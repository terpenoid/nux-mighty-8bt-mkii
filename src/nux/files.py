import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from .models import DeviceInfo, LiveState, StoredPreset, PARAMETERS, EFFECT_FIELDS
from .preset_reads import PresetBank, compare_bytes
from .protocol import snapshot


def frames(text):
    data = bytes.fromhex(text)
    pos = 0
    while pos < len(data):
        status = data[pos]
        if status == 240:
            end = data.find(b"\xf7", pos + 1)
            if end < 0:
                raise ValueError("Unterminated SysEx")
            end += 1
        elif status >> 4 in (11, 12):
            end = pos + (3 if status >> 4 == 11 else 2)
        else:
            raise ValueError(f"Unexpected status at byte {pos}")
        frame = data[pos:end]
        body = frame[1:-1] if status == 240 else frame[1:]
        if end > len(data) or any(b >= 128 for b in body):
            raise ValueError("Malformed MIDI data")
        yield frame
        pos = end


def record(state):
    if not isinstance(state, (LiveState, StoredPreset)):
        raise ValueError("Expected a live or stored snapshot")
    return dict(schema_version=1, kind="live" if isinstance(state, LiveState) else "stored",
                preset_index=state.index, payload=list(state.payload), parameters=state.parameters, effect_fields=state.effects,
                blocks={k: asdict(b) for k, b in state.blocks.items()})


def _unique_fields(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"Duplicate JSON field: {key}")
        obj[key] = value
    return obj


def _version_one(obj):
    if not isinstance(obj, dict) or type(obj.get("schema_version")) is not int or obj["schema_version"] != 1:
        raise ValueError("Expected a schema version 1 document")


def _snapshot_record(obj):
    _version_one(obj)
    if obj.get("kind") not in ("stored", "live"):
        raise ValueError("Expected a live or stored snapshot")
    values = obj.get("payload")
    if not isinstance(values, list) or len(values) != 128 or any(
            type(v) is not int or not 0 <= v <= 127 for v in values):
        raise ValueError("Expected 128 seven-bit integer payload bytes")
    cls = LiveState if obj["kind"] == "live" else StoredPreset
    return cls(obj.get("preset_index"), bytes(values))


def load(path):
    """Load one JSON v1 snapshot or a text capture containing one SysEx snapshot."""
    text = Path(path).read_text(encoding="utf-8")
    if text.lstrip().startswith("{"):
        return _snapshot_record(json.loads(text, object_pairs_hook=_unique_fields))
    packets = [f for f in frames(text) if f.startswith(b"\xf0")]
    if len(packets) != 1 or len(packets[0]) < 5:
        raise ValueError("Expected one SysEx snapshot")
    return snapshot(packets[0], packets[0][4])


def differences(left, right):
    names = {p.offset: p.name for p in PARAMETERS.values() if p.offset is not None}
    names.update({offset: f"{name} raw field" for name, offset in EFFECT_FIELDS.items()})
    for i, (a, b) in enumerate(zip(left.payload, right.payload)):
        if a != b:
            yield i, a, b, names.get(i, "")


@dataclass(frozen=True)
class BankDocument:
    """Seven historical stored observations, ordered by their original index."""
    presets: tuple[StoredPreset, ...]
    timestamp: str
    device: DeviceInfo | None = None

    def __post_init__(self):
        if (not isinstance(self.presets, tuple) or len(self.presets) != 7 or
                any(not isinstance(s, StoredPreset) or s.index != i for i, s in enumerate(self.presets))):
            raise ValueError("Expected exactly one stored preset for each slot 0 through 6")
        if not isinstance(self.timestamp, str) or not self.timestamp.strip():
            raise ValueError("Expected a backup timestamp")
        if self.device is not None and (not isinstance(self.device, DeviceInfo) or
                not all(isinstance(v, str) for v in asdict(self.device).values())):
            raise ValueError("Invalid port/backend metadata")

    def slot(self, index):
        if type(index) is not int or not 0 <= index <= 6:
            raise ValueError("Expected a slot index 0 through 6")
        return self.presets[index]

    @classmethod
    def from_read(cls, bank: PresetBank, device=None):
        if bank.status != "complete":
            raise ValueError("A partial bank cannot be exported as a backup")
        presets = []
        for slot in bank.slots:
            if (slot.status != "read" or type(slot.index) is not int or
                    not isinstance(slot.snapshot, StoredPreset) or slot.index != slot.snapshot.index):
                raise ValueError("A backup requires a fresh addressed read for every slot")
            presets.append(slot.snapshot)
        return cls(tuple(sorted(presets, key=lambda s: s.index)), _now(), device)


