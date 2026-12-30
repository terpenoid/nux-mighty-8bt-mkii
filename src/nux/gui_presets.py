"""Local preset documents and serialized worker reads for the desktop editor."""
from queue import Full

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import files, gui_theme as theme
from .gui_geometry import WindowFit
from .preset_preview import patch_change


STALE_SLOT = "Stale (previously read)"


def confirm_activation(parent, target, modified):
    warn = ("Live differs from stored. Switching will discard unsaved live changes."
            if modified else "Switching reloads the selected preset and discards any unsaved live changes.")
    buttons = QMessageBox.StandardButton
    return QMessageBox.question(parent, "Activate preset", f"{warn}\nActivate slot {target + 1}?",
                                buttons.Yes | buttons.Cancel, buttons.Cancel) == buttons.Yes


class PresetManager(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("Preset Manager")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.bank = self.document = self.bank_context = None
        self.comparison = None
        self.local_path = ""
        self.future = None
        self.initial_context = None
        self.choosing_file = False
        self.timer = QTimer(self)
        self.timer.setInterval(20)
        self.timer.timeout.connect(self._poll)
        self.finished.connect(self._closed)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        viewport = QScrollArea()
        viewport.setFrameShape(QFrame.NoFrame)
        viewport.setWidgetResizable(True)
        outer.addWidget(viewport)
        content = QWidget(objectName="bankContent")
        content.setStyleSheet(f"QWidget#bankContent {{background:{theme.PANEL}}}")
        viewport.setWidget(content)
        layout = QVBoxLayout(content)

        self.source = QLabel()
        self.source.setWordWrap(True)
        self.source.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.source)
        summary = QHBoxLayout()
        self.active = QLabel()
        self.selection = QLabel()
        self.progress = QLabel()
        summary.addWidget(self.active)
        summary.addStretch()
        summary.addWidget(self.progress)
        summary.addStretch()
        summary.addWidget(self.selection)
        self.review = self._button(summary, "Review interrupted Save…", window.saver.open_review)
        layout.addLayout(summary)
        self.table = QTableWidget(7, 4)
        self.table.setHorizontalHeaderLabels(["Slot", "Status", "Amp", "Cabinet"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        layout.addWidget(self.table)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.refresh = self._button(actions, "Refresh", lambda: self._request("bank"))
        self.compare = self._button(actions, "Compare active live / stored", lambda: self._request("compare"))
        self.activate = self._button(actions, "Activate selected slot…", lambda: self._request("activate"))
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.open_file = self._button(actions, "Open bank…", self._open_file)
        self.export = self._button(actions, "Export full backup…", self._export)
        self.extract = self._button(actions, "Extract slot…", self._extract)
        self.preview = self._button(actions, "Preview restore…", self._preview)
        self.preview.setToolTip("Compare the selected source with a local stored snapshot")
        self.details = QPlainTextEdit(readOnly=True)
        layout.addWidget(self.details, 1)
        self.table.currentCellChanged.connect(self.update_actions)
        self.table.selectRow(0)
        self._render()
        self.table.ensurePolished()
        self.details.ensurePolished()
        self._size_bank_table()
        self.details.setMinimumHeight(self.details.sizeHint().height())
        self.window_fit = WindowFit(self, content.minimumSizeHint)
        self.resize(content.sizeHint())

    def _size_bank_table(self):
        table = self.table
        header = table.horizontalHeader()
        frame = 2 * table.frameWidth()
        metrics = table.fontMetrics()
        padding = 2 * metrics.horizontalAdvance(" ")
        # Measure all active labels once, independently of the current bank.
        active = max(metrics.horizontalAdvance(f"{i + 1}  ·  Active") for i in range(table.rowCount()))
        status = metrics.horizontalAdvance(STALE_SLOT) + padding
        for column, width in enumerate((active + padding, status)):
            header.setSectionResizeMode(column, QHeaderView.Fixed)
            header.resizeSection(column, max(header.sectionSizeHint(column), width))
        # Preserve the accepted minimum. Amp and Cabinet share the remaining width.
        table.setMinimumWidth(frame + table.columnCount() * max(status, header.minimumSectionSize()))
        table.setFixedHeight(frame + header.sizeHint().height() + table.verticalHeader().length())

    def showEvent(self, event):
        super().showEvent(event)
        self.window_fit.shown()

    @property
    def busy(self):
        return self.future is not None or self.choosing_file

    def start_initial_read(self):
        self.initial_context = self.window.confirmed_context()
        if self.initial_context:
            self.window.worker.command_finished.connect(self._initial_read)
            self._initial_read()

    def _closed(self):
        self.initial_context = None
        self.timer.stop()

    def _initial_read(self):
        if self.initial_context is None:
            return
        if self.initial_context != self.window.confirmed_context() or self.document:
            self.initial_context = None
            self.details.setPlainText("Initial bank read cancelled. Context changed.")
        elif self.choosing_file:
            return
        elif self.window.pending or self.window.saver.busy or self.window.worker.command_busy:
            self.details.setPlainText("Waiting for the current operation to finish…")
            self.update_actions()
        else:
            self.initial_context = None
            self._request("bank")

    def _button(self, row, text, callback):
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(callback)
        row.addWidget(button)
        return button

    def invalidate_bank(self):
        self.bank_context = None
        self._invalidate_comparison()
        self._render()

    def _invalidate_comparison(self):
        if self.comparison is not None:
            self.comparison = None
            self.details.setPlainText("Previous comparison is stale. Compare again for a fresh result.")

    def _complete_current_bank(self, bank, context):
        return (context is not None and context == self.window.confirmed_context()
                and bank is not None and bank.session_id == context[0]
                and bank.status == "complete" and len(bank.slots) == 7
                and all(slot.status == "read" and slot.index == i and slot.snapshot is not None
                        and slot.snapshot.index == i for i, slot in enumerate(bank.slots)))

    def save_finished(self, context, bank):
        if not self.document and self._complete_current_bank(bank, context):
            self.bank, self.bank_context = bank, context
        self._render()

    def _full(self):
        return self._complete_current_bank(self.bank, self.bank_context)

    def _selected(self):
        i = self.table.currentRow()
        if i >= 0:
            if self.document:
                return self.document.slot(i)
            if self.bank and self.bank_context and self.bank_context == self.window.confirmed_context():
                slot = self.bank.slots[i]
                if slot.status == "read":
                    return slot.snapshot
        return None

    def update_actions(self):
        idle = not self.busy and not self.window.saver.busy
        self.review.setVisible(idle and self.window.saver.notice())
        context = self.window.confirmed_context()
        active = context[2] + 1 if context else None
        online = bool(context) and not self.window.pending and self.initial_context is None
        self.progress.setText("Save in progress…" if self.window.saver.busy else
                              "Waiting for readback…" if self.window.pending else "")
        self.active.setText(f"Active preset: {active or 'Unknown'}")
        self.active.setVisible(not self.document)
        self.selection.setText(f"Selected slot: {self.table.currentRow() + 1 or '—'}")
        for i in range(7):
            item = self.table.item(i, 0)
            if item:
                item.setText(f"{i + 1}  ·  Active" if not self.document and active == i + 1 else str(i + 1))
        self.refresh.setText("Read device bank" if self.document else "Refresh")
        writable = "preset" in self.window.capabilities and online and not self.window.saver.needs_read
        self.refresh.setEnabled(idle and online)
        self.compare.setEnabled(idle and online)
        selected = self._selected()
        self.activate.setEnabled(bool(idle and writable and self.bank and selected and self.window.confirmed
                                      and selected.index != self.window.confirmed.index))
        self.open_file.setEnabled(idle)
        self.export.setEnabled("backup" in self.window.capabilities and idle and online and self._full())
        readable = bool(idle and selected and (self.document or online))
        self.extract.setEnabled(readable)
        self.preview.setEnabled(readable)
        self.table.setEnabled(idle)

    def _render(self):
        origin = "Demo device" if self.window.demo else "Device"
        if not self.window.worker or self.window.worker.stop.is_set() or not self.window.worker.session_id:
            origin = "Disconnected"
        heading = f"{origin} · bank not read"
        stale = self.bank is not None and (self.bank_context is None or self.bank_context != self.window.confirmed_context())
        if self.document:
            heading = f"Local file · {self.local_path}"
        elif self.bank:
            heading = f"{origin} · {self.bank.status} bank"
            if stale:
                heading = f"{origin} · stale bank (previously {self.bank.status})"
            if self.bank.reason:
                heading += f" · {self.bank.reason}"
        if self.window.saver.needs_read and not self.document:
            heading += " · stored state uncertain · read a fresh bank"
        self.source.setText(heading)
        failed_slot = None
        if self.bank and self.bank.status == "partial" and "timed out" in self.bank.reason.lower():
            failed_slot = next((s.index for s in self.bank.slots if s.status == "unread"), None)
        for i in range(7):
            state, status = None, "Unread"
            if self.document:
                state, status = self.document.slot(i), "Read from file"
            elif self.bank:
                slot = self.bank.slots[i]
                state = slot.snapshot
                status = slot.status.capitalize()
                if stale and slot.status == "read":
                    status = STALE_SLOT
                if i == failed_slot:
                    status = "Error (unread)"
            blocks = state.blocks if state else {}
            cells = [str(i + 1), status]
            for key in ("amp", "ir"):
                cells.append((blocks[key].model_name or f"ID {blocks[key].model_id}") if blocks else "—")
            for col, value in enumerate(cells):
                self.table.setItem(i, col, QTableWidgetItem(value))
        self.update_actions()

    def context_updated(self):
        self._initial_read()
        if self.comparison is not None:
            context, state = self.comparison
            if context != self.window.confirmed_context() or self.window.confirmed != state:
                self._invalidate_comparison()
        if not self.document and (not self.bank or self.bank_context != self.window.confirmed_context()):
            # Returning to the same slot cannot revive a previously invalidated read.
            self.bank_context = None
            self._render()
        else:
            self.update_actions()

    def _request(self, action, *, export_path=None):
        if action == "activate" and "preset" not in self.window.capabilities:
            return
        worker = self.window.worker
        context = self.window.confirmed_context()
        if (self.busy or self.window.saver.busy or not context
                or self.window.pending or self.initial_context is not None):
            return
        try:
            self.request_context = context
            self.request_revision = worker.midi_revision
            self.target = self.table.currentRow()
            self.action = action
            self.export_path = export_path
            self.future = (worker.request_stored_bank() if action == "bank"
                           else worker.request_active_comparison())
        except (RuntimeError, Full) as exc:
            self.details.setPlainText(f"Read unavailable: {exc}")
            self.update_actions()
            return
        self.comparison = None
        self.details.setPlainText("Reading device bank…" if action == "bank" else "Reading live and stored…")
        self.update_actions()
        self.window.sync_editor()
        self.timer.start()

    def _poll(self):
        if self.future is None or not self.future.done():
            return
        self.timer.stop()
        try:
            result = self.future.result()
            if self.action == "bank":
                self.document = None
                self.bank = result
                self.bank_context = (self.request_context if self.request_context == self.window.confirmed_context()
                                     and result.session_id == self.request_context[0] else None)
                if self._full():
                    self.window.saver.bank_read_completed()
                self.details.clear()
                self._render()
                if self.export_path:
                    if not self._full() or self.window.worker.midi_revision != self.request_revision:
                        self.details.setPlainText(f"Backup failed: {result.reason or 'Device context changed'}")
                    else:
                        self._write_backup(self.export_path)
            else:
                self._show_comparison(result)
        except (RuntimeError, OSError, ValueError, Full) as exc:
            self.details.setPlainText(f"Read failed: {exc}")
            if self.action == "bank":
                self.bank = self.document = None
                self._render()
        finally:
            self.future = None
            if self.window.manager is self:
                self.update_actions()
                self.window.sync_editor()

    def _show_comparison(self, result):
        if result.status != "complete":
            self.details.setPlainText(f"Device comparison {result.status}: {result.reason}")
            return
        if (self.window.confirmed_context() != self.request_context or result.session_id != self.request_context[0]
                or self.request_revision != self.window.worker.midi_revision):
            self.details.setPlainText("Device comparison stale: session or preset changed.")
            return
        active = result.live.index + 1
        if self.action == "compare":
            self.comparison = self.request_context, result.live
            lines = [f"Device slot {active} · live → stored · {len(result.differences)} different bytes"]
            for f in result.differences:
                if f.offset == self.window.patch_meta["offset"]:
                    lines.append(patch_change(f.live_raw, f.stored_raw))
                lines.append(f"Offset {f.offset}: {f.live_label or 'raw'} {f.live_raw} → "
                             f"{f.stored_label or 'raw'} {f.stored_raw}")
            self.details.setPlainText("\n".join(lines))
            return
        approved = confirm_activation(self, self.target, result.differences)
        w = self.window
        if w.manager is not self:
            return
        if not approved:
            self.details.setPlainText("Activation cancelled.")
            return
        if (w.confirmed_context() != self.request_context or w.confirmed != result.live or w.pending
                or w.saver.busy or w.saver.needs_read or w.worker.midi_revision != self.request_revision
                or self.table.currentRow() != self.target or self._selected() is None
                or self.target == result.live.index or w.worker.command_busy):
            self.details.setPlainText("Activation cancelled: live context changed. Read again.")
            return
        self.future = None
        self.details.clear()
        w.send("preset", "", self.target, activation_confirmed=True)

    def _choose_path(self, picker, title, *, check_source=False):
        # Native dialogs may run a nested event loop. Capture the exact source
        # and row before entering it and never substitute the latest selection.
        if self.busy or self.window.saver.busy:
            return None
        source = self.document or self.bank
        row = self.table.currentRow()
        self.choosing_file = True
        self.update_actions()
        self.window.sync_editor()
        try:
            path, _ = picker(self, title)
        finally:
            self.choosing_file = False
            if self.window.manager is self:
                self.update_actions()
                self.window.sync_editor()
        if self.window.manager is not self:
            return None
        if path and check_source and (source is not (self.document or self.bank)
                                      or row != self.table.currentRow() or self._selected() is None):
            self.details.setPlainText("Operation cancelled: source or selection changed.")
            return None
        return path

    def _open_file(self):
        path = self._choose_path(QFileDialog.getOpenFileName, "Open local preset bank")
        if self.window.manager is not self:
            return
        if not path:
            self._initial_read()
            return
        self.initial_context = None
        try:
            document = files.load_bank(path)
        except (ValueError, OSError) as exc:
            self.details.setPlainText(f"Open failed: {exc}")
            self.update_actions()
            return
        self.document, self.local_path = document, path
        self.bank = self.comparison = None
        self.details.clear()
        self._render()

    def _export(self):
        if "backup" not in self.window.capabilities:
            return
        path = self._choose_path(QFileDialog.getSaveFileName, "Create new full backup", check_source=True)
        if path and self._full():
            if self.window.kind_selected == "bluetooth":
                self._request("bank", export_path=path)
            else:
                self._write_backup(path)

    def _write_backup(self, path):
        try:
            document = files.BankDocument.from_read(self.bank)
            files.export_bank(document, path)
            if files.load_bank(path) != document:
                raise ValueError("Backup verification failed")
            self.details.setPlainText(f"Backup created: {path}")
        except (ValueError, OSError) as exc:
            self.details.setPlainText(f"Backup failed: {exc}")

    def _extract(self):
        path = self._choose_path(QFileDialog.getSaveFileName, "Create new stored snapshot", check_source=True)
        if path:
            try:
                files.export_snapshot(self._selected(), path)
                self.details.setPlainText(f"Snapshot created: {path}")
            except (ValueError, OSError) as exc:
                self.details.setPlainText(f"Extraction failed: {exc}")

    def _preview(self):
        path = self._choose_path(QFileDialog.getOpenFileName, "Choose local stored target snapshot", check_source=True)
        if path:
            try:
                preview = files.preview_restore(self._selected(), files.load(path))
            except (ValueError, OSError) as exc:
                self.details.setPlainText(f"Preview failed: {exc}")
                return
            self.comparison = None
            lines = [f"Source: {self.local_path if self.document else 'Device bank'} · slot {preview.source.index + 1}",
                     f"Target: {path} · slot {preview.target.index + 1}",
                     f"{len(preview.differences)} different bytes · target → source"]
            for f in preview.differences:
                if f.offset == self.window.patch_meta["offset"]:
                    lines.append(patch_change(f.target_raw, f.source_raw))
                lines.append(f"Offset {f.offset}: {f.target_label or 'raw'} {f.target_raw} → "
                             f"{f.source_label or 'raw'} {f.source_raw}")
            self.details.setPlainText("\n".join(lines))
