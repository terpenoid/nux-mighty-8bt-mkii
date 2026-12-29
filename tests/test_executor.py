from dataclasses import replace
from importlib.resources import files
import json
from threading import Event
from time import monotonic, sleep

import pytest

from nux import protocol
from nux.blocks import catalog
from nux.demo import DemoTransport
from nux.device import Device
from nux.executor import SessionExecutor
from nux.planner import Records, plan_switch
from nux.profile import MemoryScope
from support import Clock


# Initial AMP is bypassed Hiwire. Jazz Clean Master uses the core Level alias.
WRITES = tuple(bytes((0xB0, cc, value)) for cc, value in [
    (3, 65), (24, 61), (9, 20), (68, 63), (69, 14), (70, 72), (3, 1),
])


class Trace(DemoTransport):
    def __init__(self):
        super().__init__()
        self.payload[3] = 70
        self.packets = []
        self.writes = []
        self.fault = None
        self.at = 0
        self.on_live = lambda: None

    def send(self, packet):
        self.packets.append(packet)
        if packet[0] == 0xB0:
            self.writes.append(packet)
            if len(self.writes) == self.at:
                if self.fault == "send_error":
                    raise OSError("USB lost during send")
                if self.fault == "mismatch":
                    return
        elif packet == protocol.LIVE_REQUEST:
            self.on_live()
            if self.at and len(self.writes) == self.at:
                if self.fault == "timeout":
                    return
                if self.fault == "disconnect":
                    raise OSError("USB lost during readback")
        super().send(packet)


@pytest.fixture(scope="module")
def semantics():
    return json.loads(files("nux").joinpath("semantic_catalog.json").read_bytes())


def make_plan(baseline, semantics, target=("amp", 1)):
    scope = MemoryScope("per_preset", preset_index=baseline.live.index)
    records = Records(baseline.profile_id, baseline.namespace, scope, target,
                      memory={"amp.master": 61}, pair={"ir_id": 20, "values": {
                          "ir.level": 63, "ir.low_cut": 14, "ir.high_cut": 72}})
    settings = dict(model_switching="remember_last_settings", model_memory=scope.mode,
                    automatic_ir_change=True, amp_ir="remember_amp_ir_pairing", bypass_policy="enable")
    return plan_switch(baseline, target, settings, records, semantics=semantics, blocks=catalog())


@pytest.fixture
def rig(semantics):
    midi = Trace()
    clock = Clock()
    revision = [0]
    def observe(event):
        if event.kind in ("program_change", "control_change"):
            revision[0] += 1
    dev = Device(midi, clock=clock.now, pause=clock.advance, on_event=observe)
    stopped = Event()
    executor = SessionExecutor(dev, "stage", "demo", lambda: revision[0], stopped.is_set)
    plan = make_plan(executor.baseline(), semantics)
    midi.packets.clear()
    return midi, dev, executor, plan


def test_full_sequence_and_scoped_alias(rig, monkeypatch):
    midi, dev, executor, plan = rig
    seen = []
    original = dev.write_parameter
    def log(key, *args, **kwargs):
        seen.append(key)
        return original(key, *args, **kwargs)
    monkeypatch.setattr(dev, "write_parameter", log)
    result = executor.execute(plan)
    assert result.status == "completed" and result.baseline_accepted and not result.snapshot_uncertain
    assert seen == ["amp.master", "ir.level", "ir.low_cut", "ir.high_cut"]
    packets = [protocol.LIVE_REQUEST]
    previous = plan.baseline.live
    for write, step, confirmed in zip(WRITES, plan.changes, result.confirmed, strict=True):
        packets.extend([protocol.LIVE_REQUEST, write, protocol.LIVE_REQUEST])
        assert confirmed.step == step
        assert confirmed.trial.initial == previous
        assert confirmed.trial.outgoing == write
        assert confirmed.trial.final.payload[midi.offsets[write[1]]] == write[2]
        assert confirmed.trial.attempts == 1
        previous = confirmed.trial.final
    assert result.snapshot == result.expected == previous
    assert previous.payload[84] == plan.baseline.live.payload[84]
    assert midi.packets == packets
    assert not result.remaining and result.unconfirmed is None and result.failed_step is None
    assert executor.execute(plan).status == "rejected_stale_context"
    assert midi.packets == packets


def test_no_change_reads_only(rig, semantics):
    midi, _, executor, _ = rig
    plan = make_plan(executor.baseline(), semantics, ("amp", 6))
    midi.packets.clear()
    assert not plan.changes and executor.execute(plan).status == "completed"
    assert midi.packets == [protocol.LIVE_REQUEST]


