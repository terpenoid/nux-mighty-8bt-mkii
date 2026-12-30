"""Guitar Editor Save with a real Qt worker and an in-memory MIDI endpoint."""
import pytest

pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QFileDialog, QLabel, QPlainTextEdit

from nux import files, protocol, gui_theme as theme
from nux.gui_save_settings import BackupPolicy
from test_desktop import editor, qt_app, settings, until
from test_gui_presets import open_manager, read_bank


def saves(midi):
    return [packet for packet in midi.sent if packet[4:6] == b"\x0b\x01"]


@pytest.fixture
def setup_save(editor, tmp_path, monkeypatch):
    w, midi = editor
    w.policy.store.update_settings(interaction_mode="interactive")
    m = w.saver
    assert w.manager is None
    assert m.save.text() == "Save preset 1…" and not m.save.isEnabled()
    w.settings.setValue("save/automatic", False)
    path = tmp_path / "new-bank.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(path), ""))
    midi.payload[0] ^= 1
    midi.queue.append(protocol.gain_change(midi.payload[27]))
    until(m.save.isEnabled)
    return w, midi, m, path


@pytest.mark.parametrize("apply", [True, False])
def test_preview_and_one_explicit_attempt(setup_save, monkeypatch, apply):
    w, midi, m, path = setup_save
    original = tuple(midi.bank)
    profile = w.policy.store.path.read_bytes()
    shown = []
    confirm = m._confirm_save

    def preview(plan):
        assert tuple(s.payload for s in files.load_bank(path).presets) == original
        assert len(plan.differences) == 1
        assert not saves(midi)
        def click():
            dialog = QApplication.activeModalWidget()
            shown.append(([w.text() for w in dialog.findChildren(QLabel)],
                          dialog.findChild(QPlainTextEdit).toPlainText()))
            box = dialog.findChild(QDialogButtonBox)
            box.button(box.StandardButton.Save if apply else box.StandardButton.Cancel).click()
        QTimer.singleShot(0, click)
        return confirm(plan)

    monkeypatch.setattr(m, "_confirm_save", preview)
    m.save.click()
    m.save.click()
    until(lambda: not m.busy)
    labels, diff = shown[0]
    assert labels[0] == "Save preset 1" and "Local backup created and verified." in labels
    assert "overwrite preset 1" in labels[-2] and str(path) not in " ".join(labels)
    assert diff.count("Offset ") == 1 and "changed byte" not in labels[0]
    assert "Offset 0:" in m.details.toPlainText()
    assert "undone automatically" in labels[-1] and "Offset 0:" in diff
    assert midi.index == 0 and tuple(midi.bank[1:]) == original[1:]
    assert w.policy.store.path.read_bytes() == profile and not midi.writes()
    if apply:
        assert saves(midi) == [bytes.fromhex("f0 43 58 70 0b 01 00") + midi.payload[:127] + b"\xf7"]
        assert w.manager is None and w.confirmed.index == 0
        assert m.bank.slots[0].snapshot.payload == bytes(midi.payload)
        assert m.bank.status == "complete" and m.bank.session_id == w.worker.session_id
        assert len(m.bank.slots) == 7 and all(slot.status == "read" for slot in m.bank.slots)
        assert "confirmed" in m.details.toPlainText() and m.status.text() == "Preset 1 saved."
        assert "Stored readback · slot 1" in m.details.toPlainText()
    else:
        assert not saves(midi) and tuple(midi.bank) == original
        assert "cancelled" in m.details.toPlainText()


@pytest.mark.parametrize("case", ["identical", "byte 127", "existing file", "cancel path",
                                  "bad reopen", "partial bank", "stale plan", "other stored changed"])
