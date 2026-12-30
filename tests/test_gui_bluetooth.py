"""Real Qt worker, simulated BlueZ, ALSA routes and segmented Bluetooth MIDI."""
from contextlib import contextmanager
from threading import Event

import pytest
pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from nux import gui_connection as prefs, protocol
from nux.bluetooth import connection
from nux.demo import DemoTransport
from support import calibrate_editor
from nux.desktop import Window
from nux.gui_session import Session
from test_bluetooth_transport import Fake
from test_desktop import qt_app, settings, until

ADDRESS = "02:00:00:00:00:01"  # Synthetic peer
LIVE = protocol.LIVE_REQUEST
stored = protocol.stored_request


@pytest.fixture
def radio(monkeypatch, settings, qt_app):
    fake = Fake(monkeypatch)
    fake.amp = DemoTransport()
    calibrate_editor(fake.amp)
    fake.links = []

    @contextmanager
    def manager(list_only=False, **opts):
        if list_only:
            yield [ADDRESS]
            return
        assert opts["expected"] == ADDRESS
        fake.links.append(opts["stop"])
        yield fake.link

    def reply(packet):
        fake.amp.send(packet)
        if packet[0] in (176, 192):
            return []
        raw = fake.amp.receive(0)
        if packet[4:5] in (b"\x19", b"\x6f"):
            return [raw]
        return [raw[:7] + bytes([48+i]) + raw[7+a:7+b] + b"\xf7"
                for i, (a, b) in enumerate(((0, 50), (50, 100), (100, 128)))]

    fake.respond = reply
    monkeypatch.setattr(connection, "manager", manager)
    yield fake
    for w in qt_app.topLevelWidgets():
        if isinstance(w, Window) and w.kind_selected == "bluetooth":
            w.close()
            until(lambda: w.worker is None and w.scan is None)


def configure(settings):
    settings.setValue("connection/transport", "bluetooth")
    settings.setValue(prefs.DEVICE_KEY, ADDRESS)


def dialog(w):
    w.connection_settings()
    return next(d for d in w.findChildren(prefs.ConnectionSettings) if d.isVisible())


@pytest.mark.parametrize("kind", ["slider", "knob"])
def test_gui_budget(settings, radio, kind):
    def validation(*args, **kwargs):
        return Session(*args, **kwargs, refresh_interval=None)

    w = Window(settings=settings, session_type=validation)
    w.show()
    assert w.kind_selected == "usb"
    d = dialog(w)
    d.transport.setCurrentIndex(1)
    d.reject()
    assert prefs.selected(settings) == "usb"
    d = dialog(w)
    d.transport.setCurrentIndex(1)
    d.scan.click()
    until(lambda: not w.scan)
    d.devices.setCurrentIndex(1)
    assert d.devices.width() >= d.devices.fontMetrics().horizontalAdvance(d.devices.currentText())
    d.accept()
    assert prefs.selected(settings) == "bluetooth" and not radio.links
    w.connect_btn.click()
    until(lambda: w.confirmed_context() and w.port_name)
    assert "Parameter editing" in w.status.text() and w.slots[0].isChecked()
    assert w.worker.connected_kind == "bluetooth"
    assert w.confirmed.payload == radio.amp.bank[0]
    d = dialog(w)
    assert not d.transport.isEnabled()
    d.reject()
    for style in ("knob", "slider", kind):
        w.set_controls(style)
        for strip in w.strips.values():
            assert strip.models.isEnabled() == (strip.key != "gate") and strip.toggle.isEnabled()
            assert all(not c.read_only for c in strip.numeric.values())
        gain = w.strips["amp"].numeric["Gain"]
        QTest.keyClick(gain.track, Qt.Key_Return)
        QTest.keyClick(gain.field, Qt.Key_Return)
        assert gain.field.isReadOnly() and gain.value == w.confirmed.gain
        assert gain.track.isEnabled() and not w.fader.read_only
    assert all(b.isEnabled() for b in w.slots)
    assert w.drum_action.isEnabled() and w.tuner_action.isEnabled()
    for action in ("select", "scalar", "preset", "disable", "enable"):
        w.send(action, "unknown", 100)
        with pytest.raises(PermissionError):
            w.worker.command(None, (action, "gain", 100, None, None, 0))
    assert "save" in w.capabilities and not w.saver.save.isEnabled()
    assert radio.actions == [0, 1, LIVE, stored(0)]
    w.open_manager()
    m = w.manager
    until(lambda: m._full() and not m.busy)
    assert [s.snapshot.payload for s in m.bank.slots] == radio.amp.bank
    m.table.selectRow(2)
    assert m.activate.isEnabled() and m.export.isEnabled() and m.extract.isEnabled()
    expected = [0, 1, LIVE, stored(0), LIVE, *map(stored, range(7)), LIVE]
    assert radio.actions == expected
    for value in (1, 1, 95, 99):
        radio.amp.payload[27] = value
        radio.emit(protocol.gain_change(value))
    until(lambda: w.confirmed.gain == 99)
    assert w.modified and gain.value == 99 and w.modifications.text()
    assert w.saver.save.isEnabled()
    m.compare.click()
    until(lambda: m.comparison and not m.busy)
    assert "Offset 27" in m.details.toPlainText()
    m.close()
    w.close()
    until(lambda: not w.worker)
    assert radio.actions == expected + [LIVE, LIVE, stored(0), LIVE, "close1", "close0"]
    assert len(radio.links) == 1


