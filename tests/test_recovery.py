"""Offline interrupted Save tests. No discovery or real port access."""
from collections import Counter
from contextlib import nullcontext
from dataclasses import replace
from itertools import product
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Event

import pytest

from nux import protocol as p, recovery as review, recovery_store as store, transport
from nux.bluetooth import save_guard as guard
from nux.demo import DemoTransport
from nux.models import StoredPreset
from test_bluetooth_protected_save import make_plan, verified, frames
from test_bluetooth_transport import Fake

ADDRESS = "11:22:33:44:55:66"
READS = [p.LIVE_REQUEST, *map(p.stored_request, range(7)), p.LIVE_REQUEST] * 2


@pytest.fixture
def copy(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    drive = tmp_path / "external"
    drive.mkdir()
    backup = verified(make_plan(), drive)
    return backup


@pytest.fixture
def case(copy):
    with guard.saving(guard.available(), copy, ADDRESS):
        copy.reserve()
    return store.inspect()


def test_partition():
    counts = Counter()
    for t in range(7):
        bank = tuple(StoredPreset(i, bytes([i])*128) for i in range(7))
        expected = bank[:t] + (StoredPreset(t, b"Z"+bank[t].payload[1:]),) + bank[t+1:]
        third = StoredPreset(t, bank[t].payload[:-1]+b"\x7f")
        for mask, target in product(range(64), (bank[t], expected[t], third)):
            other = iter(mask >> j & 1 for j in range(6))
            actual = tuple(target if i == t else StoredPreset(i, bytes(128)[:-1]+b"\x7e")
                           if next(other) else s for i, s in enumerate(bank))
            counts[review.classify(bank, expected, actual, t)] += 1
        assert review.classify(bank, expected, (), t) == "INCOMPLETE_BANK"
    assert counts == dict(EXPECTED_BANK_MATCH=7, ORIGINAL_BANK_MATCH=7, TARGET_SLOT_MISMATCH=7,
                          OTHER_SLOTS_CHANGED=84, MULTIPLE_DIFFERENCES=1239)


def test_external_evidence_and_relocation(case, copy):
    assert case.verified and case.intended[0].payload == copy.plan.live.payload
    marker, hold = guard.markers()
    assert marker.read_bytes() == hold.read_bytes()
    for path in marker.parent.iterdir():
        assert case.live not in path.read_bytes() and case.live.hex() not in path.read_text()
    moved = copy.path.rename(copy.path.with_name("moved"))
    assert store.inspect().backup_state == "BACKUP_MISSING"
    assert store.inspect(moved).verified
    copy.path.write_bytes(copy.contents+b" ")
    assert store.inspect().backup_state == "BACKUP_CHANGED"
    marker.unlink()
    assert guard.blocked() and store.inspect(moved).verified
    with pytest.raises(ValueError):
        store.recheck(case)


def unverified(case, folder, **kwargs):
    return review.resolve(case, None, "CLOSED_UNVERIFIED", folder, confirmed=True, **kwargs)


@pytest.mark.parametrize("fault", ["unknown", "bad_slot", "empty", "truncated", "duplicate", "legacy"])
def test_old_records(copy, fault, tmp_path):
    path = guard.pending_path()
    path.parent.mkdir(parents=True)
    raw = json.dumps(dict(session="old", revision=2, slot=1, backup=str(copy.path),
                          expected_live=copy.plan.live.payload.hex()))
    data = {"unknown": '{"version":2}', "bad_slot": raw.replace('"slot": 1', '"slot": true'),
            "empty": "", "truncated": raw[:-1], "duplicate": '{"slot": 2,'+raw[1:]}.get(fault, raw)
    path.write_text(data)
    case = store.inspect(copy.path)
    assert case.state == ("LEGACY_RESERVATION" if fault == "legacy" else "RESERVATION_CORRUPTED")
    assert bool(case.intended) == (fault == "legacy")
    assert not case.verified
    with pytest.raises(ValueError):
        unverified(case, tmp_path)
    assert guard.blocked()
    archive = unverified(case, tmp_path, repeated=True)
    result = json.loads(archive.read_bytes())["data"]
    assert bytes.fromhex(result["reservation"][path.name]).decode() == data
    assert result["history"] == "partial_unknown" and not guard.blocked()
    path.write_text(data)
    with pytest.raises(ValueError):
        unverified(case, tmp_path, repeated=True)
    assert guard.blocked()


def test_drive_lost_and_archive_error(case, tmp_path, monkeypatch):
    case.source.parent.rename(tmp_path / "offline")
    missing = store.inspect()
    assert not missing.verified
    with pytest.raises(ValueError, match="ARCHIVE_FAILED"):
        unverified(missing, case.source.parent, repeated=True)
    assert not case.source.parent.exists() and guard.blocked()
    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", lambda *_: (_ for _ in ()).throw(OSError("full")))
        with pytest.raises(ValueError, match="ARCHIVE_FAILED"):
            unverified(missing, tmp_path, repeated=True)
    assert guard.blocked()
    path = unverified(missing, tmp_path, repeated=True)
    data = json.loads(path.read_text())["data"]
    assert data["backup"] is data["expected_live"] is None
    assert not guard.blocked()


def test_interrupted_retirement(case, tmp_path, monkeypatch):
    original = Path.unlink

    def interrupt(path):
        if path == guard.markers()[1]:
            raise SystemExit
        original(path)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", interrupt)
        with pytest.raises(SystemExit):
            unverified(case, tmp_path, repeated=True)
    assert not guard.pending_path().exists() and guard.blocked()
    assert len(list(tmp_path.glob("save-review-*.json"))) == 1
    with pytest.raises(ValueError):
        unverified(case, tmp_path, repeated=True)
    unverified(store.inspect(), tmp_path, repeated=True)
    assert store.inspect().state == "NO_PENDING_OPERATION"


def test_concurrent_process_and_stale_permission(copy, tmp_path):
    epoch = guard.available()
    with guard.saving(guard.available(), copy, ADDRESS):
        copy.reserve()
    case = store.inspect()
    with guard.lock():
        result = subprocess.run([sys.executable, "-B", "-c",
                                 "from nux.bluetooth.save_guard import lock\nwith lock(): pass"],
                                capture_output=True, text=True)
        assert result.returncode and "OPERATION_BUSY" in result.stderr
        with pytest.raises(ValueError, match="BUSY"):
            unverified(case, tmp_path, repeated=True)
    with guard.lock(session=True, editing=True), pytest.raises(ValueError, match="BUSY"):
        review.verify(case, "usb", None, Event(), print)
    with pytest.raises(ValueError, match="Unresolved"):
        with guard.saving(epoch, copy):
            pytest.fail()
    unverified(case, tmp_path, repeated=True)
    with pytest.raises(ValueError, match="stale"), guard.saving(epoch, copy):
        pytest.fail()
    with guard.saving(guard.available(), copy):
        pass


def test_bluetooth_wire(case, monkeypatch):
    fake = Fake(monkeypatch)
    monkeypatch.setattr(review.connection, "manager", lambda **kw: nullcontext(fake.link))
    fake.respond = lambda packet: frames(make_plan(3).live if packet == p.LIVE_REQUEST
                                         else case.intended[packet[6]])
    result = review.verify(case, "bluetooth", ADDRESS, Event(), print)
    assert fake.actions == [0, 1, *READS, "close1", "close0"]
    assert result.current == case.intended and result.identity == "COMPATIBLE_HINT"
    assert review.decision(case, result) == "CLOSED_MATCH"


@pytest.mark.parametrize("fault", ["cancel", "timeout", "malformed", "lost", "cc", "active", "live",
                                   "different", "match", "original", "accept", "rotated"])
def test_review_and_decision(case, monkeypatch, tmp_path, fault):
    midi = DemoTransport()
    midi.bank = [s.payload for s in (case.original if fault == "original" else case.intended)]
    midi.index = 5
    if fault == "accept":
        midi.bank[6] = bytes(128)
    sent, stop = [], Event()
    transmit = midi.send

    def send(packet):
        sent.append(packet)
        if len(sent) == 10:
            if fault == "active":
                midi.index = 6
            if fault == "live":
                midi.payload[127] ^= 1
            if fault == "different":
                midi.bank[1] = bytes(128)
            if fault == "cancel":
                stop.set()
            if fault == "lost":
                raise OSError
            if fault == "timeout":
                return
            if fault == "malformed":
                midi.queue.append(b"\xf0\x01\xf7")
            if fault == "cc":
                midi.queue.append(p.gain_change(39))
        transmit(packet)

    midi.send = send
    monkeypatch.setattr(review, "_connect", lambda *_: nullcontext(midi))
    kind = "usb" if fault != "rotated" else "bluetooth"
    result = review.verify(case, kind, "other", stop, print)
    assert sent == READS[:len(sent)]
    if fault in ("match", "original", "accept", "rotated"):
        assert sent == READS and result.identity == "DEVICE_IDENTITY_UNCERTAIN"
        action = review.decision(case, result)
        assert action == ("CLOSED_CURRENT_STATE_ACCEPTED" if fault == "accept" else "CLOSED_USER_ATTESTED")
        assert not review.decision(case, replace(result, identity="DEVICE_MISMATCH"))
        with pytest.raises(ValueError):
            review.resolve(case, result, action, tmp_path, confirmed=True)
        assert guard.blocked()
        archive = review.resolve(case, result, action, tmp_path, confirmed=True, same_device=True,
                                 target="other", stop=stop, progress=print)
        body = json.loads(archive.read_text())["data"]
        assert body["review"]["decision"] == action and body["review"]["same_device_attested"]
        assert len(body["review"]["passes"]) == 2 and body["history"] == "partial_unknown"
        assert sent == READS*2 and not guard.blocked() and case.source.read_bytes() == case.backup
        report = json.dumps(review.diagnostic(case, result))
        assert case.live.hex() not in report and ADDRESS not in report and str(tmp_path) not in report
        return
    assert result.status == {"timeout": "INCOMPLETE_BANK", "malformed": "INCOMPLETE_BANK",
                             "lost": "CONNECTION_LOST", "cancel": "CANCELLED"}.get(fault, "UNSTABLE_BANK")
    assert not review.decision(case, result) and guard.blocked()


def test_output_filter():
    midi = transport.MidiTransport(None, None, None, None)
    with transport.read_only():
        for packet in (p.program_change(0), p.gain_change(40), p.bluetooth_save(1), p.TUNER_OFF,
                       p.DRUM_STATE_REQUEST, p.TUNER_ON, p.PREFIX+b"\x0b\x01\x01"+bytes(127)+b"\xf7"):
            with pytest.raises(PermissionError):
                midi.send(packet)


@pytest.mark.parametrize("stage", [1, 2, 3])
def test_crash_after_publish(copy, monkeypatch, stage):
    publish = guard.publish
    writes = []

    def crash(path, raw):
        publish(path, raw)
        writes.append(path)
        if len(writes) == stage:
            raise SystemExit

    monkeypatch.setattr(guard, "publish", crash)
    with pytest.raises(SystemExit):
        copy.reserve()
    assert guard.blocked() and store.inspect().verified == (stage == 3)
    assert copy.path.read_bytes() == copy.contents


def test_retention(copy):
    for _ in range(3):
        copy.reserve()
        copy.complete()
        assert list(copy.path.parent.iterdir()) == [copy.path]
        assert not guard.blocked()


def test_changed_evidence(case):
    guard.pending_path().write_bytes(b"bad")
    changed = store.inspect()
    assert changed.state == "RESERVATION_CORRUPTED" and not changed.verified
    assert changed.live == case.live and changed.original == case.original
    for path in guard.markers():
        path.write_text('{"version":4}')
    assert store.inspect().state == "RESERVATION_CORRUPTED"


def test_archive_recheck(case, tmp_path, monkeypatch):
    publish = guard.publish

    def break_file(path, data):
        publish(path, data)
        if path.name.startswith("save-review-"):
            path.write_bytes(b"bad")

    monkeypatch.setattr(guard, "publish", break_file)
    with pytest.raises(ValueError, match="ARCHIVE_FAILED"):
        unverified(case, tmp_path, repeated=True)
    assert guard.blocked() and case.source.read_bytes() == case.backup


def assert_private_bytes_absent(document, marker):
    # Inspect every nested string including encoded envelopes, independent of JSON escaping.
    if isinstance(document, dict):
        for key, value in document.items():
            assert_private_bytes_absent(key, marker)
            assert_private_bytes_absent(value, marker)
    elif isinstance(document, list):
        for value in document:
            assert_private_bytes_absent(value, marker)
    elif isinstance(document, str):
        raw = document.encode()
        while raw:
            assert marker not in raw and marker.hex().encode() not in raw.lower()
            try:
                raw = bytes.fromhex(raw.decode())
            except ValueError:
                break


@pytest.mark.parametrize("moved", [False, True])
def test_archive_exact_verified_bank(case, moved, tmp_path):
    if moved:
        case = store.inspect(case.source.rename(tmp_path / "relocated.json"))
    data = json.loads(unverified(case, tmp_path, repeated=True).read_bytes())["data"]
    assert data["backup_state"] == "VERIFIED"
    assert bytes.fromhex(data["backup"]) == case.backup
    assert bytes.fromhex(data["expected_live"]) == case.live


@pytest.mark.parametrize("kind", ["text", "binary", "invalid_json", "another_bank", "corrupt_original",
                                  "bad_live", "short_live"])
def test_archive_rejects_foreign_bytes(case, kind, tmp_path):
    marker = b"PRIVATE-candidate-73afc291"
    path = tmp_path / "candidate"
    if kind == "another_bank":
        from nux import files
        files.export_bank(make_plan(index=1).bank, path)
        bank = json.loads(path.read_text())
        bank["timestamp"] = marker.decode()
        path.write_text(json.dumps(bank))
        assert files.load_bank(path).presets != case.original
    elif kind == "corrupt_original":
        path = case.source
        path.write_bytes(case.backup[:100] + marker)
    elif kind.endswith("live"):
        path = case.source.with_name(f".save-{case.operation}.live")
        path.write_bytes(marker.ljust(128, b"!") if kind == "bad_live" else marker)
    else:
        path.write_bytes({"text": b"memo ", "binary": b"\xff\x00", "invalid_json": b'{"bad":"'}[kind] + marker)
    before = path.read_bytes()
    rejected = store.inspect(path if path.parent == tmp_path else None)
    assert not rejected.verified
    if kind.endswith("live"):
        assert rejected.live is None and rejected.backup == case.backup
    else:
        assert rejected.backup is None and rejected.backup_state == "BACKUP_CHANGED"
    report = review.diagnostic(rejected, None)
    assert_private_bytes_absent(report, marker)
    assert str(path) not in json.dumps(report) and case.live.hex() not in json.dumps(report)
    with pytest.raises(ValueError):
        unverified(rejected, tmp_path)
    with pytest.raises(ValueError, match="ARCHIVE_FAILED"):
        unverified(rejected, tmp_path / "absent", repeated=True)
    assert guard.blocked()
    archive = json.loads(unverified(rejected, tmp_path, repeated=True).read_bytes())
    assert_private_bytes_absent(archive, marker)
    data = archive["data"]
    assert data["history"] == "partial_unknown" and data["review"]["decision"] == "CLOSED_UNVERIFIED"
    if kind.endswith("live"):
        assert data["expected_live"] is None and data["rejected_live_sha256"] == guard.digest(before)
        assert bytes.fromhex(data["backup"]) == case.backup
    else:
        assert data["backup"] is None and data["rejected_backup_sha256"] == guard.digest(before)
        assert bytes.fromhex(data["expected_live"]) == case.live
        if kind != "corrupt_original":
            assert bytes.fromhex(data["verified_original"]) == case.backup
    assert not guard.blocked() and path.read_bytes() == before


@pytest.mark.parametrize("valid", [True, False])
def test_legacy_archive_reference_only(copy, tmp_path, valid):
    marker = b"Legacy-foreign-e14b7d"
    path = guard.pending_path()
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(dict(session="old", revision=1, slot=1, backup=str(copy.path),
                                    expected_live=copy.plan.live.payload.hex())))
    if not valid:
        copy.path.write_bytes(marker)
    case = store.inspect(copy.path)
    data = json.loads(unverified(case, tmp_path, repeated=True).read_bytes())["data"]
    assert data["backup_state"] == ("REFERENCE_ONLY" if valid else "BACKUP_CHANGED")
    assert data["backup"] == (copy.contents.hex() if valid else None)
    assert_private_bytes_absent(data, marker)


@pytest.mark.parametrize("sidecar", [True, False])
def test_rejected_candidate_replacement_blocks_closure(case, tmp_path, sidecar):
    path = case.source.with_name(f".save-{case.operation}.live") if sidecar else case.source
    path.write_bytes(b"rejected A")
    before = store.inspect()
    path.write_bytes(b"rejected B")
    with pytest.raises(ValueError, match="changed"):
        unverified(before, tmp_path, repeated=True)
    assert guard.blocked() and not list(tmp_path.glob("save-review-*"))
