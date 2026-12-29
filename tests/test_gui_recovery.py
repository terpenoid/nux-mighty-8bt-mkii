"""USB lifecycle through real Qt sessions and the memory-only Mido backend."""
import pytest

pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QDialog, QFileDialog, QInputDialog

from nux import protocol
from nux.desktop import Window
from test_desktop import Trace, qt_app, settings, until
from test_gui_connection import KEY, PORT, backend, change_setting
from test_gui_presets import INITIAL, open_manager, read_bank

RECOVER = "connection/auto_reconnect"
NEW = PORT.replace("20:", "45:")


def setting(w, enabled):
    w.connection_settings_action.trigger()
    dialog = next(d for d in w.findChildren(QDialog)
                  if d.windowTitle() == "Connection Settings" and d.isVisible())
    box = next(c for c in dialog.findChildren(QCheckBox)
               if c.text() == "Reconnect automatically after connection loss")
    before = box.isChecked()
    box.setChecked(enabled)
    dialog.accept()
    return before


def connect(w):
    w.connect_btn.click()
    until(lambda: w.port_name and w.confirmed_context())


@pytest.fixture
def online(backend, settings):
    settings.setValue(RECOVER, True)
    w = Window(settings=settings)
    w.show()
    connect(w)
    return w


def lose(w, backend):
    backend.names = []
    backend.midi.lost = True
    until(lambda: w.worker is None)
    assert w.confirmed_context() is None and not w.patch.isEnabled()
    assert not any(b.isChecked() or b.isEnabled() for b in w.slots)


def retry(w, backend, index=3):
    backend.names = [NEW]
    backend.midi = Trace()
    backend.midi.index = index
    backend.midi.payload[:] = backend.midi.bank[index]
    backend.midi.payload[27] = 29
    assert w.retry.isActive()
    w.retry.timeout.emit()
    assert "Reconnecting" in w.status.text() and not w.patch.isEnabled()
    worker = w.worker
    w.retry.timeout.emit()
    assert w.worker is worker
    until(lambda: w.port_name == NEW and w.confirmed_context())
    return backend.midi


def test_preferences_and_intent(backend, settings):
    w = Window(settings=settings)
    w.show()
    connect(w)
    lose(w, backend)
    assert not w.retry.isActive() and "Connection lost" in w.status.text()
    assert not setting(w, True)
    settings.sync()
    saved = QSettings(settings.fileName(), QSettings.Format.IniFormat)
    assert saved.value(RECOVER, type=bool) and not saved.value(KEY, False, type=bool)
    assert not w.retry.isActive()
    backend.names, backend.midi = [PORT], Trace()
    connect(w)
    w.connect_btn.click()
    until(lambda: w.worker is None)
    assert setting(w, False) and not setting(w, True)
    assert not w.retry.isActive() and backend.attempts == 2


@pytest.mark.parametrize("startup", [False, True])
@pytest.mark.parametrize("recover", [False, True])
def test_launch_matrix(backend, settings, qt_app, startup, recover):
    backend.names = ["Midi Through"]
    settings.setValue(KEY, startup)
    settings.setValue(RECOVER, recover)
    w = Window(settings=settings)
    w.show()
    qt_app.processEvents()
    if startup:
        until(lambda: backend.attempts and w.worker is None)
    assert backend.attempts == int(startup) and not backend.opened
    assert w.retry.isActive() == (startup and recover)
    assert not w.startup.isActive() and qt_app.activeModalWidget() is None
    assert "stale" not in w.status.text() and w.confirmed is None
    if not startup:
        # An unsuccessful manual connection never opts into startup waiting.
        w.connect_btn.click()
        until(lambda: w.worker is None)
        assert not w.retry.isActive()
        backend.names = [PORT]
        connect(w)
        lose(w, backend)
        assert w.retry.isActive() == recover


@pytest.fixture
def waiting(backend, settings):
    backend.names = []
    settings.setValue(KEY, True)
    settings.setValue(RECOVER, True)
    w = Window(settings=settings)
    w.show()
    until(w.retry.isActive)
    assert w.status.text() == "Waiting for amplifier…" and w.cancel_retry.isVisible()
    assert w.recovery_ports is None and w.worker is None
    return w


