"""Stored-to-live presentation for validated preset differences. No Qt or I/O."""
from decimal import Decimal
import re

from .preset_reads import comparison_fields


def patch_level_text(raw):
    if type(raw) is not int or not 0 <= raw <= 100:
        raise ValueError("Invalid Patch Level")
    hundredths = (raw - 50) * 24
    tenths = (abs(hundredths) + 5) // 10
    sign = "-" if hundredths < 0 else "+"
    return f"{sign}{tenths // 10}.{tenths % 10} dB"


def patch_level_raw(text):
    """Round on the nominal grid, keeping exact halfway values toward zero."""
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", text):
        raise ValueError("Invalid dB value")
    db = Decimal(text)
    if not -12 <= db <= 12:
        raise ValueError("Outside Patch Level range")
    numerator, denominator = db.as_integer_ratio()
    steps, remainder = divmod(abs(numerator) * 100, denominator * 24)
    steps += remainder > denominator * 12
    return 50 - steps if numerator < 0 else 50 + steps


def _patch(raw):
    return patch_level_text(raw) if 0 <= raw <= 100 else f"raw {raw}"


def patch_change(before, after):
    return f"Patch Level: {_patch(before)} → {_patch(after)}"


def _model(block):
    return block.model_name or f"Unknown model (ID {block.model_id})"


def _value(field, raw):
    if field["type"] in ("enum", "boolean"):
        return field.get("choices", {}).get(str(raw), f"raw {raw}")
    return str(raw)


def format_changes(stored, live, differences):
    """Format SaveDifference or ByteDifference records without changing their scope."""
    before, after = comparison_fields(stored), comparison_fields(live)
    groups = {}
    for change in differences:
        offset = change.offset
        old, new = before.get(offset), after.get(offset)
        a, b = change.stored_raw, change.live_raw
        if old is None or new is None:
            left = f"{old.label} {a}" if old else str(a)
            right = f"{new.label} {b}" if new else str(b)
            groups.setdefault("Other changes", []).append(f"Offset {offset}: {left} → {right}")
            continue
        if old.block is None:
            groups.setdefault("Preset", []).append(patch_change(a, b))
            continue
        source, target = old.block, new.block
        title = source.block.upper() + " · " + _model(source)
        if source.model_id != target.model_id:
            title += " → " + _model(target)
        lines = groups.setdefault(title, [])
        if old.parameter is None:
            if source.enabled != target.enabled:
                lines.append("Enabled → Bypassed" if source.enabled else "Bypassed → Enabled")
            continue
        first, last = old.parameter, new.parameter
        left, right = _value(first, a), _value(last, b)
        if first["name"] == last["name"] and first["type"] == last["type"]:
            lines.append(f"{first['name']}: {left} → {right}")
        else:
            lines.append(f"{first['name']}: {left} → {last['name']}: {right}")
    return "\n\n".join("\n".join([title, *lines]) for title, lines in groups.items())
