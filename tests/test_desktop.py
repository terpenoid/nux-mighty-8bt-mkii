import os
from time import monotonic

import pytest

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QRect, QSize, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QScrollArea

from nux import protocol, transport
from nux.demo import DemoTransport
from support import calibrate_editor
from nux.desktop import Window
from nux.gui_session import Session


def until(check):
    end = monotonic()+4
    while not check() and monotonic()<end:
        QTest.qWait(10)
    assert check()


class Trace(DemoTransport):
    def __init__(self):
        super().__init__()
        calibrate_editor(self)
        self.sent = []
        self.lost = self.drop_write = False

    def send(self, pkt):
        self.sent.append(pkt)
        if self.drop_write and pkt[0]==176:
            return
        super().send(pkt)

    def receive(self, timeout):
        if self.lost:
            raise OSError("USB disconnected")
        return super().receive(timeout)

    def writes(self):
        return [p for p in self.sent if p[0] in (176,192)]


@pytest.fixture(scope="session")
def qt_app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def settings(tmp_path, qt_app, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    from PySide6.QtCore import QSettings
    yield QSettings(str(tmp_path / "window.ini"), QSettings.Format.IniFormat)
    # These tests close multiple windows without running QApplication.exec().
    for widget in qt_app.topLevelWidgets():
        if isinstance(widget, Window):
            widget.close()
            widget.deleteLater()
    qt_app.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture
def editor(monkeypatch, qt_app, settings):
    def forbidden(*args,**kwargs):
        pytest.fail("Demo attempted hardware discovery")
    monkeypatch.setattr(transport,"ports",forbidden)
    midi = Trace()
    window = Window(True, lambda demo: Session(demo,lambda:midi), settings=settings)
    window.show()
    until(lambda: window.confirmed is not None and window.strips["amp"].isEnabled())
    try:
        yield window,midi
    finally:
        worker = window.worker
        window.close()
        until(lambda: not worker or window.worker is None or not worker.isRunning())
        window.deleteLater()
        qt_app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def exact(control, text):
    QTest.keyClick(control.track, Qt.Key_Return)
    control.field.setText(text)
    QTest.keyClick(control.field, Qt.Key_Return)


def test_layout_and_operations(editor):
    w,m = editor
    assert list(w.strips) == ["gate","efx","amp","ir","mod","delay","reverb"]
    assert all(s.isVisible() for s in w.strips.values()) and not m.writes()
    amp = w.strips["amp"]
    mix = w.strips["delay"].controls["Mix"][1]
    assert isinstance(amp.controls["Bright"][1],QCheckBox)
    assert amp.controls["Bright"][1].isEnabled()
    amp.models.setCurrentText("Hiwire")
    amp.models.activated.emit(amp.models.currentIndex())
    assert w.pending and w.confirmed.blocks["amp"].model_name=="Jazz Clean"
    until(lambda: not w.pending)
    assert "Presence" in amp.controls and "Bright" not in amp.controls
    assert w.strips["delay"].controls["Mix"][1] is mix
    w.strips["delay"].toggle.click()
    until(lambda: not w.pending and mix.isEnabled())
    exact(mix.parentWidget(), "35")
    # The completed signal can arrive before command_finished re-enables navigation.
    until(lambda: not w.pending and w.slots[4].isEnabled())
    assert w.confirmed.parameters["delay"] == 35 and len(m.writes()) == 3
    w.slots[4].click()
    until(lambda:w.confirmed.index==4 and not w.pending)
    assert w.slots[4].isChecked() and len(m.writes()) == 4
    # Exercise the fallback independently of the host screen size.
    w.window_fit.apply(QRect(0, 0, 700, 400), QSize(12, 32))
    w.resize(680,360)
    QTest.qWait(25)
    assert w.findChild(QScrollArea).horizontalScrollBar().maximum() > 0


def test_physical_burst_unknown_and_stale(editor):
    w,m = editor
    m.sent.clear()
    # Inject physical changes into the simulated endpoint, including asynchronous events.
    for value in range(20,30):
        m.payload[27] = value
        m.queue.append(protocol.gain_change(value))
    m.payload[3] = 63
    until(lambda:w.confirmed.gain==29)
    assert w.strips["amp"].models.currentText().startswith("Unknown ID 63")
    assert not m.writes() and m.sent.count(protocol.LIVE_REQUEST)==1
    DemoTransport.send(m,protocol.program_change(3))
    m.queue.append(protocol.program_change(3))
    until(lambda:w.confirmed.index==3)
    assert not m.writes()
    worker = w.worker
    m.lost = True
    until(lambda:w.worker is None)
    assert "stale" in w.status.text() and not w.strips["amp"].isEnabled()
    m.lost = False
    w.connection_click()
    until(lambda:w.strips["amp"].isEnabled())
    assert not m.writes()


def test_guard_and_error(editor):
    w,m = editor
    # completed may precede command_finished. Wait for the next edit to be authorized.
    m.payload[3] = 6
    w.send("scalar","gain",20)
    until(lambda: not w.pending and w.patch.isEnabled())
    assert not m.writes() and w.confirmed.blocks["amp"].model_name=="Hiwire"
    DemoTransport.send(m,protocol.program_change(2))
    w.send("enable","delay",None)
    until(lambda: not w.pending and w.patch.isEnabled())
    assert not m.writes() and w.confirmed.index==2
    m.drop_write = True
    w.send("scalar","gain",97)
    until(lambda: not w.pending and w.patch.isEnabled())
    assert "mismatch" in w.statusBar().currentMessage() and w.confirmed.gain!=97
    assert m.writes() == [protocol.gain_change(97)]
    w.connection_click()
    w.send("scalar","gain",10)
    until(lambda:w.worker is None)
    assert len(m.writes())==1


def test_discovery_failure_and_retry(monkeypatch, qt_app, settings):
    def unavailable(_):
        return ["Midi Through"], []
    monkeypatch.setattr(transport,"ports",unavailable)
    w = Window(settings=settings)
    try:
        assert not w.strips["gate"].isEnabled() and w.worker is None
        w.connection_click()
        until(lambda:w.worker is None)
        assert not w.strips["gate"].isEnabled() and w.connect_btn.isEnabled()
        assert "unavailable" in w.statusBar().currentMessage()
    finally:
        w.close()
        w.deleteLater()
        QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)


