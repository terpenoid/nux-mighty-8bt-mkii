"""Offline desktop policy integration through the real worker and demo transport."""

import pytest

pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialogButtonBox, QLabel, QPlainTextEdit

from nux import gui_policy, protocol
from nux.gui_policy import OPTIONS
from nux.profile import MemoryScope, ProfileStore, SETTINGS
from test_desktop import editor, qt_app, settings, until


SLOT = MemoryScope("per_preset", preset_index=0)
IR = {"ir.level": 31, "ir.low_cut": 15, "ir.high_cut": 90}
Button = QDialogButtonBox.StandardButton


def dialog(w):
    until(lambda: w.policy.dialog is not None)
    return w.policy.dialog


def click(d, button):
    d.findChild(QDialogButtonBox).button(button).click()


def text(d):
    return d.findChild(QPlainTextEdit).toPlainText()


def select(w, block="amp", name="Hiwire"):
    w.policy.store.update_settings(interaction_mode="interactive")
    combo = w.strips[block].models
    combo.setCurrentText(name)
    combo.activated.emit(combo.currentIndex())
    return dialog(w)


def menu(w, command, block="amp"):
    action = next(a for a in w.strips[block].menu.actions() if a.text() == gui_policy.ACTIONS[command])
    action.trigger()


def test_settings_persist_without_planning_or_midi(editor, monkeypatch):
    w, midi = editor
    def unexpected(*args, **kwargs):
        pytest.fail("Settings accessed transition or MIDI")
    monkeypatch.setattr(gui_policy, "plan_switch", unexpected)
    monkeypatch.setattr(w.worker, "request_plan_baseline", unexpected)
    monkeypatch.setattr(w.worker, "submit_plan", unexpected)
    midi.sent.clear()
    for idx in range(3):
        w.policy.settings_action.trigger()
        d = dialog(w)
        expected = {}
        for key in OPTIONS:
            combo = d.findChild(QComboBox, key)
            if idx == 0:
                assert combo.currentData() == SETTINGS[key][0]
            choice = idx % combo.count()
            combo.setCurrentIndex(choice)
            expected[key] = SETTINGS[key][choice]
        auto = d.findChild(QCheckBox, "automatic_ir_change")
        auto.setChecked(idx != 0)
        click(d, Button.Save)
        assert ProfileStore("default", demo=True).get_settings() == expected | {"automatic_ir_change": idx != 0, "amp_ir": "remember_amp_ir_pairing"}
    assert not midi.sent
    assert list(w.strips) == ["gate", "efx", "amp", "ir", "mod", "delay", "reverb"]


def test_preview_cancel_and_empty_plan(editor, monkeypatch):
    w, midi = editor
    monkeypatch.setattr(w.worker, "submit_plan", lambda *_: pytest.fail("Unexpected execution"))
    store = w.policy.store
    assert not store.path.exists()
    d = select(w)
    assert not midi.writes()
    assert "no default" in text(d) and "raw" in text(d)
    assert "IR Level" in text(d) and "AMP Master" in text(d)
    assert any("Volume may jump" in label.text() for label in d.findChildren(QLabel))
    click(d, Button.Cancel)
    assert not w.pending and w.strips["amp"].models.currentText() == "Jazz Clean"
    assert store.get_memory(SLOT, "amp", 1) is None
    d = select(w, name="Jazz Clean")
    assert "No device changes" in text(d)
    assert not d.findChild(QDialogButtonBox).button(Button.Apply).isEnabled()
    click(d, Button.Cancel)
    menu(w, "reset")
    d = dialog(w)
    assert "no default" in text(d) and not d.findChild(QDialogButtonBox).button(Button.Apply).isEnabled()
    click(d, Button.Cancel)
    assert not midi.writes() and store.get_memory(SLOT, "amp", 1) is None


