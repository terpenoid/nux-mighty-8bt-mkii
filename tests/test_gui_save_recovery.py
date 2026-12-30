"""Run the production review with in-memory MIDI and isolated settings."""
from contextlib import nullcontext
from threading import Event

import pytest
pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtWidgets import QFileDialog

from nux import gui_connection, recovery, recovery_store as store
from nux.bluetooth import save_guard
from nux.demo import DemoTransport
from nux.desktop import Window
from nux.save_backup import UsbBackup
from test_desktop import qt_app, settings, until
from test_recovery import ADDRESS, case, copy, unverified, READS
from test_usb_save_backup import usb


def test_usb_preview_held_across_resolution(tmp_path, monkeypatch, usb):
    monkeypatch.setenv("HOME", str(tmp_path))
    worker, midi, plan, backup = usb
    marker = save_guard.pending_path()
    marker.parent.mkdir(parents=True)
    marker.write_text("old")
    with pytest.raises(ValueError, match="Unresolved"):
        worker.submit_active_save(plan, backup=backup)
    with pytest.raises(ValueError, match="Unresolved"):
        worker.prepare_active_save(6)
    unverified(store.inspect(), tmp_path, repeated=True)
    result = worker.submit_active_save(plan, backup=backup).result(3)
    assert result.status == "failed_before_send" and not midi.saves
    fresh = worker.prepare_active_save(6).result(3)
    new = UsbBackup(tmp_path / "new.json", fresh)
    assert worker.submit_active_save(fresh, backup=new).result(3).status == "confirmed"
    assert len(midi.saves) == 1


@pytest.mark.parametrize("scenario", ["verify", "usb", "cancel", "unverified"])
def test_guided_review(case, scenario, settings, monkeypatch, tmp_path):
    settings.setValue("connection/auto_connect", True)
    settings.setValue(gui_connection.DEVICE_KEY, ADDRESS)
    settings.setValue("save/confirm", False)
    w = Window(settings=settings, session_type=lambda *_: pytest.fail("Unexpected editor connection"))
    w.show()
    assert not w.startup.isActive() and not w.worker
    assert w.saver.warning.isVisible() and not w.saver.save.isEnabled()
    w.saver.later.click()
    w.open_manager()
    assert w.manager.review.isVisible()
    w.manager.review.click()
    dialog = w.saver.review
    until(lambda: not dialog.job)
    assert dialog.keep.isDefault() and not dialog.close_case.isEnabled()
    dialog.keep.click()
    assert save_guard.blocked()
    w.saver.warning.click()
    dialog = w.saver.review
    until(lambda: not dialog.job)
    assert "Gain" in dialog.details.toPlainText()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(tmp_path))
    requests = []
    midi = DemoTransport()
    midi.bank = [s.payload for s in case.intended]
    send = midi.send
    gate = Event()

    def transmit(packet):
        requests.append(packet)
        if scenario == "cancel":
            assert gate.wait(3)
        send(packet)

    midi.send = transmit
    monkeypatch.setattr(recovery, "_connect", lambda *_: nullcontext(midi))
    if scenario == "unverified":
        confirmations = []
        dialog.ask = lambda message: confirmations.append(message) or len(confirmations) != 2
        dialog.exception.click()
        assert len(confirmations) == 2 and save_guard.blocked()
        dialog.exception.click()
    else:
        if scenario == "usb":
            dialog.kind.setCurrentIndex(1)
        dialog.read.click()
        assert not dialog.exception.isEnabled()
        if scenario == "cancel":
            until(lambda: requests and "Connecting" in dialog.status.text())
            dialog.cancel.click()
            gate.set()
            until(lambda: not dialog.job)
            assert "Cancelled" in dialog.status.text() and not dialog.close_case.isEnabled()
            assert save_guard.blocked()
            dialog.reject()
            return
        until(lambda: not dialog.job)
        assert requests == READS and "match the intended" in dialog.status.text()
        assert dialog.table.item(0, 2).text() == "Matches intended"
        assert dialog.table.currentRow() == 0 and "Gain" in dialog.details.toPlainText()
        dialog.identity.setCurrentIndex(2)
        assert not dialog.close_case.isEnabled()
        dialog.identity.setCurrentIndex(1)
        assert dialog.close_case.isEnabled()
        dialog.ask = lambda message: True
        dialog.close_case.click()
    until(lambda: not dialog.job)
    assert dialog.closed_case and not save_guard.blocked(), dialog.status.text()
    assert requests == ([] if scenario == "unverified" else READS*2)
    dialog.keep.click()
    assert settings.value("connection/auto_connect") and not settings.value("save/confirm")
    assert not w.saver.warning.isVisible()


def test_demo_while_pending(case, settings):
    w = Window(True, settings=settings)
    w.show()
    until(lambda: w.confirmed_context())
    assert not w.saver.warning.isVisible()
    assert w.worker.prepare_active_save(1).result(3).status == "no_changes"
    assert save_guard.blocked()


def test_usb_wire_and_route(case, monkeypatch):
    from test_gui_connection import MemoryBackend
    backend = MemoryBackend()
    backend.closed = backend.autoreset = False
    monkeypatch.setattr(recovery.mido, "Backend", backend.backend)
    result = recovery.verify(case, "usb", None, Event(), print)
    assert backend.midi.sent == READS
    assert result.current and result.identity == "DEVICE_IDENTITY_UNCERTAIN"
    backend.midi.sent.clear()
    backend.names.append(backend.names[-1] + " B")
    result = recovery.verify(case, "usb", None, Event(), print)
    assert not result.current and not backend.midi.sent