def test_drag_commit_and_incoming_mix_head(editor):
    w,m = editor
    slider = w.strips["delay"].controls["Mix"][1]
    start = slider.rect().center()
    QTest.mousePress(slider, Qt.LeftButton, pos=start)
    for n in (25,24,23,22):
        end = start + QPoint(round((n - 40) * (slider.width() - 14) / 100), 0)
        QTest.mouseMove(slider, end)
    assert not m.writes() and not w.pending
    QTest.mouseRelease(slider, Qt.LeftButton, pos=end)
    until(lambda:w.confirmed.parameters["delay"]==22)
    until(lambda:not w.pending)
    assert len(m.writes())==1
    m.payload[7] = 4
    m.payload[63] = 35
    m.queue.append(bytes.fromhex("b03723"))
    until(lambda:w.confirmed.parameters["delay"]==35)
    assert w.strips["delay"].state.enabled and w.strips["delay"].state.model_name=="Tape Echo"
    assert len(m.writes())==1


def test_extended_catalog_is_selectable(editor):
    w, midi = editor
    for block, strip in w.strips.items():
        from nux.blocks import catalog
        for model in catalog()[block]["models"]:
            if model["name"]:
                index = strip.models.findText(model["name"])
                assert index >= 0 and strip.models.model().item(index).isEnabled()
    assert not midi.writes()
    assert w.strips["gate"].controls["Sens"][0] == "gate.sens"


