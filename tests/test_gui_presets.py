"""Preset Manager integration with the real session worker and a demo endpoint."""
from collections import Counter
from concurrent.futures import Future
from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox

from nux import files, protocol
from nux.gui_policy import ACTIONS
from nux.preset_reads import PresetComparison
from test_desktop import editor, qt_app, settings, until


INITIAL = Path(__file__).resolve().parent / "fixtures/legacy-bank.json"


def open_manager(w):
    w.manager_action.trigger()
    return w.manager


def read_bank(manager):
    assert manager.refresh.isEnabled()
    manager.refresh.click()
    assert manager.details.toPlainText() == "Reading device bank…"
    until(lambda: manager.future is None)


@pytest.fixture(params=["light", "dark"])
def system_palette(qt_app, request):
    previous = qt_app.palette()
    palette = QPalette(previous)
    light = request.param == "light"
    base = QColor("#ffffff" if light else "#151515")
    text = QColor("#111111" if light else "#ffffff")
    roles = QPalette.ColorRole
    palette.setColor(roles.Base, base)
    palette.setColor(roles.Text, text)
    palette.setColor(roles.Button, QColor("#f9f9f9" if light else "#272727"))
    palette.setColor(roles.ButtonText, text)
    palette.setColor(roles.Highlight, QColor("#3177cc" if light else "#88ccff"))
    palette.setColor(roles.HighlightedText, base)
    qt_app.setPalette(palette)
    try:
        yield
    finally:
        qt_app.setPalette(previous)


def contrast(a, b):
    def luminance(rgb):
        def linear(c):
            return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

        r, g, b, _ = QColor.fromRgb(rgb).getRgbF()
        return 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b)

    low, high = sorted((luminance(a), luminance(b)))
    return (high + 0.05) / (low + 0.05)


def readable_background(view, rect):
    # Sample painted glyphs and their background, excluding borders and grid lines.
    image = view.viewport().grab(rect.adjusted(3, 3, -3, -3)).toImage()
    pixels = Counter(image.pixel(x, y) for x in range(image.width()) for y in range(image.height()))
    background = pixels.most_common(1)[0][0]
    assert sum(n for rgb, n in pixels.items() if contrast(rgb, background) >= 4.5) >= 5
    return background


def test_table_contrast(system_palette, editor, qt_app):
    window, midi = editor
    manager = open_manager(window)
    table = manager.table
    header = table.horizontalHeader()
    manager.resize(900, 690)
    until(lambda: manager.future is None)
    midi.sent.clear()
    table.selectRow(3)
    table.setFocus()
    qt_app.processEvents()
    assert table.hasFocus()

    def check_table():
        section = header.viewport().rect()
        section.setWidth(header.sectionSize(0))
        readable_background(header, section)
        assert "Active" in table.item(0, 0).text()
        readable_background(table, table.visualItemRect(table.item(0, 0)))
        normal = readable_background(table, table.visualItemRect(table.item(1, 1)))
        selected = readable_background(table, table.visualItemRect(table.item(3, 1)))
        assert contrast(normal, selected) >= 3

    check_table()
    other = QDialog(manager)
    other.show()
    other.activateWindow()
    qt_app.processEvents()
    assert not manager.isActiveWindow()
    check_table()
    other.close()
    manager.future = Future()
    manager.update_actions()
    qt_app.processEvents()
    assert not table.isEnabled()
    check_table()
    assert not midi.sent