def test_pre_send_guards(setup_save, monkeypatch, case):
    w, midi, m, path = setup_save
    if case == "identical":
        midi.payload[:] = midi.bank[0]
    elif case == "byte 127":
        midi.payload[127] ^= 1
    elif case == "existing file":
        path.write_bytes(b"previous backup")
    elif case == "cancel path":
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: ("", ""))
    elif case == "bad reopen":
        def failed(path):
            raise ValueError("corrupt backup")
        monkeypatch.setattr(files, "load_bank", failed)
    elif case == "partial bank":
        original = midi.send
        def lose(packet):
            original(packet)
            if packet == protocol.stored_request(6):
                midi.queue.clear()
        midi.send = lose

    def preview(plan):
        if case == "stale plan":
            midi.payload[2] ^= 1
        elif case == "other stored changed":
            midi.bank[6] = bytes([midi.bank[6][0] ^ 1]) + midi.bank[6][1:]
        else:
            pytest.fail("Unexpected Save confirmation")
        return True

    monkeypatch.setattr(m, "_confirm_save", preview)
    m.save.click()
    until(lambda: not m.busy)
    assert not saves(midi)
    text = m.details.toPlainText()
    if case == "identical":
        assert "no changes" in text and m.status.text() == "No changes." and not path.exists()
    elif case == "byte 127":
        assert "127" in text
    elif case == "existing file":
        assert path.read_bytes() == b"previous backup"
    elif case in ("stale plan", "other stored changed"):
        assert "failed_before_send" in text


@pytest.mark.parametrize("fault", ["timeout", "disconnect", "wrong response", "mismatch"])
def test_unknown_requires_explicit_fresh_read(setup_save, monkeypatch, fault):
    w, midi, m, path = setup_save
    monkeypatch.setattr(m, "_confirm_save", lambda plan: True)
    original = midi.send

    def inject(packet):
        original(packet)
        if packet[4:6] == b"\x0b\x01":
            if fault == "timeout":
                midi.queue.clear()
            elif fault == "disconnect":
                midi.lost = True
            elif fault == "wrong response":
                midi.queue[-1] = midi.queue[-1][:-2] + b"\x01\xf7"
            else:
                midi.bank[0] = midi.bank[0][:-1] + bytes([midi.payload[127] ^ 1])
    midi.send = inject
    m.save.click()
    until(lambda: not m.busy)
    text = m.details.toPlainText()
    assert "partial_unknown" in text and "uncertain" in text and len(saves(midi)) == 1
    assert not m.save.isEnabled() and m.needs_read
    assert theme.WARNING in m.status.styleSheet() and not w.modifications.text()
    assert "uncertain" in m.status.text() and m.report.isVisible()
    if fault == "mismatch":
        assert "Offset 127:" in text
    if fault in ("timeout", "disconnect"):
        until(lambda: w.worker is None)
        midi.lost = False
        w.connection_click()
        until(lambda: w.confirmed_context() is not None)
    assert not m.save.isEnabled()
    manager = open_manager(w)
    assert not manager.export.isEnabled() and not hasattr(manager, "save")
    until(lambda: manager.future is None)
    assert manager._full() and manager.export.isEnabled() and not m.needs_read
    read_bank(manager)
    manager.close()
    if w.modified is None:
        midi.queue.append(protocol.gain_change(midi.payload[27]))
    until(lambda: w.modified is not None)
    assert m.save.isEnabled() == (bytes(midi.payload) != midi.bank[0])
    assert len(saves(midi)) == 1


@pytest.mark.parametrize("change", ["active slot", "backup removed"])
def test_changed_context_or_missing_backup_after_confirmation(setup_save, monkeypatch, change):
    w, midi, m, path = setup_save

    def confirm(plan):
        if change == "active slot":
            midi.index = 5
            midi.payload[:] = midi.bank[5]
            midi.queue.append(protocol.program_change(5))
            until(lambda: w.confirmed.index == 5)
        else:
            path.unlink()
        return True

    monkeypatch.setattr(m, "_confirm_save", confirm)
    monkeypatch.setattr(w.worker, "submit_active_save", lambda *a, **kw: pytest.fail("Invalid preview submitted"))
    m.save.click()
    until(lambda: not m.busy)
    assert "stopped before submission" in m.details.toPlainText() and not saves(midi)


def test_claimed_success_without_addressed_readback_is_uncertain(setup_save, monkeypatch):
    from concurrent.futures import Future
    from nux.active_save import ActiveSaveResult

    w, midi, m, path = setup_save
    monkeypatch.setattr(m, "_confirm_save", lambda plan: True)
    future = Future()
    future.set_result(ActiveSaveResult("confirmed", "Synthetic response without readback",
                                       response=bytes.fromhex("f0 43 58 70 0b 03 00 00 00 00 00 00 00 00 f7")))
    monkeypatch.setattr(w.worker, "submit_active_save", lambda plan, *, backup: future)
    m.save.click()
    until(lambda: not m.busy)
    assert "partial_unknown" in m.details.toPlainText() and not m.save.isEnabled()
    assert not saves(midi)