def test_startup_pc_poll_and_recovery(settings, radio):
    configure(settings)
    settings.setValue("connection/auto_connect", True)
    settings.setValue("connection/auto_reconnect", True)
    w = Window(settings=settings)
    w.show()
    until(lambda: w.port_name)
    generation = w.worker.session_id
    radio.amp.send(protocol.program_change(2))
    radio.emit(protocol.program_change(2))
    until(lambda: w.confirmed.index == 2)
    assert radio.actions[-2:] == [LIVE, stored(2)]
    w.worker.last_read = 0
    until(lambda: radio.actions.count(LIVE) == 3 and w.worker.last_read > 0)
    radio.pair[0] = None
    w.worker.last_read = 0
    until(lambda: w.retry.isActive())
    assert not w.confirmed_context()
    w._retry_connection()
    until(lambda: w.port_name)
    assert w.worker.session_id != generation and len(radio.links) == 2
    assert radio.actions[-4:] == [0, 1, LIVE, stored(2)]
    w.connection_click()
    until(lambda: not w.worker)
    assert not w.retry.isActive()


@pytest.mark.parametrize("kind", ["unknown", "bluetooth"])
def test_invalid_settings_no_fallback(settings, radio, kind):
    settings.setValue("connection/transport", kind)
    settings.setValue(prefs.DEVICE_KEY, "x" * 500)
    settings.setValue("connection/auto_connect", True)
    w = Window(settings=settings)
    w.show()
    QTest.qWait(50)
    assert not w.worker and not radio.links
    w.close()
    demo = Window(True, settings=settings)
    demo.show()
    until(lambda: demo.confirmed_context())
    assert demo.kind_selected == "demo" and not dialog(demo).scan.isEnabled()
    demo.close()
    assert not radio.links


@pytest.mark.parametrize("scanning", [False, True])
def test_close_during_discovery(settings, radio, monkeypatch, scanning):
    configure(settings)
    started = Event()

    @contextmanager
    def waiting(*args, **kw):
        started.set()
        assert kw["stop"].wait(3)
        raise InterruptedError("Cancelled")
        yield

    monkeypatch.setattr(connection, "manager", waiting)
    w = Window(settings=settings)
    w.show()
    if scanning:
        dialog(w).scan.click()
    else:
        w.connection_click()
    until(started.is_set)
    w.close()
    until(lambda: not w.isVisible() and not w.worker and not w.scan)
    assert not radio.actions


@pytest.mark.parametrize("stage", ["initial", "bank", "recovery"])
def test_close_interrupts_bluetooth(settings, radio, stage):
    configure(settings)
    settings.setValue("connection/auto_reconnect", True)
    original = radio.respond
    began = Event()

    def respond(packet):
        if stage == "initial" or stage == "bank" and packet == stored(3):
            began.set()
            assert radio.links[0].wait(3)
        return original(packet)

    radio.respond = respond
    w = Window(settings=settings)
    w.show()
    w.connection_click()
    if stage != "initial":
        until(lambda: w.port_name)
        if stage == "bank":
            w.open_manager()
        else:
            radio.pair[0] = None
            w.worker.last_read = 0
            until(w.retry.isActive)
    if stage != "recovery":
        until(began.is_set)
    before = len(radio.actions)
    w.close()
    until(lambda: not w.worker and not w.isVisible())
    assert not w.retry.isActive() and len(radio.links) == 1
    assert not any(isinstance(packet, bytes) for packet in radio.actions[before:])


