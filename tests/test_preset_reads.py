"""Exercise preset reads on the real worker with an isolated demo endpoint."""
from importlib.resources import files
import json
from time import monotonic, sleep

import pytest

pytest.importorskip("PySide6.QtCore")
from nux import protocol
from nux.demo import DemoTransport
from nux.gui_session import Session
from nux.profile import ProfileStore


def preset(i):
    """Replay exact stored frames, including byte-identical duplicate replies."""
    bank = json.loads(files("nux").joinpath("demo_bank.json").read_bytes())
    return bytes.fromhex("F0 43 58 70 0B 02") + bytes([i]) + bytes.fromhex(bank[i]) + b"\xf7"


class Endpoint(DemoTransport):
    def __init__(self):
        super().__init__()
        self.sent = []
        self.after_send = None

    def send(self, packet):
        self.sent.append(packet)
        super().send(packet)
        if self.after_send:
            self.after_send(packet)


@pytest.fixture
def rig():
    midi = Endpoint()
    worker = Session(True, lambda: midi)
    worker.start()
    try:
        end = monotonic() + 3
        while not worker.session_id:
            assert monotonic() < end
            sleep(.005)
        midi.sent.clear()
        yield worker, midi
    finally:
        worker.stop.set()
        assert worker.wait(3000)


def test_read_bank_and_identical_comparison(rig, monkeypatch, tmp_path):
    worker, midi = rig
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    store = ProfileStore("default", demo=True)
    store.update_settings(interaction_mode="interactive")
    original = store.path.read_bytes()
    bank = worker.request_stored_bank().result(3)
    assert bank.status == "complete" and bank.session_id == worker.session_id
    assert [(s.index, s.status, s.snapshot.payload) for s in bank.slots] == [
        (i, "read", preset(i)[7:-1]) for i in range(7)]
    diff = worker.request_active_comparison().result(3)
    assert diff.status == "complete" and diff.differences == ()
    assert midi.sent == [protocol.stored_request(i) for i in range(7)] + [
        protocol.LIVE_REQUEST, protocol.stored_request(0), protocol.LIVE_REQUEST]
    assert midi.index == 0 and store.path.read_bytes() == original


@pytest.mark.parametrize("invalid", ["wrong slot", "duplicate previous", "short", "invalid byte", "absent"])
def test_bad_reply_leaves_partial_bank_without_retry(rig, invalid):
    worker, midi = rig

    def damage(packet):
        if packet == protocol.stored_request(3):
            raw = midi.queue.pop()
            if invalid == "wrong slot":
                midi.queue.append(preset(6))
            elif invalid == "duplicate previous":
                midi.queue.append(preset(2))
            elif invalid == "short":
                midi.queue.append(raw[:-2] + raw[-1:])
            elif invalid == "invalid byte":
                midi.queue.append(raw[:10] + b"\x80" + raw[11:])

    midi.after_send = damage
    bank = worker.request_stored_bank().result(3)
    assert bank.status == "partial" and "Timed out" in bank.reason
    assert [s.status for s in bank.slots] == ["read"] * 3 + ["unread"] * 4
    assert all(s.snapshot is None for s in bank.slots[3:])
    assert worker.wait(3000)
    assert midi.sent == [protocol.stored_request(i) for i in range(4)]
    with pytest.raises(RuntimeError, match="No active session"):
        worker.request_stored_bank()


def test_duplicate_and_unrelated_replies_before_valid_reply(rig):
    worker, midi = rig

    def duplicate(packet):
        if packet == protocol.stored_request(2):
            midi.queue.appendleft(preset(1))
            midi.queue.append(preset(2))

    midi.after_send = duplicate
    bank = worker.request_stored_bank().result(3)
    assert [s.snapshot.payload for s in bank.slots] == [preset(i)[7:-1] for i in range(7)]
    assert midi.sent == [protocol.stored_request(i) for i in range(7)]


