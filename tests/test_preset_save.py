"""Offline active-slot Save contract with detached synthetic session observations."""
from dataclasses import replace

import pytest

from nux.demo import DemoTransport
from nux.models import LiveState, StoredPreset
from nux.preset_reads import BankSlot, PresetBank, PresetComparison, compare_bytes
from nux.preset_save import (
    SaveBaseline, SaveContext, SaveDifference, SaveIntent, model_save_outcome, plan_save, recheck_save,
)


@pytest.fixture(autouse=True)
def no_device_commands(monkeypatch):
    packets = []

    def unexpected(self, packet):
        packets.append(packet)
        pytest.fail("Offline Save contract sent a device command")

    monkeypatch.setattr(DemoTransport, "send", unexpected)
    yield
    assert packets == []


def evidence(live_raw=9, stored_raw=3, slot=7):
    context = SaveContext("session-A", 12, slot - 1)
    intent = SaveIntent(slot, context, "save_current_live_to_active_slot")
    slots = tuple(BankSlot(i, "read", StoredPreset(i, bytes(127) + bytes([stored_raw]))) for i in range(7))
    bank = PresetBank(context.session_id, slots, "complete")
    live = LiveState(slot - 1, bytes(127) + bytes([live_raw]))
    stored = slots[slot - 1].snapshot
    comparison = PresetComparison(context.session_id, "complete", live, stored, compare_bytes(live, stored))
    return intent, SaveBaseline(context, comparison, context, bank), context


@pytest.mark.parametrize("slot", [1, 7])
def test_active_slot_only_and_exact_raw_diff(slot):
    intent, baseline, context = evidence(slot=slot)
    plan = plan_save(intent, baseline, context)
    assert plan.status == "planned" and plan.intent == intent and plan.live == baseline.comparison.live
    assert plan.stored.index == slot - 1 and plan.differences == (SaveDifference(127, 9, 3),)
    recheck_save(plan, baseline, context)


def test_no_changes_and_separate_intent():
    intent, baseline, context = evidence(3)
    plan = plan_save(intent, baseline, context)
    assert plan.status == "no_changes" and plan.differences == ()
    with pytest.raises(ValueError):
        model_save_outcome(plan, sent=True)
    with pytest.raises(ValueError):
        replace(intent, action="select_model")
    for value in (True, 0, 8):
        with pytest.raises(ValueError):
            replace(intent, target_slot=value)
    with pytest.raises(ValueError):
        plan_save(replace(intent, target_slot=1), baseline, context)
    with pytest.raises(ValueError):
        plan_save(intent, baseline.comparison.live, context)
    with pytest.raises(ValueError):
        plan_save(intent, baseline.bank, context)


@pytest.mark.parametrize("fault", [
    "lost", "reconnected", "version", "active", "old bank version", "old comparison version",
    "partial bank", "stale bank slot", "missing target", "foreign bank", "foreign comparison",
    "partial comparison", "wrong live index", "wrong stored index", "missing live", "mismatched stored",
    "truncated", "non-midi byte", "invented diff",
])
def test_rejected_context_or_evidence(fault):
    intent, base, current = evidence()
    bank, comp = base.bank, base.comparison
    old = replace(current, revision=1)
    if fault == "lost":
        current = None
    elif fault == "reconnected":
        current = replace(current, session_id="session-B")
    elif fault == "version":
        current = old
    elif fault == "active":
        current = replace(current, active_index=1)
    elif fault == "old bank version":
        base = replace(base, bank_context=old)
    elif fault == "old comparison version":
        base = replace(base, comparison_context=old)
    elif fault == "partial bank":
        bank = replace(bank, status="partial")
    elif fault == "stale bank slot":
        bank = replace(bank, slots=(replace(bank.slots[0], status="stale"), *bank.slots[1:]))
    elif fault == "missing target":
        bank = replace(bank, slots=(*bank.slots[:-1], replace(bank.slots[-1], snapshot=None)))
    elif fault == "foreign bank":
        bank = replace(bank, session_id="other")
    elif fault == "foreign comparison":
        comp = replace(comp, session_id="other")
    elif fault == "partial comparison":
        comp = replace(comp, status="stale")
    elif fault == "wrong live index":
        comp = replace(comp, live=replace(comp.live, index=0))
    elif fault == "wrong stored index":
        comp = replace(comp, stored=replace(comp.stored, index=0))
    elif fault == "missing live":
        comp = replace(comp, live=None)
    elif fault == "mismatched stored":
        comp = replace(comp, stored=StoredPreset(6, bytes(128)))
    elif fault in ("truncated", "non-midi byte"):
        # Exercise boundary validation even for a corrupted in-memory object.
        object.__setattr__(comp.live, "payload", b"" if fault == "truncated" else bytes([128]) * 128)
    else:
        comp = replace(comp, differences=())
    with pytest.raises(ValueError):
        plan_save(intent, replace(base, bank=bank, comparison=comp), current)


@pytest.mark.parametrize("new_values", [(10, 3), (9, 4), (10, 4)])
def test_fresh_recheck_detects_either_payload_change(new_values):
    intent, base, context = evidence()
    plan = plan_save(intent, base, context)
    _, fresh, _ = evidence(*new_values)
    with pytest.raises(ValueError, match="payload changed"):
        recheck_save(plan, fresh, context)


def test_synthetic_outcomes_require_addressed_stored_readback_and_completion():
    intent, base, context = evidence()
    plan = plan_save(intent, base, context)
    exact = StoredPreset(6, plan.live.payload)
    assert model_save_outcome(plan, sent=False, error="stale guard").status == "failed_before_send"
    options = dict(sent=True, completion_verified=True, context=context, readback=exact)
    assert model_save_outcome(plan, **options).status == "confirmed"
    for change in [dict(error="timeout"), dict(completion_verified=False), dict(context=None),
                   dict(context=replace(context, revision=13)), dict(readback=None),
                   dict(readback=replace(exact, index=5)), dict(readback=plan.stored), dict(readback=plan.live)]:
        result = model_save_outcome(plan, **(options | change))
        assert result.status == "partial_unknown" and result.reason
        observed = change.get("readback", exact)
        assert result.observed_stored == (observed if isinstance(observed, StoredPreset) else None)
    with pytest.raises(ValueError):
        model_save_outcome(plan, sent=False, readback=exact)