def _now():
    return datetime.now(timezone.utc).isoformat()


def load_bank(path):
    """Load a typed bank or the original untyped backup envelope."""
    return parse_bank(Path(path).read_bytes())


def parse_bank(data):
    """Decode a single immutable file snapshot using the import validation rules."""
    obj = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_fields)
    _version_one(obj)
    legacy = "kind" not in obj
    if legacy:
        if set(obj) != {"schema_version", "timestamp", "device", "presets"}:
            raise ValueError("Unrecognized legacy backup")
    elif obj["kind"] != "preset_bank" or obj.get("status") != "complete":
        raise ValueError("Expected a complete preset_bank document")
    rows = obj.get("presets")
    if not isinstance(rows, list) or len(rows) != 7:
        raise ValueError("Expected seven stored presets")
    presets = []
    for row in rows:
        state = _snapshot_record(row)
        if not isinstance(state, StoredPreset) or row.get("status", "read") != "read":
            raise ValueError("Expected a complete stored slot")
        presets.append(state)
    device = obj.get("device")
    if device is not None or legacy:
        if not isinstance(device, dict) or set(device) != {"backend", "input_port", "output_port"}:
            raise ValueError("Invalid backup device metadata")
        device = DeviceInfo(**device)
    return BankDocument(tuple(sorted(presets, key=lambda s: s.index)), obj.get("timestamp"), device)


def _create_json(path, obj):
    tmp = NamedTemporaryFile(dir=Path(path).parent, mode="w", encoding="utf-8", delete=False)
    try:
        with tmp:
            json.dump(obj, tmp, indent=2)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.link(tmp.name, path)
    finally:
        os.unlink(tmp.name)


def export_snapshot(state, path):
    _create_json(path, record(state))


def export_bank(bank, path):
    """Save a complete worker read or re-export a validated local document."""
    if isinstance(bank, PresetBank):
        bank = BankDocument.from_read(bank)
    if not isinstance(bank, BankDocument):
        raise ValueError("Expected a complete preset bank")
    obj = dict(schema_version=1, kind="preset_bank", status="complete",
               timestamp=bank.timestamp, presets=[record(s) for s in bank.presets])
    if bank.device is not None:
        obj["device"] = asdict(bank.device)
    _create_json(path, obj)


def backup(device, path):
    presets = device.stored_bank()
    export_bank(BankDocument(presets, _now(), device.info), path)


@dataclass(frozen=True)
class PreviewDifference:
    offset: int
    target_raw: int
    source_raw: int
    target_label: str | None
    source_label: str | None


@dataclass(frozen=True)
class RestorePreview:
    source: StoredPreset | LiveState
    target: StoredPreset
    differences: tuple[PreviewDifference, ...]


def preview_restore(source, target):
    """Compare local snapshots in target-to-source order without applying them."""
    if not isinstance(source, (LiveState, StoredPreset)) or not isinstance(target, StoredPreset):
        raise ValueError("Preview requires a source snapshot and a stored target snapshot")
    changes = compare_bytes(target, source)
    return RestorePreview(source, target, tuple(
        PreviewDifference(f.offset, f.live_raw, f.stored_raw, f.live_label, f.stored_label)
        for f in changes))


def journal_trial(log, trial, **request):
    def snapshot_record(state):
        return record(state) if state else None

    def diff(state):
        if not trial.initial or not state:
            return []
        return [dict(offset=i, old=a, new=b, name=name)
                for i, a, b, name in differences(trial.initial, state)]

    entry = dict(timestamp=datetime.now(timezone.utc).isoformat(), **request,
                 outgoing=list(trial.outgoing), initial=snapshot_record(trial.initial),
                 final=snapshot_record(trial.final), settled=snapshot_record(trial.settled),
                 attempts=trial.attempts, observed=trial.observed, elapsed=trial.elapsed,
                 confirmation_attempts=[snapshot_record(s) for s in trial.snapshots],
                 result=trial.result, differences=diff(trial.final),
                 settled_differences=diff(trial.settled), context=trial.context)
    print(json.dumps(entry), file=log, flush=True)
