"""Build or check the offline semantic catalog against published 8BT evidence."""
import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

from nux.blocks import catalog, parameters, validate_value

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "src/nux/semantic_catalog.json"
TABLE = "tools/observations.tsv"
COVERAGE = "controls"
SWITCHING = "switching"
MAPPING = "mapping"
UNITS = "calibration"


def contexts():
    fields = {}
    models = {}
    for block, definition in catalog().items():
        for model in definition["models"]:
            if model["name"] is None:
                continue
            model_id = model["id_candidate"]
            if type(model_id) is not int or not 0 <= model_id < 64 or (block, model_id) in models:
                raise ValueError(f"Invalid or duplicate model ID: {block}, {model_id}")
            models[block, model_id] = model["name"]
            for key, field in parameters(model).items():
                if not key.startswith(block + ".") or not field["write_key"]:
                    raise ValueError(f"Invalid model parameter: {block}, {model_id}, {key}")
                fields[block, model_id, key] = field
    return fields, models


def raw_groups(fields, models):
    """Follow reviewed meaning/type/encoding associations to the tested model."""
    ids = {(block, name): ident for (block, ident), name in models.items()}
    groups = {}
    for context, field in fields.items():
        if field.get("client_write_status") != "SHARED_SCHEMA":
            continue
        block, _, key = context
        rep = (block, ids[block, field["tested_model"]], key)
        reference = fields[rep]
        if (reference.get("client_write_status") == "SHARED_SCHEMA"
                or any(reference.get(k) != field.get(k)
                       for k in ("name", "type", "choices", "encoding", "input_range", "cc", "offset"))):
            raise ValueError(f"Representative schema mismatch: {context}")
        groups[context] = groups[rep] = rep
    return groups


def burst_evidence(models):
    """Index the published table only. Row numbers include the header."""
    with (ROOT / TABLE).open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    values = defaultdict(list)
    pairs = []
    for line, row in enumerate(rows, 2):
        commands = [token.split("=") for token in row["following_CC_hex_value_decimal"].split()]
        for cc, raw in commands:
            values[row["block"], row["model"], int(cc, 16), int(raw)].append((line, row["source"]))
        if row["within_amp_burst"] != "1":
            continue
        amp = rows[line - 3]
        amp_id = int(amp["head_decimal"]) & 63
        ir_id = int(row["head_decimal"]) & 63
        if (amp["block"] != "amp" or row["block"] != "ir" or amp["source"] != row["source"]
                or models["amp", amp_id] != amp["model"] or models["ir", ir_id] != row["model"]
                or f"09={row['head_decimal']}" not in amp["following_CC_hex_value_decimal"].split()):
            raise ValueError(f"Invalid embedded IR association at {TABLE}:{line}")
        ir_values = dict(commands)
        pairs.append(dict(amp_id=amp_id, ir_id=ir_id, status="OBSERVED",
                          raw={key: int(ir_values[cc]) for key, cc in
                               (("ir.level", "44"), ("ir.low_cut", "45"), ("ir.high_cut", "46"))},
                          source=row["source"], table_rows=[line - 1, line]))
    return values, pairs


def display_samples(model, key, field):
    # Only explicit observations in the published calibration tables.
    if "calibration" in field:
        return dict(unit=field["unit"], samples=field["calibration"], source=UNITS)
    samples = {
        "G-J15": [[(0, -12), (100, 12)], [(0, 20), (100, 300)], [(0, 5000), (100, 20000)]],
        "JZ120": [[(50, 0)], [(0, 20)], [(100, 20000)]],
    }
    if model == "Tape Echo" and key == "delay.time":
        return dict(unit=None, samples=[[0, 0], [50, 50], [100, 100]], source=UNITS)
    if model not in samples:
        return None
    index = ("ir.level", "ir.low_cut", "ir.high_cut").index(key)
    return dict(unit=("dB", "Hz", "Hz")[index], samples=samples[model][index],
                source=MAPPING if model == "G-J15" else UNITS)