@pytest.mark.parametrize("offset", [None, 3, 28, 84])
def test_stale_baseline_before_first_write(rig, offset):
    midi, _, executor, plan = rig
    if offset is None:
        midi.index = 6
    else:
        midi.payload[offset] ^= 1
    result = executor.execute(plan)
    assert result.status == "rejected_stale_context" and not result.baseline_accepted and not midi.writes
    assert result.snapshot != result.expected and result.expected == plan.baseline.live
    assert result.remaining == plan.changes and result.unconfirmed is None
    assert result.can_replan_after_read


@pytest.mark.parametrize("fault", ["timeout", "send_error", "disconnect", "mismatch"])
@pytest.mark.parametrize("at", range(1, len(WRITES) + 1))
def test_terminal_fault_at_each_step(rig, fault, at):
    midi, _, executor, plan = rig
    midi.fault, midi.at = fault, at
    result = executor.execute(plan)
    assert result.baseline_accepted
    assert result.status == ("partial" if at > 1 else "failed")
    assert tuple(s.step for s in result.confirmed) == plan.changes[:at-1]
    assert result.failed_step == result.unconfirmed.step == plan.changes[at-1]
    assert result.unconfirmed.trial.outgoing == WRITES[at-1]
    assert result.remaining == plan.changes[at:]
    assert result.snapshot_uncertain and result.reason
    assert result.can_replan_after_read == (fault == "mismatch")
    assert result.expected != result.snapshot
    assert midi.writes == list(WRITES[:at])
    assert all(p == protocol.LIVE_REQUEST or p in WRITES for p in midi.packets)
    if fault == "timeout":
        # Device may have acted although no confirmation reached the client.
        assert bytes(midi.payload) == result.expected.payload
    attempts = list(midi.packets)
    assert executor.execute(plan).status == "rejected_stale_context"
    assert midi.packets == attempts


@pytest.mark.parametrize("offset", [3, 9, 28, 84])
def test_change_between_steps(rig, offset):
    midi, _, executor, plan = rig
    def change():
        if midi.writes == [WRITES[0]] and midi.packets[-2] == protocol.LIVE_REQUEST:
            midi.payload[offset] ^= 1
    midi.on_live = change
    result = executor.execute(plan)
    assert result.status == "partial" and len(result.confirmed) == 1
    assert result.failed_step == plan.changes[1] and result.unconfirmed is None
    assert result.remaining == plan.changes[2:] and result.snapshot != result.expected
    assert midi.writes == [WRITES[0]]


@pytest.mark.parametrize("event", ["pc", "head_aba", "unrelated_byte", "alias_head"])
def test_readback_guards(rig, event):
    midi, _, executor, plan = rig
    def change():
        if len(midi.writes) == 2:
            if event == "pc":
                midi.queue.append(protocol.program_change(midi.index))
            elif event == "head_aba":
                midi.queue.extend((bytes((176, 3, 70)), bytes((176, 3, 65))))
            elif event == "alias_head":
                midi.payload[3] ^= 64
            else:
                midi.payload[84] ^= 1
    midi.on_live = change
    result = executor.execute(plan)
    assert result.status == "partial" and len(result.confirmed) == 1
    assert result.unconfirmed.step.key == "amp.master" and len(midi.writes) == 2


def test_baseline_error_and_superseded_plan(rig):
    midi, _, executor, plan = rig
    executor.baseline()
    assert executor.execute(plan).status == "rejected_stale_context"
    fresh = replace(plan, baseline=executor.baseline())
    def fail():
        raise OSError("USB lost before write")
    midi.on_live = fail
    result = executor.execute(fresh)
    assert result.status == "failed_before_write" and not midi.writes
    assert result.failed_step is None and result.remaining == fresh.changes
    assert result.snapshot_uncertain and not result.can_replan_after_read


def test_reject_unsupported_late_step_before_sending(rig):
    midi, _, executor, plan = rig
    bad = replace(plan.changes[-1], block="patch", key="patch.level", value=0)
    result = executor.execute(replace(plan, changes=plan.changes + (bad,)))
    assert result.status == "failed_before_write" and not midi.writes