def test_live_extended_controls_and_patch(editor):
    w, midi = editor
    exact(w.strips["gate"].numeric["Sens"], "43")
    # Wait for command_finished to re-arm the next control after readback.
    until(lambda: not w.pending and w.strips["amp"].controls["Bright"][1].isEnabled())
    assert midi.writes() == [bytes([176, 43, 43])]
    w.strips["amp"].controls["Bright"][1].click()
    until(lambda: not w.pending and w.patch.isEnabled())
    assert midi.writes()[-1] == bytes([176, 28, 0])
    exact(w.fader, "-2.9")
    until(lambda: not w.pending and w.patch.isEnabled())
    assert midi.writes()[-1] == bytes([176, 73, 38]) and w.confirmed.payload[84] == 38
    midi.payload[84] = 27
    midi.queue.append(bytes([176, 73, 27]))
    until(lambda: w.patch.value() == 27)
    assert len(midi.writes()) == 3
    amp = w.strips["amp"]
    amp.models.setCurrentText("Tweedy")
    amp.models.activated.emit(amp.models.currentIndex())
    until(lambda: not w.pending)
    assert "Bright" not in amp.controls and "Middle" not in amp.controls
    assert len(midi.writes()) == 4


def test_patch_drag_replaced_after_physical_preset_switch(editor):
    w, midi = editor
    stale = w.patch
    QTest.mousePress(stale, Qt.LeftButton)
    QTest.mouseMove(stale, QPoint(10, 30))
    assert w.fader.drag and w.fader.value != w.fader.confirmed
    DemoTransport.send(midi, protocol.program_change(1))
    midi.queue.append(protocol.program_change(1))
    until(lambda: w.confirmed.index == 1)
    QTest.mouseRelease(stale, Qt.LeftButton)
    assert not w.fader.drag and w.patch.value() == midi.payload[84]
    assert not midi.writes()


def test_enum_widget_uses_declared_codes(qt_app):
    from PySide6.QtWidgets import QComboBox
    from nux.blocks import BlockState
    from nux.desktop import BlockEditorWidget
    # Synthetic schema exercises enum rendering without assigning semantics to a real CC.
    strip = BlockEditorWidget("mod", "MOD", "#ffffff")
    state = BlockState("mod", 1, 1, "CE-1", True, "VERIFIED", "OBSERVED", {
        "Mode": dict(type="enum", core="mod.example", choices={"2": "A", "7": "B"},
                     raw=7, status="VERIFIED")})
    from types import SimpleNamespace
    calls = []
    strip.edit.connect(lambda *args: calls.append(args))
    strip.display(SimpleNamespace(index=0, blocks={"mod": state}, parameters={}))
    widget = strip.controls["Mode"][1]
    assert isinstance(widget, QComboBox) and widget.currentData() == 7 and not calls
    widget.activated.emit(0)
    assert calls == [("scalar", "mod.example", 2)]
    strip.deleteLater()


def test_editor_page_rebuilds_rotary_enum_and_sparse_amp(editor):
    w, midi = editor
    for block, model in [("efx", "Touch Wah"), ("amp", "Tweedy")]:
        w.send("select", block, model)
        until(lambda: not w.pending)
    strip = w.strips["efx"]
    assert list(strip.controls) == ["Type", "Wow", "Sense"]
    combo = strip.controls["Type"][1]
    assert combo.isEnabled() and {combo.itemData(i) for i in range(combo.count())} == {0, 1, 2, 3}
    midi.payload[20] = 42
    midi.queue.append(bytes((176, 17, 42)))
    until(lambda: "raw 42" in combo.placeholderText())
    assert combo.currentIndex() == -1
    assert list(w.strips["amp"].controls) == ["Gain", "Master", "Tone"]
    assert w.strips["amp"].controls["Tone"][0] == "amp.tone"
    assert len(midi.writes()) == 2
    combo.activated.emit(combo.findData(1))
    until(lambda: not w.pending)
    assert combo.currentData() == 1 and midi.payload[20] == 1
    assert midi.writes()[-1] == bytes((176, 0x11, 1))