@pytest.mark.parametrize("stage", ["prepare", "confirmation"])
@pytest.mark.parametrize("interrupt", ["disconnect", "close"])
def test_cancel_before_submission(setup_save, monkeypatch, stage, interrupt):
    w, midi, m, path = setup_save
    monkeypatch.setattr(w.worker, "submit_active_save", lambda *_, **kw: pytest.fail("Cancelled plan submitted"))

    def cancel():
        if interrupt == "disconnect":
            w.connection_click()
        else:
            assert not w.close() and w.isVisible()
        return True

    monkeypatch.setattr(m, "_confirm_save", lambda plan: cancel())
    m.save.click()
    if stage == "prepare":
        cancel()
    until(lambda: not m.busy)
    assert not saves(midi) and path.exists() == (stage == "confirmation")
    assert "cancelled" in m.status.text()
    if interrupt == "disconnect":
        until(lambda: w.worker is None)
        assert not m.save.isEnabled()


def test_submission_blocks_edits_and_close_until_report(setup_save, monkeypatch):
    from threading import Event

    w, midi, m, path = setup_save
    sent, release = Event(), Event()
    original = midi.send
    submissions = []
    submit = w.worker.submit_active_save

    def count(plan, *, backup):
        submissions.append(plan)
        return submit(plan, backup=backup)

    def hold(packet):
        original(packet)
        if packet[4:6] == b"\x0b\x01":
            sent.set()
            release.wait(3)

    monkeypatch.setattr(w.worker, "submit_active_save", count)
    monkeypatch.setattr(midi, "send", hold)
    monkeypatch.setattr(m, "_confirm_save", lambda plan: True)
    m.save.click()
    try:
        assert not w.pending and not w.uncertain and m.busy
        assert not w.patch.isEnabled() and not w.slots[3].isEnabled()
        assert not w.strips["amp"].isEnabled() and not w.manager_action.isEnabled()
        w.send("preset", "", 3)
        w.send("scalar", "gain", 28)
        w.send("select", "amp", "Hiwire")
        w.open_manager()
        m.start()
        until(sent.is_set)
        assert m.submitted and not w.connect_btn.isEnabled() and not m.save.isEnabled()
        w.connection_click()
        assert not w.close() and w.isVisible() and not w.worker.stop.is_set()
        m.start()
    finally:
        release.set()
    until(lambda: not m.busy)
    assert len(submissions) == len(saves(midi)) == 1 and not midi.writes()
    assert w.manager is None and w.connect_btn.isEnabled() and w.patch.isEnabled()
    assert "confirmed" in m.details.toPlainText()
    m.report.click()
    assert m.dialog.isVisible() and str(path) in m.details.toPlainText()
    m.dialog.close()


def test_editor_target_and_modified_indicator(editor, tmp_path, monkeypatch):
    w, midi = editor
    m = w.saver
    w.slots[3].click()
    assert not m.save.isEnabled()
    until(lambda: not w.pending and w.confirmed.index == 3)
    assert not m.save.isEnabled()
    w.settings.setValue("save/automatic", False)
    assert m.save.text() == "Save preset 4…" and not w.modifications.text()
    w.send("scalar", "gain", (w.confirmed.gain + 1) % 101)
    until(lambda: m.save.isEnabled() and bool(w.modifications.text()))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(tmp_path / "bank.json"), ""))
    monkeypatch.setattr(m, "_confirm_save", lambda plan: plan.intent.target_slot == 4)
    midi.sent.clear()
    m.save.click()
    until(lambda: not m.busy)
    assert w.manager is None and m.status.text() == "Preset 4 saved."
    assert not w.modifications.text() and not m.save.isEnabled() and len(saves(midi)) == 1
    assert saves(midi)[0][6] == 3 and midi.bank[3] == bytes(midi.payload)
    assert midi.sent[midi.sent.index(saves(midi)[0]) + 1] == protocol.stored_request(3)