@pytest.mark.parametrize("case", ["early", "during", "late"])
def test_bank_context_guard(settings, radio, case):
    configure(settings)
    w = Window(settings=settings)
    w.show()
    w.connection_click()
    until(lambda: w.port_name)
    original = radio.respond

    def respond(packet):
        if case == "early" or case == "late" and stored(6) in radio.actions:
            radio.amp.payload[27] = 88
        if case == "during" and packet == stored(2):
            radio.emit(protocol.gain_change(30))
        return original(packet)

    radio.respond = respond
    future = w.worker.request_stored_bank()
    until(future.done)
    result = future.result()
    assert result.status == "partial" and not any(slot.status == "read" for slot in result.slots)
    if case != "late":
        assert stored(3) not in radio.actions


@pytest.mark.parametrize("foreign", [False, True])
def test_session_alsa_owner(monkeypatch, settings, radio, foreign):
    """Linux sequencer reports the native task that opened each client."""
    import os
    from threading import get_native_id
    from nux.bluetooth import endpoints

    configure(settings)
    observed = []

    def graph(text, address, remote, local):
        if radio.pair[0]:
            observed.append((local, get_native_id()))
            if local != (os.getpid() if foreign else get_native_id()):
                raise ValueError("OWNER_MISMATCH")
        return tuple(radio.pair)

    monkeypatch.setattr(endpoints, "subscriptions", graph)
    w = Window(settings=settings)
    w.show()
    w.connect_btn.click()
    until(lambda: observed and (w.worker is None or w.confirmed_context()))
    w.close()
    until(lambda: w.worker is None)
    assert all(owner == tid != os.getpid() for owner, tid in observed)
    if foreign:
        assert radio.actions == [0, "close0"]
    else:
        assert radio.actions == [0, 1, LIVE, stored(0), "close1", "close0"]


@pytest.mark.parametrize("kind,echo", [("slider", False), ("knob", True)])
def test_gain_commit(settings, radio, kind, echo):
    configure(settings)
    settings.setValue(prefs.DEVICE_KEY + "_name", "Studio AMP")
    assert prefs.connecting(settings) == "Connecting to Studio AMP…"
    radio.amp.payload[27] = 28
    respond = radio.respond
    cc = bytes.fromhex("B0 17 1B")

    def reply(packet):
        parts = respond(packet)
        return [packet] if packet == cc and echo else parts

    radio.respond = reply
    w = Window(settings=settings)
    w.show()
    w.set_controls(kind)
    w.connection_click()
    assert w.status.text() == "Connecting to Studio AMP…"
    until(lambda: w.port_name)
    assert w.modified and w.worker.can_write_scalar(w.confirmed, "gain")
    assert w.worker.can_write_scalar(w.confirmed, "level")
    gain = w.strips["amp"].numeric["Gain"]
    QTest.mouseDClick(gain.field, Qt.LeftButton)
    QTest.keyClicks(gain.field, "27")
    assert radio.actions == [0, 1, LIVE, stored(0)]
    QTest.keyClick(gain.field, Qt.Key_Return)
    until(lambda: not w.pending and w.confirmed.gain == 27)
    assert gain.value == 27 and w.modified and w.modifications.text()
    assert radio.actions[:7] == [0, 1, LIVE, stored(0), LIVE, cc, LIVE]
    if echo:
        until(lambda: radio.actions.count(LIVE) == 4 and w.worker.due is None)
    future = w.worker.request_active_comparison()
    until(future.done)
    assert future.result().live.gain == 27 and future.result().stored.gain == 40
    assert radio.actions.count(cc) == 1


