"""Immutable results for sequential stored reads and active-preset comparisons."""
from dataclasses import dataclass
from typing import Literal

from .blocks import BlockState, catalog, definitions, model_named, parameters
from .models import LiveState, StoredPreset


@dataclass(frozen=True)
class BankSlot:
    index: int
    status: Literal["read", "unread", "stale"]
    snapshot: StoredPreset | None


@dataclass(frozen=True)
class PresetBank:
    """Individual observations from one session, not an atomic bank snapshot."""
    session_id: str
    slots: tuple[BankSlot, ...]
    status: Literal["complete", "partial"]
    reason: str = ""


@dataclass(frozen=True)
class ByteDifference:
    offset: int
    live_raw: int
    stored_raw: int
    live_label: str | None
    stored_label: str | None


@dataclass(frozen=True)
class PresetComparison:
    session_id: str
    status: Literal["complete", "stale", "failed"]
    live: LiveState | None
    stored: StoredPreset | None
    differences: tuple[ByteDifference, ...] | None
    reason: str = ""


@dataclass(frozen=True)
class ComparisonField:
    block: BlockState | None
    parameter: dict | None

    @property
    def label(self):
        if self.block is None:
            return self.parameter["name"]
        name = self.block.model_name or f"ID {self.block.model_id}"
        prefix = f"{self.block.block.upper()} · {name}"
        return f"{prefix} · {self.parameter['name']}" if self.parameter else prefix


def comparison_fields(snapshot):
    """Resolve one side of a comparison in its own model context."""
    fields = {}
    for key, block in snapshot.blocks.items():
        fields[catalog()[key]["offset"]] = ComparisonField(block, None)
        if block.model_name:
            for field in parameters(model_named(key, block.model_name)).values():
                if field["offset_status"] in ("VERIFIED", "SHARED_SCHEMA"):
                    fields[field["offset"]] = ComparisonField(block, field)
    patch = parameters(definitions()["patch"])["patch.level"]
    fields[patch["offset"]] = ComparisonField(None, patch)
    return fields


def _labels(snapshot):
    return {offset: field.label for offset, field in comparison_fields(snapshot).items()}


def compare_bytes(live, stored):
    """Describe both sides independently, retaining unmapped byte differences."""
    live_labels, stored_labels = _labels(live), _labels(stored)
    return tuple(ByteDifference(i, a, b, live_labels.get(i), stored_labels.get(i))
                 for i, (a, b) in enumerate(zip(live.payload, stored.payload)) if a != b)
