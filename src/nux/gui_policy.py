"""Explicit policy actions, preview and readback presentation for the desktop rack."""
from functools import lru_cache
from importlib.resources import files
import json
from queue import Full

from PySide6.QtCore import QObject, QTimer, Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QLabel, QPlainTextEdit, QVBoxLayout)

from . import gui_theme as theme
from .blocks import catalog, model_named, parameters, validate_value
from .planner import Records, plan_switch
from .profile import IR_FIELDS, MemoryScope, SETTINGS, ProfileStore


OPTIONS = {
    "interaction_mode": ("Model selection", ("Direct", "Interactive")),
    "model_switching": ("Model switching", ("Remember last settings", "Preserve compatible parameters", "Load model defaults")),
    "model_memory": ("Model memory", ("Per preset, persistent", "Global per model", "Current session only")),
    "bypass_policy": ("Bypass on switch", ("Keep current state", "Enable", "Bypass")),
}
ACTIONS = {"reset": "Reset to defaults", "set_default": "Set current settings as default",
           "restore": "Restore original defaults", "forget": "Forget last settings"}


@lru_cache(maxsize=1)
def _semantics():
    return json.loads(files("nux").joinpath("semantic_catalog.json").read_bytes())


def _recommendations():
    return [r for r in _semantics().get("accepted_amp_ir", ())
            if r.get("status") == "accepted" and r.get("source")]


def _scope(mode, slot, session_id):
    if mode == "per_preset":
        return MemoryScope(mode, preset_index=slot)
    if mode == "current_session_only":
        return MemoryScope(mode, session_id=session_id)
    return MemoryScope(mode)


def _values(state, block):
    name = state.blocks[block].model_name
    result = {}
    if name:
        for key, field in parameters(model_named(block, name)).items():
            raw = state.payload[field["offset"]]
            try:
                validate_value(field, raw)
            except ValueError:
                continue
            result[key] = raw
    return result


def _model(block, ident):
    return next((m["name"] for m in catalog()[block]["models"]
                 if m["id_candidate"] == ident and m["name"]), f"ID {ident}")


def _value(field, raw):
    if field.key == "model":
        return _model(field.block, raw)
    if field.key == "bypass":
        return "Bypassed" if raw else "Enabled"
    return f"raw {raw}"


def _line(field):
    return (f"{field.block.upper()} · {_model(field.block, field.model_id)} · {field.key}: "
            f"{_value(field, field.before)} → {_value(field, field.value)}"
            f"  ({field.origin.replace('_', ' ')})" + (f" · {field.source}" if field.source else ""))


def _preview(plan):
    lines = [f"Preset {plan.baseline.live.index + 1} · {plan.target[0].upper()} · "
             f"{_model(*plan.target)}", "", "Proposed changes"]
    lines.extend([_line(f) for f in plan.changes] or ["No device changes"])
    blocks = {plan.target[0]}
    if "amp" in blocks:
        blocks.add("ir")
    lines += ["", "Retained settings"]
    lines.extend(f"{f.block.upper()} · {f.key}: {_value(f, f.value)}  ({f.origin.replace('_', ' ')})"
                 for f in plan.unchanged if f.block in blocks)
    if plan.skipped:
        lines += ["", "Skipped"]
        lines.extend(f"{f.block.upper()} · {f.key}: " + ", ".join(r.replace("_", " ") for r in f.reasons)
                     for f in plan.skipped)
    if plan.volume.possible_jump:
        levels = ["", "Projected levels"]
        for block, _, _, before, after in plan.volume.levels:
            label = "AMP Master" if block == "amp" else "IR Level"
            levels.append(f"{label}: raw {before if before is not None else 'unknown'} → "
                         f"{after if after is not None else 'unknown'}")
        lines[1:1] = levels
    return "\n".join(lines)


BLOCK_LABELS = {"gate": "Noise gate", "efx": "Effects (EFX)", "amp": "Amplifier (AMP)",
                "ir": "Cabinet (IR)", "mod": "Modulation", "delay": "Delay", "reverb": "Reverb"}