@pytest.mark.parametrize("view", ["device", "local", "closed", "uncertain", "refresh failed"])
def test_save_with_manager_open(setup_save, monkeypatch, view):
    from test_gui_presets import INITIAL

    w, midi, saver, path = setup_save
    m = open_manager(w)
    until(lambda: m.future is None)
    m.table.selectRow(6)
    if view == "local":
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(INITIAL), ""))
        m.open_file.click()
        document = m.document
    else:
        m.compare.click()
        until(lambda: m.future is None)
        assert m.comparison is not None
    old = m.bank
    calls = []
    read = w.worker.request_stored_bank

    def refresh():
        calls.append(1)
        if view == "refresh failed":
            raise RuntimeError("fixture refresh failure")
        return read()

    def confirm(plan):
        assert not m.refresh.isEnabled() and not m.compare.isEnabled() and not m.export.isEnabled()
        assert not m.activate.isEnabled() and "Save" in m.progress.text()
        m._request("bank")
        if view == "closed":
            m.close()
        return True

    if view == "uncertain":
        send = midi.send

        def wrong_reply(packet):
            send(packet)
            if packet[4:6] == b"\x0b\x01":
                midi.queue[-1] = midi.queue[-1][:-2] + b"\x01\xf7"
        monkeypatch.setattr(midi, "send", wrong_reply)
    monkeypatch.setattr(w.worker, "request_stored_bank", refresh)
    monkeypatch.setattr(saver, "_confirm_save", confirm)
    assert saver.save.isEnabled()
    saver.save.click()
    until(lambda: not saver.busy)
    assert len(saves(midi)) == 1 and path.exists()
    assert len(calls) == (0 if view == "uncertain" else 1)
    if view == "closed":
        assert w.manager is None and "confirmed" in saver.details.toPlainText()
        return
    assert m.table.currentRow() == 6 and m.comparison is None and m.refresh.isEnabled()
    if view == "device":
        assert m.bank is saver.bank and m.bank is not old and m._full()
        assert m.bank.slots[0].snapshot.payload == bytes(midi.payload) and m.export.isEnabled()
    elif view == "local":
        assert m.document is document and str(INITIAL) in m.source.text() and m.bank is None
    else:
        assert m.bank is old and "stale" in m.source.text() and not m.export.isEnabled()
        assert not m.extract.isEnabled() and not m.activate.isEnabled()
        if view == "uncertain":
            assert saver.needs_read and not saver.save.isEnabled()
            read_bank(m)
            assert not saver.needs_read and m._full()
            midi.queue.append(protocol.gain_change(midi.payload[27]))
            until(lambda: w.modified is not None)
            assert not saver.save.isEnabled() and bytes(midi.payload) == midi.bank[0]
        else:
            assert "confirmed" in saver.details.toPlainText() and "refresh failed" in saver.details.toPlainText()


def test_physical_comparison_and_disabled_save(editor):
    w, midi = editor
    m = w.saver
    midi.sent.clear()
    assert m.save.isVisible() and "No unsaved changes" in m.save.toolTip()
    m.save.click()
    m.start()
    assert not m.busy and not midi.sent
    geometry = m.save.geometry()
    gain = w.confirmed.gain
    midi.payload[27] = (gain + 1) % 101
    midi.queue.append(protocol.gain_change(midi.payload[27]))
    until(m.save.isEnabled)
    assert w.modifications.text() == "Unsaved changes"
    assert w.modifications.palette().windowText().color().name() == theme.WARNING
    assert m.save.geometry() == geometry
    midi.payload[27] = gain
    midi.queue.append(protocol.gain_change(gain))
    until(lambda: w.modified is None)
    assert not m.save.isEnabled() and not w.modifications.text()
    until(lambda: w.modified is False)
    assert not m.save.isEnabled() and not w.modifications.text()
    assert midi.sent == [protocol.LIVE_REQUEST] * 2
    w.send("scalar", "gain", (gain + 1) % 101)
    until(m.save.isEnabled)
    w.send("scalar", "gain", gain)
    until(lambda: not w.pending)
    assert not m.save.isEnabled() and not w.modifications.text()
    w.send("scalar", "gain", (gain + 1) % 101)
    until(m.save.isEnabled)
    w.slots[1].click()
    until(lambda: not w.pending)
    assert w.confirmed.index == 1 and not m.save.isEnabled() and not w.modifications.text()
    w.send("scalar", "gain", (w.confirmed.gain + 1) % 101)
    until(m.save.isEnabled)
    w.connection_click()
    assert not w.modifications.text() and not m.save.isEnabled() and not saves(midi)


