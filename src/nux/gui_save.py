"""One editor-owned workflow for explicit, guarded active preset saves."""
from datetime import datetime
from pathlib import Path
from queue import Full

from PySide6.QtCore import QObject, Qt, QTimer, Slot
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from . import files, gui_theme as theme
from .gui_save_settings import BackupPolicy
from .bluetooth.save_guard import VerifiedCopy, blocked
from .save_backup import UsbBackup, publish_bank
from .preset_reads import BankSlot, PresetBank
from .preset_preview import format_changes


class ActivePresetSaveController(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.review = None
        self.warning = QPushButton("Interrupted Save · Review…")
        self.warning.clicked.connect(self.open_review)
        self.warning.setToolTip("Bluetooth Save could not be verified. Saving is disabled. "
                                "Editing or switching presets can change LIVE.")
        self.later = QPushButton("Later")
        self.later.clicked.connect(self.defer)
        for widget in (self.warning, self.later):
            window.statusBar().addPermanentWidget(widget)
            widget.hide()
        self.needs_read = False
        self.save = QPushButton("Save preset 1…")
        self.save.clicked.connect(self.start)
        self.action = None
        self.future = None
        self.timer = QTimer(self)
        self.timer.setInterval(20)
        self.timer.timeout.connect(self._poll)
        self.status = QLabel()
        self.report = QPushButton("Details…", objectName="saveDetails")
        self.report.setFlat(True)
        self.report.setAccessibleName("Save details")
        self.report.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        window.statusBar().addPermanentWidget(self.status)
        window.statusBar().addPermanentWidget(self.report)
        self.report.ensurePolished()
        window.statusBar().setMinimumHeight(window.statusBar().sizeHint().height())
        self.report.hide()
        self.dialog = QDialog(window)
        self.dialog.setWindowTitle("Preset Save report")
        self.dialog.resize(710, 380)
        layout = QVBoxLayout(self.dialog)
        self.details = QPlainTextEdit(readOnly=True)
        layout.addWidget(self.details)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.dialog.reject)
        layout.addWidget(close)
        self.report.clicked.connect(self.dialog.show)

    def defer(self):
        self.later.hide()
        self.warning.setText("Save on hold · LIVE may change · Review…")

    def notice(self):
        pending = not self.window.demo and blocked()
        if pending and self.warning.isHidden():
            self.warning.setText("Interrupted Save · Review…")
            self.warning.show()
            self.later.show()
            self.window.statusBar().showMessage("Bluetooth Save unverified. Editing can change LIVE. Saving disabled.")
        elif not pending and not self.warning.isHidden():
            self.window.statusBar().clearMessage()
            self.warning.hide()
            self.later.hide()
        return pending

    def open_review(self):
        from .gui_recovery import Review
        if self.window.demo or self.busy or self.window.manager_busy or self.review:
            return
        self.defer()
        self.review = Review(self.window)
        self.review.finished.connect(self.review_finished)
        self.review.open()

    def review_finished(self):
        self.review = None
        self.update_action()
        if self.window.manager:
            self.window.manager.update_actions()

    @property
    def busy(self):
        return self.action is not None

    @property
    def submitted(self):
        return self.action in ("submit", "refresh")

    @Slot()
    def update_action(self):
        w = self.window
        context = w.confirmed_context()
        policy = self.policy if self.busy else BackupPolicy.read(w.settings)
        suffix = "…" if policy.confirm or not policy.automatic else ""
        target = f" {context[2] + 1}" if context else ""
        self.save.setText(f"Save preset{target}{suffix}")
        modified = w.modified if context and w.port_name and not w.pending and not self.needs_read else None
        w.modifications.setText("Unsaved changes" if modified else "")
        if not self.busy and self.notice():
            reason = "Unresolved Bluetooth Save. Review it in Preset Manager."
        elif "save" not in w.capabilities:
            reason = "Save unavailable for this connection."
        elif w.kind_selected == "bluetooth" and w.drum and w.drum.trainer.run.active:
            reason = "End Tempo Trainer before saving."
        elif self.needs_read:
            reason = "Read a complete bank in Preset Manager before saving again."
        elif self.busy or w.pending or w.manager_busy or (w.worker and w.worker.command_busy):
            reason = "Wait for the current operation to finish."
        elif modified is None:
            reason = "Waiting for a confirmed live and stored preset comparison."
        elif not modified:
            reason = "No unsaved changes in the active preset."
        else:
            reason = ""
        self.save.setEnabled(not reason)
        hint = ("Review changes before saving the active preset." if policy.confirm else
                "Overwrite the active preset after backup verification without another confirmation.")
        self.save.setToolTip(reason or hint)

    def start(self):
        w = self.window
        self.update_action()
        if not self.save.isEnabled() or not w.isVisible():
            return
        self.request_context = w.confirmed_context()
        if not self.request_context:
            return
        self.bluetooth = w.worker.kind == "bluetooth"
        self.request_revision = w.worker.save_revision
        self.request_live = w.confirmed
        self.request_stored = w.worker.stored
        self.save_slot = self.request_context[2] + 1
        self.preview = ""
        self.raw_diff = ()
        self.policy = BackupPolicy.read(w.settings)
        self.status.setStyleSheet("")
        self.bank = None
        self.save_path = ""
        self.cancelled = False
        self.action = "prepare"
        w.statusBar().clearMessage()
        self.dialog.hide()
        self.report.hide()
        w.manager_action.setEnabled(False)
        w.arm(False)
        self.status.setText("Preparing preset save…")
        try:
            self._watch(w.worker.prepare_active_save(self.save_slot))
        except (RuntimeError, ValueError, Full) as exc:
            self._finish("Save unavailable.", str(exc))

    def cancel_before_submission(self):
        if self.busy and not self.submitted:
            self.cancelled = True
            self.status.setText("Cancelling preset save…")

    def _watch(self, future):
        self.future = future
        self.timer.start()

    def _poll(self):
        if self.future is None or not self.future.done():
            return
        self.timer.stop()
        future, self.future = self.future, None
        try:
            result = future.result()
            if self.action == "prepare":
                self._preview_save(result)
            elif self.action == "submit":
                self._show_save_result(result)
            else:
                self._show_refreshed_bank(result)
        except (RuntimeError, OSError, ValueError, Full) as exc:
            if self.action == "submit":
                self._uncertain(f"Save outcome unknown: {exc}")
            elif self.action == "refresh":
                self._finish(f"Preset {self.save_slot} saved.",
                             f"{self.save_report}\nBank refresh failed: {exc}", theme.PRIMARY)
            else:
                self._finish("Save cancelled." if self.cancelled else "Save stopped.",
                             f"Save stopped before submission: {exc}",
                             theme.SECONDARY if self.cancelled else theme.ERROR)

    def _finish(self, summary, message, color=theme.ERROR):
        w = self.window
        if self.submitted and w.manager:
            w.manager.save_finished(self.request_context, self.bank)
        self.action = None
        self.status.setStyleSheet(f"color: {color}")
        self.status.setText(summary)
        if not message.startswith(f"Preset {self.save_slot}:"):
            message = f"Preset {self.save_slot}: {summary}\n{message}"
        w.statusBar().clearMessage()
        if self.save_path and self.save_path not in message:
            message += f"\nLocal backup: {self.save_path}"
        if self.raw_diff:
            message += f"\n\nPreview · stored → live\n{self.preview}\n\nRaw differences ({len(self.raw_diff)})\n"
            message += "\n".join(self.raw_diff)
        self.details.setPlainText(message)
        self.report.show()
        w.manager_action.setEnabled(True)
        w.connect_btn.setEnabled(not w.worker or not w.worker.stop.is_set())
        w.arm(bool(w.worker and not w.worker.stop.is_set() and not w.pending and not w.uncertain))

    def _uncertain(self, message):
        if self.bluetooth:
            message += "\nDo not retry. Review the interrupted Save in Preset Manager."
        self.needs_read = True
        self.window.modified = None
        self._finish("Save outcome uncertain. Read bank in Preset Manager.",
                     message + "\nStored state uncertain. Read the device bank again.", theme.WARNING)

    def bank_read_completed(self):
        if self.needs_read:
            self.needs_read = False
            self.status.setStyleSheet(f"color: {theme.SECONDARY}")
            self.status.setText("Bank refreshed. Previous Save outcome uncertain.")
            self.update_action()

    def _check_save_context(self):
        w = self.window
        if (self.cancelled or w.confirmed_context() != self.request_context or not w.isVisible()
                or w.pending or self.needs_read
                or (self.bluetooth and w.drum and w.drum.trainer.run.active)):
            raise ValueError("Active preset or session changed. Prepare a fresh preview.")
        # Addressed readback replaces the stored snapshot before the bank refresh.
        if self.submitted:
            return
        if (w.worker.save_revision != self.request_revision or w.confirmed != self.request_live
                or w.worker.stored != self.request_stored):
            raise ValueError("Preset data or revision changed since Save was requested. Review and try again.")

    def _confirm_save(self, plan):
        dialog = QDialog(self.window)
        dialog.setWindowTitle("Confirm preset Save")
        layout = QVBoxLayout(dialog)
        slot = plan.intent.target_slot
        layout.addWidget(QLabel(f"Save preset {slot}", objectName="title"))
        text = QPlainTextEdit(readOnly=True)
        text.setAccessibleName("Changes from stored to live")
        text.setTabChangesFocus(True)
        text.setPlainText(self.preview)
        layout.addWidget(text)
        layout.addWidget(QLabel("Local backup created and verified."))
        destination = "in Demo" if self.window.demo else "on the device"
        warning = QLabel(f"Saving will overwrite preset {slot} {destination}.", objectName="saveWarning")
        layout.addWidget(warning)
        note = QLabel("This Save cannot be undone automatically. Restoring a local backup "
                      "to the device has not been verified.")
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        cancel = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        cancel.setDefault(True)
        cancel.setFocus()
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if self.bluetooth:
            # Qt can promote the accept-role button when the box enters a dialog.
            save = buttons.button(QDialogButtonBox.StandardButton.Save)
            save.setAutoDefault(False)
            save.setDefault(False)
            cancel.setDefault(True)
            cancel.setFocus()
        dialog.ensurePolished()
        rows = min(13, max(3, text.blockCount()))
        dialog.resize(500, 230 + rows * text.fontMetrics().lineSpacing())
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        return accepted

    def _preview_save(self, plan):
        self._check_save_context()
        if (plan.intent.target_slot != self.save_slot or plan.live.index + 1 != self.save_slot
                or plan.bank.session_id != self.request_context[0]):
            raise ValueError("Save preview belongs to another slot or session")
        if plan.status == "no_changes":
            self.window.modified = False
            self._finish("No changes.", f"Preset {self.save_slot}: no changes.", theme.SECONDARY)
            return
        if plan.live.payload[127] != plan.stored.payload[127]:
            raise ValueError("Live and stored byte 127 differ. Saving a change to this byte is unsupported.")
        if (plan.intent.context.revision != self.request_revision or plan.live != self.request_live
                or plan.stored != self.request_stored):
            self.window.modified = None
            raise ValueError("Fresh comparison differs from the requested preset. Review and try again.")
        self.preview = format_changes(plan.stored, plan.live, plan.differences)
        self.raw_diff = tuple(
            f"Offset {d.offset}: {d.stored_raw} → {d.live_raw}" for d in plan.differences
        )
        suggested = datetime.now().strftime("preset-bank-%Y%m%d-%H%M%S-%f")
        self.status.setText("Creating backup…")
        try:
            if self.policy.automatic:
                path = str(self.policy.destination(self.window.demo, suggested))
            else:
                path, _ = QFileDialog.getSaveFileName(
                    self.window, "Create a new pre-Save backup", suggested + ".json")
                if not path:
                    self._finish("Save cancelled.", "Backup cancelled. Save was not submitted.", theme.SECONDARY)
                    return
            self._check_save_context()
            if self.bluetooth:
                document, contents = publish_bank(Path(path), plan)
                verified = VerifiedCopy(Path(path), document, contents, plan)
            else:
                verified = UsbBackup(Path(path), plan)
            self.save_path = path
        except (OSError, ValueError) as exc:
            if self.cancelled:
                raise
            self._finish("Backup failed. Save stopped.", f"Backup failed before submission: {exc}")
            return
        if self.policy.confirm:
            self._check_save_context()
            self.status.setText("Waiting for confirmation…")
            if not self._confirm_save(plan):
                self._finish("Save cancelled.", f"Save cancelled. Local backup: {path}", theme.SECONDARY)
                return
        self._check_save_context()
        if files.load_bank(path) != verified.document or Path(path).read_bytes() != verified.contents:
            raise ValueError("Backup changed before submission")
        self._check_save_context()
        self.save_plan = plan
        worker = self.window.worker
        future = worker.submit_active_save(plan, backup=verified)
        self.action = "submit"
        if self.window.manager:
            self.window.manager.invalidate_bank()
        self.window.connect_btn.setEnabled(False)
        self.status.setText(f"Saving preset {self.save_slot}… Verifying addressed readback…")
        self._watch(future)

    def _show_refreshed_bank(self, result):
        self.bank = result
        status = result.status
        if self.window.confirmed_context() != self.request_context or result.session_id != self.request_context[0]:
            status = "stale"
        self._finish(f"Preset {self.save_slot} saved.",
                     f"{self.save_report}\nBank refresh: {status} {result.reason}".rstrip(), theme.PRIMARY)

    def _show_save_result(self, result):
        stored = result.readback
        confirmed = (result.status == "confirmed" and stored is not None
                     and stored.index == self.save_plan.live.index and stored.payload == self.save_plan.live.payload)
        status = "partial_unknown" if result.status == "confirmed" and not confirmed else result.status
        lines = [f"Preset {self.save_slot}: {status} · {result.reason}", f"Local backup: {self.save_path}",
                 f"Device response: {result.response.hex(' ') if result.response is not None else 'unavailable'}"]
        if stored is not None:
            lines.append(f"Stored readback · slot {stored.index + 1}: {stored.payload.hex(' ')}")
        else:
            lines.append("Stored readback unavailable")
        if result.differences is not None:
            lines.append(f"Readback differences: {len(result.differences)}")
            lines.extend(f"Offset {d.offset}: expected {d.live_raw}, stored {d.stored_raw}"
                         for d in result.differences)
        if confirmed and self.bluetooth:
            bank = result.bank_readback
            expected = tuple(stored if s.index == stored.index else s.snapshot for s in self.save_plan.bank.slots)
            if bank != expected:
                self._uncertain("\n".join(lines) + "\nFull Bluetooth bank not confirmed")
                return
            slots = tuple(BankSlot(i, "read", s) for i, s in enumerate(bank))
            self.bank = PresetBank(self.request_context[0], slots, "complete")
            self._finish(f"Preset {self.save_slot} saved.",
                         "\n".join(lines) + "\nBluetooth bank verified · other six slots unchanged", theme.PRIMARY)
            return
        self.save_report = "\n".join(lines)
        if confirmed:
            self.action = "refresh"
            self.status.setText(f"Preset {self.save_slot} saved. Refreshing bank…")
            self._check_save_context()
            self._watch(self.window.worker.request_stored_bank())
        elif status == "partial_unknown":
            self._uncertain(self.save_report)
        else:
            self._finish("Save stopped before sending.", self.save_report +
                         "\nNo write attempted. Check the cause and prepare a new Save.")