def test_startup_wait_then_recovery(waiting, backend, qt_app):
    w = waiting
    timer = w.retry
    for attempt, delay in enumerate((1, 2, 4, 8, 10, 10), 2):
        assert timer.interval() == delay * 1000 and not w.startup.isActive()
        timer.timeout.emit()
        worker = w.worker
        assert worker and not timer.isActive() and w.status.text() == "Connecting"
        timer.timeout.emit()
        assert w.worker is worker
        until(timer.isActive)
        assert w.retry is timer and backend.attempts == attempt and w.worker is None
        assert not w.confirmed_context() and qt_app.activeModalWidget() is None
    backend.names = ["Midi Through", NEW]
    w.cancel_retry.setFocus()
    timer.timeout.emit()
    until(lambda: w.port_name == NEW and w.confirmed_context())
    assert w.status.hasFocus() and not w.retry_authorized and not timer.isActive()
    assert backend.opened == [NEW, NEW] and backend.attempts == 8
    assert backend.midi.sent == [protocol.LIVE_REQUEST, protocol.stored_request(0)]
    lose(w, backend)
    assert timer.interval() == 1000 and timer.isActive() and "stale" in w.status.text()
    backend.names = ["NUX NGA-8BT different 45:0"]
    timer.timeout.emit()
    until(lambda: w.worker is None)
    assert not timer.isActive() and backend.opened == [NEW, NEW]


@pytest.mark.parametrize("action", ["cancel", "disable", "manual", "close", "disconnect"])
def test_stop_startup_waiting(waiting, backend, action):
    w = waiting
    backend.names = [PORT]
    if action == "cancel":
        w.cancel_retry.setFocus()
        QTest.keyClick(w.cancel_retry, Qt.Key.Key_Return)
        assert w.status.hasFocus() and w.status.text() == "Connection stopped"
    elif action == "disable":
        assert setting(w, False)
    elif action == "manual":
        connect(w)
        assert w.status.hasFocus()
    elif action == "close":
        assert w.close()
    else:
        w.retry.timeout.emit()
        w.connect_btn.click()
        until(lambda: w.worker is None)
    assert not w.retry.isActive() and not w.retry_authorized and not w.cancel_retry.isVisible()
    assert "stale" not in w.status.text()
    w.retry.timeout.emit()
    assert backend.attempts == (2 if action in ("manual", "disconnect") else 1)


def test_deliberate_tab_focus_during_startup_wait(waiting, backend):
    w = waiting
    QTest.keyClick(w.status, Qt.Key.Key_Tab)
    assert w.cancel_retry.hasFocus()
    QTest.keyClick(w.cancel_retry, Qt.Key.Key_Tab)
    assert w.connect_btn.hasFocus()
    backend.names = [NEW]
    w.retry.timeout.emit()
    until(lambda: w.port_name == NEW)
    assert w.connect_btn.hasFocus()
    QTest.keyClick(w.connect_btn, Qt.Key.Key_Space)
    until(lambda: w.worker is None)
    assert w.status.hasFocus() and not w.retry_authorized


def test_startup_setting_change_only_applies_next_launch(waiting, backend):
    change_setting(waiting, False)
    assert waiting.retry.isActive() and waiting.startup_wait
    backend.names = [PORT]
    waiting.retry.timeout.emit()
    until(lambda: waiting.port_name == PORT)
    assert not waiting.settings.value(KEY, type=bool)


@pytest.mark.parametrize("accept", [False, True])
def test_ambiguous_first_connection_uses_normal_selection(waiting, backend, monkeypatch, accept):
    w = waiting
    backend.names = [PORT, NEW]
    prompts = []

    def choose(parent, title, label, names, *args):
        assert not w.retry_authorized and not w.retry.isActive()
        prompts.append(label)
        return NEW, accept

    monkeypatch.setattr(QInputDialog, "getItem", choose)
    w.retry.timeout.emit()
    until(lambda: w.port_name if accept else w.worker is None)
    assert prompts == (["input", "output"] if accept else ["input"])
    assert backend.opened == ([NEW, NEW] if accept else [])
    if accept:
        lose(w, backend)
    assert not w.retry.isActive() and backend.attempts == 2


def test_fatal_startup_error(backend, settings):
    settings.setValue(KEY, True)
    settings.setValue(RECOVER, True)
    backend.fail = True
    w = Window(settings=settings)
    w.show()
    until(lambda: backend.attempts and w.worker is None)
    assert not w.retry_authorized and not w.retry.isActive()
    assert "Fixture port busy" in w.statusBar().currentMessage()
    assert "stale" not in w.status.text()


def test_demo_ignores_both_options(backend, settings):
    settings.setValue(KEY, True)
    settings.setValue(RECOVER, True)
    w = Window(True, settings=settings)
    w.show()
    until(lambda: w.port_name and w.confirmed_context())
    assert w.status.hasFocus() and not backend.attempts and not w.retry_authorized
    w.connect_btn.click()
    until(lambda: w.worker is None)
    assert not w.retry.isActive()


