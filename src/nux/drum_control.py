"""Serialized drum transactions on the owning Device."""

from . import protocol
from .drum import DrumFrame, DrumResult, DrumState


# Payload offset and reviewed encoder.
_CC = {
    "playback": (0, protocol.drum_playback),
    "rhythm": (1, protocol.drum_rhythm),
    "volume": (2, protocol.drum_volume),
    "bass": (3, protocol.drum_bass),
    "middle": (4, protocol.drum_middle),
    "treble": (5, protocol.drum_treble),
}
CANCELLED_BEFORE_SEND = "Drum request cancelled before send"


class DrumConflict(RuntimeError):
    """An operator guard detected a conflicting session event."""


def conflicts(raw):
    return (len(raw) == 2 and raw[0] >> 4 == 12
            or protocol.decode_drum_event(raw) is not None
            or len(raw) == 3 and raw[0] == 176 and raw[1] in (77, 78, 104, 105, 106)
            or raw.startswith(protocol.PREFIX + b"\x19\x01"))


def production_packet(operation, value, baseline):
    """Rebuild the named command at a restricted transport boundary."""
    if operation == "tempo":
        return protocol.drum_tempo(baseline, value)
    if operation not in _CC or baseline.playing is None:
        raise ValueError("Unsupported drum operation or playback state")
    return _CC[operation][1](value)


class _Transaction:
    def __init__(self, device, operation, value):
        self.device = device
        self.queued_flags = set()
        self.link = device.transport
        self.revision = device._preset_revision
        self.operation = operation
        self.value = value
        self.start = device.clock()
        self.frames = []
        self.readbacks = []
        self.differences = []
        self.replies = []
        self.baseline = self.expected = None
        self.attempted = b""
        self.sent = False
        self.conflict = ""

    def record(self, direction, raw):
        frame = DrumFrame(self.device.clock(), direction, raw)
        self.frames.append(frame)
        if direction == "in" and raw == protocol.DRUM_SET_REPLY:
            self.replies.append(frame.timestamp)

    def observe(self, raw):
        self.record("in", raw)
        if conflicts(raw):
            self.conflict = f"Concurrent event {raw.hex(' ')}"
        if self.operation == "tempo" or self.baseline is not None:
            try:
                pending = protocol.decode_drum_state(raw)
            except ValueError:
                return
            if self.baseline is None:
                self.queued_flags.add(pending.raw_flag)
            if self.baseline is not None and pending != (self.expected if self.sent else self.baseline):
                self.conflict = "Conflicting unsolicited drum state"

    def check(self):
        if self.conflict:
            raise DrumConflict(self.conflict)
        if (self.device.transport is not self.link or self.device._expired
                or self.device._preset_revision != self.revision):
            raise DrumConflict("Session or preset changed")

    def finish(self, status, reason=""):
        return DrumResult(self.operation, self.value, status, reason, self.start,
                          self.device.clock(), self.baseline, self.expected,
                          self.attempted, self.sent, tuple(self.frames), tuple(self.replies),
                          tuple(self.readbacks), tuple(self.differences))

    def run(self, previous, cancelled):
        dev = self.device
        if dev._expired:
            return self.finish("rejected", "Expired session")
        tempo = self.operation == "tempo"
        if tempo:
            offset = 6
            data = protocol._tempo_pair(self.value)
        else:
            offset, encode = _CC[self.operation]
            packet = encode(self.value)
            data = packet[2:]
        self.baseline = base = dev.drum_state(_trial=self)
        self.check()
        if previous is not None and (type(previous) is not DrumState or previous != base):
            raise DrumConflict("Drum state changed since previous step")
        if base.playing is None:
            return self.finish("rejected", "Unknown drum playback")
        if tempo and self.queued_flags - {base.raw_flag}:
            raise DrumConflict("Playback changed before tempo baseline")
        if tempo:
            packet = protocol.drum_tempo(base, self.value)
        self.expected = DrumState(base.payload[:offset] + data + base.payload[offset+len(data):])
        send_by = dev.clock() + min(dev.timeout, 0.5)
        dev.drain_pending(send_by, _trial=self)
        if dev.clock() >= send_by:
            raise TimeoutError("Drum baseline expired")
        self.check()
        if cancelled and cancelled():
            raise DrumConflict(CANCELLED_BEFORE_SEND)
        if self.expected == base:
            return self.finish("no_op")

        self.attempted = packet
        sender = getattr(self.link, "send_drum", None)
        if sender is None:
            self.link.send(packet)
        else:
            sender(packet, self.operation, self.value, base)
        self.sent = True
        self.record("out", packet)
        deadline = dev.clock() + 0.5
        for attempt in range(10):
            self.check()
            if dev.clock() >= deadline:
                break
            actual = dev.drum_state(_trial=self, _deadline=deadline)
            self.readbacks.append(actual)
            diff = tuple((i, a, b, c) for i, (a, b, c) in enumerate(zip(
                base.payload, self.expected.payload, actual.payload)) if a != b or a != c)
            self.differences.append(diff)
            self.check()
            if any(not offset <= i < offset + len(data) for i, *_ in diff):
                return self.finish("collateral_change")
            if tempo and base.playing and actual not in (base, self.expected):
                return self.finish("context_conflict", "Unexpected intermediate tempo")
            dev.drain_pending(deadline, _trial=self)
            if dev.clock() >= deadline:
                raise TimeoutError("Drum confirmation expired")
            self.check()
            if actual == self.expected:
                return self.finish("confirmed")
            if attempt == 9 or deadline - dev.clock() <= 0.05:
                break
            dev.pause(0.05)
        return self.finish("readback_mismatch" if self.readbacks else "unconfirmed")


def execute(device, operation, value, previous, cancelled):
    with device.serialized():
        trial = _Transaction(device, operation, value)
        try:
            return trial.run(previous, cancelled)
        except DrumConflict as exc:
            return trial.finish("context_conflict", str(exc))
        except TimeoutError as exc:
            device._expired = True
            return trial.finish("context_conflict" if trial.conflict else "timeout",
                                trial.conflict or str(exc))
        except (OSError, RuntimeError) as exc:
            device._expired = True
            return trial.finish("transport_error", str(exc))
        except ValueError as exc:
            return trial.finish("unconfirmed" if trial.attempted else "rejected", str(exc))
