"""Offline active Save contract with fake BlueZ, MIDI and independent flash payloads."""
from dataclasses import replace

import pytest

from nux import files, protocol as p
from nux.bluetooth import save_guard
from nux.active_save import _send_rechecked, validate_bluetooth_save
from nux.bluetooth.transport import open_ports
from nux.device import Device
from nux.models import LiveState, StoredPreset
from nux.preset_reads import BankSlot, PresetBank, PresetComparison, compare_bytes
from nux.preset_save import SaveBaseline, SaveContext, SaveIntent, plan_save
from test_bluetooth_transport import Fake

SAVE = bytes.fromhex("F0 43 58 70 75 01 30 00 F7")
# First physical slot-1 Save, 28 December 2026. No field semantics inferred.
REPLY = bytes.fromhex("F0 43 58 70 75 03 30 00 00 00 00 00 00 00 F7")
# Slot 2 physical replay. The CC preceded the SysEx in the application log.
REPLY_2 = bytes.fromhex("F0 43 58 70 75 03 30 01 00 00 00 00 00 00 F7")
NOTICE_2 = bytes.fromhex("B0 7F 01")
NOTICE = bytes.fromhex("B0 7F 00")
UNKNOWN = bytes.fromhex("F0 43 58 70 75 03 30 00 F7")


def payload(gain=40, model=1):
    data = bytearray(range(128))
    data[3] = model
    data[27] = gain
    return bytes(data)


def make_plan(index=0, gain=39, model=1, edits=None):
    context = SaveContext("offline", 1, index)
    intent = SaveIntent(index + 1, context, "save_current_live_to_active_slot")
    bank = PresetBank("offline", tuple(
        BankSlot(i, "read", StoredPreset(i, payload(40, model) if i == index else bytes([i])*128))
        for i in range(7)), "complete")
    stored = bank.slots[index].snapshot
    data = bytearray(payload(gain, model))
    for offset, value in (edits or {}).items():
        data[offset] = value
    live = LiveState(index, bytes(data))
    comparison = PresetComparison("offline", "complete", live, stored, compare_bytes(live, stored))
    return plan_save(intent, SaveBaseline(context, comparison, context, bank), context)


def verified(plan, tmp_path):
    path = tmp_path / "bluetooth.json"
    files.export_bank(plan.bank, path)
    return save_guard.VerifiedCopy(path, files.load_bank(path), path.read_bytes(), plan)


@pytest.fixture(autouse=True)
def isolate(monkeypatch, tmp_path):
    monkeypatch.setattr(save_guard, "pending_path", lambda: tmp_path / "attempted")


@pytest.fixture
def backup(tmp_path):
    return verified(make_plan(), tmp_path)


def frames(snapshot):
    cmd = 12 if isinstance(snapshot, LiveState) else 11
    return [p.PREFIX + bytes([cmd, 2, snapshot.index, 48+i]) + snapshot.payload[start:start+50] + b"\xf7"
            for i, start in enumerate((0, 50, 100))]


@pytest.mark.parametrize("plan", [
    make_plan(gain=40), make_plan(edits={127: 0}),
    replace(make_plan(), stored=make_plan(index=1).stored),
    replace(make_plan(), live=make_plan(index=1).live),
    replace(make_plan(), intent=replace(make_plan().intent, target_slot=2)),
    replace(make_plan(), differences=()),
])
def test_invalid_plan(plan):
    with pytest.raises(ValueError):
        validate_bluetooth_save(plan)


@pytest.mark.parametrize("index", [-1, 7, True, 1.0, None])
def test_invalid_index(index):
    with pytest.raises(ValueError):
        p.bluetooth_save(index)