@pytest.mark.parametrize("failure", ["stale", "model", "preset", "extra", "lost", "timeout", "mismatch"])
def test_unconfirmed_gain(settings, radio, failure):
    configure(settings)
    assert prefs.connecting(settings) == "Connecting via Bluetooth…"
    w = Window(settings=settings)
    w.show()
    w.connection_click()
    until(lambda: w.port_name)
    original = radio.respond
    cc = bytes.fromhex("B0 17 27")

    def reply(packet):
        if packet == cc:
            if failure == "lost":
                raise OSError("Link down")
            if failure == "mismatch":
                return [cc]
            original(packet)
            if failure == "extra":
                radio.amp.payload[28] += 1
            if failure == "model":
                radio.amp.payload[3] = 2
            if failure == "preset":
                radio.amp.index = 1
            return []
        if failure == "timeout" and cc in radio.actions:
            return []
        return original(packet)

    radio.respond = reply
    if failure == "stale":
        radio.amp.payload[27] = 38
        w.send("scalar", "gain", 39)
        until(lambda: not w.pending)
        assert w.confirmed.gain == 38 and cc not in radio.actions
        return
    w.send("scalar", "gain", 39)
    until(lambda: w.worker is None)
    assert w.uncertain and w.confirmed.gain == 40
    assert w.strips["amp"].numeric["Gain"].value == 40
    assert radio.actions.count(cc) == 1
    assert radio.actions.count(LIVE) == (2 if failure == "lost" else 4 if failure == "mismatch" else 3)
    radio.respond = original
    w.connection_click()
    until(lambda: w.port_name)
    assert radio.actions.count(cc) == 1
    if failure in ("model", "preset"):
        assert "Parameter editing" in w.status.text()


@pytest.mark.parametrize("kind", ["knob", "slider"])
def test_gain_drag(settings, radio, kind):
    from PySide6.QtCore import QPoint

    configure(settings)
    w = Window(settings=settings)
    w.show()
    w.set_controls(kind)
    w.connection_click()
    until(lambda: w.port_name)
    gain = w.strips["amp"].numeric["Gain"]
    start = gain.track.rect().center()
    QTest.mousePress(gain.track, Qt.LeftButton, pos=start)
    for step in (3, 6, 9):
        end = start + (QPoint(step, 0) if kind == "slider" else QPoint(0, -step))
        QTest.mouseMove(gain.track, end)
    value = gain.value
    assert value != w.confirmed.gain and radio.actions == [0, 1, LIVE, stored(0)]
    QTest.mouseRelease(gain.track, Qt.LeftButton, pos=end)
    until(lambda: not w.pending and w.confirmed.gain == value)
    assert radio.actions[4:] == [LIVE, protocol.gain_change(value), LIVE]


def test_gain_second_read_async_event(settings, radio):
    from threading import Thread

    configure(settings)
    w = Window(settings=settings)
    w.show()
    w.connection_click()
    until(lambda: w.port_name)
    respond = radio.respond
    cc = protocol.gain_change(39)

    def delayed(packet):
        if packet == cc:
            return []
        parts = respond(packet)
        if cc in radio.actions and radio.actions.count(LIVE) == 3:
            radio.amp.send(cc)
            Thread(target=radio.emit, args=(cc,)).start()
        return parts

    radio.respond = delayed
    w.send("scalar", "gain", 39)
    until(lambda: not w.pending and w.confirmed.gain == 39)
    assert radio.actions[4:8] == [LIVE, cc, LIVE, LIVE]
    assert w.worker.midi_revision == 1 and radio.actions.count(cc) == 1


@pytest.mark.parametrize("kind", ["slider", "knob"])
def test_gain_window_hit_and_focus(settings, radio, kind):
    """Route the double-click through window hit testing and type into actual focus."""
    configure(settings)
    w = Window(settings=settings)
    w.show()
    w.set_controls(kind)
    w.connection_click()
    until(lambda: w.port_name)
    w.activateWindow()
    until(w.isActiveWindow)
    # Let the deferred rack layout and scrollbars settle before window hit testing.
    from PySide6.QtCore import QCoreApplication, QEventLoop
    QCoreApplication.processEvents(QEventLoop.AllEvents, 100)
    control = w.strips["amp"].numeric["Gain"]
    field = control.field
    until(lambda: field.isVisible() and w.childAt(field.mapTo(w, field.rect().center())) is field)
    point = field.mapTo(w, field.rect().center())
    assert w.childAt(point) is field and field.isEnabled() and control.track.isEnabled()
    handle = w.windowHandle()
    QTest.mouseClick(handle, Qt.LeftButton, pos=point)
    QTest.mouseDClick(handle, Qt.LeftButton, pos=point)
    assert w.focusWidget() is field and not field.isReadOnly() and field.selectedText() == "40"
    QTest.keyClick(handle, Qt.Key_Escape)
    assert field.isReadOnly()
    w.status.setFocus()
    QTest.keyClick(handle, Qt.Key_F2)
    assert field.isReadOnly()
    control.track.setFocus()
    QTest.keyClick(handle, Qt.Key_F2)
    assert w.focusWidget() is field and field.selectedText() == "40"
    for key in (Qt.Key_3, Qt.Key_9, Qt.Key_Return):
        QTest.keyClick(handle, key)
    until(lambda: not w.pending and w.confirmed.gain == 39)
    assert radio.actions[4:] == [LIVE, protocol.gain_change(39), LIVE]


