"""Pure planning for an explicit model selection against a confirmed live snapshot."""
from dataclasses import dataclass

from .blocks import validate_value
from .models import LiveState
from .profile import IR_FIELDS, MemoryScope, _settings


@dataclass(frozen=True)
class Confirmed:
    profile_id: str
    namespace: str
    session_id: str
    live: LiveState


@dataclass(frozen=True)
class Records:
    """Detached ProfileStore results collected for exactly one selection."""
    profile_id: str
    namespace: str
    scope: MemoryScope
    target: tuple[str, int]
    memory: dict | None = None
    user_defaults: dict | None = None
    pair: dict | None = None


@dataclass(frozen=True)
class Field:
    block: str
    model_id: int | None
    key: str
    before: int | bool | None
    value: int | bool | None
    origin: str
    reasons: tuple[str, ...] = ()
    source: str | None = None


@dataclass(frozen=True)
class VolumeRisk:
    possible_jump: bool
    causes: tuple[Field, ...]
    # (block, old model, new model, current raw Master/Level, projected raw or None)
    levels: tuple[tuple[str, int, int, int | None, int | None], ...]


@dataclass(frozen=True)
class Plan:
    baseline: Confirmed
    target: tuple[str, int]
    scope: MemoryScope
    changes: tuple[Field, ...]
    unchanged: tuple[Field, ...]
    skipped: tuple[Field, ...]
    status: str
    volume: VolumeRisk


def _valid(field, raw):
    try:
        validate_value(field, raw)
    except ValueError:
        return False
    return True


def _error(field):
    return "unknown_code" if field["choices"] else "outside_domain"


def _transfer(field, sources, conflicts, payload):
    matches = []
    incompatible = False
    for src in sources:
        if frozenset((tuple(src["context"]), tuple(field["context"]))) in conflicts:
            incompatible = True
            continue
        if (field["status"] == src["status"] == "shared_raw_control"
                and field["representative"] and field["representative"] == src["representative"]
                and field["encoding"] == src["encoding"] and field["type"] == src["type"]
                and field["choices"] == src["choices"]):
            matches.append(src)
    if len(matches) == 1:
        src = matches[0]
        raw = payload[src["offset"]]
        if _valid(src, raw) and _valid(field, raw):
            return raw, "compatible:" + "/".join(map(str, src["context"])), ()
        return None, "", (_error(field),)
    return None, "", ("incompatible_semantics" if incompatible else "unconfirmed_semantics",)


def _initial(field, records, semantics):
    key = field["context"][2]
    if records.user_defaults and key in records.user_defaults:
        record = records.user_defaults[key]
        if not isinstance(record, dict) or record.get("origin") != "user":
            return None, "", ("invalid_default_origin",), None
        return record.get("raw"), "user_default", (), None
    editor = semantics["editor_defaults"]
    for origin, entries in (("editor", editor["values"] if editor["status"] == "confirmed" else ()),
                            ("application", semantics["application_defaults"])):
        for entry in entries:
            if (entry.get("context") == field["context"] and entry.get("origin") == origin
                    and entry.get("status") == "confirmed" and entry.get("source")):
                return entry.get("raw"), origin + "_default", (), entry["source"]
    return None, "", ("no_default",), None


def _desired(field, sources, conflicts, payload, mode, records, semantics):
    key = field["context"][2]
    reasons = ()
    if mode == "preserve_compatible_parameters":
        raw, origin, reasons = _transfer(field, sources, conflicts, payload)
        if origin:
            return raw, origin, (), None
    elif mode == "remember_last_settings":
        if records.memory and key in records.memory:
            return records.memory[key], "model_memory", (), None
        reasons = ("no_memory",)
    raw, origin, missing, source = _initial(field, records, semantics)
    return raw, origin, () if origin else reasons + missing, source


def _ir_choice(settings, remembered, recommendations, amp_id):
    if not settings["automatic_ir_change"]:
        return None, "", "automatic_ir_disabled"
    if settings["amp_ir"] == "keep_current_ir":
        return None, "", None
    if settings["amp_ir"] == "remember_amp_ir_pairing":
        if remembered is None:
            return None, "", "no_pair"
        if not isinstance(remembered, dict):
            return None, "", "invalid_pair"
        return remembered, "remembered_pair", None
    matches = [r for r in recommendations if r.get("status") == "accepted" and r.get("source")
               and type(r.get("amp_id")) is int and r["amp_id"] == amp_id]
    if len(matches) == 1:
        return matches[0], "accepted_recommendation", None
    return None, "", "ambiguous_recommendation" if matches else "no_recommendation"