@pytest.mark.parametrize("kind", ["slider", "knob"])
def test_all_catalog_pages_build_without_sending(qt_app, kind):
    from nux.gui_parameters import CompactKnob
    from types import SimpleNamespace
    from PySide6.QtWidgets import QComboBox, QSlider
    from nux.blocks import catalog, decode_block, parameters
    from nux.desktop import BlockEditorWidget

    emitted = []
    for key, block in catalog().items():
        strip = BlockEditorWidget(key, key, "#ffffff", kind)
        strip.edit.connect(lambda *args: emitted.append(args))
        for model in block["models"]:
            if not model["name"]:
                continue
            payload = bytearray(128)
            payload[block["offset"]] = model["id_candidate"]
            state = decode_block(key, payload)
            strip.display(SimpleNamespace(index=0, blocks={key: state}))
            fields = list(parameters(model).values())
            assert list(strip.controls) == [p["name"] for p in fields]
            grid = strip.body.layout()
            positions = []
            for p in fields:
                control = strip.numeric.get(p["name"]) or strip.controls[p["name"]][1]
                row, col, *_ = grid.getItemPosition(grid.indexOf(control))
                positions.append(((row, col), p["type"]))
            assert [t for _, t in sorted(positions)] == sorted(
                (p["type"] for p in fields), key=["numeric", "enum", "boolean"].index)
            for p in fields:
                target, widget, _ = strip.controls[p["name"]]
                assert target == p["write_key"] and widget.isEnabled()
                assert isinstance(widget, {"numeric": QSlider if kind == "slider" else CompactKnob, "boolean": QCheckBox,
                                           "enum": QComboBox}[p["type"]])
        strip.deleteLater()
    assert not emitted


@pytest.mark.parametrize("block,model,name,cc,offset,choices", [
    ("efx", "Touch Wah", "Type", 0x11, 20, ["CRY", "VX", "FULL", "TALK"]),
    ("mod", "S.C.F.", "Mode", 0x31, 56, ["Chorus", "P.M.", "FLANGER"]),
])
def test_enum_switch_leaves_unmapped_inherited_value(editor, block, model, name, cc, offset, choices):
    window, midi = editor
    midi.payload[offset] = 65 if block == "efx" else 20
    window.send("select", block, model)
    until(lambda: not window.pending)
    combo = window.strips[block].controls[name][1]
    assert combo.currentIndex() == -1 and window.confirmed.payload[offset] == midi.payload[offset]
    assert len(midi.writes()) == 1
    assert [(combo.itemData(i), combo.itemText(i)) for i in range(combo.count())] == list(enumerate(choices))
    for raw, label in enumerate(choices[2:], 2):
        combo.activated.emit(combo.findData(raw))
        until(lambda: not window.pending)
        assert midi.writes()[-1] == bytes((176, cc, raw))
        assert window.confirmed.payload[offset] == raw and combo.currentText() == label
    assert len(midi.writes()) == 1 + len(choices[2:])


@pytest.mark.parametrize("block,model,offset,initial,target", [
    ("amp", "Super Rvb", 32, 50, 50),
    ("amp", "Super Rvb", 32, 1, 1),
    ("mod", "U-Vibe", 56, 2, 2),
    ("efx", "Touch Wah", 20, 3, 3),
])
def test_select_preserves_compatible_and_bypass(editor, block, model, offset, initial, target):
    from nux.blocks import catalog, model_named

    w, midi = editor
    if block == "mod":
        w.send("select", block, "S.C.F.")
        until(lambda: not w.pending)
    midi.payload[offset] = initial
    before = bytes(midi.payload)
    midi.sent.clear()
    w.send("select", block, model)
    until(lambda: not w.pending)
    expected = bytearray(before)
    head = catalog()[block]["offset"]
    expected[head] = (before[head] & 64) | model_named(block, model)["id_candidate"]
    expected[offset] = target
    assert w.confirmed.payload == midi.payload == expected
    assert len(midi.writes()) == 1 + (initial != target)


def test_raw_gui_model_select_is_rejected():
    from nux.device import Device
    midi = Trace()
    worker = Session(True)
    dev = Device(midi)
    results = []
    worker.completed.connect(results.append)
    worker.command(dev, ("select", "efx", "Touch Wah", dev.live(), "efx", 0))
    assert "requires a reviewed plan" in results[-1] and not midi.writes()