def test_apply_exact_plan_readback_and_pair_memory(editor, monkeypatch):
    w, midi = editor
    store = w.policy.store
    store.update_settings(automatic_ir_change=True)
    store.save_pair(SLOT, 6, 20, IR)
    store.save_memory(SLOT, "amp", 6, {"amp.master": 26})
    submitted = []
    original = w.worker.submit_plan
    def submit(plan):
        submitted.append(plan)
        return original(plan)
    monkeypatch.setattr(w.worker, "submit_plan", submit)
    d = select(w)
    preview = text(d)
    assert "remembered pair" in preview and "model memory" in preview and not midi.writes()
    click(d, Button.Apply)
    assert w.pending and not w.strips["amp"].isEnabled()
    until(lambda: not w.pending and w.confirmed.blocks["amp"].model_id == 6)
    assert len(submitted) == 1
    assert [p[1:] for p in midi.writes()] == [bytes(x) for x in (
        (3, 6), (24, 26), (9, 20), (68, 31), (69, 15), (70, 90))]
    assert store.get_memory(SLOT, "amp", 1)["amp.master"] == 80
    assert store.get_memory(SLOT, "amp", 6)["amp.master"] == 26
    assert store.get_pair(SLOT, 1)["ir_id"] == 1
    assert store.get_pair(SLOT, 6) == {"ir_id": 20, "values": IR}
    assert w.strips["ir"].controls["Level"][1].value() == 31
    w.policy.report_action.trigger()
    assert "AMP · amp.master: raw 26" in text(dialog(w))


def test_stale_apply_never_saves_or_rebuilds(editor, monkeypatch):
    w, midi = editor
    d = select(w)
    monkeypatch.setattr(gui_policy, "plan_switch", lambda *a, **k: pytest.fail("Unexpected replan"))
    midi.payload[28] = 29
    click(d, Button.Apply)
    until(lambda: not w.pending)
    report = text(dialog(w))
    assert "Rejected stale context" in report and "differs" in report and "uncertain" in report
    assert not midi.writes() and w.policy.store.get_memory(SLOT, "amp", 1) is None
    assert w.uncertain and not w.strips["amp"].isEnabled()


def test_partial_preserves_target_memory_and_requires_read(editor, monkeypatch):
    w, midi = editor
    store = w.policy.store
    saved = {"amp.master": 26, "amp.treble": 24}
    store.save_memory(SLOT, "amp", 6, saved)
    send = midi.send
    def drop_master(packet):
        if packet[:2] == bytes((176, 24)):
            midi.sent.append(packet)
        else:
            send(packet)
    monkeypatch.setattr(midi, "send", drop_master)
    d = select(w)
    click(d, Button.Apply)
    until(lambda: not w.pending)
    d = dialog(w)
    report = text(d)
    for part in ("Partial", "Confirmed by live readback", "Hiwire", "Unconfirmed attempt",
                 "amp.master", "Not executed", "amp.treble", "uncertain"):
        assert part in report
    assert store.get_memory(SLOT, "amp", 6) == saved
    assert store.get_memory(SLOT, "amp", 1)["amp.master"] == 80
    assert w.uncertain and not w.strips["amp"].isEnabled()
    writes = midi.writes()
    refresh = next(b for b in d.findChild(QDialogButtonBox).buttons() if "Refresh" in b.text())
    refresh.click()
    until(lambda: not w.pending and not w.uncertain and w.confirmed.blocks["amp"].model_id == 6)
    assert w.strips["amp"].isEnabled() and midi.writes() == writes


