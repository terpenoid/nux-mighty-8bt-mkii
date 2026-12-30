"""Worker-side evidence for one guarded active-slot Save."""
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Literal

from . import protocol
from .bluetooth import save_guard
from .models import StoredPreset
from .save_backup import UsbBackup
from .preset_save import SaveBaseline, recheck_save
from .preset_reads import ByteDifference, PresetComparison, compare_bytes


@dataclass(frozen=True)
class ActiveSaveResult:
    status: Literal["confirmed", "no_changes", "failed_before_send", "partial_unknown"]
    reason: str
    send_status: Literal["not_attempted", "raised", "returned"] = "not_attempted"
    # RtMidi does not expose the kernel's USB URB completion status.
    usb_out_completion: int | None = None
    response: bytes | None = None
    readback: StoredPreset | None = None
    differences: tuple[ByteDifference, ...] | None = None
    session_lost: bool = False
    bank_readback: tuple[StoredPreset, ...] | None = None


def validate_bluetooth_save(plan):
    """Reconstruct the plan from all raw snapshots at the transport boundary."""
    context = plan.intent.context
    comparison = PresetComparison(context.session_id, "complete", plan.live, plan.stored,
                                  compare_bytes(plan.live, plan.stored))
    recheck_save(plan, SaveBaseline(context, comparison, context, plan.bank), context)
    if not plan.differences or plan.live.payload[127] != plan.stored.payload[127]:
        raise ValueError("Expected a changed active preset with unchanged byte 127")


def _usb_response(dev, check_context):
    deadline = dev.clock() + dev.timeout
    while (remaining := deadline - dev.clock()) > 0:
        raw = dev.transport.receive(remaining)
        if raw is None:
            break
        if raw[:1] == b"\xf0":
            return bytes(raw)
        dev.observe(raw)
        check_context()
    raise TimeoutError("Timed out waiting for the observed Save response")


def _send_rechecked(dev, plan, check_context, *, backup=None, epoch=None, demo=False, peer=None):
    scope = nullcontext() if demo else save_guard.saving(epoch, backup, peer)
    with scope:
        return _send_locked(dev, plan, check_context, backup, demo)


def _send_locked(dev, plan, check_context, backup, demo):
    """Called only under the worker's Device lock after consuming and rechecking a plan."""
    index = plan.live.index
    bluetooth = getattr(dev.transport, "send_protected_save", None)
    if bluetooth is not None:
        validate_bluetooth_save(plan)
        if backup is None or dev.last_live != plan.live:
            raise ValueError("Missing Bluetooth Save authorization or stale LIVE")
        packet = protocol.bluetooth_save(index)
        # Observed on indices 0 and 1. Require the matching echo and exact tail.
        expected = protocol.PREFIX + bytes((0x75, 3, 0x30, index)) + bytes(6) + b"\xf7"
    else:
        if type(backup) is not UsbBackup or dev.last_live != plan.live:
            raise ValueError("Missing USB backup or stale LIVE")
        packet = protocol.PREFIX + bytes((11, 1, index)) + plan.live.payload[:127] + b"\xf7"
        expected = protocol.PREFIX + bytes((11, 3, index)) + bytes(7) + b"\xf7"

    def guard(live):
        check_context()
        if live != plan.live:
            raise ValueError("Active slot or LIVE changed during Save verification")

    response = readback = differences = bank = None
    send_status = "not_attempted"

    def reserved():
        nonlocal send_status
        # The durable reservation is final even if a race now blocks transmission.
        send_status = "raised"
        check_context()

    try:
        if bluetooth is None:
            # Disk failures are local preflight failures, not transport disconnects.
            try:
                backup.verify(plan, sync=True)
            except OSError as exc:
                raise ValueError(f"Cannot verify or sync pre-Save backup: {exc}") from exc
            dev.drain_pending()
            try:
                backup.check_path()
            except OSError as exc:
                raise ValueError(f"Pre-Save backup unavailable: {exc}") from exc
            check_context()
            if not demo:
                save_guard.authorize(packet)
            send_status = "raised"
            dev.transport.send(packet)
            send_status = "returned"
            response = _usb_response(dev, check_context)
        else:
            check_context()
            bluetooth(packet, plan, backup, reserved)
            send_status = "returned"
            # Conservative worker-side settling interval, not a flash timing claim.
            dev.pause(.5)
            response = dev.transport.finish_save_response()
            if response != expected:
                raise ValueError("Unexpected Bluetooth Save response")
            dev.drain_pending()
        check_context()
        readback = dev.stored(index)
        differences = compare_bytes(plan.live, readback)
        dev.drain_pending()
        check_context()
        if response != expected:
            raise ValueError("Unexpected Save response framing, slot or data")
        if differences:
            raise ValueError("Addressed stored readback differs from the confirmed live payload")
        if bluetooth is not None:
            bank = dev.stored_bank(guard=guard)
            for slot, actual in zip(plan.bank.slots, bank, strict=True):
                if actual != (readback if slot.index == index else slot.snapshot):
                    raise ValueError(f"Unexpected stored bank change in preset {slot.index + 1}")
            check_context()
            backup.complete()
    except Exception as exc:
        if send_status == "not_attempted":
            raise
        if bluetooth is not None:
            response = getattr(dev.transport, "save_response", None)
        # Backend send/receive exceptions can occur after the device received data.
        return ActiveSaveResult("partial_unknown", str(exc), send_status, response=response,
                                readback=readback, differences=differences,
                                bank_readback=bank,
                                session_lost=bluetooth is not None or not isinstance(exc, ValueError)
                                or send_status == "raised")
    return ActiveSaveResult("confirmed", "Full addressed stored readback matches", send_status,
                            response=response, readback=readback, differences=differences,
                            bank_readback=bank)