def connected_window(settings, radio):
    configure(settings)
    w = Window(settings=settings, session_type=lambda *a, **kw: Session(*a, **kw, refresh_interval=None))
    w.show()
    w.connection_click()
    until(lambda: w.port_name and w.confirmed_context())
    return w


def enter_number(control, text):
    assert control.isEnabled() and not control.read_only
    control.track.setFocus()
    QTest.keyClick(control.track, Qt.Key_F2)
    assert not control.field.isReadOnly()
    QTest.keyClicks(control.field, text)
    QTest.keyClick(control.field, Qt.Key_Return)


def test_bluetooth_sequential_controls_and_compare(settings, radio):
    from nux.preset_preview import patch_level_text

    w = connected_window(settings, radio)
    before = w.confirmed
    bank = radio.amp.bank.copy()
    actions = [0, 1, LIVE, stored(0)]
    expected = bytearray(before.payload)

    def confirmed(cc, offset, value):
        expected[offset] = value
        actions.extend([LIVE, bytes([176, cc, value]), LIVE])
        until(lambda: not w.pending and w.confirmed.payload == bytes(expected))
        assert radio.actions == actions
        assert w.modified and w.modifications.text() and w.saver.save.isEnabled()

    for style, block, label, cc, offset in (
        ("slider", "amp", "Master", 24, 28), ("knob", "amp", "Bass", 25, 29),
        ("slider", "gate", "Sens", 43, 49), ("knob", "ir", "Low Cut", 69, 79),
        ("slider", "delay", "Mix", 55, 63), ("knob", "reverb", "Level", 62, 71),
        ("slider", "efx", "Volume", 17, 20), ("knob", "mod", "Rate", 49, 56),
    ):
        w.set_controls(style)
        c = w.strips[block].numeric[label]
        value = c.value - 1 if c.value else 1
        enter_number(c, str(value))
        confirmed(cc, offset, value)
        assert c.value == value and w.confirmed.gain == before.gain
    assert not before.blocks["delay"].enabled and not w.confirmed.blocks["delay"].enabled
    bright = w.strips["amp"].controls["Bright"][1]
    assert bright.isEnabled() and bright.isChecked()
    bright.click()
    confirmed(28, 32, 0)
    assert not bright.isChecked()
    enter_number(w.fader, "-0.24")
    confirmed(73, 84, 49)
    assert w.fader.field.text() == patch_level_text(49)
    enter_number(w.fader, "-0.24")
    assert not w.pending and radio.actions == actions
    w.open_manager()
    m = w.manager
    until(lambda: m._full() and not m.busy)
    m.compare.click()
    until(lambda: m.comparison and not m.busy)
    details = m.details.toPlainText()
    assert "10 different bytes" in details and "Offset 32" in details and "Patch Level" in details
    assert not m.activate.isEnabled() and m.export.isEnabled()
    assert radio.amp.bank == bank
    radio.amp.payload[29] = 15
    radio.emit(bytes([176, 25, 15]))
    until(lambda: w.confirmed.payload[29] == 15 and m.comparison is None)
    assert radio.actions == actions + [LIVE, *map(stored, range(7)), LIVE, LIVE, stored(0), LIVE, LIVE]
    m.close()


@pytest.mark.parametrize("block,model,label,target", [
    ("efx", "Touch Wah", "Type", 3), ("efx", "U-Vibe", "Mode", 1),
    ("mod", "S.C.F.", "Mode", 2), ("mod", "U-Vibe", "Mode", 1),
])
def test_enum_raw_code_and_unknown(settings, radio, block, model, label, target):
    from nux.blocks import catalog, model_named, parameters

    schema = model_named(block, model)
    head = catalog()[block]["offset"]
    radio.amp.payload[head] = schema["id_candidate"] | 64
    field = next(f for f in parameters(schema).values() if f["name"] == label)
    offset, cc = field["offset"], field["cc"]
    radio.amp.payload[offset] = 127
    w = connected_window(settings, radio)
    selector = w.strips[block].controls[label][1]
    assert not selector.isEnabled() and selector.currentIndex() == -1
    assert not w.worker.can_write_scalar(w.confirmed, field["write_key"])
    assert not w.fader.read_only
    radio.amp.payload[offset] = 0
    radio.emit(bytes([176, cc, 0]))
    until(lambda: selector.isEnabled() and selector.currentData() == 0)
    assert radio.actions == [0, 1, LIVE, stored(0), LIVE]
    index = selector.findData(target)
    assert index >= 0
    if model == "U-Vibe" and block == "efx":
        assert index != target
    selector.setCurrentIndex(index)
    assert not w.pending
    selector.activated.emit(index)
    until(lambda: not w.pending and w.confirmed.payload[offset] == target)
    assert radio.actions[5:] == [LIVE, bytes([176, cc, target]), LIVE]
    assert selector.currentData() == target and w.confirmed.payload[head] == schema["id_candidate"] | 64