def test_worker_explicit_commands_only(semantics):
    pytest.importorskip("PySide6.QtCore")
    from nux.gui_session import Session
    midi = Trace()
    worker = Session(True, lambda: midi, profile_id="stage")
    worker.start()
    try:
        end = monotonic() + 3
        while worker._executor is None:
            assert monotonic() < end
            sleep(.01)
        baseline = worker.request_plan_baseline().result(3)
        plan = make_plan(baseline, semantics)
        midi.queue.append(protocol.program_change(0))
        # Processing pending MIDI, periodic refresh and obtaining a baseline never dispatch a plan.
        worker.last_read = 0
        stale = worker.submit_plan(plan).result(3)
        assert stale.status == "rejected_stale_context" and not midi.writes
        fresh = make_plan(worker.request_plan_baseline().result(3), semantics)
        assert worker.submit_plan(fresh).result(3).status == "completed"
        assert worker.submit_plan(fresh).result(3).status == "rejected_stale_context"
        assert midi.writes == list(WRITES)
    finally:
        worker.stop.set()
        assert worker.wait(3000)


def test_late_confirmation_retries_only_live_reads(rig):
    midi, _, executor, plan = rig
    # The first confirmation of the model head still reports its pre-write byte.
    def delayed():
        if len(midi.writes) == 1 and midi.packets[-2] == WRITES[0]:
            payload = bytearray(midi.payload)
            payload[3] = 70
            midi.queue.append(protocol.PREFIX + bytes([12, 2, 0]) + payload + b"\xf7")
    midi.on_live = delayed
    result = executor.execute(plan)
    assert result.status == "completed"
    assert result.confirmed[0].trial.observed == [70, 65]
    assert midi.writes == list(WRITES)


def test_already_equal_scalar_step_reads_without_a_cc(rig):
    midi, _, executor, plan = rig
    master = plan.changes[1]
    redundant = replace(master, value=master.before)
    result = executor.execute(replace(plan, changes=(plan.changes[0], redundant, *plan.changes[1:])))
    assert result.status == "completed"
    trial = result.confirmed[1].trial
    assert trial.result == "no-op" and not trial.outgoing
    assert trial.initial == trial.final and midi.writes == list(WRITES)


def test_stop_before_second_send(rig):
    midi, _, executor, plan = rig
    executor.stopped = lambda: len(midi.writes) == 1 and midi.packets[-2:] == [protocol.LIVE_REQUEST] * 2
    result = executor.execute(plan)
    assert result.status == "partial" and result.failed_step == plan.changes[1]
    assert result.unconfirmed is None and not result.can_replan_after_read
    assert midi.writes == [WRITES[0]]


def test_passive_preset_refresh_and_reconnect(semantics):
    pytest.importorskip("PySide6.QtCore")
    from nux.gui_session import Session

    def connect_demo(midi):
        worker = Session(True, lambda: midi)
        worker.start()
        end = monotonic() + 3
        while worker._executor is None:
            assert monotonic() < end
            sleep(.01)
        return worker

    midi = Trace()
    worker = connect_demo(midi)
    try:
        baseline = worker.request_plan_baseline().result(3)
        old_plan = make_plan(baseline, semantics)
        worker.commands.put_nowait(("preset", None, 1, baseline.live, None, worker.pc_serial))
        end = monotonic() + 3
        while midi.index != 1:
            assert monotonic() < end
            sleep(.01)
        assert worker.submit_plan(old_plan).result(3).status == "rejected_stale_context"
        assert not midi.writes and midi.packets.count(protocol.program_change(1)) == 1
    finally:
        worker.stop.set()
        assert worker.wait(3000)
    midi = Trace()
    worker = connect_demo(midi)
    try:
        new = worker.request_plan_baseline().result(3)
        assert new.session_id != baseline.session_id and new.live == baseline.live
        assert worker.submit_plan(old_plan).result(3).status == "rejected_stale_context"
        assert not midi.writes
    finally:
        worker.stop.set()
        assert worker.wait(3000)


def test_queued_plan_reports_shutdown_without_write(semantics):
    pytest.importorskip("PySide6.QtCore")
    from nux.gui_session import Session
    midi = Trace()
    worker = Session(True, lambda: midi)
    entered, release = Event(), Event()
    worker.start()
    try:
        end = monotonic() + 3
        while worker._executor is None:
            assert monotonic() < end
            sleep(.01)
        plan = make_plan(worker.request_plan_baseline().result(3), semantics)
        def hold_read():
            entered.set()
            assert release.wait(3)
        midi.on_live = hold_read
        reading = worker.request_plan_baseline()
        assert entered.wait(3)
        pending = worker.submit_plan(plan)
        worker.stop.set()
        release.set()
        with pytest.raises(RuntimeError, match="stopped"):
            reading.result(3)
        result = pending.result(3)
        assert result.status == "failed_before_write" and result.remaining == plan.changes
        assert not result.can_replan_after_read and not midi.writes
    finally:
        release.set()
        worker.stop.set()
        assert worker.wait(3000)
