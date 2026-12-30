"""Exercise the real editor and the Bluetooth worker with isolated in-memory endpoints."""
from pathlib import Path

import pytest
pytest.importorskip("PySide6.QtWidgets")

from nux import files, protocol as p
from nux.bluetooth.save_guard import pending_path
from test_desktop import qt_app, settings, until
from test_gui_bluetooth import connected_window, radio
from test_bluetooth_protected_save import REPLY

SAVE = bytes.fromhex("F0 43 58 70 75 01 30 00 F7")


@pytest.fixture
def protected(settings, radio, tmp_path, monkeypatch, request):
    monkeypatch.setenv("HOME", str(tmp_path))
    settings.setValue("save/directory", str(tmp_path))
    if getattr(request, "param", None) == "prepared":
        radio.amp.payload[27] = 39
    return connected_window(settings, radio)


@pytest.mark.parametrize("case", [
    "ok", "cancel", "live", "bank", "stored", "peer", "pc", "cc", "backup", "disk", "other", "loss", "playing",
])
def test_protected_gui(protected, radio, case, monkeypatch, settings):
    w = protected
    w.send("scalar", "gain", 39)
    until(lambda: not w.pending)
    assert w.confirmed.gain == 39 and w.modified and w.saver.save.isEnabled()
    if case == "playing":
        radio.amp.drum[0] = 1
    if case == "disk":
        def fail(*args):
            raise OSError("Disk full")
        monkeypatch.setattr(files, "export_bank", fail)
    reply = radio.respond

    def respond(packet):
        if packet == SAVE:
            if case == "loss":
                raise OSError("connection lost")
            radio.amp.bank[0] = bytes(radio.amp.payload)
            if case == "other":
                radio.amp.bank[5] = bytes(128)
            return [bytes.fromhex("B0 7F 00"), REPLY]
        return reply(packet)

    radio.respond = respond
    confirmations = []

    def confirm(plan):
        confirmations.append(plan)
        assert not w.saver.save.isEnabled()
        assert "Gain" in w.saver.preview
        if case == "bank":
            radio.amp.bank[6] = bytes(128)
        if case == "peer":
            w.worker.identity = "other"
        if case == "stored":
            radio.amp.bank[0] = bytes(128)
        if case == "live":
            radio.amp.payload[42] += 1
        if case == "pc":
            radio.emit(p.program_change(1))
            radio.emit(p.program_change(0))
        if case == "cc":
            radio.emit(p.gain_change(38))
        if case == "backup":
            Path(w.saver.save_path).write_bytes(b"changed")
        return case != "cancel"

    monkeypatch.setattr(w.saver, "_confirm_save", confirm)
    w.saver.start()
    w.saver.start()
    until(lambda: not w.saver.busy)
    assert len(confirmations) == int(case not in ("disk", "playing")), w.saver.details.toPlainText()
    attempted = case in ("ok", "other", "loss")
    assert radio.actions.count(SAVE) == int(attempted), w.saver.details.toPlainText()
    assert pending_path().exists() == (case in ("other", "loss"))
    assert settings.value("save/confirm", True, type=bool)
    if case == "ok":
        until(lambda: not w.modified)
        assert w.worker.stored.gain == 39 and w.saver.bank.status == "complete"
        assert "other six slots unchanged" in w.saver.details.toPlainText()
        w.open_manager()
        until(lambda: w.manager.compare.isEnabled())
        w.manager.compare.click()
        until(lambda: w.manager.comparison and not w.manager.busy)
        assert "0 different bytes" in w.manager.details.toPlainText()
    if case in ("other", "loss"):
        assert w.saver.needs_read and "partial_unknown" in w.saver.details.toPlainText()
        until(lambda: not w.worker)
        w.connection_click()
        until(lambda: w.port_name and w.confirmed_context())
        w.saver.start()
        assert not w.saver.busy and radio.actions.count(SAVE) == 1


@pytest.mark.parametrize("second", ["success", "restart", "missing"])
def test_independent_saves(protected, radio, settings, second, tmp_path):
    w = protected
    settings.setValue("save/confirm", False)
    reply = radio.respond
    historical = pending_path().with_name("bluetooth-save-1.TX_ATTEMPTED")
    historical.parent.mkdir(parents=True)
    historical.write_text("historical")

    def respond(packet):
        if packet == SAVE:
            radio.amp.bank[0] = bytes(radio.amp.payload)
            if second == "missing" and radio.actions.count(SAVE) == 2:
                return []
            return [REPLY, bytes.fromhex("b0 7f 00")]
        return reply(packet)

    radio.respond = respond
    for n in (1, 2):
        before = radio.amp.bank.copy()
        w.send("scalar", "gain", 40 - n)
        until(lambda: not w.pending and w.saver.save.isEnabled())
        w.saver.save.click()
        w.saver.start()
        until(lambda: not w.saver.busy)
        assert radio.actions.count(SAVE) == n, w.saver.details.toPlainText()
        assert [s.payload for s in files.load_bank(w.saver.save_path).presets] == before
        if second == "missing" and n == 2:
            assert w.saver.needs_read and pending_path().exists()
        else:
            until(lambda: not w.modified)
            assert not pending_path().exists() and w.worker.stored.gain == 40 - n
        if second == "restart" and n == 1:
            w.close()
            until(lambda: not w.worker)
            w = connected_window(settings, radio)
    assert len(list((tmp_path / "real").glob("*.json"))) == 2
    assert historical.read_text() == "historical"


