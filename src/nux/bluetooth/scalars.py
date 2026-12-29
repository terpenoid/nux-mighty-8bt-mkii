"""Resolve ordinary editor writes against one complete LIVE snapshot."""
from collections import Counter
from dataclasses import dataclass

from ..blocks import catalog, definitions, parameters, validate_value
from ..models import LiveState, READABLE


@dataclass(frozen=True)
class Scalar:
    block: str | None
    field: dict


def _reviewed(name, field, payload, planned):
    key = field.get("write_key")
    status = field.get("offset_status")
    if not isinstance(key, str) or not key or status not in ("VERIFIED", "SHARED_SCHEMA"):
        return False
    if key != name:
        # The five original keys use Device's unscoped codecs and offsets.
        legacy = READABLE.get(key)
        if (not legacy or not legacy.writable or status != "VERIFIED"
                or (legacy.cc, legacy.offset) != (field["cc"], field["offset"])):
            return False
    elif field.get("client_write_status") != status:
        return False
    limits = field.get("input_range")
    if (not isinstance(limits, (list, tuple)) or len(limits) != 2
            or any(type(x) is not int for x in limits)
            or not 0 <= limits[0] <= limits[1] <= 127):
        return False
    kind = field.get("type")
    if kind not in ("numeric", "boolean", "enum"):
        return False
    if kind == "boolean" and limits != [0, 1]:
        return False
    if kind == "enum" and (not isinstance(field.get("choices"), dict)
                           or not all(field["choices"].values())):
        return False
    if planned:
        # Destination bytes may still encode the previous model. Validate the target at TX.
        return True
    try:
        validate_value(field, payload[field["offset"]])
    except ValueError:
        return False
    return True


def scalar_fields(state, *, planned=False):
    """Index unambiguous live mappings by their actual GUI write key."""
    if not isinstance(state, LiveState):
        return {}
    blocks = catalog()
    contexts = [(None, definitions()["patch"])]
    for block, spec in blocks.items():
        if spec["head_status"] != "VERIFIED":
            continue
        ident = state.payload[spec["offset"]] & 63
        models = [m for m in spec["models"] if m["id_candidate"] == ident]
        if len(models) != 1 or not models[0]["name"]:
            continue
        model = models[0]
        if model["client_selection"] in ("VERIFIED", "NO_OP_ONLY"):
            contexts.append((block, model))

    fields = [(block, name, field) for block, context in contexts
              for name, field in parameters(context).items()]
    # Collisions are local to the selected schemas. Count even read-only
    # fields, and never allow a scalar to address a block head.
    ccs = Counter(b["cc"] for b in blocks.values())
    offsets = Counter(b["offset"] for b in blocks.values())
    keys = Counter(f.get("write_key") for _, _, f in fields)
    ccs.update(f.get("cc") for _, _, f in fields)
    offsets.update(f.get("offset") for _, _, f in fields)
    result = {}
    for block, name, field in fields:
        key, cc, offset = field.get("write_key"), field.get("cc"), field.get("offset")
        if (type(cc) is int and 0 <= cc < 128 and type(offset) is int and 0 <= offset < 128
                and keys[key] == ccs[cc] == offsets[offset] == 1
                and _reviewed(name, field, state.payload, planned)):
            result[key] = Scalar(block, field)
    return result