def plan_switch(state: Confirmed, target: tuple[str, int], settings, records: Records, *,
                semantics, blocks, recommendations=(), reset_user_defaults=False, ir_user_defaults=None,
                repair_inherited=False):
    """Plan from caller-supplied catalogs and detached data; never fetch or apply state."""
    _settings(settings)
    if (not isinstance(state.live, LiveState) or state.namespace not in ("real", "demo")
            or not state.profile_id or not state.session_id or records.target != target
            or (records.profile_id, records.namespace) != (state.profile_id, state.namespace)):
        raise ValueError("Selection and profile context mismatch")
    scope = records.scope
    if (scope.mode != settings["model_memory"]
            or (scope.mode == "per_preset" and scope.preset_index != state.live.index)
            or (scope.mode == "current_session_only" and scope.session_id != state.session_id)):
        raise ValueError("Memory scope mismatch")
    if type(semantics["schema_version"]) is not int or semantics["schema_version"] != 1:
        raise ValueError("Unsupported semantic catalog")
    block, ident = target
    payload = state.live.payload
    fields = {}
    for position in semantics["positions"]:
        b, i, key = position["context"]
        fields.setdefault((b, i), {})[key] = position

    def current(b):
        head = payload[blocks[b]["offset"]]
        return head & 63, bool(head & 64)

    def selectable(b, i):
        if (b not in blocks or blocks[b]["head_status"] != "VERIFIED" or type(i) is not int
                or (b, i) not in fields):
            return False
        return any(m["id_candidate"] == i and m.get("name") and
                   (m.get("client_selection") == "VERIFIED" or
                    (m.get("client_selection") == "NO_OP_ONLY" and current(b)[0] == i))
                   for m in blocks[b]["models"])

    if not selectable(block, ident):
        raise ValueError("Target model is not selectable in this context")
    target_fields = fields[target]
    if any(set(mapping or {}) - target_fields.keys() for mapping in (records.memory, records.user_defaults)):
        raise ValueError("Record contains a parameter outside the target context")
    old, bypassed = current(block)
    changes, unchanged, skipped = [], [], []
    risk_causes = []

    def propose(b, i, key, before, value, origin, source=None):
        item = Field(b, i, key, before, value, origin, source=source)
        if before == value:
            unchanged.append(item)
            return
        changes.append(item)
        label = fields.get((b, i), {}).get(key, {}).get("control")
        if b in ("amp", "ir") or key in ("model", "bypass") or label in ("Master", "Level", "Volume", "Output"):
            risk_causes.append(item)

    def skip(b, i, key, before, *reasons):
        skipped.append(Field(b, i, key, before, None, "skipped", reasons))

    def finish():
        touched = {f.block for f in changes + unchanged + skipped}
        for other in blocks:
            if other not in touched:
                retain(other)
        # Verified preset-scoped Patch Level offset in the 8BT live payload.
        patch = payload[84]
        unchanged.append(Field("patch", None, "patch.level", patch, patch, "current"))
        levels = []
        for b, key in (("amp", "amp.master"), ("ir", "ir.level")):
            previous, _ = current(b)
            destination = next((f.model_id for f in changes if f.block == b and f.key == "model"), previous)
            source_field = fields.get((b, previous), {}).get(key)
            dest_field = fields.get((b, destination), {}).get(key)
            before = payload[source_field["offset"]] if source_field else None
            after = payload[dest_field["offset"]] if dest_field else None
            after = next((f.value for f in changes if f.block == b and f.key == key), after)
            levels.append((b, previous, destination, before, after))
        unresolved = any(f.reasons != ("automatic_ir_disabled",) for f in skipped)
        status = "partial" if unresolved else "full" if changes else "no_changes"
        return Plan(state, target, scope, tuple(changes), tuple(unchanged), tuple(skipped), status,
                    VolumeRisk(bool(risk_causes), tuple(risk_causes), tuple(levels)))

    def retain(b):
        i, bypass = current(b)
        unchanged.extend((Field(b, i, "model", i, i, "current"), Field(b, i, "bypass", bypass, bypass, "current")))
        for key, field in fields.get((b, i), {}).items():
            raw = payload[field["offset"]]
            reasons = () if _valid(field, raw) else (_error(field),)
            unchanged.append(Field(b, i, key, raw, raw, "current", reasons))

    if reset_user_defaults:
        if old != ident:
            raise ValueError("Reset requires the current model")
        propose(block, ident, "model", old, ident, "current")
        propose(block, ident, "bypass", bypassed, bypassed, "current")
        for key, field in target_fields.items():
            before = payload[field["offset"]]
            record = (records.user_defaults or {}).get(key)
            if record is None:
                skip(block, ident, key, before, "no_default")
            elif record.get("origin") != "user" or not _valid(field, record.get("raw")):
                skip(block, ident, key, before, "invalid_user_default")
            else:
                propose(block, ident, key, before, record["raw"], "user_default")
        return finish()

    if old == ident:
        retain(block)
        return finish()

    policy = settings["bypass_policy"]
    desired_bypass = bypassed if policy == "keep_current" else policy == "bypass"
    if desired_bypass and not bypassed:
        propose(block, old, "bypass", False, True, "bypass_policy")
    propose(block, ident, "model", old, ident, "user_selection")
    conflicts = {frozenset((tuple(r["left"]), tuple(r["right"]))) for r in semantics["incompatible"]}
    sources = fields.get((block, old), {}).values()
    for key, field in target_fields.items():
        before = payload[field["offset"]]
        raw, origin, reasons, source = _desired(
            field, sources, conflicts, payload, settings["model_switching"], records, semantics
        )
        if repair_inherited and not origin and not _valid(field, before):
            for entry in semantics["fallbacks"]:
                if (entry["context"] == field["context"] and entry["purpose"] == "repair_out_of_domain"
                        and entry.get("source") and _valid(field, entry["raw"])):
                    raw, origin, source = entry["raw"], "compatibility_fallback", entry["source"]
                    break
        if origin and _valid(field, raw):
            propose(block, ident, key, before, raw, origin, source)
        else:
            if not _valid(field, before) and field["choices"] and "unknown_code" not in reasons:
                reasons += ("unknown_code",)
            skip(block, ident, key, before, *(reasons or (_error(field),)))

    if block == "amp":
        ir_id, ir_bypass = current("ir")
        pair, origin, reason = _ir_choice(settings, records.pair, recommendations, ident)
        if pair is not None:
            dest = pair.get("ir_id")
            values = pair.get("values", {})
            valid = selectable("ir", dest) and isinstance(values, dict) and set(values) <= IR_FIELDS
            if valid and origin == "remembered_pair":
                valid = set(values) == IR_FIELDS
            if valid:
                valid = all(_valid(fields["ir", dest][key], raw) for key, raw in values.items())
            defaults = {}
            if valid and ir_user_defaults is not None:
                # A one-time option for a cabinet already associated with this AMP.
                defaults = ir_user_defaults.get(dest, {})
                valid = bool(defaults) and set(defaults) <= IR_FIELDS and all(
                    isinstance(record, dict) and record.get("origin") == "user"
                    and _valid(fields["ir", dest][key], record.get("raw"))
                    for key, record in defaults.items())
            if valid:
                evidence = pair["source"] if origin == "accepted_recommendation" else None
                propose("ir", dest, "model", ir_id, dest, origin, evidence)
                propose("ir", dest, "bypass", ir_bypass, ir_bypass, "current")
                for key, field in fields["ir", dest].items():
                    before = payload[field["offset"]]
                    source = origin if key in values else "current"
                    value = values.get(key, before)
                    if key in defaults:
                        source, value = "user_default", defaults[key]["raw"]
                    propose("ir", dest, key, before, value, source, evidence if source == origin else None)
            else:
                reason = "invalid_pair"
        if pair is None or reason:
            retain("ir")
            if reason:
                skip("ir", ir_id, "pairing", ir_id, reason)

    if not desired_bypass or bypassed:
        propose(block, ident, "bypass", bypassed, desired_bypass, "bypass_policy")
    return finish()