def test_settings_persist_without_creating_directories(editor, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QCheckBox, QLineEdit, QPushButton, QRadioButton

    w, midi = editor
    midi.sent.clear()
    folder = tmp_path / "custom"
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(folder))
    shown = []

    def configure():
        dialog = QApplication.activeModalWidget()
        next(b for b in dialog.findChildren(QPushButton) if b.text() == "Browse…").click()
        confirm = dialog.findChild(QCheckBox)
        shown.append((dialog.findChild(QLineEdit).text(), confirm.text(), confirm.isChecked()))
        confirm.setChecked(False)
        next(b for b in dialog.findChildren(QRadioButton) if b.text().startswith("Ask")).click()
        dialog.accept()

    QTimer.singleShot(0, configure)
    w.save_settings_action.trigger()
    w.settings.sync()
    saved = QSettings(w.settings.fileName(), QSettings.Format.IniFormat)
    assert shown == [(str(folder), "Confirm before saving preset", True)]
    assert BackupPolicy.read(saved) == BackupPolicy(False, folder, False)
    assert w.saver.save.text() == "Save preset 1…"
    assert not folder.exists() and not midi.sent and not w.saver.busy


def test_default_backup_cancel_then_save(editor, tmp_path, monkeypatch):
    from pathlib import Path
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    w, midi = editor
    m = w.saver
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: pytest.fail("Unexpected picker"))
    root = tmp_path / "Mighty Controller" / "preset-backups"
    policy = BackupPolicy.read(w.settings)
    assert policy == BackupPolicy(True, root) and not root.exists()
    assert policy.destination(False, "bank").parent == root / "real"
    w.send("scalar", "gain", (w.confirmed.gain + 1) % 101)
    until(m.save.isEnabled)
    original = tuple(midi.bank)
    paths = []

    def confirm(plan):
        path = Path(m.save_path)
        assert path.parent == root / "demo" and path.suffix == ".json"
        assert tuple(s.payload for s in files.load_bank(path).presets) == original
        assert not saves(midi)
        paths.append(path)
        return len(paths) == 2

    monkeypatch.setattr(m, "_confirm_save", confirm)
    m.save.click()
    w.settings.setValue("save/automatic", False)
    until(lambda: not m.busy)
    assert theme.SECONDARY in m.status.styleSheet() and "cancelled" in m.status.text()
    assert str(paths[0]) in m.details.toPlainText() and not saves(midi)
    first = paths[0].read_bytes()
    w.settings.setValue("save/automatic", True)
    m.save.click()
    until(lambda: not m.busy)
    assert paths[0] != paths[1] and paths[0].read_bytes() == first
    assert theme.PRIMARY in m.status.styleSheet() and len(saves(midi)) == 1
    assert not m.save.isEnabled() and not w.modifications.text()
    assert m.report.isFlat() and m.report.isVisible()
    m.report.setFocus()
    QTest.keyClick(m.report, Qt.Key.Key_Space)
    assert m.dialog.isVisible() and str(paths[1]) in m.details.toPlainText()
    assert "Stored readback · slot 1" in m.details.toPlainText()


