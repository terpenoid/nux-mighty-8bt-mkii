"""Startup and keyboard lifecycle with Session and an in-memory Mido backend."""
from contextlib import nullcontext

import mido
import pytest

pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QInputDialog

from nux import protocol
from nux.desktop import Window
from test_desktop import Trace, qt_app, settings, until


KEY = "connection/auto_connect"
PORT = "NUX NGA-8BT MIDI 20:0"


class MemoryBackend:
    def __init__(self):
        self.midi = Trace()
        self.names = ["Midi Through", PORT]
        self.attempts = 0
        self.opened = []
        self.fail = False

    def backend(self, name):
        self.attempts += 1
        return self

    def get_input_names(self):
        return self.names

    get_output_names = get_input_names

    def open_input(self, name):
        if self.fail:
            raise OSError("Fixture port busy")
        self.opened.append(name)
        return nullcontext(self)

    def open_output(self, name, autoreset):
        assert not autoreset
        self.opened.append(name)
        return nullcontext(self)

    def send(self, message):
        self.midi.send(bytes(message.bytes()))

    def poll(self):
        raw = self.midi.receive(0)
        return mido.Message.from_bytes(raw) if raw else None


@pytest.fixture
def backend(monkeypatch, settings):
    fake = MemoryBackend()
    monkeypatch.setattr(mido, "Backend", fake.backend)
    return fake


def change_setting(w, enabled, accept=True):
    w.connection_settings_action.trigger()
    dialog = next(d for d in w.findChildren(QDialog) if d.windowTitle() == "Connection Settings" and d.isVisible())
    check = dialog.auto
    assert check.text() == "Connect automatically on startup"
    check.setChecked(enabled)
    dialog.accept() if accept else dialog.reject()


def test_usb_startup_program_notice_refreshes_from_live(backend, settings, qt_app, monkeypatch):
    midi = backend.midi
    send = midi.send

    def send_with_notice(packet):
        if packet == protocol.LIVE_REQUEST and not midi.sent:
            midi.queue.append(protocol.program_change(4))
        send(packet)

    monkeypatch.setattr(midi, "send", send_with_notice)
    settings.setValue(KEY, True)
    w = Window(settings=settings)
    w.show()
    try:
        until(lambda: midi.sent.count(protocol.LIVE_REQUEST) >= 2 and w.confirmed_context())
        assert w.worker.pc_serial == 1
        assert w.confirmed.index == 0
        assert midi.sent == [protocol.LIVE_REQUEST, protocol.stored_request(0), protocol.LIVE_REQUEST]
    finally:
        w.close()


def test_connection_setting_applies_only_next_launch(backend, settings, qt_app):
    w = Window(settings=settings)
    w.show()
    qt_app.processEvents()
    assert not backend.attempts and w.worker is None
    change_setting(w, True, False)
    assert not settings.value(KEY, False, type=bool)
    change_setting(w, True)
    settings.sync()
    qt_app.processEvents()
    assert w.worker is None and not backend.attempts
    w.close()
    other = Window(settings=QSettings(settings.fileName(), QSettings.Format.IniFormat))
    other.show()
    until(lambda: other.confirmed_context() is not None and bool(other.port_name))
    worker = other.worker
    assert backend.attempts == 1 and backend.opened == [PORT, PORT]
    assert backend.midi.sent == [protocol.LIVE_REQUEST, protocol.stored_request(0)]
    assert PORT in other.status.text()
    change_setting(other, False)
    qt_app.processEvents()
    assert other.worker is worker and not worker.stop.is_set()
    assert not settings.value(KEY, type=bool)
    other.close()


@pytest.mark.parametrize("mode", ["absent", "error", "cancel input", "cancel output", "choose"])
def test_startup_discovery_and_manual_retry(mode, backend, settings, monkeypatch, qt_app):
    settings.setValue(KEY, True)
    if mode == "absent":
        backend.names = ["Midi Through"]
    elif mode == "error":
        backend.fail = True
    else:
        backend.names.append(PORT + " B")
    prompts = []

    def choose(parent, title, label, names, *args):
        prompts.append(label)
        assert names == backend.names[1:]
        return names[-1], mode != "cancel " + label

    monkeypatch.setattr(QInputDialog, "getItem", choose)
    w = Window(settings=settings)
    w.show()
    if mode == "choose":
        # Session publishes the first comparison before the connected notice.
        until(lambda: w.confirmed_context() is not None and bool(w.port_name))
        assert prompts == ["input", "output"] and backend.opened == [PORT + " B"] * 2
        assert PORT + " B" in w.status.text()
    else:
        until(lambda: backend.attempts and w.worker is None)
        QTest.qWait(50)
        assert backend.attempts == 1 and not backend.opened
        assert w.status.text() == "Disconnected" and w.connect_btn.isEnabled()
        assert qt_app.activeModalWidget() is None
        reason = w.statusBar().currentMessage()
        if mode.startswith("cancel"):
            assert "cancelled" in reason and prompts[-1] == mode.split()[-1]
        else:
            assert not prompts and "Connection failed" in reason
            assert ("unavailable" if mode == "absent" else "Fixture port busy") in reason
        backend.names, backend.fail = ["Midi Through", PORT], False
        w.connect_btn.click()
        until(lambda: w.confirmed_context() is not None)
        assert backend.attempts == 2
    attempts = backend.attempts
    w.connect_btn.click()
    assert w.status.text() == "Disconnecting"
    until(lambda: w.worker is None)
    QTest.qWait(50)
    assert backend.attempts == attempts and not backend.midi.writes()
    w.close()