def test_invalid_existing_discrete_on_connection_refresh_and_preset(qt_app, settings):
    from nux.blocks import model_named

    midi = Trace()
    midi.payload[2] = model_named("efx", "Touch Wah")["id_candidate"]
    midi.payload[20] = 65
    midi.bank[1] = bytes(midi.payload)
    w = Window(True, lambda demo: Session(demo, lambda: midi), settings)
    try:
        w.show()
        until(lambda: w.confirmed is not None and w.strips["efx"].isEnabled())
        combo = w.strips["efx"].controls["Type"][1]
        assert combo.currentIndex() == -1 and "65" in combo.placeholderText()
        midi.payload[20] = 44
        midi.queue.append(bytes((176, 17, 44)))
        until(lambda: "44" in combo.placeholderText())
        assert not midi.writes()
        w.slots[1].click()
        until(lambda: not w.pending)
        assert midi.writes() == [protocol.program_change(1)]
        assert w.confirmed.payload[20] == 65 and combo.currentIndex() == -1
    finally:
        w.close()


@pytest.mark.parametrize("saved", ["missing", "invalid", "offscreen"])
def test_window_geometry_restore_and_first_size(qt_app, settings, saved):
    from PySide6.QtCore import QByteArray
    if saved == "invalid":
        settings.setValue("window/geometry", QByteArray(b"invalid"))
    if saved == "offscreen":
        old = Window(settings=settings)
        old.move(30000, 30000)
        old.close()
    w = Window(settings=settings)
    w.show()
    QTest.qWait(10)
    assert w.screen().availableGeometry().contains(w.frameGeometry())
    w.resize(680, 440)
    w.move(16, 22)
    QTest.qWait(10)
    geometry = w.geometry()
    w.close()
    again = Window(settings=settings)
    again.show()
    QTest.qWait(10)
    assert again.geometry() == geometry
    again.showMaximized()
    QTest.qWait(10)
    again.close()
    final = Window(settings=settings)
    assert final.isMaximized()
    final.close()


def test_longest_rack_fits_first_height_without_resizing_on_select(editor):
    w, _ = editor
    original = w.size()
    for model in ("Hiwire", "Jazz Clean"):
        w.send("select", "amp", model)
        until(lambda: not w.pending)
        QTest.qWait(10)
        assert w.size() == original
        assert w.findChild(QScrollArea).verticalScrollBar().maximum() == 0


