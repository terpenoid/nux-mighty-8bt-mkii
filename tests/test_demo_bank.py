"""Independent slot expectations and round trips through the real Demo endpoint."""
from dataclasses import replace
import json
from pathlib import Path
import runpy
import subprocess
import sys

import pytest

from nux.blocks import catalog, model_named, parameters, validate_value
from nux.demo import DemoTransport
from nux.device import Device
from nux.models import LiveState

TOOL = Path(__file__).resolve().parents[1] / "tools/demo_bank.py"
generator = runpy.run_path(str(TOOL))
tones = generator["TONES"]
build = generator["build"]
# Slot name, Gate/EFX/AMP/IR/MOD/Delay/Reverb heads including bypass, Gain, Patch Level.
EXPECTED = (
    ("Crystal Clean", (65, 14, 1, 1, 66, 65, 1), 32, 73),
    ("Blues Drive", (65, 6, 2, 2, 74, 68, 4), 43, 71),
    ("Classic Rock", (1, 66, 10, 7, 70, 65, 3), 56, 69),
    ("Heavy Rhythm", (1, 5, 16, 13, 69, 66, 69), 71, 66),
    ("Metal Lead", (1, 12, 14, 11, 73, 2, 3), 78, 75),
    ("Ambient Space", (65, 71, 9, 18, 3, 3, 2), 27, 70),
    ("Bass Groove", (1, 15, 26, 25, 65, 69, 65), 38, 72),
)


def test_reproducible_resource(tmp_path):
    def run(*args):
        return subprocess.check_output([sys.executable, str(TOOL), *args], cwd=tmp_path)

    resource = generator["OUTPUT"].read_bytes()
    assert run("--emit") == run("--emit") == resource
    assert run("--check") == run()
    bank = json.loads(resource)
    assert build() == bank and len(bank) == len(set(bank)) == 7


def test_invalid_bank():
    with pytest.raises(ValueError, match="seven"):
        build(tones[:-1])
    with pytest.raises(ValueError, match="Duplicate"):
        build(tones[:-1] + tones[:1])
    for bad in (replace(tones[0], level=101), replace(tones[0], bypass=("unknown",)),
                replace(tones[0], blocks={})):
        with pytest.raises(ValueError):
            build((bad, *tones[1:]))


@pytest.mark.parametrize("index,key,name,changes", [
    (0, "amp", 63, {}), (0, "amp", "Unknown", {}), (0, "amp", "Jazz Clean", {"bright": 2}),
    (0, "amp", "Jazz Clean", {"gain": -1}), (0, "amp", "Jazz Clean", {"gain": True}),
    (0, "ir", "DR112", {}), (0, "delay", "Analog", {"extra": 0}),
    (4, "mod", "U-Vibe", {"mode_31": 2}),
])
def test_invalid_controls(index, key, name, changes):
    tone = tones[index]
    blocks = dict(tone.blocks)
    blocks[key] = name, blocks[key][1] | changes
    with pytest.raises(ValueError):
        build((*tones[:index], replace(tone, blocks=blocks), *tones[index+1:]))


def test_all_live_and_stored_slots():
    device = Device(DemoTransport())
    assert device.live().index == 0
    bank = device.stored_bank()
    assert len(bank) == 7
    for i, (name, heads, gain, level) in enumerate(EXPECTED):
        device.select(i)
        state = device.live()
        assert isinstance(state, LiveState) and state.index == bank[i].index == i
        raw = state.payload
        assert raw == bank[i].payload and len(raw) == 128 and max(raw) <= 127
        assert tones[i].name == name and state.gain == gain and raw[84] == level
        assert tuple(raw[j] for j in (5, 2, 3, 9, 6, 7, 8)) == heads
        used = {84}
        for key, block in state.blocks.items():
            used.add(catalog()[key]["offset"])
            assert block.enabled == (key not in tones[i].bypass)
            model, controls = tones[i].blocks[key]
            assert block.model_name == model
            for field, spec in parameters(model_named(key, model)).items():
                assert spec["write_key"]
                offset = spec["offset"]
                assert offset not in used
                used.add(offset)
                validate_value(spec, raw[offset])
                assert raw[offset] == controls[field.split(".")[1]]
        assert 127 not in used and all(raw[j] == 0 for j in range(128) if j not in used)
