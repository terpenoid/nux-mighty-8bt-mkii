"""Explicit active-slot Save on the serialized worker with a private fake endpoint."""
from dataclasses import replace
from time import monotonic, sleep

import pytest

pytest.importorskip("PySide6.QtCore")
from nux import protocol
from nux.demo import DemoTransport
from nux.gui_session import Session
from nux.save_backup import UsbBackup


class Endpoint(DemoTransport):
    def __init__(self):
        super().__init__()
        self.index = 5
        self.payload[:] = self.bank[5]
        self.payload[0] ^= 1
        self.sent = []
        self.fault = None
        self.reply = None

    def send(self, packet):
        self.sent.append(packet)
        if packet[4:6] != b"\x0b\x01":
            super().send(packet)
            if self.fault == "missing target" and packet == protocol.stored_request(5):
                self.queue.clear()
            if self.saves and packet == protocol.stored_request(5):
                if self.fault == "disconnect":
                    raise OSError("Disconnected during readback")
                if self.fault == "missing readback":
                    self.queue.clear()
                if self.fault == "post context":
                    self.queue.append(protocol.program_change(5))
            return
        if self.fault == "out":
            raise OSError("OUT submission uncertain")
        assert packet[6] == self.index
        self.bank[self.index] = packet[7:-1] + self.bank[self.index][-1:]
        if self.fault == "mismatch":
            self.bank[5] = self.bank[5][:-1] + bytes([self.bank[5][-1] ^ 1])
        self.reply = bytes.fromhex("f0 43 58 70 0b 03 05 00 00 00 00 00 00 00 f7")
        if self.fault == "wrong slot":
            self.reply = self.reply[:6] + b"\x06" + self.reply[7:]
        if self.fault == "wrong length":
            self.reply = self.reply[:-2] + b"\xf7"
        if self.fault == "wrong format":
            self.reply = self.reply[:-2] + b"\x01\xf7"
        if self.fault != "timeout":
            self.queue.append(self.reply)

    @property
    def saves(self):
        return [packet for packet in self.sent if packet[4:6] == b"\x0b\x01"]


@pytest.fixture
def rig():
    endpoint = Endpoint()
    worker = Session(True, lambda: endpoint)
    worker.start()
    try:
        end = monotonic() + 3
        while not worker.session_id:
            assert monotonic() < end
            sleep(.005)
        yield worker, endpoint
    finally:
        worker.stop.set()
        assert worker.wait(3000)


def test_exact_packet_and_addressed_confirmation(rig, tmp_path):
    worker, midi = rig
    before = midi.bank.copy()
    plan = worker.prepare_active_save(6).result(3)
    backup = UsbBackup(tmp_path / "bank.json", plan)
    assert not midi.saves
    midi.sent.clear()
    result = worker.submit_active_save(plan, backup=backup).result(3)
    packet = bytes.fromhex("f0 43 58 70 0b 01 05") + bytes(midi.payload[:127]) + b"\xf7"
    assert len(packet) == 135
    assert midi.sent == [protocol.stored_request(i) for i in range(7)] + [
        protocol.LIVE_REQUEST, protocol.stored_request(5), protocol.LIVE_REQUEST,
        packet, protocol.stored_request(5)]
    assert result.status == "confirmed" and result.response == midi.reply
    assert result.send_status == "returned" and result.usb_out_completion is None
    assert result.readback.payload == plan.live.payload and result.differences == ()
    assert [i for i in range(7) if before[i] != midi.bank[i]] == [5]
    assert worker.submit_active_save(plan, backup=backup).result(3).status == "failed_before_send"
    assert midi.saves == [packet]


@pytest.mark.parametrize("fault", ["wrong slot", "wrong format", "wrong length", "out",
                                   "timeout", "disconnect", "missing readback", "mismatch", "post context"])
def test_uncertain_attempt_is_never_repeated(rig, fault, tmp_path):
    worker, midi = rig
    plan = worker.prepare_active_save(6).result(3)
    backup = UsbBackup(tmp_path / "bank.json", plan)
    midi.fault = fault
    result = worker.submit_active_save(plan, backup=backup).result(3)
    assert result.status == "partial_unknown" and result.reason
    if fault in ("wrong slot", "wrong format", "wrong length", "mismatch", "post context"):
        assert result.response == midi.reply and result.readback is not None
        assert [d.offset for d in result.differences] == ([127] if fault == "mismatch" else [])
    if fault in ("out", "timeout"):
        assert result.response is None and result.readback is None
    assert result.send_status == ("raised" if fault == "out" else "returned")
    if result.session_lost:
        assert worker.wait(3000)
        with pytest.raises(RuntimeError):
            worker.submit_active_save(plan, backup=backup)
    else:
        assert worker.submit_active_save(plan, backup=backup).result(3).status == "failed_before_send"
    assert len(midi.saves) == 1
    assert all(p == protocol.LIVE_REQUEST or p[4:6] in (b"\x0b\x02", b"\x0b\x01") for p in midi.sent)


