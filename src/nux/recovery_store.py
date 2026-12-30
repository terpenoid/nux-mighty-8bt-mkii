"""Inspect immutable evidence and archive an explicit decision before releasing Save."""
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from uuid import uuid4

from . import files
from .bluetooth import save_guard as guard
from .models import StoredPreset


@dataclass(frozen=True)
class Evidence:
    token: str
    state: str
    records: tuple
    slot: int = 0
    created: str = ""
    peer: str | None = None
    operation: str = ""
    source: Path | None = None
    selected: Path | None = None
    backup: bytes | None = None
    live: bytes | None = None
    original: tuple = ()
    intended: tuple = ()
    backup_state: str = "BACKUP_MISSING"
    rejected_backup_sha256: str | None = None
    rejected_live_sha256: str | None = None
    source_backup: bytes | None = None
    rejected_source_sha256: str | None = None

    @property
    def verified(self):
        return self.state == "PENDING" and self.backup_state == "VERIFIED" and bool(self.intended)


def _records():
    entries = []
    for path in guard.markers():
        if guard.present(path):
            data = guard.read_file(path)
            info = path.lstat()
            entries.append((path, data, info.st_dev, info.st_ino, info.st_ctime_ns))
    return tuple(entries)


def _decode(raw):
    obj = json.loads(raw.decode(), object_pairs_hook=files._unique_fields)
    if (not isinstance(obj, dict) or type(obj.get("slot")) is not int or not 1 <= obj["slot"] <= 7
            or not isinstance(obj.get("backup"), str) or not obj["backup"] or "\0" in obj["backup"]):
        raise ValueError
    if set(obj) == {"session", "revision", "slot", "backup", "expected_live"}:
        if (not isinstance(obj["session"], str) or not obj["session"]
                or type(obj["revision"]) is not int or obj["revision"] < 0
                or not re.fullmatch("[0-7][0-9a-f]" * 128, obj["expected_live"])):
            raise ValueError
        return obj
    checksum = obj.pop("checksum", None)
    if (checksum != guard.digest(json.dumps(obj, sort_keys=True).encode())
            or set(obj) != {"version", "operation", "created", "transport", "status", "slot", "backup",
                     "peer", "bank_sha256", "live_sha256"}
            or type(obj["version"]) is not int or obj["version"] != 1
            or obj["transport"] != "bluetooth" or obj["status"] != "pending"
            or not Path(obj["backup"]).is_absolute() or not Path(obj["backup"]).name
            or ".." in Path(obj["backup"]).parts
            or not re.fullmatch("[0-9a-f]{32}", obj["operation"])
            or any(not re.fullmatch("[0-9a-f]{64}", obj[k]) for k in ("live_sha256", "bank_sha256"))
            or obj["peer"] is not None and not re.fullmatch("[0-9a-f]{64}", obj["peer"])
            or datetime.fromisoformat(obj["created"]).tzinfo is None):
        raise ValueError
    return obj


def _optional(path):
    try:
        return guard.read_file(path)
    except (OSError, ValueError):
        return None


def _bank(path, expected_digest):
    """Only parsed banks may supply archive bytes. Legacy references have no digest."""
    raw = _optional(path) if path else None
    if raw is None:
        return None, (), None
    actual = guard.digest(raw)
    if expected_digest is None or actual == expected_digest:
        try:
            return raw, files.parse_bank(raw).presets, None
        except (ValueError, TypeError, RecursionError):
            pass
    return None, (), actual