def _summary(plan):
    sources = {"user_selection": "Your selection", "bypass_policy": "Bypass setting",
               "remembered_pair": "Remembered pairing", "accepted_recommendation": "Accepted recommendation",
               "compatibility_fallback": "Compatibility fallback",
               "model_memory": "Last settings", "user_default": "Your defaults",
               "editor_default": "Editor defaults", "application_default": "Application defaults"}
    lines = []
    for block in dict.fromkeys(f.block for f in plan.changes):
        lines.append(BLOCK_LABELS[block])
        for f in plan.changes:
            if f.block != block:
                continue
            origin = sources.get(f.origin, "Compatible control")
            if f.key in ("model", "bypass"):
                description = _value(f, f.value)
            else:
                field = parameters(model_named(block, _model(block, f.model_id)))[f.key]
                description = field["name"]
                if field.get("choices"):
                    description += " → " + field["choices"][str(f.value)]
            lines.append(f"  {description} · {origin}")
    if not lines:
        lines.append("No device changes")
    skipped = [f for f in plan.skipped if f.key != "pairing"]
    if skipped:
        lines.append("Some controls have no applicable saved or compatible value and will be left as they are.")
    pairing_reasons = {"no_pair": "No saved pairing for this amp.",
                       "no_recommendation": "No accepted recommendation for this amp.",
                       "automatic_ir_disabled": "Automatic cabinet changes are off."}
    for field in plan.skipped:
        if field.key == "pairing":
            reason = pairing_reasons.get(field.reasons[0], "No usable cabinet association.")
            lines.append(f"{reason} The current cabinet will stay selected.")
    return "\n".join(lines)


def _report(result):
    lines = [result.status.replace("_", " ").capitalize(), result.reason,
             "", "Confirmed by live readback"]
    for confirmed in result.confirmed:
        field, state = confirmed.step, confirmed.trial.final
        block = state.blocks[field.block]
        if field.key == "model":
            raw = block.model_id
        elif field.key == "bypass":
            raw = not block.enabled
        else:
            raw = _values(state, field.block)[field.key]
        lines.append(f"{field.block.upper()} · {field.key}: {_value(field, raw)}")
    if not result.confirmed:
        lines.append("None")
    if result.unconfirmed:
        lines += ["", "Unconfirmed attempt", _line(result.unconfirmed.step),
                  f"Observed raw readbacks: {result.unconfirmed.trial.observed}"]
    elif result.failed_step:
        lines += ["", "Stopped before sending", _line(result.failed_step)]
    if result.remaining:
        lines += ["", "Not executed", *(_line(f) for f in result.remaining)]
    if result.snapshot is None:
        lines.append("\nNo live snapshot available")
    else:
        quality = "last observed · uncertain" if result.snapshot_uncertain else "confirmed"
        lines.append(f"\nSnapshot: preset {result.snapshot.index + 1} · {quality}")
    if result.snapshot_uncertain and result.snapshot and result.expected:
        mismatches = [f"byte {i}: expected {a}, observed {b}"
                      for i, (a, b) in enumerate(zip(result.expected.payload, result.snapshot.payload)) if a != b]
        if result.snapshot.index != result.expected.index:
            mismatches.insert(0, f"Expected preset {result.expected.index + 1}, observed {result.snapshot.index + 1}")
        if mismatches:
            lines += ["", "Last observed differences", *mismatches]
    return "\n".join(lines)