@pytest.mark.parametrize("protected", ["prepared"], indirect=True)
def test_confirmation_defaults_to_cancel(protected, radio, monkeypatch):
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLabel, QPlainTextEdit

    saver = protected.saver
    observed = []
    original = saver._confirm_save

    def inspect_dialog():
        dialog = QApplication.activeModalWidget()
        box = dialog.findChild(QDialogButtonBox)
        observed.append((" ".join(label.text() for label in dialog.findChildren(QLabel)),
                         dialog.findChild(QPlainTextEdit).toPlainText(),
                         box.button(box.StandardButton.Cancel).isDefault()))
        QTest.keyClick(dialog, Qt.Key_Return)
        if dialog.isVisible():
            dialog.reject()

    def preview(plan):
        QTimer.singleShot(0, inspect_dialog)
        return original(plan)

    monkeypatch.setattr(saver, "_confirm_save", preview)
    saver.save.click()
    until(lambda: not saver.busy)
    labels, changes, safe_default = observed[0]
    assert "backup created and verified" in labels and "Gain: 40 → 39" in changes
    assert safe_default and SAVE not in radio.actions and not pending_path().exists()


@pytest.mark.parametrize("index", range(7))
def test_active_manager_save(index, settings, radio, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    settings.setValue("save/directory", str(tmp_path))
    radio.amp.index = index
    before = radio.amp.bank.copy()
    radio.amp.payload[:] = before[index]
    radio.amp.payload[27] -= 1
    radio.amp.payload[0] ^= 1
    w = connected_window(settings, radio)
    w.open_manager()
    until(lambda: not w.manager.busy and w.manager._full())
    row = (index + 1) % 7
    w.manager.table.selectRow(row)
    packet = SAVE[:-2] + bytes([index, 247])
    reply = radio.respond

    def respond(raw):
        if raw == packet:
            radio.amp.bank[index] = bytes(radio.amp.payload)
            return [REPLY[:7] + bytes([index]) + REPLY[8:]]
        return reply(raw)

    radio.respond = respond
    monkeypatch.setattr(w.saver, "_confirm_save", lambda plan: plan.intent.target_slot == index + 1)
    w.saver.save.click()
    until(lambda: not w.saver.busy and not w.modified)
    assert radio.actions.count(packet) == 1
    assert [s.payload for s in files.load_bank(w.saver.save_path).presets] == before
    assert w.manager._full() and w.manager.table.currentRow() == row
    assert w.manager.bank.slots[index].snapshot == w.worker.stored
    assert w.worker.stored.payload == w.confirmed.payload
    assert not w.modifications.text() and not pending_path().exists()


def test_crash_record_blocks_new_window(protected, radio, settings):
    w = protected
    w.close()
    until(lambda: not w.worker)
    pending_path().parent.mkdir(parents=True)
    pending_path().write_text("interrupted")
    radio.amp.payload[27] -= 1
    w = connected_window(settings, radio)
    assert w.modified and not w.saver.save.isEnabled()
    with pytest.raises(ValueError, match="Unresolved"):
        w.worker.prepare_active_save(1)
    assert SAVE not in radio.actions


def test_no_changes_and_inactive_target(protected, radio):
    worker = protected.worker
    with pytest.raises(RuntimeError):
        worker.prepare_active_save(2).result(3)
    plan = worker.prepare_active_save(1).result(3)
    assert worker.submit_active_save(plan).result(3).status == "no_changes"
    assert worker.submit_active_save(plan).result(3).status == "failed_before_send"
    assert SAVE not in radio.actions and not pending_path().exists()


@pytest.mark.parametrize("automatic", [False, True])
@pytest.mark.parametrize("confirm", [False, True])
def test_bluetooth_backup_policy(protected, radio, settings, tmp_path, monkeypatch, automatic, confirm):
    from PySide6.QtWidgets import QFileDialog

    w = protected
    settings.setValue("save/automatic", automatic)
    settings.setValue("save/confirm", confirm)
    before = tuple(radio.amp.bank)
    reply = radio.respond
    calls = []

    def respond(packet):
        if packet == SAVE:
            assert pending_path().exists()
            radio.amp.bank[0] = bytes(radio.amp.payload)
            return [REPLY]
        return reply(packet)

    def pick(*args):
        calls.append("picker")
        return str(tmp_path / "chosen.json"), ""

    def review(plan):
        calls.append("review")
        return True

    radio.respond = respond
    monkeypatch.setattr(QFileDialog, "getSaveFileName", pick)
    monkeypatch.setattr(w.saver, "_confirm_save", review)
    w.send("scalar", "gain", 31)
    until(w.saver.save.isEnabled)
    w.saver.save.click()
    until(lambda: not w.saver.busy)
    assert calls == ([] if automatic else ["picker"]) + (["review"] if confirm else [])
    assert radio.actions.count(SAVE) == 1 and not pending_path().exists()
    assert tuple(s.payload for s in files.load_bank(w.saver.save_path).presets) == before
    assert "other six slots unchanged" in w.saver.details.toPlainText()
