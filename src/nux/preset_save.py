"""Offline contracts for an explicit active-slot Save. No transport or clock access."""
from dataclasses import dataclass
from typing import Literal

from .models import LiveState, StoredPreset
from .preset_reads import BankSlot, ByteDifference, PresetBank, PresetComparison


@dataclass(frozen=True)
class SaveContext:
    """Worker-owned generation, invalidated by session, slot or state changes."""
    session_id: str
    revision: int
    active_index: int

    def __post_init__(self):
        if not isinstance(self.session_id, str) or not self.session_id.strip():
            raise ValueError("Missing session identity")
        if type(self.revision) is not int or self.revision < 0:
            raise ValueError("Invalid Save context revision")
        if type(self.active_index) is not int or not 0 <= self.active_index <= 6:
            raise ValueError("Invalid active preset index")


@dataclass(frozen=True)
class SaveIntent:
    target_slot: int  # Operator-facing number, 1 through 7.
    context: SaveContext
    action: Literal["save_current_live_to_active_slot"]

    def __post_init__(self):
        if self.action != "save_current_live_to_active_slot":
            raise ValueError("An explicit active-slot Save intent is required")
        if type(self.target_slot) is not int or not 1 <= self.target_slot <= 7:
            raise ValueError("Expected a target slot from 1 through 7")


@dataclass(frozen=True)
class SaveBaseline:
    """Detached worker observations bound to their generation at acquisition."""
    comparison_context: SaveContext
    comparison: PresetComparison
    bank_context: SaveContext
    bank: PresetBank


@dataclass(frozen=True)
class SaveDifference:
    offset: int
    live_raw: int
    stored_raw: int


@dataclass(frozen=True)
class PresetSavePlan:
    intent: SaveIntent
    live: LiveState
    stored: StoredPreset
    differences: tuple[SaveDifference, ...]
    bank: PresetBank  # The same worker observations used for the local pre-Save backup.

    @property
    def status(self):
        return "planned" if self.differences else "no_changes"


def _valid_snapshot(state, cls, index):
    return (isinstance(state, cls) and type(state.index) is int and state.index == index
            and isinstance(state.payload, bytes) and len(state.payload) == 128
            and max(state.payload) <= 127)


def plan_save(intent: SaveIntent, baseline: SaveBaseline, current: SaveContext | None):
    """Validate an explicit intent against captured evidence and the current guard."""
    if not isinstance(intent, SaveIntent) or not isinstance(baseline, SaveBaseline):
        raise ValueError("Expected a Save intent and a session baseline")
    if (not isinstance(current, SaveContext) or current != intent.context
            or current != baseline.comparison_context or current != baseline.bank_context):
        raise ValueError("Save context is stale or the session has ended")
    index = intent.target_slot - 1
    if current.active_index != index:
        raise ValueError("Target must be the current active slot")
    bank, comparison = baseline.bank, baseline.comparison
    if (not isinstance(bank, PresetBank) or bank.session_id != current.session_id
            or bank.status != "complete" or len(bank.slots) != 7):
        raise ValueError("Expected a complete stored bank from this session")
    stored = None
    for i, slot in enumerate(bank.slots):
        if (not isinstance(slot, BankSlot) or type(slot.index) is not int or slot.index != i or slot.status != "read"
                or not _valid_snapshot(slot.snapshot, StoredPreset, i)):
            raise ValueError("Missing, invalid or stale stored slot")
        if i == index:
            stored = slot.snapshot
    if (not isinstance(comparison, PresetComparison) or comparison.session_id != current.session_id
            or comparison.status != "complete" or not _valid_snapshot(comparison.live, LiveState, index)
            or not _valid_snapshot(comparison.stored, StoredPreset, index)
            or comparison.stored != stored):
        raise ValueError("Active live/stored comparison is inconsistent with the bank")
    live = comparison.live
    changes = tuple(SaveDifference(i, a, b) for i, (a, b) in enumerate(zip(live.payload, stored.payload))
                    if a != b)
    if (not isinstance(comparison.differences, tuple)
            or not all(isinstance(d, ByteDifference) for d in comparison.differences) or
            tuple(SaveDifference(d.offset, d.live_raw, d.stored_raw) for d in comparison.differences) != changes):
        raise ValueError("Comparison differences disagree with the authoritative payloads")
    return PresetSavePlan(intent, live, stored, changes, bank)


def recheck_save(plan: PresetSavePlan, fresh: SaveBaseline, current: SaveContext | None):
    """Require a fresh independent observation matching both full preview payloads."""
    if plan_save(plan.intent, fresh, current) != plan:
        raise ValueError("Live or stored bank payload changed since Save was planned")


@dataclass(frozen=True)
class SaveOutcome:
    """Hypothetical result. Even a matching observation cannot resolve a timeout."""
    status: Literal["confirmed", "partial_unknown", "failed_before_send"]
    reason: str
    observed_stored: StoredPreset | None


def model_save_outcome(plan: PresetSavePlan, *, sent: bool, completion_verified: bool = False,
                       context: SaveContext | None = None, readback: StoredPreset | None = None,
                       error: str = ""):
    """Classify supplied evidence only. Completion evidence is synthetic in this phase."""
    if type(sent) is not bool or type(completion_verified) is not bool:
        raise ValueError("Attempt and completion flags must be boolean")
    if not sent:
        if readback is not None or completion_verified:
            raise ValueError("Post-send evidence without an attempt")
        return SaveOutcome("failed_before_send", error or "No attempt was sent", None)
    if plan.status == "no_changes":
        raise ValueError("A no-changes plan cannot have a send attempt")
    if not isinstance(readback, StoredPreset):
        readback = None
    if error:
        return SaveOutcome("partial_unknown", error, readback)
    if not completion_verified or context != plan.intent.context:
        return SaveOutcome("partial_unknown", "Completion or session context unconfirmed", readback)
    if (not _valid_snapshot(readback, StoredPreset, plan.live.index)
            or readback.payload != plan.live.payload):
        return SaveOutcome("partial_unknown", "Addressed stored readback missing or different", readback)
    return SaveOutcome("confirmed", "Completion and addressed stored payload confirmed", readback)