class PolicyEditor(QObject):
    """All widget and profile access stays on the Qt main thread."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.profile_id = "default"
        self.namespace = "demo" if window.demo else "real"
        self.store = ProfileStore(self.profile_id, demo=window.demo)
        self.dialog = None
        self.preview = None
        self.future = None
        self.last_report = ""
        self.can_refresh = False
        self.closing = False
        self.timer = QTimer(self)
        self.timer.setInterval(15)
        self.timer.timeout.connect(self.poll)
        menu = window.editor_menu
        self.settings_action = menu.addAction("Editor Settings…", self.settings)
        self.report_action = menu.addAction("Last transition result…", self.show_report)
        self.report_action.setEnabled(False)

    def use_profile(self, profile_id):
        if profile_id != self.profile_id:
            self.store = ProfileStore(profile_id, demo=self.window.demo)
            self.profile_id = profile_id

    def settings(self):
        w = self.window
        try:
            settings = self.store.get_settings()
        except ValueError as exc:
            w.statusBar().showMessage(str(exc))
            return
        dialog = QDialog(w)
        dialog.setWindowTitle("Editor Settings")
        form = QFormLayout(dialog)
        inputs = {}
        for key, (label, labels) in OPTIONS.items():
            combo = QComboBox(objectName=key)
            for code, text in zip(SETTINGS[key], labels, strict=True):
                combo.addItem(text, code)
            combo.setCurrentIndex(combo.findData(settings[key]))
            form.addRow(label, combo)
            inputs[key] = combo
        automatic = QCheckBox("Allow automatic IR changes on AMP selection", objectName="automatic_ir_change")
        legacy_keep = settings["amp_ir"] == "keep_current_ir"
        initially_automatic = settings["automatic_ir_change"] and not legacy_keep
        automatic.setChecked(initially_automatic)
        form.addRow(automatic)
        source = QComboBox(objectName="amp_ir")
        source.addItem("Remembered AMP/IR pairing", "remember_amp_ir_pairing")
        available = bool(_recommendations())
        if available or settings["amp_ir"] == "load_recommended_ir":
            source.addItem("Accepted recommendation" if available else
                           "Accepted recommendation (currently unavailable)", "load_recommended_ir")
        if not available and source.count() > 1:
            source.model().item(1).setEnabled(False)
        source.setCurrentIndex(max(0, source.findData(settings["amp_ir"])))
        source.setEnabled(initially_automatic)
        automatic.toggled.connect(source.setEnabled)
        form.addRow("Automatic IR source", source)
        form.addRow(QLabel("When automatic IR changes are off, switching amps keeps the current cabinet.",
                           wordWrap=True))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        def save():
            try:
                changes = {k: c.currentData() for k, c in inputs.items() if c.currentData() != settings[k]}
                if not legacy_keep or automatic.isChecked():
                    if source.currentData() != settings["amp_ir"]:
                        changes["amp_ir"] = source.currentData()
                    if automatic.isChecked() != settings["automatic_ir_change"]:
                        changes["automatic_ir_change"] = automatic.isChecked()
                if changes:
                    self.store.update_settings(**changes)
            except ValueError as exc:
                w.statusBar().showMessage(str(exc))
            dialog.accept()
        buttons.accepted.connect(save)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        self._open(dialog)

    def _open(self, dialog):
        self.dialog = dialog
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.finished.connect(lambda _: self._closed(dialog))
        dialog.open()

    def _closed(self, dialog):
        if self.dialog is dialog:
            self.dialog = None
        if self.preview is dialog:
            self.preview = None

    def session_ended(self):
        self.poll()
        if self.preview is not None:
            self.preview.reject()
            self.window.statusBar().showMessage("Session ended before Apply. Select the model again after reconnecting.")

    def _details(self, title, text):
        dialog = QDialog(self.window)
        dialog.setWindowTitle(title)
        layout = QVBoxLayout(dialog)
        body = QPlainTextEdit(readOnly=True)
        body.setPlainText(text)
        layout.addWidget(body)
        dialog.resize(560, 430)
        return dialog, layout

    def show_report(self):
        dialog, layout = self._details("Transition result", self.last_report)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        w = self.window
        if self.can_refresh and w.uncertain and w.worker and not w.worker.stop.is_set():
            refresh = buttons.addButton("Refresh live state", QDialogButtonBox.ButtonRole.ActionRole)
            def read():
                dialog.accept()
                try:
                    w.pending = True
                    w.arm(False)
                    self._wait(w.worker.request_plan_baseline(), lambda _: self._finish("Live state refreshed"))
                except (ValueError, RuntimeError, Full) as exc:
                    self._finish(str(exc))
            refresh.clicked.connect(read)
        layout.addWidget(buttons)
        self._open(dialog)

    def _finish(self, message):
        w = self.window
        w.pending = False
        self.settings_action.setEnabled(True)
        w.arm(bool(w.worker and not w.worker.stop.is_set() and not w.uncertain))
        w.statusBar().showMessage(message)

    def _wait(self, future, callback):
        self.future, self.callback = future, callback
        self.timer.start()

    def poll(self):
        if self.future is None or not self.future.done():
            return
        self.timer.stop()
        future, callback = self.future, self.callback
        self.future = self.callback = None
        try:
            callback(future.result())
        except (ValueError, RuntimeError, OSError, Full) as exc:
            self._finish(str(exc))

    def start(self, action, block, name=None):
        w = self.window
        worker, displayed = w.worker, w.confirmed
        if w.pending or w.uncertain or not displayed or not worker or worker.stop.is_set():
            return
        w.strips[block].display(displayed)
        current = displayed.blocks[block]
        if action != "select" and not current.model_name:
            w.statusBar().showMessage("Unknown model: no reviewed parameter schema")
            return
        try:
            if worker.profile_id != self.profile_id:
                raise ValueError("Editor and MIDI session use different profiles")
            settings = self.store.get_settings()
            if action in ("restore", "forget"):
                if action == "restore":
                    self.store.forget_user_defaults(block, current.model_id)
                else:
                    scope = _scope(settings["model_memory"], displayed.index, worker.session_id)
                    self.store.forget_memory(scope, block, current.model_id)
                w.statusBar().showMessage(f"{ACTIONS[action]} · {current.model_name} · local profile updated")
                return
            w.pending = True
            w.arm(False)
            self.settings_action.setEnabled(False)
            w.statusBar().showMessage("Reading current model settings…")
            serial = w.serial
            def ready(baseline):
                if (w.worker is not worker or worker.stop.is_set() or baseline.live.index != displayed.index
                        or worker.pc_serial != serial or baseline.live.blocks[block].raw != current.raw
                        or (w.kind_selected == "bluetooth" and baseline.live != displayed)):
                    raise ValueError("Model or preset changed before preparation")
                self._prepare(action, block, name, worker, settings, baseline)
            self._wait(worker.request_plan_baseline(), ready)
        except (ValueError, RuntimeError, Full) as exc:
            self._finish(str(exc))

    def _prepare(self, action, block, name, worker, settings, baseline):
        if (baseline.profile_id, baseline.namespace) != (self.profile_id, self.namespace):
            raise ValueError("Baseline belongs to a different profile")
        live = baseline.live
        if action == "set_default":
            values = _values(live, block)
            if not values:
                raise ValueError("No valid current values to save")
            self.store.save_user_defaults(block, live.blocks[block].model_id, values)
            self._finish(f"Saved {len(values)} user defaults for {live.blocks[block].model_name}")
            return
        ident = model_named(block, name)["id_candidate"] if action == "select" else live.blocks[block].model_id
        target = (block, ident)
        scope = _scope(settings["model_memory"], live.index, baseline.session_id)
        reset = action == "reset"
        records = Records(baseline.profile_id, baseline.namespace, scope, target,
                          memory=None if reset else self.store.get_memory(scope, *target),
                          user_defaults=self.store.get_user_defaults(*target),
                          pair=self.store.get_pair(scope, ident) if block == "amp" and not reset else None)
        def build(policies, ir_defaults=None):
            return plan_switch(baseline, target, policies, records, semantics=_semantics(), blocks=catalog(),
                               recommendations=_recommendations(), reset_user_defaults=reset,
                               ir_user_defaults=ir_defaults,
                               repair_inherited=self.window.kind_selected == "bluetooth" and action == "select")

        active = build(settings)
        if not reset and settings["interaction_mode"] == "direct":
            self._submit(worker, active, reset)
            return

        # Only the IR has reviewed cross-block associations. The primary model
        # and its policy are fixed by the user's explicit dropdown selection.
        variants = []
        selected = 0
        if (not reset and block == "amp" and settings["automatic_ir_change"]
                and settings["amp_ir"] != "keep_current_ir" and ident != live.blocks[block].model_id):
            keep = build(settings | {"amp_ir": "keep_current_ir"})
            variants.append(("Keep current cabinet", keep))
            for policy, label in (("remember_amp_ir_pairing", "Remembered pairing"),
                                  ("load_recommended_ir", "Accepted recommendation")):
                policies = settings | {"amp_ir": policy}
                candidate = active if settings["amp_ir"] == policy else build(policies)
                if any(f.block == "ir" for f in candidate.skipped):
                    continue
                ir_head = next(f for f in candidate.changes + candidate.unchanged
                               if f.block == "ir" and f.key == "model")
                cabinet = _model("ir", ir_head.value)
                if settings["amp_ir"] == policy:
                    selected = len(variants)
                variants.append((f"{cabinet} · {label}", candidate))
                defaults = self.store.get_user_defaults("ir", ir_head.value)
                if defaults:
                    custom = build(policies, {ir_head.value: defaults})
                    if not any(f.block == "ir" for f in custom.skipped):
                        variants.append((f"{cabinet} · {label} with user defaults", custom))
        self._review(worker, active, variants, selected, reset)

    def _submit(self, worker, plan, reset):
        if not plan.changes:
            self._finish("No device changes")
            return
        if worker is not self.window.worker or worker.stop.is_set():
            self._finish("Session ended before applying the transition")
            return
        self._wait(worker.submit_plan(plan), lambda result: self._result(plan, result, reset))
        self.window.statusBar().showMessage("Waiting for transition readback…")

    def _review(self, worker, active, variants, selected, reset):
        dialog = QDialog(self.window)
        dialog.setWindowTitle("Reset to defaults" if reset else "Review model switch")
        layout = QVBoxLayout(dialog)
        target = _model(*active.target)
        title = QLabel(f"{BLOCK_LABELS[active.target[0]]} · {target}   |   Preset {active.baseline.live.index + 1}")
        layout.addWidget(title)
        choice = QComboBox(dialog, objectName="cabinet_options")
        choice.setVisible(len(variants) > 1)
        if len(variants) > 1:
            layout.addWidget(QLabel("Cabinet (IR)"))
            for label, _ in variants:
                choice.addItem(label)
            choice.setCurrentIndex(selected)
            layout.addWidget(choice)
        summary = QLabel(wordWrap=True, objectName="summary")
        layout.addWidget(summary)
        warning = QLabel(wordWrap=True, objectName="volume_warning")
        warning.setStyleSheet(f"font-weight:bold; color:{theme.WARNING}; "
                              f"background:{theme.WARNING_BG}; padding:{theme.INSET}px")
        layout.addWidget(warning)
        disclosure = QCheckBox("Show technical details")
        layout.addWidget(disclosure)
        details = QPlainTextEdit(readOnly=True)
        layout.addWidget(details)
        details.hide()
        disclosure.toggled.connect(details.setVisible)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Cancel)
        apply = buttons.button(QDialogButtonBox.StandardButton.Apply)
        def current():
            return variants[choice.currentIndex()][1] if choice.count() else active

        def render():
            plan = current()
            summary.setText(_summary(plan))
            levels = [f"{'AMP Master' if b == 'amp' else 'IR Level'}: "
                      f"{before if before is not None else 'unknown'} → {after if after is not None else 'unknown'} (raw)"
                      for b, _, _, before, after in plan.volume.levels]
            warning.setText("Volume may jump during this change. Check your listening volume.\n" + "    ".join(levels))
            warning.setVisible(plan.volume.possible_jump)
            details.setPlainText(_preview(plan))
            apply.setEnabled(bool(plan.changes))
        choice.currentIndexChanged.connect(render)
        render()
        apply.clicked.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        def decision(code):
            dialog.finished.disconnect(decision)
            apply.setEnabled(False)
            if code == QDialog.DialogCode.Accepted:
                try:
                    self._submit(worker, current(), reset)
                except (ValueError, RuntimeError, Full) as exc:
                    self._finish(str(exc))
            else:
                self._finish("Transition cancelled")
        dialog.finished.connect(decision)
        self.preview = dialog
        layout.addWidget(buttons)
        dialog.setMinimumWidth(425)
        self._open(dialog)

    def _remember(self, state, block, scope):
        values = _values(state, block)
        if values:
            self.store.save_memory(scope, block, state.blocks[block].model_id, values)

    def _remember_pair(self, state, scope):
        values = _values(state, "ir")
        if state.blocks["amp"].model_name and set(values) == IR_FIELDS:
            self.store.save_pair(scope, state.blocks["amp"].model_id, state.blocks["ir"].model_id, values)

    def _result(self, plan, result, reset):
        w = self.window
        self.can_refresh = result.can_replan_after_read
        self.last_report = _report(result)
        self.report_action.setEnabled(True)
        block = plan.target[0]
        old = plan.baseline.live
        paired = any(f.block == "ir" for f in plan.changes) and block == "amp"
        memory_error = None
        try:
            if result.baseline_accepted and result.status != "rejected_stale_context" and not reset:
                self._remember(old, block, plan.scope)
                if block == "amp":
                    self._remember_pair(old, plan.scope)
                if paired and any(f.block == "ir" and f.key == "model" for f in plan.changes):
                    self._remember(old, "ir", plan.scope)
            if result.status == "completed":
                self._remember(result.snapshot, block, plan.scope)
                if paired:
                    self._remember(result.snapshot, "ir", plan.scope)
                if paired or block == "ir":
                    self._remember_pair(result.snapshot, plan.scope)
        except ValueError as exc:
            memory_error = str(exc)
            self.last_report += f"\nLocal memory update failed: {memory_error}"
        if result.snapshot_uncertain:
            w.uncertain = True
            if w.worker and not w.worker.stop.is_set():
                w.status.setText("Snapshot uncertain · awaiting live refresh")
        self._finish(self.last_report.splitlines()[0] + " · " + (result.reason or
                     f"{len(result.confirmed)} confirmed · see Last transition result"))
        if not self.closing and (result.status != "completed" or memory_error is not None):
            self.show_report()
