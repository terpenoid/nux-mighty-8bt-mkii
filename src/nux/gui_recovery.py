"""Guided review. Each hardware job owns one fresh, non-editable session."""
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
from threading import Event

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView,
    QLabel, QMessageBox, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
    QScrollArea, QWidget,
)

from . import gui_connection, gui_theme as theme, recovery, recovery_store as store
from .bluetooth import save_guard
from .gui_geometry import WindowFit
from .preset_preview import format_changes, patch_level_text
from .preset_reads import compare_bytes

MESSAGES = {
    "EXPECTED_BANK_MATCH": "All seven presets now match the intended settings.",
    "ORIGINAL_BANK_MATCH": "All seven presets now match the backup.",
    "TARGET_SLOT_MISMATCH": "The target preset differs from both versions.",
    "OTHER_SLOTS_CHANGED": "Another preset differs from the backup.",
    "MULTIPLE_DIFFERENCES": "Several presets differ. Review each change.",
    "STABLE": "Both reads agree. The original or intended bank is unavailable.",
    "INCOMPLETE_BANK": "Incomplete bank. Check the connection and read again.",
    "UNSTABLE_BANK": "Settings changed during verification. Stop other edits and read again.",
    "CONNECTION_LOST": "Connection failed or lost. Check the amplifier.",
    "CANCELLED": "Cancelled. Saving remains on hold.",
}


class _Job(QThread):
    progress = Signal(str)

    def __init__(self, parent, task):
        super().__init__(parent)
        self.task = task
        self.stop = Event()
        self.error = ""

    def run(self):
        try:
            self.result = self.task(self.stop, self.progress.emit)
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


