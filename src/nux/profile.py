"""Local editor policies and model memory. All operations are offline."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
import fcntl
from functools import lru_cache
from importlib.resources import files
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import RLock

from .blocks import validate_value


class ProfileError(ValueError):
    """A stored profile could not be read, validated or safely replaced."""


SETTINGS = {
    "interaction_mode": ("direct", "interactive"),
    "model_switching": ("remember_last_settings", "preserve_compatible_parameters", "load_model_defaults"),
    "model_memory": ("per_preset", "global_per_model", "current_session_only"),
    "amp_ir": ("remember_amp_ir_pairing", "keep_current_ir", "load_recommended_ir"),
    "bypass_policy": ("keep_current", "enable", "bypass"),
}
IR_FIELDS = {"ir.level", "ir.low_cut", "ir.high_cut"}
_READ = object()
_DELETE = object()


@dataclass(frozen=True)
class MemoryScope:
    """Specify exactly one namespace for a memory or pairing operation."""

    mode: str
    preset_index: int | None = None
    session_id: str | None = None

    def __post_init__(self):
        if self.mode not in SETTINGS["model_memory"]:
            raise ValueError("Unknown model memory mode")
        if self.mode == "per_preset":
            if type(self.preset_index) is not int or not 0 <= self.preset_index <= 6:
                raise ValueError("Per-preset memory requires preset_index 0 through 6")
        elif self.preset_index is not None:
            raise ValueError("Only per-preset memory accepts preset_index")
        if self.mode == "current_session_only":
            if not isinstance(self.session_id, str) or not self.session_id.strip():
                raise ValueError("Session memory requires a nonempty session_id")
        elif self.session_id is not None:
            raise ValueError("Only session memory accepts session_id")

    def disk_key(self):
        if self.mode == "current_session_only":
            raise ValueError("Session memory has no disk key")
        if self.mode == "per_preset":
            return f"preset/{self.preset_index}"
        return "global"


@lru_cache(maxsize=1)
def _catalog():
    data = json.loads(files("nux").joinpath("semantic_catalog.json").read_bytes())
    if data["schema_version"] != 1:
        raise ProfileError("Unsupported packaged semantic catalog version")
    models = {}
    for entry in data["positions"]:
        block, ident, key = entry["context"]
        models.setdefault((block, ident), {})[key] = entry
    return data["schema_version"], models


def _model(block, ident):
    if not isinstance(block, str) or type(ident) is not int or (block, ident) not in _catalog()[1]:
        raise ValueError(f"Unknown model context: {block!r}, {ident!r}")
    return _catalog()[1][block, ident]


def _keys(value, names):
    if not isinstance(value, dict) or set(value) != set(names):
        raise ValueError(f"Expected fields: {', '.join(sorted(names))}")


def _settings(values):
    if isinstance(values, dict):
        values = {"interaction_mode": "direct", **values}
    _keys(values, {*SETTINGS, "automatic_ir_change"})
    if type(values["automatic_ir_change"]) is not bool:
        raise ValueError("automatic_ir_change must be boolean")
    for key, choices in SETTINGS.items():
        if values[key] not in choices:
            raise ValueError(f"Invalid {key}: {values[key]!r}")


def _entry_value(section, block, ident, value):
    fields = _model(block, ident)
    if section == "amp_ir_pairs":
        if block != "amp":
            raise ValueError("A pairing requires an AMP model")
        _keys(value, {"ir_id", "values"})
        fields = _model("ir", value["ir_id"])
        value = value["values"]
        _keys(value, IR_FIELDS)
    if not isinstance(value, dict) or not value:
        raise ValueError("Expected a nonempty mapping of parameter keys")
    for key, raw in value.items():
        if key not in fields:
            raise ValueError(f"Unknown parameter {key!r} in model context")
        if section == "user_defaults":
            _keys(raw, {"origin", "raw"})
            if raw["origin"] != "user":
                raise ValueError("User defaults require user origin")
            raw = raw["raw"]
        validate_value(fields[key], raw)


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key {key!r}")
        result[key] = value
    return result


def _validate_records(section, records):
    if not isinstance(records, dict):
        raise ValueError(f"Expected a mapping in {section}")
    for key, value in records.items():
        match = re.fullmatch(r"([a-z]+)/([1-9][0-9]*|0)", key)
        if not match:
            raise ValueError(f"Invalid model record key {key!r}")
        _entry_value(section, match[1], int(match[2]), value)


class ProfileStore:
    """One profile handle with isolated session RAM. Reads return detached data."""

    def __init__(self, profile_id, *, demo=False, config_home=None):
        if not isinstance(profile_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", profile_id):
            raise ValueError("Invalid profile ID (use 1-64 ASCII letters, digits, underscores or hyphens)")
        if type(demo) is not bool:
            raise ValueError("demo must be boolean")
        if config_home is None:
            xdg = Path(os.environ.get("XDG_CONFIG_HOME", ""))
            config_home = xdg if xdg.is_absolute() else Path.home() / ".config"
        self._namespace = "demo" if demo else "real"
        self._profile_id = profile_id
        self.path = Path(config_home) / "nux-controller" / self._namespace / f"{profile_id}.json"
        self._sessions = {}
        self._session_lock = RLock()

    def _empty(self):
        settings = {key: choices[0] for key, choices in SETTINGS.items()}
        settings["automatic_ir_change"] = False
        return dict(schema_version=1, semantic_catalog_version=_catalog()[0],
                    profile_id=self._profile_id, namespace=self._namespace, settings=settings,
                    model_memory={}, user_defaults={}, amp_ir_pairs={})

    def _validate(self, data):
        if not isinstance(data, dict):
            raise ValueError("Expected a profile object")
        for key, expected in (("schema_version", 1), ("semantic_catalog_version", _catalog()[0])):
            if type(data.get(key)) is not int or data[key] != expected:
                raise ValueError(f"Unsupported {key}: {data.get(key)!r}")
        _keys(data, self._empty())
        if data["profile_id"] != self._profile_id or data["namespace"] != self._namespace:
            raise ValueError("Profile identity mismatch")
        _settings(data["settings"])
        _validate_records("user_defaults", data["user_defaults"])
        for section in ("model_memory", "amp_ir_pairs"):
            if not isinstance(data[section], dict):
                raise ValueError(f"Invalid {section}")
            for scope, records in data[section].items():
                if scope != "global" and not re.fullmatch(r"preset/[0-6]", scope):
                    raise ValueError(f"Invalid disk scope {scope!r}")
                _validate_records(section, records)

    def _load(self):
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return self._empty()
        except OSError as exc:
            raise ProfileError(f"Cannot read {self.path}: {exc}") from exc
        try:
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_keys)
            self._validate(data)
        except (ValueError, RecursionError) as exc:
            raise ProfileError(f"Invalid profile {self.path}: {exc}") from exc
        return data

    def _replace(self, data):
        serialized = json.dumps(data, indent=2, sort_keys=True, allow_nan=False) + "\n"
        temporary = None
        try:
            with NamedTemporaryFile(dir=self.path.parent, mode="w", encoding="utf-8", delete=False) as tmp:
                temporary = Path(tmp.name)
                tmp.write(serialized)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    @contextmanager
    def _edit(self):
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            # The sibling lock stays at the same inode across profile replacements.
            with self.path.with_suffix(".lock").open("a+b") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                data = self._load()
                yield data
                self._validate(data)
                self._replace(data)
        except OSError as exc:
            raise ProfileError(f"Cannot save profile {self.path}: {exc}") from exc

    def get_settings(self):
        return {"interaction_mode": "direct", **self._load()["settings"]}

    def update_settings(self, **changes):
        """Merge the supplied options with the latest persisted settings."""
        with self._edit() as data:
            data["settings"].update(changes)

    def _record(self, section, scope, block, ident, value):
        _model(block, ident)
        key = f"{block}/{ident}"
        if section != "user_defaults" and not isinstance(scope, MemoryScope):
            raise ValueError("An explicit MemoryScope is required")
        if value is not _READ and value is not _DELETE:
            value = deepcopy(value)
            _entry_value(section, block, ident, value)

        if scope is not None and scope.mode == "current_session_only":
            bucket = (scope.session_id, section, key)
            with self._session_lock:
                if value is _READ:
                    return deepcopy(self._sessions.get(bucket))
                if value is _DELETE:
                    self._sessions.pop(bucket, None)
                else:
                    self._sessions[bucket] = value
            return

        bucket = scope.disk_key() if scope else None
        if value is _READ:
            records = self._load()[section]
            if bucket is not None:
                records = records.get(bucket, {})
            return records.get(key)
        with self._edit() as data:
            records = data[section]
            if bucket is not None:
                records = records.setdefault(bucket, {})
            if value is _DELETE:
                records.pop(key, None)
                if bucket is not None and not records:
                    del data[section][bucket]
            else:
                records[key] = value

    def get_memory(self, scope, block, model_id):
        return self._record("model_memory", scope, block, model_id, _READ)

    def save_memory(self, scope, block, model_id, values):
        self._record("model_memory", scope, block, model_id, values)

    def forget_memory(self, scope, block, model_id):
        self._record("model_memory", scope, block, model_id, _DELETE)

    def get_user_defaults(self, block, model_id):
        return self._record("user_defaults", None, block, model_id, _READ)

    def save_user_defaults(self, block, model_id, values):
        if not isinstance(values, dict):
            raise ValueError("Expected a mapping of user default values")
        defaults = {key: {"origin": "user", "raw": raw} for key, raw in values.items()}
        self._record("user_defaults", None, block, model_id, defaults)

    def forget_user_defaults(self, block, model_id):
        self._record("user_defaults", None, block, model_id, _DELETE)

    def get_pair(self, scope, amp_id):
        return self._record("amp_ir_pairs", scope, "amp", amp_id, _READ)

    def save_pair(self, scope, amp_id, ir_id, values):
        pair = {"ir_id": ir_id, "values": values}
        self._record("amp_ir_pairs", scope, "amp", amp_id, pair)

    def forget_pair(self, scope, amp_id):
        self._record("amp_ir_pairs", scope, "amp", amp_id, _DELETE)