@pytest.mark.parametrize("target", ["status", "menu", "cancel", "reactivate", "cancel key"])
def test_focus_through_automatic_transitions(backend, settings, target):
    settings.setValue(KEY, True)
    settings.setValue(RECOVER, True)
    w = Window(settings=settings)
    w.show()
    until(lambda: w.port_name and w.confirmed_context())
    assert w.status.hasFocus()
    expected = w.menuBar() if target == "menu" else w.status
    expected.setFocus()
    lose(w, backend)
    assert expected.hasFocus()
    if target in ("cancel", "reactivate", "cancel key"):
        w.cancel_retry.setFocus()
        assert w.cancel_retry.hasFocus()
        if target == "reactivate":
            other = QDialog(w)
            other.show()
            other.activateWindow()
            until(other.isActiveWindow)
            other.close()
            w.activateWindow()
            until(w.isActiveWindow)
            assert w.status.hasFocus()
        elif target == "cancel key":
            QTest.keyClick(w.cancel_retry, Qt.Key.Key_Space)
            assert w.status.hasFocus() and not w.retry.isActive()
            return
    retry(w, backend)
    assert expected.hasFocus() and not w.connect_btn.hasFocus()
    if target == "status":
        QTest.keyClick(w.status, Qt.Key.Key_Tab)
        assert w.connect_btn.hasFocus()
        QTest.keyClick(w.connect_btn, Qt.Key.Key_Enter)
        until(lambda: w.worker is None)
        assert w.status.hasFocus() and not w.retry.isActive()


@pytest.mark.parametrize("action", ["cancel", "disable", "manual", "close", "disconnect"])
def test_stop_waiting(online, backend, action):
    w = online
    lose(w, backend)
    assert w.cancel_retry.isVisible()
    if action == "cancel":
        w.cancel_retry.click()
    elif action == "disable":
        assert setting(w, False)
    elif action == "close":
        w.close()
    elif action == "disconnect":
        w.retry.timeout.emit()
        w.connect_btn.click()
        until(lambda: w.worker is None)
    else:
        backend.names, backend.midi = [PORT], Trace()
        connect(w)
        assert w.worker.expected_ports is None
    assert not w.retry.isActive() and w.recovery_ports is None
    w.retry.timeout.emit()
    assert backend.attempts == (2 if action in ("manual", "disconnect") else 1)
    if action != "manual":
        assert w.worker is None and "Reconnect stopped" in w.status.text()


def test_backoff_readback_reset_and_no_replay(online, backend, qt_app):
    w = online
    old = w.confirmed_context()
    w.slots[1].click()
    until(lambda: not w.pending and w.confirmed.index == 1)
    lose(w, backend)
    for attempt, delay in enumerate((1, 2, 4, 8, 10, 10), 2):
        assert w.retry.interval() == delay * 1000
        w.retry.timeout.emit()
        until(lambda: w.worker is None and w.retry.isActive())
        assert backend.attempts == attempt and qt_app.activeModalWidget() is None
    w.connect_btn.setFocus()
    midi = retry(w, backend)
    assert w.focusWidget() is w.connect_btn
    assert w.confirmed_context()[0] != old[0] and w.slots[3].isChecked()
    assert w.confirmed.gain == 29 and w.patch.isEnabled()
    assert midi.sent == [protocol.LIVE_REQUEST, protocol.stored_request(3)]
    assert backend.opened == [PORT, PORT, NEW, NEW] and not w.retry.isActive()
    lose(w, backend)
    assert w.retry.interval() == 1000


@pytest.mark.parametrize("mode", ["multiple", "different", "port number", "busy"])
def test_unsafe_or_failed_recovery_stops(online, backend, mode, qt_app):
    w = online
    lose(w, backend)
    backend.names = {"multiple": [PORT, NEW], "different": ["NUX NGA-8BT Other 45:0"],
                     "port number": [NEW[:-1] + "1"], "busy": [NEW]}[mode]
    backend.fail = mode == "busy"
    w.retry.timeout.emit()
    until(lambda: w.worker is None)
    assert "Reconnect stopped" in w.status.text() and not w.retry.isActive()
    assert qt_app.activeModalWidget() is None and backend.opened == [PORT, PORT]


def test_ambiguous_original_requires_manual_choice(backend, settings, monkeypatch):
    backend.names.append(NEW)
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: (PORT, True))
    settings.setValue(RECOVER, True)
    w = Window(settings=settings)
    w.show()
    connect(w)
    lose(w, backend)
    assert not w.retry.isActive() and "manually" in w.statusBar().currentMessage()