def test_four_block_actions_are_scoped(editor):
    w, midi = editor
    store = w.policy.store
    store.save_memory(SLOT, "amp", 1, {"amp.master": 64})
    store.save_pair(SLOT, 1, 20, IR)
    other = MemoryScope("per_preset", preset_index=6)
    store.save_memory(other, "amp", 1, {"amp.master": 71})
    midi.payload[28] = 18
    menu(w, "set_default")
    until(lambda: not w.pending)
    defaults = store.get_user_defaults("amp", 1)
    assert defaults["amp.master"] == {"raw": 18, "origin": "user"} and not midi.writes()
    menu(w, "forget")
    assert store.get_memory(SLOT, "amp", 1) is None
    assert store.get_memory(other, "amp", 1) == {"amp.master": 71}
    assert store.get_user_defaults("amp", 1) == defaults
    assert store.get_pair(SLOT, 1)["ir_id"] == 20
    midi.payload[28] = 42
    menu(w, "reset")
    d = dialog(w)
    assert "raw 42 → raw 18" in text(d) and "user default" in text(d) and not midi.writes()
    click(d, Button.Apply)
    until(lambda: not w.pending)
    assert midi.writes() == [bytes((176, 24, 18))]
    menu(w, "restore")
    assert store.get_memory(SLOT, "amp", 1)["amp.master"] == 18
    assert store.get_user_defaults("amp", 1) is None and store.get_pair(SLOT, 1)["ir_id"] == 20
    assert len(midi.writes()) == 1


def test_passive_updates_and_reconnect_do_not_plan(editor, monkeypatch):
    w, midi = editor
    def forbidden(*args, **kwargs):
        pytest.fail("Passive update triggered a plan")
    monkeypatch.setattr(gui_policy, "plan_switch", forbidden)
    monkeypatch.setattr(type(w.worker), "submit_plan", forbidden)
    monkeypatch.setattr(type(w.worker), "request_plan_baseline", forbidden)
    midi.payload[28] = 43
    midi.queue.append(bytes((176, 24, 43)))
    until(lambda: w.confirmed.payload[28] == 43)
    w.worker.last_read = 0
    until(lambda: w.worker.last_read > 0)
    w.slots[6].click()
    until(lambda: not w.pending and w.confirmed.index == 6)
    w.connection_click()
    until(lambda: w.worker is None)
    w.connection_click()
    until(lambda: w.strips["amp"].isEnabled())
    assert midi.writes() == [protocol.program_change(6)] and not w.policy.store.path.exists()


def test_disconnect_after_head_keeps_readbacks_visible(editor, monkeypatch):
    w, midi = editor
    store = w.policy.store
    store.save_memory(SLOT, "amp", 6, {"amp.master": 26})
    send = midi.send
    def disconnect_on_master(packet):
        send(packet)
        if packet == bytes((176, 24, 26)):
            midi.lost = True
    monkeypatch.setattr(midi, "send", disconnect_on_master)
    click(select(w), Button.Apply)
    until(lambda: w.worker is None)
    assert store.get_memory(SLOT, "amp", 1)["amp.master"] == 80
    assert store.get_memory(SLOT, "amp", 6) == {"amp.master": 26}
    assert "Unconfirmed attempt" in text(dialog(w)) and "uncertain" in w.policy.last_report
    assert "stale" in w.status.text() and not w.strips["amp"].isEnabled()
    assert len(midi.writes()) == 2


def test_reset_partial_defaults_preserves_ir_and_bypass(editor):
    w, midi = editor
    store = w.policy.store
    store.save_user_defaults("amp", 1, {"amp.master": 17})
    store.update_settings(automatic_ir_change=True, bypass_policy="bypass")
    store.save_pair(SLOT, 1, 20, IR)
    menu(w, "reset")
    d = dialog(w)
    assert "no default" in text(d) and "user default" in text(d)
    click(d, Button.Apply)
    until(lambda: not w.pending)
    assert midi.writes() == [bytes((176, 24, 17))]
    assert not w.confirmed.payload[3] & 64 and w.confirmed.blocks["ir"].model_id == 1


@pytest.mark.parametrize("mode", ["global_per_model", "current_session_only"])
def test_gui_uses_selected_memory_scope(editor, mode):
    w, midi = editor
    scope = (MemoryScope(mode, session_id=w.worker.session_id) if mode == "current_session_only"
             else MemoryScope(mode))
    store = w.policy.store
    store.update_settings(model_memory=mode)
    store.save_memory(SLOT, "amp", 6, {"amp.master": 65})
    store.save_memory(scope, "amp", 6, {"amp.master": 27})
    click(select(w), Button.Apply)
    until(lambda: not w.pending)
    assert midi.payload[28] == 27
    assert store.get_memory(SLOT, "amp", 1) is None
    assert store.get_memory(SLOT, "amp", 6) == {"amp.master": 65}
    assert store.get_memory(scope, "amp", 1)["amp.master"] == 80


