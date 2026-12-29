"""Offline snapshot, bank and restore-preview contracts."""
from dataclasses import replace
import json
from pathlib import Path
import shutil

import pytest

from nux import cli, files, protocol
from nux.demo import DemoTransport
from nux.device import Device
from nux.models import LiveState, StoredPreset
from nux.preset_reads import BankSlot, PresetBank
from nux.profile import ProfileStore


INITIAL = Path(__file__).resolve().parent / "fixtures/legacy-bank.json"


@pytest.fixture
def bank():
    slots = tuple(BankSlot(i, "read", StoredPreset(i, bytes((b + i) % 128 for b in range(128))))
                  for i in range(7))
    return PresetBank("offline-test", slots, "complete")


@pytest.mark.parametrize("cls", [LiveState, StoredPreset])
def test_snapshot_round_trip(tmp_path, cls):
    state = cls(6, bytes(range(128)))
    path = tmp_path / "snapshot.json"
    files.export_snapshot(state, path)
    assert files.load(path) == state
    historical = json.loads(path.read_text())
    for key in ("parameters", "blocks", "effect_fields"):
        del historical[key]
    historical["gain"] = -10
    path.write_text(json.dumps(historical))
    assert files.load(path).gain == state.payload[27]
    with pytest.raises(FileExistsError):
        files.export_snapshot(state, path)
    assert files.load(path) == state


def test_local_workflow(tmp_path, monkeypatch, bank, capsys):
    path = tmp_path / "bank.json"
    slot = tmp_path / "slot.json"
    store = ProfileStore("default", demo=True, config_home=tmp_path)
    store.update_settings(interaction_mode="interactive")
    profile = store.path.read_bytes()
    midi = DemoTransport()
    midi.index = 5
    packets = []
    send = midi.send

    def trace(packet):
        packets.append(packet)
        send(packet)

    midi.send = trace
    dev = Device(midi)
    files.backup(dev, path)
    assert packets == [protocol.LIVE_REQUEST, *(protocol.stored_request(i) for i in range(7)),
                       protocol.LIVE_REQUEST]
    packets.clear()

    def forbidden(*args, **kwargs):
        pytest.fail("Local operation attempted MIDI discovery")

    monkeypatch.setattr(cli.mido, "Backend", forbidden)
    assert files.load_bank(path).device == midi.info
    second = tmp_path / "second.json"
    files.export_bank(bank, second)
    local = files.load_bank(second)
    assert local.presets == tuple(s.snapshot for s in bank.slots)
    assert cli.main(["bank", "extract", str(second), "7", "--output", str(slot)]) == 0
    target = files.load(slot)
    assert target == local.slot(6)
    delta = files.preview_restore(local.slot(0), target)
    assert (delta.source.index, delta.target.index) == (0, 6)
    assert [(d.offset, d.target_raw, d.source_raw) for d in delta.differences] == [
        (i, target.payload[i], local.slot(0).payload[i]) for i in range(128)]
    assert delta.differences[-1].source_label is delta.differences[-1].target_label is None
    assert cli.main(["bank", "preview", str(second), "1", str(slot)]) == 0
    assert "128 different payload bytes" in capsys.readouterr().out
    assert not packets and midi.index == 5 and store.path.read_bytes() == profile


def test_initial_backup_copy(tmp_path):
    before = INITIAL.read_bytes()
    copy = tmp_path / "old.json"
    shutil.copyfile(INITIAL, copy)
    doc = files.load_bank(copy)
    assert doc == files.load_bank(INITIAL)
    assert [s.payload for s in doc.presets] == [bytes(p["payload"]) for p in json.loads(before)["presets"]]
    new = tmp_path / "typed.json"
    files.export_bank(doc, new)
    assert files.load_bank(new) == doc
    obj = json.loads(new.read_bytes())
    assert (obj["kind"], obj["status"]) == ("preset_bank", "complete")
    assert obj["timestamp"] == doc.timestamp
    assert INITIAL.read_bytes() == copy.read_bytes() == before


@pytest.mark.parametrize(("key", "value"), [
    ("kind", "other"), ("schema_version", 2), ("schema_version", True), ("status", "partial"),
    ("slot.kind", "live"), ("slot.status", "stale"), ("slot.schema_version", 2),
    ("slot.preset_index", 1), ("slot.preset_index", -1), ("slot.preset_index", 7),
    ("slot.preset_index", False), ("slot.payload", [0] * 127),
    ("slot.payload", [128] * 128), ("slot.payload", [-1] * 128), ("slot.payload", [True] * 128),
])
def test_invalid_bank(tmp_path, key, value):
    obj = json.loads(INITIAL.read_bytes())
    obj.update(kind="preset_bank", status="complete")
    if key.startswith("slot."):
        obj["presets"][0][key[5:]] = value
    else:
        obj[key] = value
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(obj))
    with pytest.raises(ValueError):
        files.load_bank(path)