def test_bank_selection_export_and_local_tools(editor, tmp_path, monkeypatch):
    w, midi = editor
    midi.sent.clear()
    m = open_manager(w)
    assert m.table.rowCount() == 7 and not m.export.isEnabled()
    assert len(w.strips) == 7 and all(len(s.menu.actions()) == len(ACTIONS) for s in w.strips.values())
    assert all(m.table.item(i, 1).text() == "Unread" for i in range(7))
    assert m.details.toPlainText() == "Reading device bank…"
    assert not m.refresh.isEnabled()
    until(lambda: m.future is None)
    assert m.refresh.text() == "Refresh"
    assert m.table.verticalScrollBar().maximum() == 0
    assert midi.sent == [protocol.stored_request(i) for i in range(7)]
    midi.sent.clear()
    read_bank(m)
    assert midi.sent == [protocol.stored_request(i) for i in range(7)]
    assert m.export.isEnabled() and "complete" in m.source.text()
    assert all(m.table.item(i, 1).text() == "Read" for i in range(7))
    midi.sent.clear()
    m.table.selectRow(6)
    dest = tmp_path / "bank.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(dest), ""))
    m.export.click()
    assert files.load_bank(dest).slot(6).payload == midi.bank[6]
    before = dest.read_bytes()
    m.export.click()
    assert "failed" in m.details.toPlainText() and dest.read_bytes() == before
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(INITIAL), ""))
    m.open_file.click()
    assert str(INITIAL) in m.source.text() and not m.activate.isEnabled()
    assert m.refresh.text() == "Read device bank" and not w.saver.save.isEnabled()
    assert m.active.isHidden() and all("Active" not in m.table.item(i, 0).text() for i in range(7))
    m.table.selectRow(3)
    dest = tmp_path / "slot.json"
    m.extract.click()
    assert files.load(dest) == files.load_bank(INITIAL).slot(3)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(dest), ""))
    m.table.selectRow(5)
    m.preview.click()
    report = m.details.toPlainText()
    assert str(INITIAL) in report and "slot 6" in report and str(dest) in report and "slot 4" in report
    assert "Offset" in report and not midi.sent and midi.index == 0
    read_bank(m)
    assert m.document is None and m.refresh.text() == "Refresh" and m.active.isVisible()


def test_partial_timeout_blocks_backup(editor):
    w, midi = editor
    original = midi.send

    def timeout(packet):
        original(packet)
        if packet == protocol.stored_request(2):
            midi.queue.clear()

    midi.send = timeout
    midi.sent.clear()
    m = open_manager(w)
    until(lambda: m.future is None)
    until(lambda: w.worker is None)
    assert m.bank.status == "partial" and "Timed out" in m.source.text()
    assert m.table.item(0, 1).text() == "Stale (previously read)"
    assert m.table.item(2, 1).text() == "Error (unread)" and m.table.item(3, 1).text() == "Unread"
    for row in (0, 2, 3):
        readable_background(m.table, m.table.visualItemRect(m.table.item(row, 1)))
    assert not m.export.isEnabled() and not m.activate.isEnabled()
    assert midi.sent == [protocol.stored_request(i) for i in range(3)]


@pytest.mark.parametrize("status", ["stale", "failed"])
def test_diff_and_failure_clear_old_values(editor, monkeypatch, status):
    w, midi = editor
    m = open_manager(w)
    until(lambda: m.future is None)
    midi.payload[3] = 6
    midi.payload[32] = 19
    midi.payload[84] = 67
    midi.payload[127] ^= 1
    midi.sent.clear()
    m.compare.click()
    until(lambda: m.future is None)
    report = m.details.toPlainText()
    assert "Patch Level: +4.1 dB → +0.0 dB" in report and "Offset 84: Level 67 → Level 50" in report
    assert "Presence 19" in report and "Bright" in report
    assert f"Offset 127: raw {midi.payload[127]} → raw {midi.bank[0][127]}" in report
    assert midi.sent == [protocol.LIVE_REQUEST, protocol.stored_request(0), protocol.LIVE_REQUEST]
    future = Future()
    future.set_result(PresetComparison(w.worker.session_id, status, None, None, None, "fixture reason"))
    monkeypatch.setattr(w.worker, "request_active_comparison", lambda: future)
    m.compare.click()
    until(lambda: m.future is None)
    assert status in m.details.toPlainText() and "fixture reason" in m.details.toPlainText()
    assert "Offset" not in m.details.toPlainText() and not midi.writes()


def test_dirty_activation_requires_explicit_confirmation(editor, monkeypatch):
    w, midi = editor
    w.send("scalar", "gain", 23)
    until(lambda: not w.pending and w.confirmed.gain == 23)
    m = open_manager(w)
    until(lambda: m.future is None)
    midi.sent.clear()
    m.table.selectRow(4)
    assert m.activate.isEnabled() and not midi.sent
    answers = iter([QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Yes])

    def question(parent, title, text, *args):
        assert "discard unsaved" in text and "slot 5" in text and not midi.writes()
        return next(answers)

    monkeypatch.setattr(QMessageBox, "question", question)
    m.activate.click()
    until(lambda: m.future is None)
    assert not midi.writes() and midi.index == 0 and m.isVisible()
    m.activate.click()
    until(lambda: w.manager is m and m.isVisible() and not w.pending and w.confirmed.index == 4)
    assert midi.writes() == [protocol.program_change(4)]
    assert set(midi.sent) <= {protocol.LIVE_REQUEST, protocol.stored_request(0),
                              protocol.program_change(4), protocol.stored_request(4)}