@pytest.mark.parametrize("fault", ["mkdir", "write", "collision", "invalid", "replace", "corrupt", "append"])
def test_auto_backup_failures(setup_save, tmp_path, monkeypatch, fault):
    from pathlib import Path

    w, midi, m, _ = setup_save
    folder = tmp_path / "custom"
    w.settings.setValue("save/automatic", True)
    w.settings.setValue("save/directory", str(folder))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: pytest.fail("Unexpected picker"))
    monkeypatch.setattr(w.worker, "submit_active_save", lambda *_, **kw: pytest.fail("Unexpected submission"))
    export = files.export_bank
    original = b"Keep this file"

    def write(bank, path):
        path = Path(path)
        assert path.parent == folder / "demo"
        if fault == "write":
            raise OSError("disk full")
        if fault == "collision":
            path.write_bytes(original)
        export(bank, path)
        if fault == "invalid":
            path.write_bytes(b"broken")

    def confirm(plan):
        assert fault in ("replace", "corrupt", "append")
        path = Path(m.save_path)
        if fault == "replace":
            from dataclasses import replace
            other = tmp_path / "another.json"
            export(replace(files.load_bank(path), timestamp="changed"), other)
            other.replace(path)
        elif fault == "append":
            path.write_bytes(path.read_bytes() + b" ")
        else:
            path.write_bytes(b"broken")
        return True

    if fault == "mkdir":
        folder.write_bytes(original)
    else:
        folder.mkdir()  # Reach the intended publication or confirmation fault.
    monkeypatch.setattr(files, "export_bank", write)
    monkeypatch.setattr(m, "_confirm_save", confirm)
    m.save.click()
    until(lambda: not m.busy)
    assert not saves(midi) and theme.ERROR in m.status.styleSheet()
    assert "stopped" in m.status.text() and m.report.isVisible()
    assert "before submission" in m.details.toPlainText()
    if fault == "collision":
        assert next(folder.rglob("*.json")).read_bytes() == original
    if fault == "mkdir":
        assert folder.read_bytes() == original
    if fault == "write":
        assert "disk full" in m.details.toPlainText()


@pytest.mark.parametrize("automatic", [False, True])
@pytest.mark.parametrize("confirm", [False, True])
def test_save_interaction_matrix(editor, tmp_path, monkeypatch, automatic, confirm):
    from pathlib import Path

    w, midi = editor
    m = w.saver
    w.settings.setValue("save/automatic", automatic)
    w.settings.setValue("save/confirm", confirm)
    w.settings.setValue("save/directory", str(tmp_path))
    w.send("scalar", "gain", 30)
    until(m.save.isEnabled)
    assert m.save.text() == "Save preset 1" + ("…" if confirm or not automatic else "")
    geometry = m.save.geometry()
    calls = []
    submit = w.worker.submit_active_save

    def picker(*args):
        calls.append("picker")
        return str(tmp_path / "manual.json"), ""

    def review(plan):
        calls.append("confirm")
        assert not saves(midi)
        return True

    def send(plan, *, backup):
        calls.append("submit")
        assert files.load_bank(m.save_path).slot(0) == plan.stored
        return submit(plan, backup=backup)

    monkeypatch.setattr(QFileDialog, "getSaveFileName", picker)
    monkeypatch.setattr(m, "_confirm_save", review)
    monkeypatch.setattr(w.worker, "submit_active_save", send)
    m.save.click()
    w.settings.setValue("save/automatic", not automatic)
    w.settings.setValue("save/confirm", not confirm)
    w.settings.setValue("save/directory", str(tmp_path / "next"))
    m.save.click()
    until(lambda: not m.busy)
    assert calls == (["picker"] if not automatic else []) + (["confirm"] if confirm else []) + ["submit"]
    assert Path(m.save_path).parent == (tmp_path / "demo" if automatic else tmp_path)
    assert m.save.geometry() == geometry and m.save.text().endswith("…") == (not confirm or automatic)
    assert len(saves(midi)) == 1 and not m.save.isEnabled() and m.bank.status == "complete"
    text = m.details.toPlainText()
    assert "AMP · Jazz Clean\nGain: 40 → 30" in text and "Offset 27: 40 → 30" in text
    assert "Stored readback · slot 1" in text and m.save_path in text


@pytest.mark.parametrize("fault", ["export", "tamper", "revision", "early revision", "session", "preset",
                                   "live", "stored",
                                   "no_changes", "byte 127", "partial"])