def build():
    fields, models = contexts()
    groups = raw_groups(fields, models)
    observations, pairs = burst_evidence(models)
    positions = []
    fallbacks = []
    for (block, ident, key), field in fields.items():
        context = [block, ident, key]
        model = models[block, ident]
        group = groups.get((block, ident, key))
        positions.append(dict(context=context, model=model, control=field["name"], type=field["type"],
                              input_range=field["input_range"], choices=field.get("choices"),
                              encoding=field["encoding"], cc=field["cc"], offset=field["offset"],
                              display=display_samples(model, key, field),
                              status="shared_raw_control" if group else "same_model_only",
                              representative=group, evidence=f"{COVERAGE}:{block}:{ident}:{key}"))
        if "compatibility_fallback" in field:
            raw = field["compatibility_fallback"]
            validate_value(field, raw)
            fallback = dict(context=context, raw=raw, purpose="repair_out_of_domain",
                            source=SWITCHING)
            if field["type"] == "numeric":
                matches = observations[block, model, field["cc"], raw]
                if len({source for _, source in matches}) < 2:
                    raise ValueError(f"Missing independent fallback evidence: {context}")
                fallback["table_rows"] = [line for line, _ in matches]
            fallbacks.append(fallback)
    return dict(schema_version=1, positions=positions, unmatched_relation="unknown",
                incompatible=[
                    dict(left=["amp", 6, "amp.presence"], right=["amp", 1, "amp.bright"],
                         reason="Presence and Bright have different functions and types.", source=SWITCHING),
                    dict(left=["mod", 8, "mod.mode"], right=["mod", 9, "mod.mode_31"],
                         reason="Code 1 means P.M. and Vibrato respectively.", source=COVERAGE)],
                fallbacks=fallbacks, evidence_table=TABLE,
                editor_defaults=dict(status="insufficient_evidence", values=[], source=SWITCHING),
                application_defaults=[], observed_amp_ir=pairs)


def unique_keys(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def validate(data):
    """Require exact versioned content, including types and evidence references."""
    expected = build()
    if set(data) != set(expected):
        raise ValueError("Unexpected or missing catalog sections")
    for key, value in expected.items():
        if json.dumps(data[key], sort_keys=True) != json.dumps(value, sort_keys=True):
            raise ValueError(f"Invalid data in {key}")
    positions = {tuple(p["context"]): p for p in data["positions"]}
    if len(positions) != 340 or len({key[:2] for key in positions}) != 98:
        raise ValueError("Incomplete v1 model coverage")
    for p in positions.values():
        lo, hi = p["input_range"]
        if type(lo) is not int or type(hi) is not int or not 0 <= lo <= hi <= 127:
            raise ValueError(f"Invalid seven-bit domain: {p['context']}")
        if p["type"] in ("boolean", "enum"):
            if not p["choices"] or (p["type"] == "boolean" and set(p["choices"]) != {"0", "1"}):
                raise ValueError(f"Missing named codes: {p['context']}")
            for code, label in p["choices"].items():
                if not label or str(int(code)) != code:
                    raise ValueError(f"Invalid named code: {p['context']}")
                validate_value(p, int(code))
        elif p["type"] != "numeric" or p["choices"] is not None:
            raise ValueError(f"Unknown domain type: {p['context']}")
        if p["display"]:
            for raw, _ in p["display"]["samples"]:
                validate_value(p, raw)
    kinds = Counter()
    for entry in data["fallbacks"]:
        position = positions[tuple(entry["context"])]
        validate_value(position, entry["raw"])
        kinds[position["type"]] += 1
    if kinds != {"numeric": 237, "boolean": 3, "enum": 4}:
        raise ValueError("Incomplete v1 fallback coverage")
    for relation in data["incompatible"]:
        left, right = (positions[tuple(relation[k])] for k in ("left", "right"))
        if left == right or (left["representative"] and left["representative"] == right["representative"]):
            raise ValueError("Contradictory incompatible relation")
    for pair in data["observed_amp_ir"]:
        for key, raw in pair["raw"].items():
            validate_value(positions["ir", pair["ir_id"], key], raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--emit", action="store_true", help="print the reproducible JSON to stdout")
    args = parser.parse_args()
    if args.emit:
        print(json.dumps(build(), indent=2, ensure_ascii=False))
        return
    data = json.loads(OUTPUT.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
    validate(data)
    counts = Counter(p["status"] for p in data["positions"])
    print(f"{len(data['positions'])} positions {dict(counts)}, {len(data['fallbacks'])} fallbacks, "
          f"{len(data['observed_amp_ir'])} observed AMP/IR events")


if __name__ == "__main__":
    main()