def test_physical_pc_cancels_queued_edit_and_rebinds(settings, radio):
    w = connected_window(settings, radio)
    worker = w.worker
    stale = ("scalar", "gain", 37, w.confirmed, "amp", w.serial)
    for index in (1, 2, 3, 4, 5, 6, 0):
        radio.amp.send(protocol.program_change(index))
        radio.emit(protocol.program_change(index))
        until(lambda: w.confirmed_context() and w.confirmed.index == index)
        assert radio.actions[-2:] == [LIVE, stored(index)]
        assert not w.fader.read_only and all(b.isEnabled() for b in w.slots)
        target = 49 if w.confirmed.payload[84] != 49 else 48
        w.send("scalar", "patch.level", target)
        until(lambda: not w.pending and w.confirmed.payload[84] == target)
        assert radio.actions[-3:] == [LIVE, bytes([176, 73, target]), LIVE]
    count = len(radio.actions)
    worker.commands.put_nowait(stale)
    until(lambda: len(radio.actions) > count and not worker.command_busy)
    assert radio.actions[count:] == [LIVE] and worker is w.worker
    assert w.confirmed.gain == 40


def test_block_and_value_guards(settings, radio):
    w = connected_window(settings, radio)
    worker = w.worker
    dev = worker._executor.device
    for action, key, value, block in [
        ("scalar", "patch.level", 49, "amp"), ("scalar", "amp.bass", 49, None),
        ("scalar", "amp.bass", 49, "gate"), ("scalar", "amp.gain", 1, "amp"),
        ("scalar", "unknown", 0, None), ("enable", "amp", 0, "amp"),
        ("preset", "", 2, None), ("select", "amp", "Hiwire", "amp"),
        ("save", "", 0, None),
    ]:
        with pytest.raises(PermissionError):
            worker.command(dev, (action, key, value, w.confirmed, block, w.serial))
    for key, value, block in (("amp.bright", 2, "amp"), ("patch.level", 101, None),
                              ("level", True, "amp"), ("amp.bass", -1, "amp")):
        with pytest.raises(ValueError):
            worker.command(dev, ("scalar", key, value, w.confirmed, block, w.serial))
    assert radio.actions == [0, 1, LIVE, stored(0)]


def test_unknown_heads_and_values_disable_only_local_editing(settings, radio):
    from nux.blocks import catalog

    for spec in catalog().values():
        radio.amp.payload[spec["offset"]] = 63
    radio.amp.payload[84] = 127
    w = connected_window(settings, radio)
    assert "Preset selection" in w.status.text() and w.fader.read_only
    assert all(c.read_only for s in w.strips.values() for c in s.numeric.values())
    radio.amp.payload[3] = 1
    radio.amp.payload[32] = 2
    radio.emit(bytes([176, 3, 1]))
    until(lambda: w.confirmed.payload[3] == 1)
    assert "Parameter editing" in w.status.text() and w.fader.read_only
    assert not w.strips["amp"].numeric["Bass"].read_only
    assert not w.strips["amp"].controls["Bright"][1].isEnabled()
    assert radio.actions == [0, 1, LIVE, stored(0), LIVE]


def test_changed_bypass_before_patch_or_scoped_write(settings, radio):
    w = connected_window(settings, radio)
    for key in ("patch.level", "amp.bass"):
        radio.amp.payload[3] ^= 64
        w.send("scalar", key, 21)
        until(lambda: not w.pending)
        assert w.confirmed.payload == radio.amp.payload
    assert radio.actions == [0, 1, LIVE, stored(0), LIVE, LIVE, LIVE, LIVE]