def test_direct_save_guards(setup_save, monkeypatch, tmp_path, fault):
    from pathlib import Path

    w, midi, m, _ = setup_save
    w.settings.setValue("save/automatic", True)
    w.settings.setValue("save/confirm", False)
    w.settings.setValue("save/directory", str(tmp_path))
    monkeypatch.setattr(m, "_confirm_save", lambda *_: pytest.fail("Unexpected confirmation"))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: pytest.fail("Unexpected picker"))
    monkeypatch.setattr(w.worker, "submit_active_save", lambda *_, **kw: pytest.fail("Unauthorized submission"))
    prepare = w.worker.prepare_active_save
    load = files.load_bank
    checks = []

    def fresh(slot):
        if fault == "early revision":
            midi.queue.append(protocol.gain_change(midi.payload[27]))
            until(lambda: w.worker.save_revision != m.request_revision)
        elif fault == "live":
            midi.payload[27] ^= 1
        elif fault == "stored":
            midi.bank[0] = midi.bank[0][:1] + bytes([midi.bank[0][1] ^ 1]) + midi.bank[0][2:]
        elif fault == "no_changes":
            midi.payload[:] = midi.bank[0]
        elif fault == "byte 127":
            midi.payload[127] ^= 1
        return prepare(slot)

    def reopen(path):
        bank = load(path)
        checks.append(path)
        if len(checks) == 1:
            if fault == "tamper":
                Path(path).write_bytes(b"damaged")
            elif fault == "revision":
                midi.queue.append(protocol.gain_change(midi.payload[27]))
                until(lambda: w.worker.save_revision != m.request_revision)
            elif fault == "session":
                w.connection_click()
            elif fault == "preset":
                midi.index = 2
                midi.payload[:] = midi.bank[2]
                midi.queue.append(protocol.program_change(2))
                until(lambda: w.confirmed.index == 2)
        return bank

    if fault == "export":
        def fail(*args):
            raise OSError("disk full")
        monkeypatch.setattr(files, "export_bank", fail)
    if fault == "partial":
        send = midi.send

        def drop(packet):
            send(packet)
            if packet == protocol.stored_request(6):
                midi.queue.clear()
        monkeypatch.setattr(midi, "send", drop)
    monkeypatch.setattr(w.worker, "prepare_active_save", fresh)
    monkeypatch.setattr(files, "load_bank", reopen)
    m.save.click()
    until(lambda: not m.busy)
    assert not saves(midi) and m.report.isVisible()
    assert bool(checks) == (fault in ("tamper", "session", "revision", "preset"))
    if fault == "no_changes":
        assert m.status.text() == "No changes."
    elif fault == "byte 127":
        assert "127" in m.details.toPlainText()
    elif fault == "tamper":
        assert "Offset 0:" in m.details.toPlainText() and m.save_path in m.details.toPlainText()


def test_direct_uncertain_with_manager_never_replays(setup_save, monkeypatch):
    w, midi, m, _ = setup_save
    w.settings.setValue("save/confirm", False)
    manager = open_manager(w)
    until(lambda: manager.future is None)
    send = midi.send

    def wrong_reply(packet):
        send(packet)
        if packet[4:6] == b"\x0b\x01":
            midi.queue[-1] = midi.queue[-1][:-2] + b"\x01\xf7"

    monkeypatch.setattr(midi, "send", wrong_reply)
    monkeypatch.setattr(m, "_confirm_save", lambda *_: pytest.fail("Unexpected confirmation"))
    m.save.click()
    until(lambda: not m.busy)
    assert m.needs_read and "uncertain" in m.status.text() and not manager.export.isEnabled()
    m.start()
    read_bank(manager)
    assert not m.needs_read and len(saves(midi)) == 1 and "Offset 0:" in m.details.toPlainText()


@pytest.mark.parametrize("fault", ["deleted", "modified", "replaced"])
def test_backup_lost_after_gui_submission(setup_save, monkeypatch, fault):
    from threading import Event

    w, midi, saver, path = setup_save
    w.settings.setValue("save/confirm", False)
    entered, resume = Event(), Event()
    dispatch = w.worker._save_command

    def hold(dev, request):
        if request.plan is not None:
            entered.set()
            assert resume.wait(5)
        dispatch(dev, request)

    monkeypatch.setattr(w.worker, "_save_command", hold)
    saver.save.click()
    try:
        until(entered.is_set)
        assert saver.submitted and path.exists() and not saves(midi)
        if fault == "deleted":
            path.unlink()
        elif fault == "modified":
            path.write_bytes(b"invalid")
        else:
            other = path.with_suffix(".new")
            other.write_bytes(path.read_bytes())
            other.replace(path)
    finally:
        resume.set()
    until(lambda: not saver.busy)
    report = saver.details.toPlainText()
    assert "failed_before_send" in report and "No write attempted" in report
    assert str(path) in report and not saver.needs_read and not saves(midi)


