"""One explicit, read-only examination of an interrupted Bluetooth Save."""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from time import monotonic

import mido

from . import recovery_store as store, transport
from .bluetooth import connection, save_guard as guard
from .device import Device

MATCHES = {"EXPECTED_BANK_MATCH", "ORIGINAL_BANK_MATCH"}


def classify(original, intended, current, target):
    if len(current) != 7:
        return "INCOMPLETE_BANK"
    if current == intended:
        return "EXPECTED_BANK_MATCH"
    if current == original:
        return "ORIGINAL_BANK_MATCH"
    others = sum(a != b for i, (a, b) in enumerate(zip(original, current, strict=True)) if i != target)
    if not others:
        return "TARGET_SLOT_MISMATCH"
    if others == 1 and current[target] in (original[target], intended[target]):
        return "OTHER_SLOTS_CHANGED"
    return "MULTIPLE_DIFFERENCES"


@dataclass(frozen=True)
class Observation:
    token: str
    kind: str
    status: str
    identity: str
    observed: str
    passes: tuple
    detail: str = ""
    peer: str | None = None

    @property
    def current(self):
        return self.passes[-1] if self.status == "STABLE" else ()

    def comparison(self, case):
        if self.current and case.intended:
            return classify(case.original, case.intended, self.current, case.slot-1)
        return self.status


@contextmanager
def _connect(kind, target, stop, progress):
    if kind == "bluetooth":
        if not target:
            raise ValueError("Select a device in Connection Settings before Bluetooth review.")
        with connection.connect(expected=target, stop=stop, progress=progress) as midi:
            yield midi
    elif kind == "usb":
        with transport.connect(mido.Backend(transport.BACKEND)) as midi:
            midi.check_route()
            yield midi
            midi.check_route()
    else:
        raise ValueError("Choose Bluetooth or USB")


class _Reader:
    """Expose no editor commands. Reject extra or late frames even before a good reply."""
    def __init__(self, midi, stop):
        self.midi, self.info, self.stop = midi, midi.info, stop

    def check(self):
        if self.stop.is_set():
            raise InterruptedError("Cancelled")

    def send(self, packet):
        self.check()
        transport.check_read(packet)
        self.midi.send(packet)

    def receive(self, timeout):
        self.check()
        end = monotonic() + timeout
        raw = self.midi.receive(timeout)
        self.check()
        if timeout > 0 and monotonic() >= end:
            raise TimeoutError("Late reply")
        return raw


class _Unstable(RuntimeError):
    pass


def _read(case, kind, target, stop, progress):
    passes = []
    live = None
    count = 0
    identity = "DEVICE_IDENTITY_UNCERTAIN"
    status, detail = "STABLE", ""

    def guard_live(snapshot):
        nonlocal live, count
        reader.check()
        if live is not None and snapshot != live:
            raise _Unstable("LIVE or the active preset changed.")
        live = snapshot
        count += 1
        progress(f"Reading amplifier · {count} of 18")

    def conflict(event):
        if event.kind in ("control_change", "program_change"):
            raise _Unstable("Unexpected control or preset change.")
        raise ValueError("Unexpected or malformed MIDI reply.")

    try:
        if stop.is_set():
            raise InterruptedError
        progress("Connecting…")
        with transport.read_only(), _connect(kind, target, stop, progress) as midi:
            reader = _Reader(midi, stop)
            dev = Device(reader, on_event=conflict)
            with dev.serialized():
                for _ in range(2):
                    passes.append(dev.stored_bank(guard=guard_live))
                dev.drain_pending()
                reader.check()
                if passes[0] != passes[1]:
                    raise _Unstable("The two bank reads differ.")
        if kind == "bluetooth" and case.peer and guard.fingerprint(case.operation, target) == case.peer:
            identity = "COMPATIBLE_HINT"
    except InterruptedError:
        status = "CANCELLED"
    except _Unstable as exc:
        status, detail = "UNSTABLE_BANK", str(exc)
    except (TimeoutError, ValueError) as exc:
        status, detail = "INCOMPLETE_BANK", str(exc)
    except (OSError, RuntimeError) as exc:
        status, detail = "CONNECTION_LOST", str(exc)
    if stop.is_set():
        status = "CANCELLED"
    return Observation(case.token, kind, status, identity, datetime.now(timezone.utc).isoformat(),
                       tuple(passes), detail,
                       guard.fingerprint(case.token, target) if kind == "bluetooth" else None)


def verify(case, kind, target, stop, progress):
    with guard.lock(), guard.lock(session=True):
        store.recheck(case)
        result = _read(case, kind, target, stop, progress)
        store.recheck(case)
        return result


def diagnostic(case, observation):
    result = dict(evidence=case.state, backup=case.backup_state, slot=case.slot or None)
    if observation:
        result.update(transport=observation.kind, result=observation.comparison(case),
                      identity=observation.identity, observed=observation.observed)
    return result


def decision(case, observation):
    if not case.verified or not observation or not observation.current or observation.token != case.token:
        return None
    if observation.identity == "DEVICE_MISMATCH":
        return None
    if observation.comparison(case) not in MATCHES:
        return "CLOSED_CURRENT_STATE_ACCEPTED"
    return "CLOSED_MATCH" if observation.identity == "COMPATIBLE_HINT" else "CLOSED_USER_ATTESTED"


def resolve(case, observation, action, folder, *, confirmed, repeated=False, same_device=False,
            target=None, stop=None, progress=None):
    """A fresh pair must still reproduce the reviewed result before a verified closure."""
    with guard.lock():
        store.recheck(case)
        if not confirmed or (observation and observation.token != case.token):
            raise ValueError("Review the current operation before confirming.")
        report = diagnostic(case, observation)
        report.update(decision=action, same_device_attested=same_device)
        if observation:
            report["passes"] = [[s.payload.hex() for s in bank] for bank in observation.passes]
            report["differences"] = {
                label: [[i for i, (a, b) in enumerate(zip(left.payload, right.payload)) if a != b]
                        for left, right in zip(bank, observation.current)]
                for label, bank in (("original", case.original), ("intended", case.intended))}
        if action == "CLOSED_UNVERIFIED":
            if not repeated:
                raise ValueError("A second confirmation is required.")
            return _archive(case, folder, report)
        if not action or action != decision(case, observation) or not same_device:
            raise ValueError("Confirm the same physical amplifier and review a complete bank.")
        with guard.lock(session=True):
            fresh = _read(case, observation.kind, target, stop, progress)
            if fresh.current != observation.current or fresh.identity != observation.identity or fresh.peer != observation.peer:
                raise ValueError(f"Verification changed ({fresh.status}). Read again before closing.")
            report["rechecked"] = fresh.observed
            if stop.is_set():
                raise InterruptedError("Cancelled")
            progress("Archiving…")
            return _archive(case, folder, report)


def _archive(case, folder, report):
    try:
        return store._archive(case, folder, report)
    except (ValueError, OSError) as exc:
        raise ValueError(f"RECOVERY_ARCHIVE_FAILED: {exc}") from exc
