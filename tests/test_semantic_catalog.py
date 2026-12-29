"""Offline regressions for the semantic catalog."""
import json
import runpy
from collections import Counter
from importlib.resources import files
from pathlib import Path

import pytest

from nux.blocks import catalog, parameters

tool = runpy.run_path(str(Path(__file__).resolve().parents[1] / "tools/semantic_catalog.py"))


@pytest.fixture
def data():
    return json.loads(files("nux").joinpath("semantic_catalog.json").read_text(),
                      object_pairs_hook=tool["unique_keys"])


def test_complete_versioned_catalog(data):
    tool["validate"](data)
    positions = {tuple(p["context"]): p for p in data["positions"]}
    expected = {}
    fallback = {}
    for block, definition in catalog().items():
        for model in definition["models"]:
            if model["name"] is None:
                continue
            for key, field in parameters(model).items():
                context = (block, model["id_candidate"], key)
                expected[context] = field
                position = positions[context]
                assert position["model"] == model["name"]
                for attribute in ("type", "input_range", "encoding", "choices", "cc", "offset"):
                    assert position[attribute] == field.get(attribute)
                if "compatibility_fallback" in field:
                    fallback[context] = field["compatibility_fallback"]
    assert len(positions) == len(data["positions"]) == len(expected) == 340
    assert positions.keys() == expected.keys()
    assert len({context[:2] for context in positions}) == 98
    assert fallback == {tuple(f["context"]): f["raw"] for f in data["fallbacks"]}
    assert len(fallback) == len(data["fallbacks"]) == 244
    assert Counter(expected[c]["type"] for c in fallback) == {"numeric": 237, "enum": 4, "boolean": 3}
    assert data["editor_defaults"]["status"] == "insufficient_evidence"
    assert data["editor_defaults"]["values"] == data["application_defaults"] == []


def test_overlapping_wire_values_and_context_keys(data):
    p = {tuple(p["context"]): p for p in data["positions"]}
    presence = p["amp", 6, "amp.presence"]
    bright = p["amp", 1, "amp.bright"]
    scf = p["mod", 8, "mod.mode"]
    uvibe = p["mod", 9, "mod.mode_31"]
    assert presence["offset"] == bright["offset"] == 32
    assert presence["representative"] != bright["representative"]
    assert scf["choices"]["1"] == "P.M."
    assert uvibe["choices"]["1"] == "Vibrato"
    conflicts = {(tuple(r["left"]), tuple(r["right"])) for r in data["incompatible"]}
    for left, right in [(presence, bright), (scf, uvibe)]:
        assert (tuple(left["context"]), tuple(right["context"])) in conflicts
    tone = p["amp", 4, "amp.tone"]
    assert (tone["model"], tone["cc"], tone["control"]) == ("Tweedy", 0x1C, "Tone")
    assert p["amp", 1, "amp.master"]["control"] == "Master"
    assert ("amp", 1, "level") not in p
    assert data["unmatched_relation"] == "unknown"


def test_ir_groups_share_raw_roles_only(data):
    positions = [p for p in data["positions"] if p["context"][0] == "ir"]
    assert len(positions) == 36 * 3
    for p in positions:
        key = p["context"][2]
        assert p["status"] == "shared_raw_control"
        assert p["representative"] == ["ir", 20, key]
        if p["model"] not in {"M1936", "G-J15", "JZ120"}:
            assert p["display"] is None
    cuts = {p["model"]: p["display"] for p in positions if p["context"][2] == "ir.low_cut"}
    assert cuts["M1936"]["samples"] == [[0, 20], [49, 157], [100, 300]]
    assert cuts["G-J15"]["samples"] == [[0, 20], [100, 300]]
    assert cuts["JZ120"]["samples"] == [[0, 20]]


def test_observed_pair_occurrences_are_preserved(data):
    events = data["observed_amp_ir"]
    assert len(events) == len({e["table_rows"][0] for e in events}) == 42
    assert len({(e["amp_id"], e["ir_id"]) for e in events}) == 21
    assert all(e["status"] == "OBSERVED" for e in events)
    assert any(e["amp_id"] == 3 and e["ir_id"] == 17 and
               e["raw"] == {"ir.level": 50, "ir.low_cut": 0, "ir.high_cut": 100} for e in events)


@pytest.mark.parametrize(("section", "attribute", "bad"), [
    ("positions", "context", ["amp", 0, "gain"]),
    ("positions", "type", "raw"),
    ("positions", "input_range", [-1, 128]),
    ("positions", "status", "compatible"),
    ("positions", "evidence", ""),
    ("fallbacks", "raw", True),
    ("fallbacks", "raw", 128),
    ("fallbacks", "purpose", "default"),
    ("incompatible", "right", ["ir", 127, "ir.level"]),
    ("observed_amp_ir", "status", "RECOMMENDED"),
    ("observed_amp_ir", "table_rows", []),
])
def test_validator_rejects_corruption(data, section, attribute, bad):
    data[section][0][attribute] = bad
    with pytest.raises(ValueError, match=section):
        tool["validate"](data)


def test_validator_rejects_missing_repeated_and_future_records(data):
    removed = data["positions"].pop()
    with pytest.raises(ValueError, match="positions"):
        tool["validate"](data)
    data["positions"].append(data["positions"][0])
    with pytest.raises(ValueError, match="positions"):
        tool["validate"](data)
    data["positions"][-1] = removed
    data["schema_version"] = 2
    with pytest.raises(ValueError, match="schema_version"):
        tool["validate"](data)
    with pytest.raises(ValueError, match="Duplicate"):
        json.loads('{"context": 1, "context": 2}', object_pairs_hook=tool["unique_keys"])