def test_passive_events_only_update_the_view(editor, monkeypatch):
    w, midi = editor
    m = open_manager(w)
    until(lambda: m.future is None)

    def forbidden(*args):
        pytest.fail("Passive event requested a manager operation")

    monkeypatch.setattr(type(w.worker), "request_stored_bank", forbidden)
    monkeypatch.setattr(type(w.worker), "request_active_comparison", forbidden)
    monkeypatch.setattr(type(w.worker), "prepare_active_save", forbidden)
    monkeypatch.setattr(type(w.worker), "submit_active_save", forbidden)
    midi.sent.clear()
    midi.queue.append(bytes((176, 23, 22)))
    w.worker.last_read = 0
    until(lambda: w.worker.last_read > 0)
    midi.index = 6
    midi.queue.append(protocol.program_change(6))
    until(lambda: w.confirmed.index == 6)
    assert not m.export.isEnabled() and "stale" in m.source.text()
    w.connection_click()
    until(lambda: w.worker is None)
    w.connection_click()
    until(lambda: w.strips["amp"].isEnabled())
    assert not m.export.isEnabled() and m.refresh.isEnabled()
    assert not midi.writes()


def test_same_slot_pc_invalidates_published_bank_and_comparison(editor):
    w, midi = editor
    m = open_manager(w)
    until(lambda: m.future is None)
    m.compare.click()
    until(lambda: m.future is None)
    assert m.comparison is not None and m.export.isEnabled()
    live = w.confirmed
    midi.sent.clear()
    midi.queue.append(protocol.program_change(live.index))
    until(lambda: m.comparison is None and not m.export.isEnabled())
    assert w.confirmed == live
    assert "stale" in m.details.toPlainText() and "stale" in m.source.text()
    assert all("Stale" in m.table.item(i, 1).text() for i in range(7))
    assert set(midi.sent) <= {protocol.LIVE_REQUEST}


def test_activation_rejected_on_stale_comparison_or_changed_context(editor, monkeypatch):
    w, midi = editor
    m = open_manager(w)
    until(lambda: m.future is None)
    m.table.selectRow(6)
    original = w.worker.request_active_comparison
    future = Future()
    future.set_result(PresetComparison(w.worker.session_id, "stale", None, None, None, "Preset changed"))
    monkeypatch.setattr(w.worker, "request_active_comparison", lambda: future)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: pytest.fail("Stale comparison offered activation"))
    midi.sent.clear()
    m.activate.click()
    until(lambda: m.future is None)
    assert "stale" in m.details.toPlainText() and not midi.sent
    monkeypatch.setattr(w.worker, "request_active_comparison", original)

    def change_during_confirmation(*args):
        midi.index = 2
        midi.queue.append(protocol.program_change(2))
        until(lambda: w.confirmed.index == 2)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", change_during_confirmation)
    m.activate.click()
    until(lambda: "Activation cancelled" in m.details.toPlainText())
    assert not midi.writes() and not m.export.isEnabled()


def test_offline_file_preview(editor, monkeypatch, tmp_path):
    w, midi = editor
    w.connection_click()
    until(lambda: w.worker is None)
    m = open_manager(w)
    assert m.future is None and m.active.text() == "Active preset: Unknown" and not w.saver.save.isEnabled()
    assert not m.refresh.isEnabled() and not m.compare.isEnabled() and m.open_file.isEnabled()
    midi.sent.clear()
    target = tmp_path / "target.json"
    files.export_snapshot(files.load_bank(INITIAL).slot(0), target)
    paths = iter([str(INITIAL), str(target)])
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (next(paths), ""))
    m.open_file.click()
    m.preview.click()
    assert "0 different bytes" in m.details.toPlainText() and not midi.sent and w.worker is None


