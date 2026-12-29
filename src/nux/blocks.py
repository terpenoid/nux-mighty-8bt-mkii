"""Evidence-qualified read and write definitions for the editor's seven blocks."""
import json
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files


@lru_cache(maxsize=1)
def definitions():
    return json.loads(files("nux").joinpath("editor_catalog.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def catalog():
    return {b["key"]: b for b in definitions()["blocks"].values()}


def parameters(context):
    data = definitions()
    result = {}
    for key in data["schemas"].get(context.get("schema"), ()):
        p = dict(data["parameter_definitions"][key], **context["observations"][key])
        p["read_status"] = "verified" if p["offset_status"] == "VERIFIED" else "candidate raw"
        p["write_key"] = p["core"]
        if p.get("client_write_status") == "VERIFIED" and p["offset_status"] == "VERIFIED":
            p["write_key"] = key
        if p.get("client_write_status") == "SHARED_SCHEMA" and p["offset_status"] == "SHARED_SCHEMA":
            p["write_key"] = key
            p["read_status"] = "shared schema"
        p["write_status"] = "read-only"
        if p["write_key"]:
            p["write_status"] = "shared schema" if p["offset_status"] == "SHARED_SCHEMA" else "verified"
            if p.get("unlabelled_codes"):
                p["write_status"] = "partial enum"
        result[key] = p
    return result


def model_named(block, name):
    for model in catalog()[block]["models"]:
        if name and model["name"] == name:
            return model
    raise ValueError(f"Unknown named model for {block}: {name}")


def validate_value(parameter, value):
    limits = parameter["input_range"]
    if not limits or type(value) is not int or not limits[0] <= value <= limits[1]:
        raise ValueError("Value outside reviewed input range")
    if parameter["type"] == "boolean" and value not in (0, 1):
        raise ValueError("Invalid boolean encoding")
    if parameter["type"] == "enum" and str(value) not in parameter["choices"]:
        raise ValueError("Unknown enum encoding")


def incompatible_parameters(model, payload):
    """Yield incompatible production fields and their reviewed optional replacement."""
    for key, field in parameters(model).items():
        if not field["write_key"]:
            continue
        raw = payload[field["offset"]]
        try:
            validate_value(field, raw)
        except ValueError:
            fallback = field.get("compatibility_fallback")
            try:
                validate_value(field, fallback)
            except ValueError:
                fallback = None
            yield key, field["offset"], raw, fallback


@dataclass(frozen=True)
class BlockState:
    block: str
    raw: int
    model_id: int
    model_name: str | None
    enabled: bool
    head_status: str
    name_status: str
    parameters: dict


def decode_block(key, payload):
    block = catalog()[key]
    raw = payload[block["offset"]]
    ident = raw & 63
    model = next((m for m in block["models"] if m["id_candidate"] == ident), {})
    parameters_for_model = parameters(model)
    readings = {p["name"]: dict(raw=payload[p["offset"]], status=p["offset_status"],
                                type=p["type"], core=p["write_key"], choices=p.get("choices", {}),
                                input_range=p["input_range"], tested_model=p.get("tested_model"))
                  for p in parameters_for_model.values()}
    return BlockState(key, raw, ident, model.get("name"), not bool(raw & 64),
                      block["head_status"], model.get("status", "UNKNOWN"), readings)


def target_value(key, action, value, current):
    block = catalog()[key]
    if block["head_status"] != "VERIFIED":
        raise ValueError("Block head is unverified")
    if action == "enable":
        return current & ~64
    if action == "disable":
        return current | 64
    if action == "select":
        for model in block["models"]:
            if model["name"] and model["name"] == value and (
                    model["client_selection"] in ("VERIFIED", "NO_OP_ONLY")):
                if model["client_selection"] == "NO_OP_ONLY" and current & 63 != model["id_candidate"]:
                    raise ValueError("Only same-model selection was verified for Gate")
                return (current & 64) | model["id_candidate"]
    raise ValueError(f"Unsupported {key} {action}: {value}")