def test_missing_slot_duplicate_json_key_and_derived_labels(tmp_path):
    path = tmp_path / "bank.json"
    obj = json.loads(INITIAL.read_bytes())
    slot = obj["presets"][0]
    slot["blocks"] = {"amp": {"model_name": "invented"}}
    obj["presets"].reverse()
    path.write_text(json.dumps(obj))
    doc = files.load_bank(path)
    assert doc.slot(0).blocks["amp"].model_name != "invented"
    for i in (True, -1, 7):
        with pytest.raises(ValueError):
            doc.slot(i)
    path.write_text(path.read_text().replace('"preset_index":', '"preset_index": 0, "preset_index":', 1))
    with pytest.raises(ValueError, match="Duplicate"):
        files.load_bank(path)
    obj["presets"].pop()
    path.write_text(json.dumps(obj))
    with pytest.raises(ValueError):
        files.load_bank(path)


@pytest.mark.parametrize("problem", ["partial", "stale", "unread", "wrong address", "missing", "duplicate"])
def test_full_backup_requires_all_fresh_slots(tmp_path, bank, problem):
    slots = list(bank.slots)
    if problem in ("stale", "unread"):
        slots[0] = replace(slots[0], status=problem)
    elif problem == "wrong address":
        slots[0] = replace(slots[0], index=1)
    elif problem == "missing":
        slots.pop()
    elif problem == "duplicate":
        slots[0] = slots[1]
    result = replace(bank, slots=tuple(slots), status="partial" if problem == "partial" else "complete")
    with pytest.raises(ValueError):
        files.export_bank(result, tmp_path / "new.json")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("failure", ["serialization", "fsync", "link"])
def test_atomic_creation_failure(tmp_path, bank, monkeypatch, failure):
    def fail(*args, **kwargs):
        if failure == "serialization":
            args[1].write("incomplete")
        raise OSError("injected failure")

    if failure == "serialization":
        monkeypatch.setattr(files.json, "dump", fail)
    else:
        monkeypatch.setattr(files.os, failure, fail)
    with pytest.raises(OSError, match="injected"):
        files.export_bank(bank, tmp_path / "new.json")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(("field", "value"), [
    ("kind", "preset_bank"), ("schema_version", 2), ("schema_version", True),
    ("preset_index", True), ("payload", [1.5] * 128),
])
def test_invalid_single_snapshot(tmp_path, field, value):
    obj = {"kind": "live", "schema_version": 1, "preset_index": 0, "payload": [0] * 128}
    obj[field] = value
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps(obj))
    with pytest.raises(ValueError):
        files.load(path)


@pytest.mark.parametrize("case", ["mid-bank PC", "last stored PC", "last live PC", "same-slot PC", "silent slot"])
def test_cli_backup_rejects_changed_context(tmp_path, monkeypatch, capsys, case):
    from contextlib import nullcontext

    midi = DemoTransport()
    packets = []
    send = midi.send

    def change_slot(packet):
        packets.append(packet)
        send(packet)
        if ((case == "last stored PC" and packet == protocol.stored_request(6))
                or (case == "last live PC" and packet == protocol.LIVE_REQUEST and packets.count(packet) == 2)):
            midi.index = 3
            midi.queue.append(protocol.program_change(3))
        elif case in ("mid-bank PC", "same-slot PC", "silent slot") and packet == protocol.stored_request(2):
            midi.index = 0 if case == "same-slot PC" else 3
            if case != "silent slot":
                midi.queue.appendleft(protocol.program_change(midi.index))

    monkeypatch.setattr(midi, "send", change_slot)
    monkeypatch.setattr(cli.transport, "connect", lambda *args: nullcontext(midi))
    path = tmp_path / "new-backup.json"
    assert cli.main(["backup", "--output", str(path)]) == 1
    assert "preset context changed" in capsys.readouterr().err.lower()
    assert not path.exists()
    allowed = {protocol.LIVE_REQUEST, *(protocol.stored_request(i) for i in range(7))}
    assert set(packets) <= allowed