@pytest.mark.parametrize("fault", ["last byte", "source", "target", "active", "revision",
                                   "other session", "missing target", "foreign plan"])
def test_rejected_before_send(rig, fault, tmp_path):
    worker, midi = rig
    if fault == "last byte":
        midi.payload[127] ^= 1
    plan = worker.prepare_active_save(6).result(3)
    backup = UsbBackup(tmp_path / "bank.json", plan)
    if fault == "source":
        midi.payload[126] ^= 1
    if fault == "target":
        midi.bank[5] = bytes([midi.bank[5][0] ^ 2]) + midi.bank[5][1:]
    if fault == "active":
        midi.index = 4
    if fault == "revision":
        midi.queue.append(protocol.program_change(5))
    if fault == "other session":
        worker._executor.session_id = "different"
    if fault == "foreign plan":
        plan = replace(plan)
    midi.fault = fault
    result = worker.submit_active_save(plan, backup=backup).result(3)
    assert result.status == "failed_before_send" and result.send_status == "not_attempted"
    if fault == "last byte":
        assert "127" in result.reason
    assert not midi.saves


def test_no_changes_and_inactive_target(rig):
    worker, midi = rig
    midi.payload[:] = midi.bank[5]
    with pytest.raises(ValueError):
        worker.prepare_active_save(5).result(3)
    plan = worker.prepare_active_save(6).result(3)
    midi.sent.clear()
    assert worker.submit_active_save(plan).result(3).status == "no_changes"
    assert midi.sent == []


@pytest.mark.parametrize("side", ["live", "stored"])
def test_each_changed_byte_invalidates_the_issued_plan(side, tmp_path):
    from nux.device import Device
    from nux.executor import SessionExecutor

    midi = Endpoint()
    worker = Session(True)
    dev = Device(midi, on_event=worker.observe)
    worker._executor = SessionExecutor(dev, "default", "demo", lambda: 0, worker.stop.is_set)

    def dispatch(future):
        worker.command(dev, worker.commands.get_nowait())
        return future.result()

    for offset in range(128):
        plan = dispatch(worker.prepare_active_save(6))
        if side == "live":
            midi.payload[offset] ^= 2
        else:
            raw = bytearray(midi.bank[5])
            raw[offset] ^= 2
            midi.bank[5] = bytes(raw)
        result = dispatch(worker.submit_active_save(plan, backup=UsbBackup(tmp_path / f"{offset}.json", plan)))
        assert result.status == "failed_before_send", (side, offset)
    assert not midi.saves


def test_ordinary_worker_operations_cannot_submit_or_reuse_save(rig, tmp_path):
    worker, midi = rig
    plan = worker.prepare_active_save(6).result(3)
    backup = UsbBackup(tmp_path / "bank.json", plan)
    with pytest.raises(TypeError):
        worker.submit_plan(plan)
    assert worker.request_stored_bank().result(3).status == "complete"
    comparison = worker.request_active_comparison().result(3)
    assert comparison.status == "complete"
    worker.request_plan_baseline().result(3)
    target = 11 if comparison.live.gain == 10 else 10
    worker.commands.put_nowait(("scalar", "gain", target, comparison.live, None, worker.pc_serial))
    deadline = monotonic() + 3
    while midi.payload[27] != target:
        assert monotonic() < deadline
        sleep(.005)
    assert worker.submit_active_save(plan, backup=backup).result(3).status == "failed_before_send"
    assert not midi.saves


def test_pc_after_successful_recheck_blocks_save(rig, monkeypatch, tmp_path):
    from nux import gui_session

    worker, midi = rig
    plan = worker.prepare_active_save(6).result(3)
    backup = UsbBackup(tmp_path / "bank.json", plan)
    recheck = gui_session.recheck_save

    def change_after_recheck(*args):
        recheck(*args)
        midi.index = 4
        midi.queue.append(protocol.program_change(4))

    monkeypatch.setattr(gui_session, "recheck_save", change_after_recheck)
    result = worker.submit_active_save(plan, backup=backup).result(3)
    assert result.status == "failed_before_send" and result.send_status == "not_attempted"
    assert "context changed" in result.reason and not midi.saves
