"""Guarded delivery of normalized MIDI to Device."""
from contextlib import ExitStack, contextmanager
import logging
from queue import Empty, Queue
from threading import Lock, get_native_id
from time import monotonic

import mido

from .. import drum_control, protocol, transport
from ..active_save import validate_bluetooth_save
from ..blocks import catalog, model_named, parameters, target_value, validate_value
from ..models import DeviceInfo
from ..transport import BACKEND
from . import endpoints
from .reassembly import Response
from .save_guard import VerifiedCopy, require_owner
from .scalars import scalar_fields

# Keep the verified preset requests pinned to their exact wire encodings.
_READS = {bytes.fromhex("F0 43 58 70 0B 02") + bytes((i, 247)): (11, i)
          for i in range(7)}
_READS[bytes.fromhex("F0 43 58 70 0C 00 F7")] = (12, None)
_READS[protocol.DRUM_STATE_REQUEST] = (0x19, None)


class _TunerResponse:
    """A single short frame. The shared service reply carries no state."""

    def __init__(self, request, deadline):
        self.request = request
        self.deadline = deadline
        self.transaction = object()

    def cancel(self):
        self.transaction = None

    def feed(self, raw, transaction, now):
        if transaction is not self.transaction or now >= self.deadline:
            raise ValueError("Stale Bluetooth tuner response")
        if self.request == protocol.TUNER_QUERY:
            valid = protocol.matches_tuner_parameters(raw)
        else:
            valid = raw == protocol.TUNER_REPLY
        if not valid:
            raise ValueError("Unexpected Bluetooth tuner response")
        return raw


class _DrumResponse:
    """One complete short frame, independent of segmented presets."""

    # Only the observed service fragments may precede a complete state body.
    _service_fragments = (protocol.DRUM_SET_REPLY[:8], protocol.DRUM_SET_REPLY[:11])
    _state_body_size = len(protocol.DRUM_STATE_PREFIX[1:]) + 8 + 1

    def __init__(self, deadline, *, after_tempo):
        self.after_tempo = after_tempo
        self.transaction = object()
        self.deadline = deadline

    def cancel(self):
        self.transaction = None

    def feed(self, raw, transaction, now):
        if transaction is not self.transaction or now >= self.deadline:
            raise ValueError("Stale Bluetooth drum response")
        if self.after_tempo and raw[:-self._state_body_size] in self._service_fragments:
            raw = protocol.PREFIX[:1] + raw[-self._state_body_size:]
        self.state = protocol.decode_drum_state(raw)
        return raw


def operation(packet):
    if type(packet) is bytes and packet in _READS:
        return _READS[packet]
    raise PermissionError("Unsupported Bluetooth command. Expected a verified read request.")