class Review(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.editor = window
        self.setWindowTitle("Interrupted preset save")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.case = self.observation = self.job = None
        self.closed_case = False
        outer = QVBoxLayout(self)
        area = QScrollArea(widgetResizable=True)
        outer.addWidget(area)
        content = QWidget(objectName="reviewContent")
        content.setStyleSheet(f"QWidget#reviewContent {{background:{theme.PANEL}}}")
        area.setWidget(content)
        layout = QVBoxLayout(content)
        self.fit = WindowFit(self, content.minimumSizeHint)
        self.summary = QLabel(wordWrap=True, textFormat=Qt.PlainText)
        layout.addWidget(self.summary)
        self.row = QHBoxLayout()
        layout.addLayout(self.row)
        self.kind = QComboBox()
        self.kind.addItems(["Bluetooth", "USB"])
        self.row.addWidget(self.kind)
        self.read = self.button("Read amplifier", self.verify)
        self.cancel = self.button("Cancel read", self.cancel_read)
        self.locate = self.button("Locate backup…", self.choose_backup)
        self.reload = self.button("Reload records", self.load)
        self.status = QLabel(wordWrap=True, textFormat=Qt.PlainText)
        layout.addWidget(self.status)
        self.table = QTableWidget(7, 3)
        self.table.setHorizontalHeaderLabels(["Original", "Intended", "Current"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.ensurePolished()
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setMinimumHeight(7 * (self.table.verticalHeader().minimumSectionSize() + 2)
                                    + self.table.horizontalHeader().sizeHint().height() + 4)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.currentCellChanged.connect(self.differences)
        layout.addWidget(self.table)
        self.details = QPlainTextEdit(readOnly=True)
        self.details.setMinimumHeight(105)
        layout.addWidget(self.details, 1)
        self.identity = QComboBox()
        self.identity.addItems(["Physical amplifier not confirmed", "I recognize the same physical amplifier",
                                "This is a different amplifier"])
        self.identity.currentIndexChanged.connect(self.actions)
        layout.addWidget(self.identity)
        self.row = QHBoxLayout()
        layout.addLayout(self.row)
        self.export = self.button("Save diagnostic report…", self.diagnostic)
        self.exception = self.button("Close without verification…", lambda: self.finish(True))
        self.exception.setFlat(True)
        self.exception.setStyleSheet(
            f"QPushButton:enabled {{background:transparent;color:{theme.SECONDARY};border-color:transparent}}"
            f"QPushButton:focus, QPushButton:hover {{color:{theme.FOCUS};border-color:{theme.FOCUS}}}")
        self.row = QHBoxLayout()
        layout.addLayout(self.row)
        self.close_case = self.button("Archive review and enable saving…", lambda: self.finish(False))
        self.keep = self.button("Keep on hold", self.reject)
        self.keep.setDefault(True)
        self.keep.setStyleSheet(f"QPushButton:enabled {{color:{theme.PRIMARY}}}")
        self.kind.currentIndexChanged.connect(self.reset_read)
        self.resize(750, 720)
        self.load()

    def showEvent(self, event):
        super().showEvent(event)
        self.fit.shown()

    def button(self, name, callback):
        button = QPushButton(name, autoDefault=False)
        button.clicked.connect(callback)
        self.row.addWidget(button)
        return button

    def reject(self):
        if self.job:
            self.cancel_read()
        else:
            super().reject()

    def cancel_read(self):
        if self.job and self.cancel.isEnabled():
            self.job.stop.set()
            self.cancel.setEnabled(False)
            self.status.setText("Cancelling after the current request…")

    def run_job(self, task, done, cancellable=False):
        self.job = _Job(self, task)
        self.cancel.setEnabled(cancellable)
        self.job.progress.connect(self.progress)

        def completed():
            job, self.job = self.job, None
            job.deleteLater()
            if job.error:
                if self.case is None:
                    self.summary.setText("Cannot inspect Save records. Saving remains on hold.")
                self.status.setText(job.error)
            else:
                done(job.result)
            self.actions()

        self.job.finished.connect(completed)
        self.actions()
        self.job.start()

    def progress(self, message):
        if self.job and not self.job.stop.is_set():
            self.status.setText(message)
            if message == "Archiving…":
                self.cancel.setEnabled(False)

    def actions(self):
        ready = bool(self.case and self.case.records and not self.job and not self.closed_case)
        self.keep.setEnabled(not self.job)
        self.reload.setEnabled(not self.job and not self.closed_case)
        self.cancel.setVisible(bool(self.job))
        for button in (self.read, self.kind, self.export, self.exception):
            button.setEnabled(ready)
        self.locate.setEnabled(ready and bool(self.case.slot))
        self.identity.setEnabled(bool(ready and self.observation and self.observation.current))
        action = recovery.decision(self.case, self.observation) if ready else None
        self.close_case.setEnabled(bool(action and self.identity.currentIndex() == 1))
        self.close_case.setText({
            "CLOSED_CURRENT_STATE_ACCEPTED": "Accept current state…",
            "CLOSED_USER_ATTESTED": "Accept with manual identification…",
        }.get(action, "Archive review and enable saving…"))

    def load(self, selected=None):
        self.case = None
        self.reset_read()
        self.summary.setText("Checking local Save records…")
        self.status.setText("")

        def inspect(stop, progress):
            try:
                with save_guard.lock():
                    return store.inspect(selected or None)
            except (OSError, ValueError) as exc:
                if "OPERATION_BUSY" in str(exc):
                    raise
                raise ValueError(f"STATE_UNAVAILABLE: Check access to Save records. {exc}") from exc

        def show(case):
            self.case = case
            if not case.records:
                self.summary.setText("No interrupted Save was found.")
                return
            when = datetime.fromisoformat(case.created).strftime("%Y-%m-%d %H:%M UTC") if case.created else "Time unknown"
            source = case.selected or case.source
            self.summary.setToolTip(str(source) if source else "")
            state = {"PENDING": "Save on hold", "LEGACY_RESERVATION": "Legacy record · reference only",
                     "RESERVATION_CORRUPTED": "Damaged or incomplete record"}[case.state]
            self.summary.setText(f"{state} · Bluetooth · preset {case.slot or '?'} · {when}\n"
                                 f"Backup: {case.backup_state.replace('_', ' ').lower()} · "
                                 f"{source.name if source else 'Location unknown'}\n"
                                 "Select a row for differences. "
                                 "Current settings cannot prove what happened earlier.")
            self.status.setText("Review disconnected. Isolate the intended amplifier before reading.")
            self.render()

        self.run_job(inspect, show)

    def choose_backup(self):
        name, _ = QFileDialog.getOpenFileName(self, "Locate the original bank backup")
        if name:
            self.load(Path(name))

    def reset_read(self):
        self.observation = None
        self.identity.setCurrentIndex(0)
        self.read.setText("Read amplifier")
        self.status.setText("Review disconnected.")
        self.render()
        self.actions()

    def render(self):
        row = self.table.currentRow()
        self.table.clearContents()
        if self.case:
            current = self.observation.current if self.observation else ()
            for i in range(7):
                original, intended = self.case.original, self.case.intended
                values = ["Backup" if original else "Unavailable",
                          ("Changed" if self.case.slot == i+1 else "Same") if intended else "Unavailable",
                          "Not verified"]
                if current:
                    values[2] = ("Read" if not original else
                                 "Matches both" if intended and original[i] == intended[i] == current[i] else
                                 "Matches original" if original[i] == current[i] else
                                 "Matches intended" if intended and intended[i] == current[i] else "Different")
                for j, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setTextAlignment(Qt.AlignCenter)
                    self.table.setItem(i, j, item)
            self.table.selectRow(row if row >= 0 else max(0, self.case.slot-1))
        self.differences()

    def differences(self):
        i = self.table.currentRow()
        self.details.clear()
        if i < 0 or not self.case:
            return
        current = self.observation.current if self.observation else ()
        original, intended = self.case.original, self.case.intended
        sections = []
        if current:
            preset = current[i]
            amp = preset.blocks["amp"]
            level = preset.payload[84]
            patch = patch_level_text(level) if level <= 100 else f"raw {level}"
            sections.append(f"Current preset {i+1} · {amp.model_name or 'Unknown amp'} · Patch Level {patch}")
        for title, left, right in (("Original → intended", original, intended),
                                   ("Original → current", original, current),
                                   ("Intended → current", intended, current)):
            if left and right:
                changes = compare_bytes(right[i], left[i])
                if changes:
                    sections.append(f"{title} · changed bytes: {len(changes)}\n" +
                                    format_changes(left[i], right[i], changes))
        if len(sections) == int(bool(current)):
            sections.append("No differences among available versions.")
        self.details.setPlainText("\n\n".join(sections))

    def ask(self, text):
        return QMessageBox.warning(self, "Interrupted preset save", text,
                                   QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) == QMessageBox.Yes

    def verify(self):
        w = self.editor
        if w.worker or w.retry_authorized or w.scan:
            self.status.setText("Keep on hold, disconnect the editor and stop reconnect or discovery first. "
                                "Review unsaved LIVE changes before disconnecting.")
            return
        self.reset_read()
        kind = self.kind.currentText().lower()
        self.target = gui_connection.target(w.settings)

        def show(observation):
            self.observation = observation
            hint = ("Bluetooth hint compatible. Confirm physically." if observation.identity == "COMPATIBLE_HINT"
                    else "Identity uncertain. Any identification is manual.")
            self.status.setText(f"Disconnected · {hint}\n{MESSAGES[observation.comparison(self.case)]} "
                                f"{observation.detail}")
            self.read.setText("Read again")
            self.render()

        self.run_job(lambda stop, progress: recovery.verify(self.case, kind, self.target, stop, progress), show, True)

    def reviewed(self):
        if self.observation and self.identity.currentIndex() == 2:
            return replace(self.observation, identity="DEVICE_MISMATCH")
        return self.observation

    def diagnostic(self):
        name, _ = QFileDialog.getSaveFileName(self, "Save a redacted report", "save-review.json")
        if name:
            data = json.dumps(recovery.diagnostic(self.case, self.reviewed()), indent=2).encode()
            self.run_job(lambda *_: save_guard.publish(Path(name), data),
                         lambda _: self.status.setText("Redacted report saved. Saving remains on hold."))

    def finish(self, exceptional):
        case, observation = self.case, self.reviewed()
        action = "CLOSED_UNVERIFIED" if exceptional else recovery.decision(case, observation)
        folder = QFileDialog.getExistingDirectory(self, "Choose a private archive folder",
                                                  str((case.selected or case.source).parent)
                                                  if case.slot and case.state != "LEGACY_RESERVATION" else "")
        if not folder:
            return
        reference = (case.operation or case.token)[:12]
        notice = (f"Review {reference} · preset {case.slot or '?'} · {case.backup_state}\n"
                  f"Private archive: {folder}\n"
                  "Enable future saves? This will keep the backup, write no presets and never retry the old Save.")
        if exceptional:
            if not self.ask("Close without verification? Stored presets may be different from what you expect. "
                            "Review all available evidence first. Missing data cannot be recovered here.\n" + notice):
                return
            notice = "Final confirmation. Leave this Save permanently unverified and release the hold?\n" + notice
        else:
            notice = ("Read twice again and accept these settings on the amplifier you identified? "
                      "Your identification will be recorded as manual.\n" + notice)
        if not self.ask(notice):
            return
        same = self.identity.currentIndex() == 1

        def finish(stop, progress):
            return recovery.resolve(case, observation, action, Path(folder), confirmed=True, repeated=exceptional,
                                    same_device=same, target=getattr(self, "target", None), stop=stop, progress=progress)

        def success(path):
            self.closed_case = True
            self.keep.setText("Close")
            self.status.setText(f"Review archived at {path}. Saving enabled. Previous Save remains unverified.")
            self.editor.saver.needs_read = False
            self.editor.saver.update_action()

        self.status.setText("Archiving…" if exceptional else "Rechecking the amplifier…")
        self.run_job(finish, success, not exceptional)