@pytest.mark.parametrize("local", [False, True])
def test_manager_sync(online, backend, monkeypatch, local):
    w = online
    m = open_manager(w)
    until(m._full)
    if local:
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(INITIAL), ""))
        m.open_file.click()
    document = m.document
    m.compare.click()
    until(lambda: m.comparison is not None)
    lose(w, backend)
    assert not m._full() and m.comparison is None and not m.refresh.isEnabled()
    assert not m.export.isEnabled() and not m.activate.isEnabled()
    midi = retry(w, backend)
    until(lambda: not m.busy)
    assert w.manager is m and m.document is document and m.active.text() == "Active preset: 4"
    expected = [protocol.LIVE_REQUEST, protocol.stored_request(3)]
    if not local:
        assert m._full() and m.bank.session_id == w.worker.session_id
        expected.extend(protocol.stored_request(i) for i in range(7))
    assert midi.sent == expected


def test_no_trainer_or_play_restart(online, backend):
    w = online
    w.drum_action.trigger()
    d = w.drum
    until(lambda: d.phase == "confirmed")
    t = d.trainer
    t.toggle.click()
    t.delay.setCurrentIndex(0)
    t.start_button.click()
    until(lambda: protocol.drum_playback(True) in backend.midi.sent and d.phase == "confirmed")
    assert t.run.active
    lose(w, backend)
    assert d.state is None and not t.run.active
    midi = retry(w, backend)
    until(lambda: d.phase == "confirmed")
    assert not t.run.active and not d.state.playing
    assert midi.sent == [protocol.LIVE_REQUEST, protocol.stored_request(3), protocol.DRUM_STATE_REQUEST]


@pytest.mark.parametrize("submitted", [False, True])
def test_interrupted_save(online, backend, tmp_path, monkeypatch, submitted):
    w = online
    w.settings.setValue("save/directory", str(tmp_path))
    m = open_manager(w)
    until(m._full)
    midi = backend.midi
    midi.payload[0] ^= 1
    midi.queue.append(protocol.gain_change(midi.payload[27]))
    until(w.saver.save.isEnabled)
    send = midi.send

    def interrupt(packet):
        send(packet)
        if packet[4:6] == b"\x0b\x01":
            midi.lost = True

    def confirm(plan):
        if not submitted:
            lose(w, backend)
        return True

    monkeypatch.setattr(midi, "send", interrupt)
    monkeypatch.setattr(w.saver, "_confirm_save", confirm)
    w.saver.save.click()
    until(lambda: not w.saver.busy and w.worker is None)
    assert sum(p[4:6] == b"\x0b\x01" for p in midi.sent) == int(submitted)
    fresh = retry(w, backend)
    until(lambda: not m.busy)
    assert not any(p[4:6] == b"\x0b\x01" for p in fresh.sent)
    if submitted:
        assert w.saver.needs_read and not w.saver.save.isEnabled() and not m._full()
        assert "uncertain" in w.saver.status.text()
        read_bank(m)
        assert m._full() and not w.saver.needs_read and "uncertain" in w.saver.status.text()
    else:
        assert "cancelled" in w.saver.status.text() and not w.saver.needs_read


def test_unresponsive_then_ready(online, backend, monkeypatch):
    w = online
    lose(w, backend)
    backend.names = [NEW]
    backend.midi = Trace()

    def booting(timeout):
        raise TimeoutError("No snapshot yet")

    monkeypatch.setattr(backend.midi, "receive", booting)
    w.retry.timeout.emit()
    until(lambda: w.worker is None and w.retry.isActive())
    assert w.retry.interval() == 2000 and not w.confirmed_context()
    retry(w, backend)
    w.connect_btn.click()
    until(lambda: w.worker is None)
    assert not w.retry.isActive() and "Disconnected" in w.status.text()


def test_interrupted_parameter_is_discarded(online, backend, monkeypatch):
    w = online
    midi = backend.midi
    send = midi.send
    value = 45 if w.confirmed.gain != 45 else 46

    def drop_after_control(packet):
        send(packet)
        if packet == protocol.gain_change(value):
            midi.lost = True

    monkeypatch.setattr(midi, "send", drop_after_control)
    w.send("scalar", "gain", value)
    until(lambda: w.worker is None)
    assert not w.pending and midi.writes() == [protocol.gain_change(value)]
    fresh = retry(w, backend, index=0)
    assert w.confirmed.gain == 29 and not fresh.writes()