def test_geometry_fits_desktop_and_changed_display(tmp_path):
    import json
    import subprocess
    import sys

    screen = tmp_path / "screen.json"
    store = tmp_path / "window.ini"
    script = """
import sys
from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest
from nux.desktop import QApplication, Window, QScrollArea

app = QApplication([])
w = Window(True, settings=QSettings(sys.argv[1], QSettings.Format.IniFormat))
w.show()
try:
    for _ in range(100):
        QTest.qWait(15)
        if w.confirmed:
            break
    assert w.confirmed
    assert w.screen().availableGeometry().contains(w.frameGeometry())
    area = w.findChild(QScrollArea)
    assert len({b.y() for b in w.slots}) == 1
    assert all(b.width() == b.height() and b.isVisible() for b in w.slots)
    assert w.slots[-1].geometry().right() < w.saver.save.x()
    assert w.strips["reverb"].geometry().right() < w.column.x()
    assert w.saver.save.geometry().right() < w.width()
    if sys.argv[2] == "large":
        assert not area.verticalScrollBar().maximum() and not area.horizontalScrollBar().maximum()
        w.move(600, 250)
    else:
        assert area.horizontalScrollBar().maximum() > 0
finally:
    w.close()
"""
    for name, width, height, scale in [("large", 1920, 1080, "1"), ("small", 1080, 800, "1.25"),
                                       ("scaled", 1280, 900, "1.5")]:
        screen.write_text(json.dumps({"screens": [{"name": name, "width": width, "height": height,
                                                   "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1}]}))
        subprocess.run([sys.executable, "-c", script, str(store), name], check=True, timeout=15,
                       env=dict(os.environ, QT_QPA_PLATFORM=f"offscreen:configfile={screen}",
                                QT_SCALE_FACTOR=scale))


def test_tuner_monitor_raw_frames_and_controls(editor, caplog):
    w, midi = editor
    caplog.set_level("DEBUG", logger="nux.gui_session")
    w.tuner_action.trigger()
    dialog = w.tuner
    dlg = dialog.diagnostics
    assert dialog.isVisible() and not dlg.isVisible()
    dialog.toggle.click()
    assert dlg.isVisible()
    w.tuner_action.trigger()
    assert w.tuner is dialog
    until(lambda: dlg.pending is None)
    assert "Parameters reply" in dlg.exchange.text() and "Sent · ON" in dlg.exchange.text()
    frames = ["B0 70 01", "B0 71 02", "B0 72 03", "90 73 10",
              "B0 74 12", "F0 7D 01 02 F7", "BF 73 55", "BF 73 55"]
    midi.queue.extend(map(bytes.fromhex, frames))
    until(lambda: dlg.counts[115] == 2)
    assert dlg.counts == {112: 1, 113: 1, 114: 1, 115: 2}
    assert dlg.rows[115][0].text() == "85"
    assert dlg.last.text().endswith("BF 73 55")
    assert "b0 74 12" in caplog.text and "f0 7d 01 02 f7" in caplog.text
    assert dlg.rows[115][2].text() == "1"
    closing_progress = []
    diag = dialog.diagnostics
    diag.status_changed.connect(closing_progress.append)
    dialog.close()
    until(lambda: w.tuner is None)
    assert closing_progress[-2:] == [
        f"Sent · OFF · {protocol.TUNER_OFF.hex(' ').upper()}",
        f"Reply · {protocol.TUNER_REPLY.hex(' ').upper()}",
    ]
    assert [p for p in midi.sent if p.startswith(protocol.TUNER_PREFIX)] == [
        protocol.TUNER_QUERY, protocol.TUNER_ON, protocol.TUNER_OFF]


@pytest.mark.parametrize("drop,close_early", [
    ("query", False), ("wrong", False), ("query", True), ("on", False), ("on", True), ("off", False),
])
def test_tuner_exchange_teardown(editor, monkeypatch, drop, close_early):
    w, midi = editor
    send = midi.send
    packet_to_drop = {"query": protocol.TUNER_QUERY, "wrong": protocol.TUNER_QUERY,
                      "on": protocol.TUNER_ON, "off": protocol.TUNER_OFF}[drop]

    def drop_reply(packet):
        if packet == packet_to_drop:
            midi.sent.append(packet)
            if drop == "wrong":
                midi.queue.append(protocol.TUNER_REPLY)
        else:
            send(packet)

    monkeypatch.setattr(midi, "send", drop_reply)
    w.tuner_action.trigger()
    dialog = w.tuner
    diag = dialog.diagnostics
    if close_early:
        until(lambda: packet_to_drop in midi.sent)
    else:
        until(lambda: diag.pending is None)
        if drop != "off":
            assert "Error" in diag.exchange.text()
    if drop == "off":
        # The main window must keep the session alive until OFF times out.
        w.close()
        assert w.worker is not None and w.tuner is dialog
    else:
        dialog.reject()
    if w.tuner is not None:
        dialog.reject()
    until(lambda: w.tuner is None)
    expected = [protocol.TUNER_QUERY]
    if drop in ("on", "off"):
        expected.extend([protocol.TUNER_ON, protocol.TUNER_OFF])
    assert [p for p in midi.sent if p.startswith(protocol.TUNER_PREFIX)] == expected


def test_tuner_note_class_updates(editor):
    w, midi = editor
    w.tuner_action.trigger()
    dlg = w.tuner.diagnostics
    assert dlg.note_class.text() == "No data"
    cases = list(enumerate("A B♭ B C C♯ D E♭ E F F♯ G G♯".split()))
    cases.extend([(12, "Unknown code"), (127, "Unknown code"), (0, "A")])
    for count, (code, name) in enumerate(cases, start=1):
        midi.queue.append(bytes([0xBF, 113, code]))
        until(lambda: dlg.counts[113] == count)
        assert dlg.note_class.text() == name
        assert dlg.rows[113][0].text() == str(code)


def test_tuner_raw_change_and_reconnect(editor):
    w, midi = editor
    w.tuner_action.trigger()
    dlg = w.tuner.diagnostics
    for count, (value, change) in enumerate([(60, "—"), (65, "5"), (65, "0"), (52, "-13")], start=1):
        midi.queue.extend([bytes([0xB0, 114, 9]), bytes([0xB0, 115, value])])
        until(lambda: dlg.counts[115] == count)
        assert dlg.rows[115][0].text() == str(value)
        assert dlg.raw_change.text() == change
        assert dlg.last.text().endswith(f"B0 73 {value:02X}")
        assert dlg.note_class.text() == "No data"

    midi.queue.append(bytes([0xB0, 113, 9]))
    until(lambda: dlg.note_class.text() == "F♯")
    w.connect_btn.click()
    until(lambda: w.worker is None)
    assert w.tuner.diagnostics is dlg
    assert "Session lost" in dlg.exchange.text()
    w.tuner.close()
    until(lambda: w.tuner is None)
    w.connect_btn.click()
    until(lambda: w.worker and w.worker.session_id and w.strips["amp"].isEnabled())
    w.tuner_action.trigger()
    assert w.tuner.diagnostics.note_class.text() == "No data"
    assert w.tuner.diagnostics.counts == dict.fromkeys(range(112, 116), 0)
    midi.queue.append(bytes([0xB0, 115, 45]))
    until(lambda: w.tuner.diagnostics.counts[115] == 1)
    assert w.tuner.diagnostics.raw_change.text() == "—"


@pytest.mark.parametrize("query_error", [False, True])
def test_audio_independent_of_midi_diagnostics(editor, monkeypatch, query_error):
    import math
    import struct
    from queue import Empty, Queue
    from nux import desktop
    from nux.audio_capture import CaptureDevice, RATE
    from nux.gui_audio_tuner import Tuner

    w, midi = editor
    queue = Queue()
    opened = []
    released = []

    def source(address, stopped):
        opened.append(address)
        try:
            while not stopped():
                try:
                    yield queue.get(timeout=.01)
                except Empty:
                    continue
        finally:
            released.append(address)

    def dialog(parent, session, **options):
        return Tuner(parent, session, discover=lambda: [CaptureDevice("fake", "NUX")], source=source)

    monkeypatch.setattr(desktop, "Tuner", dialog)
    if query_error:
        original_send = midi.send

        def wrong(packet):
            if packet == protocol.TUNER_QUERY:
                midi.sent.append(packet)
                midi.queue.append(protocol.TUNER_REPLY)
            else:
                original_send(packet)
        monkeypatch.setattr(midi, "send", wrong)
    actions = [a.text() for a in w.menuBar().actions() if "Tuner" in a.text()]
    assert actions == ["Tuner…"]
    start = len(midi.sent)
    w.tuner_action.trigger()
    w.tuner_action.trigger()
    tuner = w.tuner
    diag = tuner.diagnostics
    until(lambda: diag.pending is None)
    if query_error:
        assert "Error" in diag.exchange.text()
    tone = b"".join(struct.pack("<ii", int(2**29 * math.sin(math.tau * 111.60 * i / RATE)), 0)
                    for i in range(RATE // 5))
    queue.put(tone)
    until(lambda: tuner.pitch.text() == "A2")
    reading = tuner.status.text()
    assert "Hz" in reading
    points = list(tuner.history.points)
    assert len(points) == 1
    name, cents = points[0].pitch
    assert name == "A2"
    assert cents == pytest.approx(1200 * math.log2(111.60 / 110), abs=.2)
    midi.queue.extend(map(bytes.fromhex, ["BF 71 03", "BF 73 7F", "BF 73 00"]))
    until(lambda: diag.counts[115] == 2)
    assert "Audio class A · CC 113 class C" == diag.comparison.text()
    assert diag.raw_change.text() == "-127" and tuner.status.text() == reading and tuner.pitch.text() == "A2"
    assert list(tuner.history.points) == points
    assert opened == ["fake"] and not released
    if query_error:
        midi.lost = True
        until(lambda: "Session lost" in diag.exchange.text())
        queue.put(bytes(len(tone)))
        until(lambda: tuner.status.text() == "Signal below threshold")
    tuner.close()
    until(lambda: w.tuner is None)
    assert released == opened
    expected = [protocol.TUNER_QUERY] if query_error else [
        protocol.TUNER_QUERY, protocol.TUNER_ON, protocol.TUNER_OFF]
    assert midi.sent[start:] == expected


def test_appearance_is_local_and_persistent(editor, settings):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QRadioButton
    w, midi = editor
    assert w.kind == "slider"
    until(w.patch.isEnabled)
    context = w.confirmed_context()
    before = w.confirmed
    sent = list(midi.sent)

    def choose():
        dialog = QApplication.activeModalWidget()
        next(b for b in dialog.findChildren(QRadioButton) if b.text() == "Knobs").click()
        dialog.accept()

    QTimer.singleShot(0, choose)
    w.appearance_action.trigger()
    assert w.kind == "knob" and w.fader.kind == "fader"
    assert w.confirmed_context() == context and w.confirmed is before and not w.modified
    for strip in w.strips.values():
        for name, c in strip.numeric.items():
            assert c.kind == "knob" and c.value == strip.state.parameters[name]["raw"]
    assert midi.sent == sent
    other = Window(settings=settings)
    assert other.kind == "knob" and not other.fader.isEnabled()
    other.close()
    other.deleteLater()
    w.strips["delay"].toggle.click()
    enabled = before.blocks["delay"].enabled
    assert w.pending and w.strips["delay"].toggle.isChecked() == enabled
    w.set_controls("slider")
    assert w.pending and not w.patch.isEnabled()
    until(lambda: not w.pending)
    assert w.strips["delay"].toggle.isChecked() != enabled and len(midi.writes()) == 1
    w.connection_click()
    until(lambda: w.worker is None)
    w.set_controls("knob")
    assert not w.strips["delay"].isEnabled() and len(midi.writes()) == 1


def test_exact_patch_and_hints(editor):
    from test_gui_parameters import wheel
    w, midi = editor
    assert "adjust" in w.hint.text()
    w.findChild(QScrollArea).ensureWidgetVisible(w.patch)
    QTest.qWait(20)
    QTest.mouseMove(w.patch)
    assert "Shift" in w.hint.text()
    w.statusBar().showMessage("Unconfirmed · timeout")
    QTest.mouseMove(w.slots[3])
    assert w.hint.isHidden() and "timeout" in w.statusBar().currentMessage()
    w.statusBar().clearMessage()
    assert w.hint.isVisible() and "preset 4" in w.hint.text()
    QTest.mouseMove(w.status)  # Leave preset hover before subsequent palette tests.
    c = w.fader
    exact(c, "+0.1")
    assert c.field.text() == "+0.0 dB"
    exact(c, "NaN")
    assert c.field.property("invalid")
    QTest.keyClick(c.field, Qt.Key_Escape)
    assert not midi.writes()
    exact(c, "+7.72")
    assert c.confirmed == 50 and w.pending
    until(lambda: not w.pending)
    until(w.patch.isEnabled)
    assert c.confirmed == 82 and c.field.text() == "+7.7 dB"
    assert midi.writes() == [bytes((176, 73, 82))]
    w.set_controls("knob")
    control = w.strips["delay"].numeric["Mix"]
    until(control.track.isEnabled)
    wheel(control.track, mod=Qt.ShiftModifier)
    until(lambda: not w.pending)
    assert control.confirmed == 41 and len(midi.writes()) == 2


def test_patch_field_fit_and_abandoned_edit(editor):
    from nux.preset_preview import patch_level_text
    w, midi = editor
    c = w.fader
    for raw in range(101):
        text = patch_level_text(raw)
        c.set_confirmed(raw)
        assert c.field.text() == text and c.field.width() >= c.field.fontMetrics().horizontalAdvance(text) + 10
    c.set_confirmed(w.confirmed.payload[84])
    QTest.keyClick(c.track, Qt.Key_Return)
    c.field.setText("12")
    w.slots[0].setFocus()
    assert c.field.isReadOnly() and c.field.text() == "+0.0 dB"
    strip = w.strips["amp"]
    assert strip.actions.menu() is strip.menu
    strip.menu.popup(strip.actions.mapToGlobal(QPoint(0, 0)))
    strip.menu.close()
    assert not w.pending and not midi.writes()