class BluetoothTransport:
    def __init__(self, name, check):
        self.info = DeviceInfo(name, name, BACKEND)
        self._check = check
        self._output = None
        self._queue = Queue(maxsize=1024)
        self._tuner_ready = False
        self._tuner_owned = False
        self._save_revision = -1
        self.save_response = None
        self._save_waiting = False
        self._save_cc = None
        self._queued_sysex = 0
        self._lock = Lock()
        self._pending = None
        self._failed = False
        self._next_check = 0
        self.stop = None
        self.allow_idle_pc = False
        self._live = None
        self._queued_other = 0
        self._drum = None
        self._drum_echo = None
        self._activation = None
        self._plan_echo = None

    def _receive(self, message):
        received = monotonic()
        raw = bytes(message.bytes())
        with self._lock:
            if self._save_waiting and received >= self._save_start:
                logging.getLogger(__name__).debug("Bluetooth post-Save RX %s", raw.hex(" "))
                # One matching companion on slots 1 and 2. Its meaning is unknown.
                if raw == bytes((0xB0, 127, self._save_index)) and self._save_cc is None:
                    self._save_cc = raw
                    return
                if raw[0] == 240 and self.save_response is None:
                    self.save_response = raw
                    return
                # Extra frames retain the usual queue and conflict checks.
            if self._queue.full():
                # Fail closed instead of losing a control event or blocking RtMidi.
                self._failed = True
                return
            if isinstance(self._pending, _TunerResponse):
                logging.getLogger(__name__).debug("Bluetooth tuner RX %s", raw.hex(" "))
            if isinstance(self._pending, _DrumResponse) or self._drum_echo is not None:
                logging.getLogger(__name__).debug("Bluetooth drum RX (%d bytes) %s", len(raw), raw.hex(" "))
            if raw in (self._activation, self._plan_echo, self._drum_echo):
                # A matching notification is never proof of a successful edit.
                logging.getLogger(__name__).debug("Bluetooth notification %s", raw.hex(" "))
                return
            transaction = self._pending.transaction if self._pending else None
            # Notifications are delivered to Device, never counted as replies.
            if raw == protocol.DRUM_SET_REPLY or protocol.decode_drum_event(raw):
                self._queue.put((received, transaction, raw, True))
                return
            if raw[0] == 240:
                self._queued_sysex += 1
            if raw[0] != 176 and not protocol.is_tuner_cc(raw):
                self._queued_other += 1
            self._queue.put((received, transaction, raw, False))

    def cancel(self):
        self._failed = True
        if self._pending:
            self._pending.cancel()
            self._pending = None

    def _ready(self):
        if self.stop and self.stop.is_set():
            raise InterruptedError("Bluetooth session closing")
        if self._failed or self._output is None:
            raise OSError("Bluetooth MIDI session closed or invalidated")

    def send(self, packet):
        self._send(packet, operation(packet))

    @contextmanager
    def tuner_exchange(self):
        try:
            yield
        finally:
            # Device can cancel a QUERY or time out an ON. A late response
            # remains unsolicited and cannot authorize the next transaction.
            with self._lock:
                self._tuner_ready = False
                if isinstance(self._pending, _TunerResponse):
                    self._pending.cancel()
                    self._pending = None

    def send_tuner(self, packet):
        if type(packet) is not bytes:
            raise PermissionError("Expected an exact tuner command")
        if packet == protocol.TUNER_QUERY and not self._tuner_owned:
            self._tuner_ready = False
        elif packet == protocol.TUNER_ON and self._tuner_ready:
            self._tuner_ready = False
            self._tuner_owned = True
        elif packet == protocol.TUNER_OFF and self._tuner_owned:
            self._tuner_owned = False
        else:
            raise PermissionError("Unsupported Bluetooth tuner transition")
        self._send(packet, (0x6F, None))

    def send_protected_save(self, packet, plan, backup, reserved):
        """One exact short command. No generic SysEx or long Save fallback."""
        validate_bluetooth_save(plan)
        if (plan.intent.context.revision <= self._save_revision or self._tuner_owned
                or self._save_waiting or type(backup) is not VerifiedCopy
                or not callable(reserved)
                or type(packet) is not bytes or packet != protocol.bluetooth_save(plan.live.index)
                or self._live != bytes([plan.live.index]) + plan.live.payload):
            raise PermissionError("Unsupported Bluetooth Save or stale LIVE")
        backup.verify(plan)
        self._ready()
        self._check("before-save")
        with self._lock:
            if self._pending or not self._queue.empty():
                raise OSError("Pending Bluetooth data before Save")
            self.save_response = self._save_cc = None
        require_owner(backup)
        backup.reserve()
        self._save_revision = plan.intent.context.revision
        reserved()
        # _send repeats the link and pending-input guards after the reservation.
        self._send(packet, None, saving=(plan, backup))

    def finish_save_response(self):
        with self._lock:
            if not self._save_waiting:
                raise ValueError("No protected Bluetooth Save pending")
            self._save_waiting = False
            if self.save_response is None:
                raise TimeoutError("Missing Bluetooth Save response")
            return self.save_response

    def send_drum(self, packet, operation, value, baseline):
        if (self._drum is None or baseline != self._drum or type(packet) is not bytes
                or packet != drum_control.production_packet(operation, value, baseline)):
            raise PermissionError("Unsupported Bluetooth drum command or stale baseline")
        self._send(packet, None, drum=True)

    def send_scalar(self, packet, key, baseline):
        """Consume the immediately preceding LIVE response once. CC has no transaction."""
        scalar = scalar_fields(baseline).get(key)
        if not scalar:
            raise PermissionError("Unsupported Bluetooth scalar")
        field = scalar.field
        if (self._live != bytes([baseline.index]) + baseline.payload
                or type(packet) is not bytes or len(packet) != 3
                or packet[:2] != bytes((176, field["cc"])) or packet[2] == baseline.payload[field["offset"]]):
            raise PermissionError("Unsupported Bluetooth scalar or stale LIVE")
        validate_value(field, packet[2])
        self._send(packet, None)

    def _editor_packet(self, packet, expected, baseline, *, planned=False):
        if (type(packet) is not bytes or packet != expected
                or self._live != bytes([baseline.index]) + baseline.payload):
            raise PermissionError("Unsupported Bluetooth command or stale LIVE")
        self._send(packet, None, planned=planned)

    def send_block(self, packet, key, baseline, action):
        if action not in ("enable", "disable"):
            raise PermissionError("Model selection requires a plan")
        self._send_head(packet, key, baseline, action, None, planned=False)

    def _send_head(self, packet, key, baseline, action, value, *, planned):
        spec = catalog().get(key)
        if not spec or not baseline.blocks[key].model_name or action not in ("select", "enable", "disable"):
            raise PermissionError("Unsupported Bluetooth block")
        head = baseline.payload[spec["offset"]]
        target = target_value(key, action, value, head)
        if head == target:
            raise PermissionError("Redundant Bluetooth block write")
        self._editor_packet(packet, bytes((176, spec["cc"], target)), baseline, planned=planned)

    def send_step(self, packet, key, baseline, action, value):
        # SessionExecutor has checked the complete projected before/after states.
        if action != "scalar":
            return self._send_head(packet, key, baseline, action, value, planned=True)
        block = key.partition(".")[0]
        if block not in catalog():
            raise PermissionError("Unsupported planned block")
        model = model_named(block, baseline.blocks[block].model_name)
        field = parameters(model).get(key)
        scalar = field and scalar_fields(baseline, planned=True).get(field["write_key"])
        if not scalar or scalar.block != block or scalar.field != field or baseline.payload[field["offset"]] == value:
            raise PermissionError("Unsupported planned parameter")
        validate_value(field, value)
        self._editor_packet(packet, bytes((176, field["cc"], value)), baseline, planned=True)

    @contextmanager
    def activation(self, index):
        expected = protocol.program_change(index)
        active = True

        def send(packet, key, baseline):
            if not active or key != "index" or self._activation is not None:
                raise PermissionError("Invalid Bluetooth activation")
            self._editor_packet(packet, expected, baseline)

        try:
            yield send
        finally:
            active = False
            with self._lock:
                self._activation = None

    def _send(self, packet, request, *, planned=False, drum=False, saving=None):
        self._ready()
        self._tuner_ready = False
        try:
            message = mido.Message.from_bytes(packet)
            self._check("before-send")
            if saving:
                plan, backup = saving
                backup.verify(plan)
                backup.check_reservation()
            self._ready()
            with self._lock:
                # CC notifications can race the read after a write. Keep them
                # queued for Device, but never transmit a write over pending data.
                baseline = self._drum if drum else self._live
                if (self._pending or self._queued_other
                        or (not request and (baseline is None or not self._queue.empty()))
                        or bytes(message.bytes()) != packet):
                    raise OSError("Pending Bluetooth data or changed request")
                if saving:
                    if self._live != bytes([plan.live.index]) + plan.live.payload:
                        raise PermissionError("Bluetooth LIVE changed before Save")
                    self._save_index = plan.live.index
                    self._save_start = monotonic()
                    self._save_waiting = True
                self._live = self._drum = None
                if drum:
                    self._drum_echo = packet
                if planned:
                    self._plan_echo = packet
                if packet[0] == 192:
                    self._activation = packet
                if request:
                    self._start = monotonic()
                    if request[0] == 0x6F:
                        self._pending = _TunerResponse(packet, self._start + 2)
                    elif packet == protocol.DRUM_STATE_REQUEST:
                        # Tempo is the only named drum write encoded as SysEx.
                        after_tempo = self._drum_echo is not None and self._drum_echo.startswith(protocol.PREFIX)
                        self._pending = _DrumResponse(self._start + 2, after_tempo=after_tempo)
                    else:
                        self._pending = Response(object(), *request, self._start + 2)
            # The input callback may run synchronously inside send.
            logging.getLogger(__name__).debug("Bluetooth TX %s", packet.hex(" "))
            if transport._review.get():
                transport.check_read(bytes(message.bytes()))
            self._output.send(message)
        except BaseException:
            self.cancel()
            raise

    def receive(self, timeout):
        self._ready()
        end = monotonic() + max(0, timeout)
        try:
            while True:
                pending = self._pending
                now = monotonic()
                if isinstance(pending, _TunerResponse) and now >= pending.deadline:
                    # Device owns this polling deadline and the single OFF attempt.
                    return None
                if pending and now >= pending.deadline:
                    raise TimeoutError("Bluetooth snapshot timed out")
                if now >= self._next_check:
                    self._check("receiving")
                    self._next_check = monotonic() + (.1 if pending else .5)
                until = min(end, pending.deadline) if pending else end
                try:
                    stamp, transaction, raw, notification = self._queue.get(timeout=max(0, min(.1, until - monotonic())))
                except Empty:
                    if timeout > 0 and monotonic() < until:
                        continue
                    if pending and timeout > 0:
                        self.cancel()
                    return None
                if protocol.is_tuner_cc(raw):
                    return raw
                if notification:
                    if raw != protocol.DRUM_SET_REPLY:
                        self._drum = None
                    return raw
                if raw[0] != 176:
                    with self._lock:
                        self._queued_other -= 1
                if self._activation and raw[0] >> 4 == 12:
                    raise OSError("Unexpected Program Change during Bluetooth activation")
                if raw[0] != 240:
                    self._live = self._drum = None
                    if raw[0] >> 4 == 12:
                        if pending or not self.allow_idle_pc or raw[0] != 192 or raw[1] > 6:
                            self.cancel()
                    return raw
                with self._lock:
                    self._queued_sysex -= 1
                # Keep unsolicited states in the queued SysEx count until drained.
                # A state arriving between drain and TX must block the new request.
                if not pending and transaction is None and raw.startswith(protocol.DRUM_STATE_PREFIX):
                    protocol.decode_drum_state(raw)
                    self._drum = None
                    return raw
                if not pending or stamp < self._start:
                    raise ValueError("Unsolicited Bluetooth SysEx")
                packet = pending.feed(raw, transaction, monotonic())
                if packet is not None:
                    if timeout > 0 or isinstance(pending, _TunerResponse):
                        self._check("snapshot")
                    with self._lock:
                        if self._queued_sysex:
                            raise ValueError("Extra Bluetooth response")
                    if monotonic() >= until and timeout > 0:
                        raise TimeoutError("Late Bluetooth snapshot")
                    with self._lock:
                        self._pending = None
                        self._plan_echo = None
                        self._drum_echo = None
                    if isinstance(pending, _TunerResponse):
                        self._tuner_ready = packet == protocol.TUNER_PARAMETERS
                    elif isinstance(pending, _DrumResponse):
                        self._drum = pending.state
                    elif packet[4] == 12:
                        self._live = packet[6:-1]
                    return packet
        except BaseException:
            self.cancel()
            raise