def test_late_rejection_after_initial_read_does_not_save_memory(editor, monkeypatch):
    w, midi = editor
    d = select(w)
    original = midi.send
    reads = 0
    def changed(packet):
        nonlocal reads
        if packet == protocol.LIVE_REQUEST:
            reads += 1
            if reads == 2:
                midi.payload[28] = 21
        original(packet)
    monkeypatch.setattr(midi, "send", changed)
    click(d, Button.Apply)
    until(lambda: not w.pending)
    assert "Rejected stale context" in text(dialog(w))
    assert not midi.writes() and w.policy.store.get_memory(SLOT, "amp", 1) is None


def test_direct_widget_activation_submits_once(editor, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    w, midi = editor
    submitted = []
    submit = w.worker.submit_plan

    def record(plan):
        submitted.append(plan)
        return submit(plan)

    monkeypatch.setattr(w.worker, "submit_plan", record)
    monkeypatch.setattr(w.policy, "_review", lambda *_: pytest.fail("Unexpected preview"))
    combo = w.strips["amp"].models
    combo.showPopup()
    view = combo.view()
    index = view.model().index(combo.findText("Hiwire"), 0)
    view.scrollTo(index)
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.visualRect(index).center())
    until(lambda: not w.pending and w.confirmed.blocks["amp"].model_name == "Hiwire")
    assert len(submitted) == 1 and midi.writes() == [bytes((176, 3, 6))]
    assert "Completed" in w.policy.last_report and not w.policy.dialog


def test_interactive_cabinet_choices_are_temporary(editor):
    w, midi = editor
    store = w.policy.store
    store.update_settings(interaction_mode="interactive", automatic_ir_change=True)
    store.save_pair(SLOT, 6, 20, IR)
    adjusted = IR | {"ir.level": 24}
    store.save_user_defaults("ir", 20, {"ir.level": 24})
    saved = store.get_settings()
    d = select(w)
    choices = d.findChild(QComboBox, "cabinet_options")
    summary = d.findChild(QLabel, "summary")
    assert choices.count() == 3 and choices.currentIndex() == 1
    assert "Remembered pairing" in summary.text() and "ir.level" not in summary.text()
    details = d.findChild(QPlainTextEdit)
    assert not details.isVisible() and "ir.level" in details.toPlainText()
    d.findChild(QCheckBox).click()
    assert details.isVisible()
    choices.setCurrentIndex(0)
    assert "Remembered pairing" not in summary.text()
    click(d, Button.Cancel)
    assert not midi.writes() and w.strips["amp"].models.currentText() == "Jazz Clean"
    assert store.get_settings() == saved
    d = select(w)
    d.findChild(QComboBox, "cabinet_options").setCurrentIndex(2)
    assert "Your defaults" in d.findChild(QLabel, "summary").text()
    click(d, Button.Apply)
    until(lambda: not w.pending)
    assert store.get_pair(SLOT, 6) == {"ir_id": 20, "values": adjusted}
    assert store.get_settings() == saved


@pytest.mark.parametrize("policy", ["remember_amp_ir_pairing", "load_recommended_ir"])
def test_permission_off_blocks_even_available_ir_sources(editor, monkeypatch, policy):
    w, midi = editor
    store = w.policy.store
    store.update_settings(amp_ir=policy, automatic_ir_change=False)
    store.save_pair(SLOT, 6, 20, IR)
    monkeypatch.setattr(gui_policy, "_recommendations", lambda: [
        dict(status="accepted", source="test fixture", amp_id=6, ir_id=20, values=IR)])
    w.policy.settings()
    d = dialog(w)
    sources = d.findChild(QComboBox, "amp_ir")
    assert sources.count() == 2 and sources.currentData() == policy and not sources.isEnabled()
    click(d, Button.Cancel)
    d = select(w)
    assert not d.findChild(QComboBox, "cabinet_options").isVisible()
    click(d, Button.Apply)
    until(lambda: not w.pending)
    assert midi.writes() == [bytes((176, 3, 6))] and w.confirmed.blocks["ir"].model_id == 1