@pytest.mark.parametrize("outcome", ["ready", "close", "invalidated", "file"])
def test_deferred_open(editor, monkeypatch, outcome):
    w, midi = editor
    w.pending = True
    midi.sent.clear()
    m = open_manager(w)
    assert m.future is None and not m.refresh.isEnabled()
    if outcome == "close":
        m.close()
        assert w.manager is None
    elif outcome == "invalidated":
        midi.queue.append(protocol.program_change(0))
        until(lambda: w.serial == 1)
    elif outcome == "file":
        def choose(*args):
            w.done("ready during file selection")
            return str(INITIAL), ""
        monkeypatch.setattr(QFileDialog, "getOpenFileName", choose)
        m.open_file.click()
    w.done("ready")
    w.arm(True)
    if outcome == "ready":
        until(lambda: m.future is None)
        assert m._full() and midi.sent == [protocol.stored_request(i) for i in range(7)]
    else:
        assert set(midi.sent) <= {protocol.LIVE_REQUEST}
        if outcome == "file":
            assert m.document and m.future is None and not midi.sent


def test_initial_failure_waits_for_manual_refresh(editor, monkeypatch):
    w, midi = editor
    calls = []
    original = w.worker.request_stored_bank

    def fail():
        calls.append(1)
        future = Future()
        future.set_exception(RuntimeError("fixture failure"))
        return future

    monkeypatch.setattr(w.worker, "request_stored_bank", fail)
    m = open_manager(w)
    until(lambda: m.future is None)
    m.table.selectRow(2)
    w.arm(True)
    m.context_updated()
    assert calls == [1] and "fixture failure" in m.details.toPlainText()
    monkeypatch.setattr(w.worker, "request_stored_bank", original)
    read_bank(m)
    assert m._full()


def test_active_follows_confirmed_readback_only(editor):
    w, midi = editor
    m = open_manager(w)
    until(lambda: m.future is None)
    assert m.active.text() == "Active preset: 1" and "Active" in m.table.item(0, 0).text()
    midi.sent.clear()
    m.table.selectRow(5)
    assert m.selection.text() == "Selected slot: 6" and not midi.sent
    assert w.saver.save.text() == "Save preset 1…" and "Active" in m.table.item(0, 0).text()
    midi.index = 3
    midi.payload[:] = midi.bank[3]
    midi.queue.append(protocol.program_change(3))
    until(lambda: m.active.text() == "Active preset: Unknown")
    assert not w.saver.save.isEnabled() and "Active" not in m.table.item(0, 0).text()
    until(lambda: w.confirmed.index == 3)
    assert m.active.text() == "Active preset: 4" and "Active" in m.table.item(3, 0).text()
    assert m.table.currentRow() == 5 and w.saver.save.text() == "Save preset 4…"
    assert not w.saver.save.isEnabled() and "stale" in m.source.text()
    m.close()
    assert not w.saver.save.isEnabled()
    assert midi.sent == [protocol.LIVE_REQUEST, protocol.stored_request(3)]


def test_reopen_waits_for_previous_worker_read(editor, monkeypatch):
    from threading import Event

    w, midi = editor
    started, release = Event(), Event()
    send = midi.send

    def hold_first(packet):
        if packet == protocol.stored_request(0) and not started.is_set():
            started.set()
            release.wait(3)
        send(packet)

    monkeypatch.setattr(midi, "send", hold_first)
    midi.sent.clear()
    first = open_manager(w)
    try:
        until(started.is_set)
        first.close()
        second = open_manager(w)
        assert second.future is None and not second.refresh.isEnabled()
        assert w.worker.commands.empty()
    finally:
        release.set()
    until(second._full)
    assert midi.sent == [protocol.stored_request(i) for i in range(7)] * 2


def test_non_modal_singleton_and_editor_preset_round_trip(editor, qt_app):
    w, midi = editor
    worker = w.worker
    m = open_manager(w)
    until(lambda: m.future is None)
    assert not m.isModal() and qt_app.activeModalWidget() is None
    assert w.patch.isEnabled() and not w.saver.save.isEnabled()
    m.table.selectRow(5)
    midi.sent.clear()
    m.showMinimized()
    assert open_manager(w) is m and not m.isMinimized()
    assert w.worker is worker and not midi.sent
    for index in (3, 0):
        w.slots[index].click()
        assert w.pending and not m.refresh.isEnabled() and not m.compare.isEnabled()
        until(lambda: not w.pending and w.confirmed.index == index)
        assert m.active.text() == f"Active preset: {index + 1}"
        assert "Active" in m.table.item(index, 0).text() and m.table.currentRow() == 5
        assert "stale" in m.source.text() and not m.export.isEnabled()
    assert midi.writes() == [protocol.program_change(3), protocol.program_change(0)]
    assert protocol.stored_request(6) not in midi.sent
    read_bank(m)
    assert m._full() and m.table.currentRow() == 5
    m.close()
    assert w.manager is None and w.worker is worker and not worker.stop.is_set()