@pytest.mark.parametrize("manual", [True, False])
def test_startup_timer_cancelled_by_manual_action_or_close(backend, settings, manual):
    settings.setValue(KEY, True)
    w = Window(settings=settings)
    w.show()
    if manual:
        w.connect_btn.click()
        worker = w.worker
        assert w.status.text() == "Connecting"
        until(lambda: w.confirmed_context() is not None)
        assert w.worker is worker and not worker.stop.is_set()
    assert w.close()
    QTest.qWait(60)
    assert not w.startup.isActive() and backend.attempts == int(manual)


@pytest.mark.parametrize("enabled", [True, False])
def test_demo_always_uses_memory(backend, settings, enabled):
    settings.setValue(KEY, enabled)
    w = Window(True, settings=settings)
    w.show()
    until(lambda: w.confirmed_context() is not None and bool(w.port_name))
    assert not backend.attempts and "Demo preset bank" in w.status.text()
    w.close()


@pytest.mark.parametrize("key", [Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter])
def test_explicit_keyboard_activation_and_reactivation(key, backend, settings, qt_app):
    w = Window(settings=settings)
    w.show()
    w.activateWindow()
    until(w.isActiveWindow)
    assert w.status.hasFocus() and not w.connect_btn.isDefault() and not w.connect_btn.autoDefault()
    QTest.keyClick(w.status, Qt.Key.Key_Tab)
    assert w.connect_btn.hasFocus()
    QTest.keyClick(w.connect_btn, key)
    until(lambda: w.confirmed_context() is not None)
    assert w.status.hasFocus() and not any(b.hasFocus() for b in w.slots)
    worker = w.worker
    w.connect_btn.setFocus()
    other = QDialog(w)
    other.show()
    other.activateWindow()
    until(other.isActiveWindow)
    other.close()
    w.activateWindow()
    until(w.isActiveWindow)
    assert w.status.hasFocus()
    QTest.keyClick(qt_app.focusWidget(), key)
    QTest.qWait(35)
    assert w.worker is worker and not worker.stop.is_set() and not backend.midi.writes()
    QTest.keyClick(w.status, Qt.Key.Key_Tab)
    assert w.connect_btn.hasFocus()
    QTest.keyClick(w.connect_btn, key)
    until(lambda: w.worker is None)
    w.close()


def test_no_reconnect_on_transport_loss(backend, settings):
    settings.setValue(KEY, True)
    w = Window(settings=settings)
    w.show()
    until(lambda: w.confirmed_context() is not None)
    backend.midi.lost = True
    until(lambda: w.worker is None)
    backend.midi.lost = False
    QTest.qWait(100)
    assert backend.attempts == 1 and not w.startup.isActive()
    assert "stale" in w.status.text() and "USB disconnected" in w.statusBar().currentMessage()
    assert w.connect_btn.isEnabled()
    w.close()


def test_switch_transport_after_usb_wait(backend, settings, qt_app):
    settings.setValue(KEY, True)
    settings.setValue("connection/auto_reconnect", True)
    backend.names = []
    w = Window(settings=settings)
    w.show()
    until(lambda: w.retry.isActive() and w.worker is None)

    def open_settings():
        w.connection_settings_action.trigger()
        return next(d for d in w.findChildren(QDialog) if d.windowTitle() == "Connection Settings" and d.isVisible())

    dialog = open_settings()
    assert not dialog.transport.isEnabled() and w.cancel_retry.text() in dialog.note.text()
    dialog.reject()
    w.cancel_retry.click()
    dialog = open_settings()
    assert dialog.transport.isEnabled() and not dialog.devices.isEnabled()
    dialog.transport.setCurrentText("Bluetooth")
    assert dialog.devices.isEnabled() and dialog.scan.isEnabled()
    dialog.reject()
    assert not w.retry.isActive() and not backend.opened
    assert settings.value(KEY, type=bool) and settings.value("connection/auto_reconnect", type=bool)
    w.close()
