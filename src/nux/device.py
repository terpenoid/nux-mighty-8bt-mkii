from collections import deque
from contextlib import contextmanager, nullcontext
from threading import RLock
from time import monotonic, sleep
import logging
from dataclasses import dataclass, field as data_field

from . import drum_control, protocol
from .drum import DrumResult, DrumState
from .models import LiveState
from .blocks import catalog, definitions, model_named, parameters, target_value, validate_value


@dataclass
class WriteTrial:
    initial: LiveState | None = None
    final: LiveState | None = None
    outgoing: bytes = b""
    observed: list = data_field(default_factory=list)
    snapshots: list = data_field(default_factory=list)
    settled: LiveState | None = None
    context: dict = data_field(default_factory=dict)
    attempts: int = 0
    elapsed: float = 0
    result: str = "unconfirmed"


class Device:
    """One serialized session. Reopen after a timeout before issuing another request."""

    def __init__(self, transport, timeout=2, *, clock=monotonic, pause=sleep, on_event=None):
        self.transport = transport
        self.info = transport.info
        self.clock = clock
        self.pause = pause
        self.on_event = on_event
        self.timeout = timeout
        self.events = deque(maxlen=256)
        self._preset_revision = 0
        self.last_live = None
        self._lock = RLock()
        self._expired = False

    @contextmanager
    def serialized(self):
        """Keep a group of guarded operations on this session under one lock."""
        with self._lock:
            yield

    def _ready(self):
        if self._expired:
            raise RuntimeError("Reopen the MIDI session after a timeout")

    def observe(self, raw):
        event = protocol.decode(raw)
        if event.kind == "program_change":
            self._preset_revision += 1
        self.events.append(event)
        if self.on_event is not None:
            self.on_event(event)

    def drain_pending(self, deadline=None, *, _trial=None):
        """Dispatch queued events within the session timeout before a guarded operation."""
        with self._lock:
            self._ready()
            end = self.clock() + self.timeout if deadline is None else deadline
            while self.clock() < end:
                pending = self.transport.receive(0)
                if pending is None:
                    break
                if _trial:
                    _trial.observe(pending)
                self.observe(pending)
            else:
                self._expired = True
                raise TimeoutError("MIDI input queue did not drain")

    def _request(self, packet, command, index=None, deadline=None, *, _trial=None):
        with self._lock:
            self._ready()
            end = self.clock() + self.timeout
            if deadline is not None:
                end = min(end, deadline)
            self.drain_pending(end, _trial=_trial)
            if _trial:
                _trial.check()
                if self.clock() >= end:
                    raise TimeoutError("Drum request deadline expired")
            self.transport.send(packet)
            if _trial:
                _trial.record("out", packet)
            while (remaining := end - self.clock()) > 0:
                raw = self.transport.receive(remaining)
                if raw is None:
                    break
                try:
                    if command == 0x19:
                        state = protocol.decode_drum_state(raw)
                    else:
                        state = protocol.snapshot(raw, command, index)
                except ValueError:
                    if _trial:
                        _trial.observe(raw)
                    self.observe(raw)
                    continue
                if _trial:
                    _trial.record("in", raw)
                    if self.clock() >= end:
                        raise TimeoutError("Late drum response")
                logging.getLogger(__name__).debug("Incoming snapshot: %s", raw.hex(" "))
                if command == 12:
                    self.last_live = state
                return state
            self._expired = True
            raise TimeoutError("Timed out waiting for a matching snapshot. Check device and port access.")

    def drum_state(self, *, _trial=None, _deadline=None) -> DrumState:
        """Read the drum payload once without updating the guitar baseline."""
        return self._request(protocol.DRUM_STATE_REQUEST, 0x19, deadline=_deadline, _trial=_trial)

    def set_drum_playback(self, value: bool, *, previous=None,
                          cancelled=None) -> DrumResult:
        return drum_control.execute(self, "playback", value, previous, cancelled)

    def set_drum_rhythm(self, value: int, *, previous=None,
                        cancelled=None) -> DrumResult:
        return drum_control.execute(self, "rhythm", value, previous, cancelled)

    def set_drum_volume(self, value: int, *, previous=None,
                        cancelled=None) -> DrumResult:
        return drum_control.execute(self, "volume", value, previous, cancelled)

    def set_drum_bass(self, value: int, *, previous=None,
                      cancelled=None) -> DrumResult:
        return drum_control.execute(self, "bass", value, previous, cancelled)

    def set_drum_middle(self, value: int, *, previous=None,
                        cancelled=None) -> DrumResult:
        return drum_control.execute(self, "middle", value, previous, cancelled)

    def set_drum_treble(self, value: int, *, previous=None,
                        cancelled=None) -> DrumResult:
        return drum_control.execute(self, "treble", value, previous, cancelled)

    def set_drum_tempo(self, value: int, *, previous=None,
                       cancelled=None) -> DrumResult:
        return drum_control.execute(self, "tempo", value, previous, cancelled)

    def request_tuner(self, opening, *, sent, cancelled, parameters_received=None):
        """Send the observed sequence once. A matching reply does not confirm state."""
        if type(opening) is not bool:
            raise ValueError("Expected an Open or Close tuner request")
        steps = [(protocol.TUNER_OFF, protocol.TUNER_REPLY)]
        if opening:
            steps = [(protocol.TUNER_QUERY, protocol.TUNER_PARAMETERS),
                     (protocol.TUNER_ON, protocol.TUNER_REPLY)]
        scope = getattr(self.transport, "tuner_exchange", nullcontext)
        with self.serialized(), scope():
            self._ready()
            for packet, expected in steps:
                self.drain_pending()
                if cancelled():
                    raise InterruptedError("Tuner request cancelled")
                sender = getattr(self.transport, "send_tuner", self.transport.send)
                sender(packet)
                sent(packet)
                deadline = self.clock() + self.timeout
                while self.clock() < deadline:
                    if cancelled():
                        raise InterruptedError("Tuner request cancelled")
                    raw = self.transport.receive(0)
                    if raw is None:
                        self.pause(.01)
                        continue
                    self.observe(raw)
                    if packet == protocol.TUNER_QUERY:
                        if protocol.matches_tuner_parameters(raw):
                            if parameters_received is not None:
                                parameters_received(raw)
                            if raw != protocol.TUNER_PARAMETERS:
                                raise ValueError("Tuner may already be active or settings differ")
                            break
                        # Reject a malformed parameter frame or a different NUX command.
                        if (raw.startswith(protocol.PREFIX) or expected.startswith(raw)
                                or raw[4:6] == expected[4:6]):
                            raise ValueError(f"Unexpected tuner reply: {raw.hex(' ').upper()}")
                    elif raw == expected:
                        break
                    if raw.startswith(protocol.TUNER_PREFIX):
                        raise ValueError(f"Unexpected tuner reply: {raw.hex(' ').upper()}")
                else:
                    raise TimeoutError("Timed out waiting for tuner reply")
        return raw

    def stored(self, index):
        return self._request(protocol.stored_request(index), 11, index)

    def stored_bank(self, *, guard=None):
        """Read all stored slots within one observed active-preset context."""
        with self.serialized():
            revision = self._preset_revision
            active = self.live().index

            def check_revision():
                if guard is not None:
                    guard(self.last_live)
                if self._preset_revision != revision:
                    raise RuntimeError("Preset context changed during backup")

            check_revision()
            slots = []
            for i in range(7):
                slots.append(self.stored(i))
                check_revision()
            final = self.live().index
            self.drain_pending()
            check_revision()
            if final != active:
                raise RuntimeError("Active preset context changed during backup")
            return tuple(slots)

    def live(self):
        return self._request(protocol.LIVE_REQUEST, 12)

    def _change(self, packet, field, expected, trial=None, offset=None, inspect=None, *, sender=None):
        with self._lock:
            self._ready()
            if trial is not None:
                trial.outgoing = packet
            if sender:
                sender(packet, field, trial.initial)
            else:
                self.transport.send(packet)
            start = self.clock()
            limit, window = (2, 2.0) if sender else (10, 0.5)
            deadline = start + window
            values = []
            attempts = 0
            try:
                while attempts < limit and self.clock() < deadline:
                    attempts += 1
                    state = self._request(protocol.LIVE_REQUEST, 12, deadline=deadline)
                    if offset is not None:
                        values.append(state.payload[offset])
                    else:
                        values.append(state.index if field == "index" else state.parameters[field])
                    if trial is not None:
                        trial.final = state
                        if inspect:
                            trial.snapshots.append(state)
                        if field != "index" and state.index != trial.initial.index:
                            trial.result = "unexpected_preset"
                            raise RuntimeError(f"Unexpected preset {state.index + 1}; write unconfirmed")
                    if inspect:
                        inspect(state)
                    if values[-1] == expected:
                        return state
                    if attempts == limit or deadline - self.clock() <= 0.05:
                        break
                    self.pause(0.05)
                if trial is not None:
                    trial.result = "readback_mismatch"
                raise RuntimeError(f"Readback mismatch for {field}: expected {expected}, observed {values}")
            finally:
                if trial is not None:
                    trial.attempts = attempts
                    trial.observed = values
                    trial.elapsed = self.clock() - start
                logging.getLogger(__name__).debug(
                    "Readback %s attempts=%d observed=%s elapsed=%.3fs",
                    field, attempts, values, self.clock() - start,
                )

    def select(self, index, guard=None, *, inspect=None, preset_sender=None, trial=None):
        packet = protocol.program_change(index)
        with self._lock:
            if preset_sender and (not guard or trial is None):
                raise ValueError("Preset activation requires a guarded baseline")
            if guard:
                initial = self.live()
                guard(initial)
                if trial is not None:
                    trial.initial = initial
            return self._change(packet, "index", index, trial, inspect=inspect, sender=preset_sender)

    def write_parameter(self, name, value, trial, guard=None, *, inspect=None, scalar_sender=None):
        scoped = "." in name
        if not scoped:
            packet = protocol.gain_change(value) if name == "gain" else protocol.direct_change(name, value)
        with self._lock:
            try:
                trial.initial = self.live()
                if guard:
                    guard(trial.initial)
                offset = None
                if scoped:
                    block = name.split(".", 1)[0]
                    if block == "patch":
                        context = definitions()["patch"]
                    elif block in catalog():
                        context = model_named(block, trial.initial.blocks[block].model_name)
                    else:
                        raise ValueError("Unknown parameter block")
                    p = parameters(context).get(name)
                    if not p or not p["write_key"]:
                        raise ValueError("Parameter lacks reviewed client write verification")
                    validate_value(p, value)
                    packet = bytes((176, p["cc"], value))
                    offset = p["offset"]
                def check_model(state):
                    if state.payload[head] != trial.initial.payload[head]:
                        trial.result = "unexpected_model_change"
                        raise RuntimeError("Model context changed during parameter readback")

                    if inspect:
                        inspect(state)

                readback_guard = inspect
                if scoped and block != "patch":
                    head = catalog()[block]["offset"]
                    readback_guard = check_model
                self._change(packet, name, value, trial, offset=offset, inspect=readback_guard,
                             sender=scalar_sender)
                trial.result = "confirmed"
            except TimeoutError:
                trial.result = "timeout"
                raise
            except OSError:
                trial.result = "transport_error"
                raise

    def write_block(self, key, action, value, trial, guard=None, *, inspect=None, block_sender=None):
        if key not in catalog():
            raise ValueError("Unknown block")
        block = catalog()[key]
        with self._lock:
            try:
                trial.initial = self.live()
                if guard:
                    guard(trial.initial)
                current = trial.initial.payload[block["offset"]]
                target = target_value(key, action, value, current)
                if current == target:
                    trial.final = trial.initial
                    trial.result = "no-op"
                    return
                packet = bytes((176, block["cc"], target))
                self._change(packet, key, target, trial, offset=block["offset"], inspect=inspect,
                             sender=block_sender)
                trial.result = "confirmed"
            except TimeoutError:
                trial.result = "timeout"
                raise
            except OSError:
                trial.result = "transport_error"
                raise

    def set_gain(self, value):
        return self._change(protocol.gain_change(value), "gain", value)