@pytest.mark.parametrize("operation", ["refresh", "compare"])
def test_manager_operation_blocks_editor_until_consumed(editor, operation):
    w, midi = editor
    m = open_manager(w)
    until(lambda: m.future is None)
    midi.payload[27] ^= 1
    midi.queue.append(protocol.gain_change(midi.payload[27]))
    until(w.saver.save.isEnabled)
    midi.sent.clear()
    getattr(m, operation).click()
    assert not w.patch.isEnabled() and not w.saver.save.isEnabled()
    w.send("scalar", "gain", 21)
    w.saver.start()
    assert not w.pending and not w.saver.busy
    until(lambda: m.future is None)
    assert not midi.writes() and w.patch.isEnabled() and w.saver.save.isEnabled()
    if operation == "compare":
        assert m.comparison
    w.send("scalar", "gain", 21)
    assert not m.activate.isEnabled() and not m.refresh.isEnabled()
    until(lambda: not w.pending and w.confirmed.gain == 21)
    assert m._full() and m.comparison is None
    if operation == "compare":
        assert "stale" in m.details.toPlainText()


@pytest.mark.parametrize("operation", ["export", "extract", "preview"])
@pytest.mark.parametrize("change", ["selection", "preset", "close"])
def test_nested_file_picker_cannot_substitute_source(editor, monkeypatch, tmp_path, operation, change):
    w, midi = editor
    m = open_manager(w)
    until(lambda: m.future is None)
    dest = tmp_path / "unexpected.json"

    def pick(*args):
        assert not w.saver.save.isEnabled() and not m.refresh.isEnabled()
        if change == "selection":
            m.table.selectRow(4)
        elif change == "preset":
            midi.index = 3
            midi.queue.append(protocol.program_change(3))
            until(lambda: w.confirmed.index == 3)
        else:
            m.close()
        return str(dest), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", pick)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", pick)
    monkeypatch.setattr(files, "load", lambda *_: pytest.fail("Loaded a target after invalidation"))
    getattr(m, operation).click()
    assert not dest.exists() and not midi.writes()
    if change != "close":
        assert "cancelled" in m.details.toPlainText()


@pytest.mark.parametrize("change", ["cc", "selection", "close"])
def test_activation_revalidates_nested_confirmation(editor, monkeypatch, change):
    w, midi = editor
    m = open_manager(w)
    until(lambda: m.future is None)
    m.table.selectRow(4)

    def question(*args):
        assert not w.patch.isEnabled() and not w.saver.save.isEnabled()
        if change == "cc":
            revision = w.worker.midi_revision
            midi.queue.append(bytes((176, 23, 22)))
            until(lambda: w.worker.midi_revision != revision)
        elif change == "selection":
            m.table.selectRow(2)
        else:
            m.close()
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", question)
    m.activate.click()
    until(lambda: m.future is None)
    assert not w.pending and not midi.writes() and midi.index == 0


def test_disconnect_during_read_and_close_editor(editor, monkeypatch):
    from threading import Event

    w, midi = editor
    worker = w.worker
    started, release = Event(), Event()
    send = midi.send

    def hold(packet):
        if packet == protocol.stored_request(1):
            started.set()
            release.wait(3)
        send(packet)

    monkeypatch.setattr(midi, "send", hold)
    m = open_manager(w)
    try:
        until(started.is_set)
        w.connection_click()
    finally:
        release.set()
    until(lambda: w.worker is None and m.future is None)
    assert "Disconnected" in m.source.text() and not m.export.isEnabled()
    assert not m.refresh.isEnabled() and m.open_file.isEnabled()
    midi.sent.clear()
    w.connection_click()
    until(lambda: m.refresh.isEnabled())
    assert not m.export.isEnabled() and protocol.stored_request(1) not in midi.sent
    read_bank(m)
    assert m._full() and w.worker is not worker
    assert w.close() and w.manager is None and not w.isVisible()