def test_bank_context_loss_retains_stale_observations(rig):
    worker, midi = rig

    def changed(packet):
        if packet == protocol.stored_request(1):
            midi.queue.appendleft(protocol.program_change(0))

    midi.after_send = changed
    bank = worker.request_stored_bank().result(3)
    assert bank.status == "partial" and "context" in bank.reason
    assert [s.status for s in bank.slots] == ["stale"] * 2 + ["unread"] * 5
    assert bank.slots[1].snapshot.payload == preset(1)[7:-1]
    assert midi.sent == [protocol.stored_request(i) for i in range(2)]


@pytest.mark.parametrize("change", ["session stopped", "session changed", "silent slot", "PC same slot", "live edit", "missing stored"])
def test_inconsistent_comparison_has_no_diff(rig, change):
    worker, midi = rig

    def changed(packet):
        if packet == protocol.stored_request(0):
            if change == "session stopped":
                worker.stop.set()
            elif change == "session changed":
                worker._executor.session_id = "replacement"
            elif change == "silent slot":
                midi.index = 6
            elif change == "PC same slot":
                midi.queue.appendleft(protocol.program_change(0))
            elif change == "live edit":
                midi.payload[127] ^= 1
            else:
                midi.queue.clear()

    midi.after_send = changed
    diff = worker.request_active_comparison().result(3)
    assert diff.status == ("failed" if change == "missing stored" else "stale")
    assert diff.reason and diff.differences is None
    expected = [protocol.LIVE_REQUEST, protocol.stored_request(0)]
    if change in ("silent slot", "live edit"):
        expected.append(protocol.LIVE_REQUEST)
    assert midi.sent == expected


def test_all_bytes_and_independent_model_labels(rig):
    worker, midi = rig
    midi.index = 6
    stored = bytearray(midi.bank[6])
    stored[3] = 1  # Jazz Clean
    midi.bank[6] = bytes(stored)
    midi.payload[:] = [b ^ 1 for b in stored]
    midi.payload[3] = 6  # Hiwire
    diff = worker.request_active_comparison().result(3)
    assert diff.status == "complete" and midi.index == diff.live.index == diff.stored.index == 6
    assert [(f.offset, f.live_raw, f.stored_raw) for f in diff.differences] == [
        (i, midi.payload[i], stored[i]) for i in range(128)]
    control = diff.differences[32]
    assert control.live_label == "AMP · Hiwire · Presence"
    assert control.stored_label == "AMP · Jazz Clean · Bright"
    assert diff.differences[127].live_label is diff.differences[127].stored_label is None
    assert midi.sent == [protocol.LIVE_REQUEST, protocol.stored_request(6), protocol.LIVE_REQUEST]


def test_disconnect_closes_session_and_retains_stale_slots(rig):
    worker, midi = rig

    def disconnect(packet):
        if packet == protocol.stored_request(2):
            raise OSError("USB disconnected")

    midi.after_send = disconnect
    bank = worker.request_stored_bank().result(3)
    assert bank.status == "partial" and "USB disconnected" in bank.reason
    assert [s.status for s in bank.slots] == ["stale"] * 2 + ["unread"] * 5
    assert worker.wait(3000)
    assert midi.sent == [protocol.stored_request(i) for i in range(3)]


@pytest.mark.parametrize("bank", [True, False], ids=["bank", "comparison"])
def test_pc_queued_behind_final_reply_invalidates_result(rig, bank):
    worker, midi = rig

    def change_after_reply(packet):
        final = (packet == protocol.stored_request(6) if bank else
                 packet == protocol.LIVE_REQUEST and midi.sent.count(packet) == 2)
        if final:
            midi.index = 1
            midi.queue.append(protocol.program_change(1))

    midi.after_send = change_after_reply
    if bank:
        result = worker.request_stored_bank().result(3)
        assert result.status == "partial"
        assert [s.status for s in result.slots] == ["stale"] * 7
    else:
        result = worker.request_active_comparison().result(3)
        assert result.status == "stale" and result.differences is None
    assert "context changed" in result.reason