def test_legacy_keep_profile_preserves_effective_permission(editor):
    import json

    w, midi = editor
    store = w.policy.store
    store.update_settings(amp_ir="keep_current_ir", automatic_ir_change=True)
    data = json.loads(store.path.read_bytes())
    del data["settings"]["interaction_mode"]
    store.path.write_text(json.dumps(data))
    original = store.path.read_bytes()
    assert store.get_settings()["interaction_mode"] == "direct" and store.path.read_bytes() == original
    w.policy.settings()
    d = dialog(w)
    checked = d.findChild(QCheckBox, "automatic_ir_change")
    sources = d.findChild(QComboBox, "amp_ir")
    assert not checked.isChecked() and not sources.isEnabled() and sources.count() == 1
    d.findChild(QComboBox, "interaction_mode").setCurrentIndex(1)
    click(d, Button.Save)
    assert store.get_settings()["amp_ir"] == "keep_current_ir" and store.get_settings()["automatic_ir_change"]
    w.policy.settings()
    d = dialog(w)
    d.findChild(QCheckBox, "automatic_ir_change").click()
    click(d, Button.Save)
    assert store.get_settings()["amp_ir"] == "remember_amp_ir_pairing" and not midi.writes()


@pytest.mark.parametrize("failure", ["stale", "partial"])
def test_direct_failure_is_reported_without_retry(editor, monkeypatch, failure):
    w, midi = editor
    w.policy.store.save_memory(SLOT, "amp", 6, {"amp.master": 26})
    submit = w.worker.submit_plan
    send = midi.send
    calls = []

    def intercept(plan):
        calls.append(plan)
        if failure == "stale":
            midi.payload[28] = 21
        return submit(plan)

    def lose_confirmation(packet):
        if packet == bytes((176, 24, 26)):
            midi.sent.append(packet)
        else:
            send(packet)

    monkeypatch.setattr(w.worker, "submit_plan", intercept)
    monkeypatch.setattr(midi, "send", lose_confirmation)
    combo = w.strips["amp"].models
    combo.setCurrentText("Hiwire")
    combo.activated.emit(combo.currentIndex())
    d = dialog(w)
    assert d.windowTitle() == "Transition result" and len(calls) == 1 and w.uncertain
    if failure == "stale":
        assert "Rejected stale context" in text(d) and not midi.writes()
    else:
        assert "Unconfirmed attempt" in text(d)
        assert midi.writes() == [bytes((176, 3, 6)), bytes((176, 24, 26))]


@pytest.mark.parametrize("keep", [True, False])
def test_interactive_accepted_cabinet_or_no_selection(editor, monkeypatch, keep):
    w, midi = editor
    store = w.policy.store
    store.update_settings(automatic_ir_change=True, amp_ir="load_recommended_ir")
    store.save_pair(SLOT, 6, 1, IR)
    monkeypatch.setattr(gui_policy, "_recommendations", lambda: [
        dict(status="accepted", source="test fixture", amp_id=6, ir_id=20, values=IR)])
    d = select(w)
    options = d.findChild(QComboBox, "cabinet_options")
    assert options.count() == 3 and "Accepted recommendation" in options.currentText()
    assert "test fixture" in text(d)
    if keep:
        options.setCurrentIndex(0)
    click(d, Button.Apply)
    until(lambda: not w.pending)
    if keep:
        assert midi.writes() == [bytes((176, 3, 6))]
    else:
        assert w.confirmed.blocks["ir"].model_id == 20
        assert store.get_pair(SLOT, 6)["values"] == IR
    assert store.get_settings()["amp_ir"] == "load_recommended_ir"