@contextmanager
def open_ports(link):
    """The link owns one resolved peer and its dynamic ALSA address."""
    # Linux ALSA identifies each local client by the task that opened it.
    opener_tid = get_native_id()

    def graph(stage):
        link.check()
        return endpoints.subscriptions(endpoints.clients(), link.address, link.pid, opener_tid)

    def require(stage, expected):
        if graph(stage) != expected:
            raise OSError(f"Unexpected Bluetooth subscriptions at {stage}")

    def check(stage):
        if incoming.closed or outgoing.closed:
            raise OSError("Bluetooth MIDI port lost")
        require(stage, pair)

    backend = mido.Backend(BACKEND)
    name = endpoints.endpoint(endpoints.names(), link.address)
    require("before-input", (None, None))
    midi = BluetoothTransport(name, check)
    with ExitStack() as stack:
        stack.callback(require, "closed", (None, None))
        incoming = stack.enter_context(backend.open_input(name, callback=midi._receive))
        rx, tx = graph("after-input")
        if not rx or tx or incoming.name != name or incoming.closed:
            raise OSError("Unverified Bluetooth input")
        endpoints.endpoint(endpoints.names(True), link.address)
        require("before-output", (rx, None))
        stack.callback(require, "output-closed", (rx, None))
        outgoing = stack.enter_context(backend.open_output(name, autoreset=False))
        pair = graph("after-output")
        if pair[0] != rx or not pair[1] or outgoing.name != name or outgoing.autoreset:
            raise OSError("Unverified Bluetooth output")
        check("ready")
        logging.getLogger(__name__).debug("Bluetooth input and output ready")
        midi._output = outgoing
        try:
            yield midi
        finally:
            midi.cancel()
