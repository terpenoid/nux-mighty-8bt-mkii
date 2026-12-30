"""Presentation of changes to a synthetic snapshot."""
from nux.blocks import catalog, model_named
from nux.models import LiveState, StoredPreset
from nux.preset_preview import format_changes
from nux.preset_reads import compare_bytes


def preview(updates, initial=None):
    payload = bytearray(128)
    payload[0] = 100  # Sentinel for unlabelled data
    payload[3] = payload[7] = payload[32] = 1  # Jazz Clean, Analog, Bright
    payload[27], payload[28], payload[63], payload[84] = 40, 80, 40, 50
    for offset, value in (initial or {}).items():
        payload[offset] = value
    stored = StoredPreset(0, bytes(payload))
    for offset, value in updates.items():
        payload[offset] = value
    live = LiveState(0, bytes(payload))
    return format_changes(stored, live, compare_bytes(live, stored))


def test_group_by_block_and_patch():
    assert preview({27: 30}) == "AMP · Jazz Clean\nGain: 40 → 30"
    text = preview({27: 30, 28: 66, 63: 50, 84: 60})
    assert text.count("AMP · Jazz Clean") == 1
    assert "Gain: 40 → 30\nMaster: 80 → 66" in text
    assert "DELAY · Analog\nMix: 40 → 50" in text
    assert "Patch Level: +0.0 dB → +2.4 dB" in text and "Offset" not in text


def test_head_and_parameter_use_both_model_schemas():
    amp = catalog()["amp"]["offset"]
    hiwire = model_named("amp", "Hiwire")["id_candidate"]
    assert preview({amp: hiwire}) == "AMP · Jazz Clean → Hiwire"
    text = preview({amp: hiwire | 64, 32: 45})
    assert "AMP · Jazz Clean → Hiwire\nEnabled → Bypassed" in text
    assert "Bright: On → Presence: 45" in text
    assert "Presence: 45 → Bright: Off" in preview({amp: 1, 32: 0}, {amp: hiwire, 32: 45})
    assert "Bypassed → Enabled" in preview({amp: 1}, {amp: 65})


def test_named_choices_unknown_values_and_offsets():
    wah = {catalog()["efx"]["offset"]: model_named("efx", "Touch Wah")["id_candidate"], 20: 0}
    assert "Type: CRY → FULL" in preview({20: 2}, wah)
    assert "Type: CRY → raw 127" in preview({20: 127}, wah)
    text = preview({0: 42, 3: 63, 32: 33})
    assert "Unknown model (ID 63)" in text and "Offset 0: 100 → 42" in text
    assert "Offset 32: AMP · Jazz Clean · Bright 1 → 33" in text


def test_patch_level_calibration_and_input():
    from pathlib import Path
    from decimal import Decimal
    import pytest
    from nux.preset_preview import patch_level_raw, patch_level_text

    table = (Path(__file__).parent / "fixtures/patch-level.txt").read_text()
    values = [v for row in table.splitlines() for v in row.split()[1:]]
    assert len(values) == 101
    for raw, text in enumerate(values):
        assert patch_level_text(raw) == text + " dB"
        assert patch_level_raw(text) == raw
    for step in range(50):
        midpoint = Decimal("0.24") * step + Decimal("0.12")
        for sign in (-1, 1):
            for delta in ("-0.000001", "0", "0.000001"):
                value = (midpoint + Decimal(delta)) * sign
                assert patch_level_raw(str(value)) == 50 + sign * (step + (Decimal(delta) > 0))
    for bad in ("", "NaN", "inf", "-Infinity", "1_0", "12.001", "-12.01", "4 dB", "--2"):
        with pytest.raises(ValueError):
            patch_level_raw(bad)
    for bad in (True, -1, 101, 0.5):
        with pytest.raises(ValueError):
            patch_level_text(bad)