@pytest.mark.parametrize("fault", [
    "missing", "wrong_index", "duplicate", "conflict", "duplicate_cc",
    None, "send", "lost", "timeout", "partial", "slot", "unknown", "mismatch", "active", "other", "late",
])
def test_single_protected_attempt(monkeypatch, fault, backup):
    radio = Fake(monkeypatch)
    plan = backup.plan
    marker = save_guard.pending_path()
    bank = [slot.snapshot for slot in plan.bank.slots]

    def respond(packet):
        if packet == p.LIVE_REQUEST:
            if marker.exists() and fault == "active":
                return frames(replace(plan.live, index=1))
            return frames(plan.live)
        if packet == SAVE:
            assert '"slot": 1' in marker.read_text()
            bank[0] = StoredPreset(0, plan.live.payload)
            if fault == "send":
                raise OSError("Uncertain send")
            if fault == "unknown":
                return [UNKNOWN]
            if fault == "other":
                bank[6] = StoredPreset(6, bytes(128))
            if fault == "mismatch":
                bank[0] = StoredPreset(0, plan.live.payload[:-1]+b"\0")
            if fault == "missing":
                return [NOTICE]
            if fault == "wrong_index":
                return [REPLY[:7] + b"\x01" + REPLY[8:]]
            if fault == "duplicate":
                return [REPLY, REPLY]
            if fault == "duplicate_cc":
                return [NOTICE, NOTICE, REPLY]
            if fault == "conflict":
                return [p.gain_change(42), REPLY]
            return [NOTICE, REPLY]
        assert packet == p.stored_request(packet[6])
        if fault == "lost":
            raise OSError("Lost during stored read")
        if fault == "timeout":
            return []
        if fault == "partial":
            return frames(bank[0])[:-1]
        if fault == "slot":
            return frames(bank[1])
        if fault == "late":
            return [UNKNOWN]
        return frames(bank[packet[6]])

    radio.respond = respond
    waits = []
    with open_ports(radio.link) as midi:
        dev = Device(midi, timeout=.1, pause=waits.append)
        with dev.serialized():
            assert dev.live() == plan.live
            def unchanged():
                if dev.events:
                    raise ValueError("Unexpected control during Save")

            result = _send_rechecked(dev, plan, unchanged, backup=backup)
        assert marker.exists() == bool(fault) and radio.actions.count(SAVE) == 1
        assert waits == ([] if fault == "send" else [.5])
        assert not any(raw[4:6] == b"\x0b\x01" for raw in radio.actions[2:])
        if fault:
            assert result.status == "partial_unknown" and result.session_lost
            if fault == "unknown":
                assert result.response == UNKNOWN
            if fault == "mismatch":
                assert [item.offset for item in result.differences] == [127]
            if fault == "other":
                assert result.bank_readback == tuple(bank)
            return
        assert result.status == "confirmed" and result.response == REPLY
        assert result.bank_readback == tuple(bank)
        assert result.readback.payload == plan.live.payload
        assert radio.actions[2:] == [p.LIVE_REQUEST, SAVE, p.stored_request(0), p.LIVE_REQUEST,
                                     *map(p.stored_request, range(7)), p.LIVE_REQUEST]
        with pytest.raises(PermissionError):
            _send_rechecked(dev, plan, lambda: None, backup=backup)


def test_no_passthrough_or_unguarded_packet(monkeypatch, backup):
    radio = Fake(monkeypatch)
    plan = backup.plan
    radio.respond = lambda _: frames(plan.live)
    with open_ports(radio.link) as midi:
        dev = Device(midi)
        with pytest.raises(PermissionError):
            midi.send(SAVE)
        with pytest.raises(PermissionError):
            midi.send_protected_save(SAVE, plan, backup, pytest.fail)
        dev.live()
        for raw in (SAVE[:-2]+b"\x01\xf7", SAVE[:-1]+b"\0\xf7", SAVE[:-1], bytearray(SAVE)):
            with pytest.raises(PermissionError):
                midi.send_protected_save(raw, plan, backup, pytest.fail)
        with pytest.raises(ValueError):
            _send_rechecked(dev, plan, lambda: None)
        radio.emit(p.program_change(1))
        radio.emit(p.program_change(0))
        with pytest.raises(OSError):
            _send_rechecked(dev, plan, lambda: None, backup=backup)
    assert radio.actions[2:-2] == [p.LIVE_REQUEST]


@pytest.mark.parametrize("race_with", ["midi", "reservation", "backup"])
def test_race_after_reservation_blocks_tx(monkeypatch, backup, race_with):
    radio = Fake(monkeypatch)
    plan = backup.plan
    radio.respond = lambda _: frames(plan.live)
    with open_ports(radio.link) as midi:
        dev = Device(midi)
        dev.live()
        reserve = save_guard.VerifiedCopy.reserve

        def race(backup):
            reserve(backup)
            if race_with == "midi":
                radio.emit(p.gain_change(40))
            elif race_with == "reservation":
                save_guard.pending_path().write_text("changed")
            else:
                backup.path.write_bytes(b"changed")

        monkeypatch.setattr(save_guard.VerifiedCopy, "reserve", race)
        result = _send_rechecked(dev, plan, lambda: None, backup=backup)
        assert result.status == "partial_unknown" and result.session_lost
    assert radio.actions[2:-2] == [p.LIVE_REQUEST]