@pytest.mark.parametrize("automatic", [False, True])
@pytest.mark.parametrize("confirm", [False, True])
def test_fake_usb_backup_policy(qt_app, settings, tmp_path, monkeypatch, automatic, confirm):
    from contextlib import nullcontext
    from nux.desktop import Window
    from nux.gui_session import Session
    from test_desktop import Trace

    midi = Trace()
    monkeypatch.setattr(Session, "connection", lambda self: nullcontext(midi))
    settings.setValue("save/automatic", automatic)
    settings.setValue("save/confirm", confirm)
    settings.setValue("save/directory", str(tmp_path))
    window = Window(False, settings=settings)
    window.show()
    calls = []

    def pick(*args):
        calls.append("picker")
        return str(tmp_path / "manual.json"), ""

    def review(plan):
        calls.append("review")
        assert not saves(midi)
        return True

    try:
        window.connection_click()
        until(lambda: window.confirmed_context() and window.strips["amp"].isEnabled())
        assert window.worker.kind == "usb"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", pick)
        monkeypatch.setattr(window.saver, "_confirm_save", review)
        before = tuple(midi.bank)
        window.send("scalar", "gain", 31)
        until(window.saver.save.isEnabled)
        window.saver.save.click()
        until(lambda: not window.saver.busy)
        assert calls == ([] if automatic else ["picker"]) + (["review"] if confirm else [])
        assert len(saves(midi)) == 1 and midi.bank[0][27] == 31
        assert tuple(s.payload for s in files.load_bank(window.saver.save_path).presets) == before
        assert "confirmed" in window.saver.details.toPlainText()
    finally:
        window.close()
        until(lambda: not window.worker)


@pytest.mark.parametrize("fault", ["fsync", "link", "permission", "space", "missing parent"])
def test_backup_publication_failure_stops_save(setup_save, monkeypatch, fault):
    import errno
    import os

    w, midi, saver, path = setup_save
    errors = {"fsync": errno.EIO, "link": errno.EOPNOTSUPP,
              "permission": errno.EACCES, "space": errno.ENOSPC}
    if fault == "missing parent":
        path = path.parent / "absent" / "new.json"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(path), ""))
    else:
        def fail(*args):
            raise OSError(errors[fault], os.strerror(errors[fault]))
        monkeypatch.setattr(os, "fsync" if fault == "fsync" else "link", fail)
    monkeypatch.setattr(saver, "_confirm_save", lambda *_: pytest.fail("Unexpected confirmation"))
    saver.save.click()
    until(lambda: not saver.busy)
    assert not saves(midi) and not path.exists()
    assert "Backup failed before submission" in saver.details.toPlainText()


@pytest.mark.parametrize("demo", [True, False])
@pytest.mark.parametrize("root", ["default", "custom", "missing"])
def test_backup_directory_policy(settings, tmp_path, demo, root):
    default = BackupPolicy.read(settings).directory
    drive = tmp_path / "drive"
    custom = drive / "backups"
    assert not default.exists()
    if root != "default":
        settings.setValue("save/directory", str(custom))
    policy = BackupPolicy.read(settings)
    if root == "missing":
        with pytest.raises(ValueError, match="Reconnect the drive"):
            policy.destination(demo, "trial")
        assert not drive.exists() and not default.exists()
        return
    if root == "custom":
        custom.mkdir(parents=True)
    expected = (default if root == "default" else custom) / ("demo" if demo else "real")
    assert not expected.exists()
    for _ in range(2):
        assert policy.destination(demo, "trial").parent == expected
    assert list(expected.parent.iterdir()) == [expected]
    assert expected.is_dir() and default.exists() == (root == "default")


def test_demo_missing_drive_keeps_edits(setup_save, tmp_path, monkeypatch):
    w, midi, saver, _ = setup_save
    drive = tmp_path / "unmounted"
    w.settings.setValue("save/directory", str(drive / "bank"))
    w.settings.setValue("save/automatic", True)
    w.settings.setValue("save/confirm", False)
    before = bytes(midi.payload), tuple(midi.bank)
    monkeypatch.setattr(files, "export_bank", lambda *_: pytest.fail("Unexpected backup fallback"))
    saver.save.click()
    until(lambda: not saver.busy)
    assert not drive.exists() and not saves(midi)
    assert "Reconnect the drive" in saver.details.toPlainText()
    assert w.modified and saver.save.isEnabled() and w.confirmed.payload == before[0]
    assert before == (bytes(midi.payload), tuple(midi.bank))