def inspect(selected=None):
    """Caller holds the operation lock. Never follow locators from legacy or invalid JSON."""
    records = _records()
    token = guard.digest(repr((records, guard.generation())).encode())
    if not records:
        return Evidence(token, "NO_PENDING_OPERATION", ())
    decoded = []
    for raw in {row[1] for row in records}:
        try:
            decoded.append(_decode(raw))
        except (ValueError, TypeError, RecursionError):
            continue
    if len(decoded) != 1:
        return Evidence(token, "RESERVATION_CORRUPTED", records)
    obj = decoded[0]
    legacy = "version" not in obj
    state = "LEGACY_RESERVATION" if legacy else "PENDING"
    if any(row[1] != records[0][1] for row in records):
        state = "RESERVATION_CORRUPTED"
    operation = obj.get("operation", "")
    source = Path(obj["backup"])
    index = obj["slot"] - 1
    path = selected if legacy else selected or source
    backup, original, rejected_backup = _bank(path, obj.get("bank_sha256"))
    status = "BACKUP_CHANGED" if rejected_backup else "BACKUP_MISSING"
    if original:
        status = "REFERENCE_ONLY" if legacy else "VERIFIED"

    rejected_live = rejected_source = source_backup = None
    if legacy:
        live = bytes.fromhex(obj["expected_live"])
    else:
        name = f".save-{operation}.live"
        live = _optional(source.with_name(name))
        if live is None and selected:
            live = _optional(selected.with_name(name))
        if live is not None and (len(live) != 128 or max(live) > 127
                                 or guard.digest(live) != obj["live_sha256"]):
            rejected_live = guard.digest(live)
            live = None
        if live is None:
            state = "RESERVATION_CORRUPTED"
        # A rejected selection must not displace the verified original in the archive.
        if selected and selected != source:
            candidate, _, rejected_source = _bank(source, obj["bank_sha256"])
            if not original:
                source_backup = candidate

    intended = ()
    if original and state != "RESERVATION_CORRUPTED":
        target = StoredPreset(index, live)
        if original[index] == target or original[index].payload[-1] != live[-1]:
            state = "RESERVATION_CORRUPTED"
            if not legacy:
                rejected_live = guard.digest(live)
                live = None
        else:
            intended = original[:index] + (target,) + original[index+1:]
    return Evidence(token, state, records, index+1, obj.get("created", ""), obj.get("peer"),
                    operation, source, selected, backup, live, original, intended, status,
                    rejected_backup_sha256=rejected_backup, rejected_live_sha256=rejected_live,
                    source_backup=source_backup, rejected_source_sha256=rejected_source)


def recheck(case):
    if not case.records or inspect(case.selected) != case:
        raise ValueError("Save records or backup changed. Reopen the review.")


def _archive(case, folder, report):
    """Publish a private self-contained file, then retire only the reviewed records."""
    recheck(case)
    if not folder.is_dir():
        raise OSError("Archive folder unavailable. Reconnect the drive or choose another folder.")
    data = dict(version=1, reviewed=datetime.now(timezone.utc).isoformat(),
                operation=case.operation or case.token, evidence=case.state,
                history="partial_unknown", backup_state=case.backup_state,
                reservation={row[0].name: row[1].hex() for row in case.records},
                selected=str(case.selected) if case.selected and case.backup is not None else None,
                rejected_backup_sha256=case.rejected_backup_sha256,
                rejected_live_sha256=case.rejected_live_sha256,
                rejected_source_sha256=case.rejected_source_sha256,
                verified_original=case.source_backup.hex() if case.source_backup is not None else None,
                backup=case.backup.hex() if case.backup is not None else None,
                expected_live=case.live.hex() if case.live is not None else None, review=report)
    body = json.dumps(data, sort_keys=True).encode()
    contents = json.dumps(dict(sha256=guard.digest(body), data=data), indent=2).encode()
    path = folder / f"save-review-{uuid4().hex}.json"
    guard.publish(path, contents)
    recheck(case)
    guard.invalidate_plans()
    if guard.read_file(path, len(contents)) != contents or _records() != case.records:
        raise ValueError("Archive or reservation changed")
    for marker, raw, dev, ino, changed in case.records:
        info = marker.lstat()
        if (info.st_dev, info.st_ino, info.st_ctime_ns) != (dev, ino, changed) or guard.read_file(marker) != raw:
            raise ValueError("Reservation replaced")
        if case.state == "RESERVATION_CORRUPTED":
            # Preserve unknown records in place under a unique inactive name.
            retired = marker.parent / uuid4().hex
            retired.mkdir(mode=0o700)
            marker.rename(retired / marker.name)
        else:
            marker.unlink()
        try:
            if case.state == "RESERVATION_CORRUPTED":
                guard.sync_directory(retired)
            guard.sync_directory(marker.parent)
        except OSError:
            if not guard.blocked():
                guard.publish(marker, raw)
            raise
    return path
