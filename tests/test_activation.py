"""Check approved domains, permissions and production readback."""
from collections import Counter
import pytest
import json
from pathlib import Path

from nux.blocks import catalog, definitions, model_named, parameters
@pytest.mark.parametrize("block,model,key,maximum", [
    ("efx", "Touch Wah", "efx.type", 3),
    ("mod", "S.C.F.", "mod.mode", 2),
])
def test_complete_enum_production_domain(block, model, key, maximum):
    from nux.blocks import validate_value
    from nux.cli import parser
    p = parameters(model_named(block, model))[key]
    assert p["write_status"] == "verified" and p["tested_values"] == [0, 1]
    for raw in range(maximum + 1):
        assert parser().parse_args(["set", key, str(raw)]).parameter == key
        validate_value(p, raw)
    for raw in (-1, maximum + 1, 42):
        with pytest.raises(ValueError):
            validate_value(p, raw)


def test_current_pair_coverage():
    counts = Counter()
    for block in catalog().values():
        for model in block["models"]:
            if model["name"] is None:
                continue
            fields = list(parameters(model).values())
            assert fields and all(p["write_key"] for p in fields)
            partial = sum(p["write_status"] == "partial enum" for p in fields)
            counts["full models"] += not partial
            counts["full pairs"] += len(fields) - partial
            counts["partial pairs"] += partial
    assert counts == {"full models": 98, "full pairs": 340, "partial pairs": 0}


def test_promoted_contexts_through_production_device():
    from nux.demo import DemoTransport
    from nux.device import Device, WriteTrial

    midi = DemoTransport()
    device = Device(midi)
    reviewed = Counter()
    for block in catalog().values():
        for model in block["models"]:
            for key, p in parameters(model).items():
                if not p.get("representative_mapping"):
                    continue
                midi.payload[block["offset"]] = model["id_candidate"]
                previous = midi.payload[p["offset"]]
                if p["type"] == "numeric":
                    value = 83 if previous != 83 else 82
                else:
                    value = int(previous != 1)
                trial = WriteTrial()
                device.write_parameter(key, value, trial)
                assert trial.result == "confirmed" and trial.outgoing == bytes((176, p["cc"], value))
                assert trial.observed == [value] and trial.final.index == trial.initial.index
                changed = [i for i, pair in enumerate(zip(trial.initial.payload, trial.final.payload))
                           if pair[0] != pair[1]]
                assert changed == [p["offset"]]
                reviewed[p["client_write_status"]] += 1
                for code in p.get("unlabelled_codes", []):
                    rejected = WriteTrial()
                    with pytest.raises(ValueError):
                        device.write_parameter(key, code, rejected)
                    assert not rejected.outgoing
    assert reviewed == {"VERIFIED": 47, "SHARED_SCHEMA": 27}


def test_numeric_compatibility_uses_only_valid_metadata(monkeypatch):
    from nux import blocks
    field = dict(type="numeric", input_range=[20, 50], write_key="amp.example", offset=32)
    monkeypatch.setattr(blocks, "parameters", lambda model: {"amp.example": field})
    payload = bytearray(128)
    for fallback, expected in [(None, None), (55, None), (35, 35)]:
        field["compatibility_fallback"] = fallback
        assert list(blocks.incompatible_parameters({}, payload)) == [("amp.example", 32, 0, expected)]
    payload[32] = 20
    assert not list(blocks.incompatible_parameters({}, payload))