@pytest.mark.parametrize("fault", ["used", "corrupt", "mismatch", "foreign", "missing", "reserve"])
def test_refuse_invalid_backups_or_replay(monkeypatch, fault, backup):
    radio = Fake(monkeypatch)
    plan = backup.plan
    radio.respond = lambda _: frames(plan.live)
    if fault == "used":
        backup.reserve()
    elif fault == "corrupt":
        backup.path.write_bytes(b"invalid")
    elif fault == "missing":
        backup.path.unlink()
    elif fault == "mismatch":
        path = backup.path.with_name("different")
        files.export_bank(make_plan(model=2).bank, path)
        backup = save_guard.VerifiedCopy(path, files.load_bank(path), path.read_bytes(), plan)
    elif fault == "foreign":
        backup = replace(backup, plan=make_plan())
    elif fault == "reserve":
        monkeypatch.setattr(save_guard, "pending_path", lambda: backup.path / "marker")
    with open_ports(radio.link) as midi:
        dev = Device(midi)
        dev.live()
        with pytest.raises((OSError, ValueError)):
            _send_rechecked(dev, plan, lambda: None, backup=backup)
    assert radio.actions[2:-2] == [p.LIVE_REQUEST]


@pytest.mark.parametrize("index", range(7))
@pytest.mark.parametrize("edits", [{}, {28: 22, 29: 55}, {0: 77}, {3: 65}, {3: 6},
                                   {3: 6, 4: 66, 63: 10, 71: 50, 120: 88}])
def test_active_save(index, edits, tmp_path, monkeypatch):
    plan = make_plan(index, gain=40 if edits else 39, edits=edits)
    backup = verified(plan, tmp_path)
    radio = Fake(monkeypatch)
    bank = [slot.snapshot for slot in plan.bank.slots]
    packet = SAVE[:-2] + bytes([index, 247])
    assert p.bluetooth_save(index) == packet

    def respond(raw):
        if raw == p.LIVE_REQUEST:
            return frames(plan.live)
        if raw == packet:
            bank[index] = StoredPreset(index, plan.live.payload)
            if index == 1:
                return [NOTICE_2, REPLY_2]
            # No CC required. Indices 2–6 are simulated.
            return [REPLY[:7] + bytes([index]) + REPLY[8:]]
        assert raw == p.stored_request(raw[6])
        return frames(bank[raw[6]])

    radio.respond = respond
    with open_ports(radio.link) as midi:
        dev = Device(midi, pause=lambda _: None)
        dev.live()
        result = _send_rechecked(dev, plan, lambda: None, backup=backup)
        assert result.status == "confirmed" and result.bank_readback == tuple(bank)
        assert result.readback.payload == plan.live.payload
        assert radio.actions.count(packet) == 1 and not save_guard.pending_path().exists()


@pytest.mark.parametrize("packets", [
    [NOTICE_2, REPLY], [NOTICE, REPLY_2], [NOTICE_2], [REPLY_2, REPLY_2],
    [REPLY_2[:-2] + b"\x01\xf7"], [NOTICE_2, NOTICE_2, REPLY_2],
])
def test_slot_two_rejects_stale_or_conflicting_frames(packets, tmp_path, monkeypatch):
    plan = make_plan(index=1)
    backup = verified(plan, tmp_path)
    radio = Fake(monkeypatch)
    packet = p.bluetooth_save(1)

    def respond(raw):
        if raw == p.LIVE_REQUEST:
            return frames(plan.live)
        if raw == packet:
            return packets
        pytest.fail("Unexpected request after a conflicting response")

    radio.respond = respond
    with open_ports(radio.link) as midi:
        dev = Device(midi, pause=lambda _: None)
        dev.live()

        def guard():
            if dev.events:
                raise ValueError("Conflicting control")

        result = _send_rechecked(dev, plan, guard, backup=backup)
        assert result.status == "partial_unknown" and result.session_lost
        assert radio.actions.count(packet) == 1 and save_guard.pending_path().exists()
