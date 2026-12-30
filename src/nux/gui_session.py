"""One serial MIDI owner per connection; deliver confirmed snapshots to Qt."""
from collections import deque
from concurrent.futures import Future
from contextlib import nullcontext
from dataclasses import dataclass, replace
import logging
from queue import Empty, Queue
from threading import Event, Lock
from time import monotonic, time

import mido
from PySide6.QtCore import QThread, Signal

from . import drum_control, protocol, transport
from .bluetooth import connection as bluetooth
from .bluetooth.scalars import scalar_fields
from .blocks import catalog, target_value, validate_value
from .active_save import ActiveSaveResult, _send_rechecked, validate_bluetooth_save
from .bluetooth import save_guard
from .bluetooth.save_guard import VerifiedCopy as BluetoothCopy
from .save_backup import VerifiedCopy, UsbBackup
from .preset_save import PresetSavePlan, SaveBaseline, SaveContext, SaveIntent, plan_save, recheck_save
from .demo import DemoTransport
from .device import Device, WriteTrial
from .drum import DrumState
from .executor import ExecutionResult, SessionExecutor
from .planner import Plan
from .preset_reads import BankSlot, PresetBank, PresetComparison, compare_bytes

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _PlanRequest:
    future: Future
    plan: Plan | None


@dataclass(frozen=True)
class _PresetRead:
    future: Future
    session_id: str
    revision: int
    bank: bool


@dataclass(frozen=True)
class _ActiveSave:
    future: Future
    context: SaveContext
    plan: PresetSavePlan | None
    backup: VerifiedCopy | None = None


@dataclass(frozen=True)
class _TunerRequest:
    opening: bool
    cancel: Event


@dataclass(frozen=True)
class _DrumRequest:
    future: Future
    revision: int
    operation: str
    value: int | bool | None
    previous: DrumState | None
    cancel: Event


class _ReadContextChanged(RuntimeError):
    pass


READS = frozenset({"live", "stored", "events", "bank", "compare"})
EDITOR = READS | {"scalar", "block", "model", "plan", "preset"}
FULL = EDITOR | {"edit", "save", "drum", "tuner", "backup"}
CAPABILITIES = {
    "usb": FULL, "demo": FULL, "invalid": frozenset(),
    "bluetooth": EDITOR | {"backup", "drum", "tuner", "save"},
}


class Session(QThread):
    progress = Signal(str)
    updated = Signal(object, bool, int)
    notice = Signal(str)
    preset_invalidated = Signal()
    comparison_invalidated = Signal()
    command_finished = Signal()
    completed = Signal(str)
    choose = Signal(object, object)
    failed = Signal(str)
    drum_event = Signal(object)
    tuner_cc = Signal(object, float)
    tuner_progress = Signal(object, str, str)

    def __init__(self, demo, factory=DemoTransport, *, profile_id="default", kind="usb",
                 target=None, refresh_interval=4):
        super().__init__()
        self.kind = "demo" if demo else kind
        if not demo and kind not in ("usb", "bluetooth"):
            raise ValueError("Unknown transport")
        self.target = target
        self.connected_kind = None
        self.refresh_interval = refresh_interval
        self.profile_id = profile_id
        self._plan_lock = Lock()
        self._executor = None
        self._issued_save = None
        self._save_revision = 0
        self._midi_revision = 0
        self.expected_ports = None
        self.identity = None
        self.unavailable = False
        self.initial_timeout = False
        self.bluetooth_stage = None
        self.connection_lost = False
        self.demo = demo
        self.factory = factory
        self.stop = Event()
        self.commands = Queue(maxsize=1)
        self._command_running = Event()
        self._drums = Queue(maxsize=1)
        self.drum_revision = 0
        self.drum_uncertain = False
        self.tuner_owned = False
        self.tuner_uncertain = False
        self.tuner_generation = 0
        self._tuner_lock = Lock()
        self._telemetry = deque(maxlen=256)
        self.selection = Queue(maxsize=1)
        self.due = None
        self.burst_start = 0
        self.last_read = 0
        self.stored = None
        self.pc_serial = 0
        self._displayed = None

    @property
    def save_revision(self):
        """Current generation for binding the GUI action to its worker preview."""
        return self._save_revision

    @property
    def midi_revision(self):
        """Revision used by live comparisons, including physical CC and PC events."""
        return self._midi_revision

    @property
    def command_busy(self):
        return self.commands.full() or self._command_running.is_set()

    @property
    def session_id(self):
        executor = self._executor
        return executor.session_id if executor else None

    def request_plan_baseline(self):
        """Queue a worker-side live read and return a Future of Confirmed."""
        return self._queue_plan(None)

    def submit_plan(self, plan):
        """Explicitly queue one attempt and return a Future of ExecutionResult."""
        if not isinstance(plan, Plan):
            raise TypeError("Expected a model switch Plan")
        return self._queue_plan(plan)

    def require(self, capability):
        if capability not in CAPABILITIES[self.kind]:
            raise PermissionError("Operation unavailable over Bluetooth")

    def _queue_plan(self, plan):
        self.require("model")
        if plan is not None:
            self.require("plan")
        with self._plan_lock:
            if self._executor is None or self.stop.is_set():
                raise RuntimeError("No active session for planning")
            future = Future()
            self.commands.put_nowait(_PlanRequest(future, plan))
            return future

    def request_drum(self, operation="state", value=None, *, previous=None, cancel=None):
        """One independent slot, serviced by the existing MIDI owner."""
        self.require("drum")
        if operation not in ("state", "playback", "rhythm", "tempo", "volume", "bass", "middle", "treble"):
            raise ValueError("Unknown drum operation")
        if self.kind == "bluetooth" and operation != "state" and type(previous) is not DrumState:
            raise ValueError("Read and confirm Bluetooth drum state before editing")
        with self._plan_lock:
            if self.session_id is None or self.stop.is_set():
                raise RuntimeError("No active drum session")
            future = Future()
            self._drums.put_nowait(_DrumRequest(future, self.drum_revision, operation, value,
                                               previous, cancel or Event()))
            return future

    def _drum_command(self, dev, request):
        self.require("drum")
        if not request.future.set_running_or_notify_cancel():
            return

        def cancelled():
            return (self.stop.is_set() or request.cancel.is_set()
                    or request.revision != self.drum_revision)

        try:
            if cancelled():
                raise _ReadContextChanged("Drum context changed")
            if request.operation == "state":
                result = dev.drum_state()
                dev.drain_pending()
            else:
                self._save_revision += 1
                self._issued_save = None
                operation = getattr(dev, "set_drum_" + request.operation)
                result = operation(request.value, previous=request.previous, cancelled=cancelled)
                logger.info("Drum %s=%s %s %s", request.operation, request.value,
                            result.status, result.reason)
                logger.debug("Drum transaction %r", result)
                if self.kind == "bluetooth" and result.unconfirmed:
                    self.drum_uncertain = True
                    self.stop.set()
                    raise OSError("Drum change unconfirmed. Playback may still be active. Check the amp.")
        except Exception as exc:
            request.future.set_exception(exc)
            if isinstance(exc, OSError):
                raise
            logger.warning("Drum request failed: %s", exc)
        else:
            request.future.set_result(result)
            if dev._expired:
                raise OSError("Drum session expired. Reconnect to refresh.")

    def _drum_changed(self, observation=None):
        self.drum_revision += 1
        self.drum_event.emit(observation)

    def take_telemetry(self):
        """Drain at GUI cadence, with no Qt event queued per incoming CC."""
        with self._tuner_lock:
            batch = tuple(self._telemetry)
            self._telemetry.clear()
            return batch

    def request_tuner(self, opening, cancel):
        self.require("tuner")
        with self._plan_lock:
            if self._executor is None or self.stop.is_set():
                raise RuntimeError("No active tuner session")
            self.commands.put_nowait(_TunerRequest(opening, cancel))

    def _tuner_command(self, dev, request):
        def progress(stage, detail):
            self.tuner_progress.emit(request.cancel, stage, detail)

        def sent(packet):
            if packet == protocol.TUNER_ON:
                self.tuner_owned = True
                self.tuner_generation += 1
            elif packet == protocol.TUNER_OFF:
                self.tuner_owned = False
            name = {protocol.TUNER_QUERY: "Parameters", protocol.TUNER_ON: "ON",
                    protocol.TUNER_OFF: "OFF"}[packet]
            progress("sent_on" if packet == protocol.TUNER_ON else "sent", f"{name} · {packet.hex(' ').upper()}")

        def parameters(raw):
            progress("parameters", raw.hex(" ").upper())
            if raw == protocol.TUNER_PARAMETERS and not request.cancel.is_set():
                # A backend failure during send may occur after transmission.
                self.tuner_uncertain = True

        try:
            if request.opening == self.tuner_owned or (request.opening and self.tuner_uncertain):
                raise ValueError("Invalid tuner transition · check amp")
            raw = dev.request_tuner(request.opening, sent=sent,
                                    parameters_received=parameters,
                                    cancelled=lambda: self.stop.is_set() or (
                                        request.cancel.is_set() and not self.tuner_owned))
        except (TimeoutError, InterruptedError, ValueError) as exc:
            if isinstance(exc, InterruptedError) and request.opening and not self.tuner_owned:
                self.tuner_uncertain = False
            if not request.opening and self.tuner_uncertain:
                self.stop.set()
            logger.warning("Tuner request: %s", exc)
            progress("error", str(exc))
        except Exception as exc:
            progress("error", str(exc))
            raise
        else:
            if not request.opening:
                self.tuner_uncertain = False
            progress("reply", raw.hex(" ").upper())

    def request_stored_bank(self):
        """Queue seven addressed stored reads and return a Future of PresetBank."""
        return self._queue_preset_read(bank=True)

    def request_active_comparison(self):
        """Queue a live/stored/live comparison and return a Future of PresetComparison."""
        return self._queue_preset_read(bank=False)

    def prepare_active_save(self, target_slot):
        """Return a Future of a one-use preview for an explicitly named active slot."""
        if type(target_slot) is not int or not 1 <= target_slot <= 7:
            raise ValueError("Expected a target slot from 1 through 7")
        return self._queue_save(target_slot, None)

    def submit_active_save(self, plan, *, backup=None):
        """Consume this session's exact preview in the serialized worker."""
        if not isinstance(plan, PresetSavePlan):
            raise TypeError("Expected an active-slot PresetSavePlan")
        return self._queue_save(plan.intent.target_slot, plan, backup)

    def _queue_save(self, slot, plan, backup=None):
        self.require("save")
        if not self.demo:
            save_guard.available()
        if self.kind == "bluetooth":
            if plan and plan.differences and not isinstance(backup, BluetoothCopy):
                raise ValueError("Missing verified Bluetooth backup")
        with self._plan_lock:
            if self.session_id is None or self.stop.is_set():
                raise RuntimeError("No active session for Save")
            context = SaveContext(self.session_id, self._save_revision, slot - 1)
            future = Future()
            self.commands.put_nowait(_ActiveSave(future, context, plan, backup))
            return future

    def _save_command(self, dev, request):
        context, plan = request.context, request.plan
        issued = plan is not None and plan is self._issued_save
        if issued:
            # A dequeued submission spends its exact preview even on cancellation or failure.
            self._issued_save = None
        if not request.future.set_running_or_notify_cancel():
            return
        bluetooth = self.kind == "bluetooth"

        def check_context():
            if bluetooth and (not self.target or self.target != self.identity or self.tuner_owned
                              or self.tuner_uncertain or self.drum_uncertain or self.due is not None
                              or not self.bluetooth_context(self._displayed)
                              or self._displayed.index != context.active_index or self._executor.device is not dev
                              or (plan and (self._displayed != plan.live or self.stored != plan.stored))):
                raise _ReadContextChanged("Bluetooth device or active preset changed")
            if (self.stop.is_set() or self.session_id != context.session_id
                    or self._save_revision != context.revision):
                raise _ReadContextChanged("Session or MIDI context changed during Save")

        try:
            self.require("save")
            check_context()
            if plan is not None and (not issued or plan.intent.context != context):
                raise ValueError("Save preview is stale, foreign or already consumed")
            if plan is None:
                self._issued_save = None
                self._save_epoch = None if self.demo else save_guard.available()
            elif plan.status == "no_changes":
                request.future.set_result(ActiveSaveResult("no_changes", "Preview contains no changes"))
                return
            if plan is not None and not bluetooth and type(request.backup) is not UsbBackup:
                raise ValueError("Missing verified pre-Save backup")
            with dev.serialized():
                if bluetooth and dev.drum_state().playing is not False:
                    raise ValueError("Stop Drum Machine and Tempo Trainer before Save")
                bank = self._read_for_save(dev, context, True, check_context)
                comparison = self._read_for_save(dev, context, False, check_context)
                baseline = SaveBaseline(context, comparison, context, bank)
                if plan is None:
                    intent = SaveIntent(context.active_index + 1, context, "save_current_live_to_active_slot")
                    result = plan_save(intent, baseline, context)
                    if bluetooth:
                        if result.status == "planned":
                            validate_bluetooth_save(result)
                        if result.live != self._displayed or result.stored != self.stored:
                            raise ValueError("Displayed LIVE or stored preset changed")
                    self._issued_save = result
                else:
                    recheck_save(plan, baseline, context)
                    if plan.live.payload[127] != plan.stored.payload[127]:
                        raise ValueError("Cannot safely save a change to payload byte 127")
                    # Account for input that arrived behind the last live reply.
                    dev.drain_pending()
                    check_context()
                    result = _send_rechecked(dev, plan, check_context, backup=request.backup,
                                             epoch=self._save_epoch, demo=self.demo,
                                             peer=self.identity if bluetooth else None)
                    if bluetooth:
                        self._save_revision += 1
                        logger.info("Bluetooth Save slot=%d status=%s reason=%s",
                                    plan.intent.target_slot, result.status, result.reason)
                    self.stored = result.readback if result.status == "confirmed" else None
                    self._executor.invalidate()
                    if result.session_lost:
                        self.stop.set()
        except Exception as exc:
            if isinstance(exc, OSError):
                self.stop.set()
            if plan is None:
                request.future.set_exception(exc)
                return
            result = ActiveSaveResult("failed_before_send", str(exc))
        request.future.set_result(result)
        if plan is not None and result.status == "confirmed":
            # Reuse the rechecked live snapshot and the addressed stored readback.
            self._display_snapshot(plan.live)

    def _read_for_save(self, dev, context, bank, check_context):
        result, error = self._read_presets(dev, context.session_id, bank, check_context)
        if error:
            raise error
        return result

    def _queue_preset_read(self, *, bank):
        with self._plan_lock:
            if self._executor is None or self.stop.is_set():
                raise RuntimeError("No active session for preset reads")
            future = Future()
            revision = self.pc_serial if bank and self.kind != "bluetooth" else self._midi_revision
            self.commands.put_nowait(_PresetRead(future, self.session_id, revision, bank))
            return future

    def _read_context_error(self, request):
        if self.stop.is_set() or self.session_id != request.session_id:
            return "Session changed or closed during preset read"
        revision = self.pc_serial if request.bank and self.kind != "bluetooth" else self._midi_revision
        if request.revision != revision:
            return "MIDI context changed during preset read"
        return ""

    def _check_read_context(self, request):
        reason = self._read_context_error(request)
        if reason:
            raise _ReadContextChanged(reason)

    def _preset_read(self, dev, request):
        if not request.future.set_running_or_notify_cancel():
            return
        try:
            result, error = self._read_presets(dev, request.session_id, request.bank,
                                               lambda: self._check_read_context(request))
        except Exception as exc:
            request.future.set_exception(exc)
            raise
        request.future.set_result(result)
        if isinstance(error, OSError):
            raise error

    def _read_presets(self, dev, session_id, bank, check_context):
        slots = [BankSlot(i, "unread", None) for i in range(7)]
        live = stored = None
        try:
            with dev.serialized():
                check_context()
                if bank and self.kind == "bluetooth":
                    previous = self._displayed

                    def guard_bank(live):
                        check_context()
                        if previous != live or (self.kind == "bluetooth" and not self.bluetooth_context(previous)):
                            raise _ReadContextChanged(f"{self.kind.title()} LIVE changed during bank read")

                    snapshots = dev.stored_bank(guard=guard_bank)
                    if (self._issued_save and tuple(s.snapshot for s in self._issued_save.bank.slots)
                            != snapshots):
                        self._issued_save = None
                    slots = [BankSlot(i, "read", snap) for i, snap in enumerate(snapshots)]
                    result = PresetBank(session_id, tuple(slots), "complete")
                elif bank:
                    for i in range(7):
                        snapshot = dev.stored(i)
                        if (self._issued_save is not None and i == self._issued_save.stored.index
                                and snapshot != self._issued_save.stored):
                            self._issued_save = None
                        slots[i] = BankSlot(i, "read", snapshot)
                        check_context()
                    result = PresetBank(session_id, tuple(slots), "complete")
                else:
                    live = dev.live()
                    self._observe_live(live)
                    check_context()
                    stored = dev.stored(live.index)
                    if self._issued_save is not None and stored != self._issued_save.stored:
                        self._issued_save = None
                    check_context()
                    final = dev.live()
                    self._observe_live(final)
                    check_context()
                    if live != final:
                        raise _ReadContextChanged("Active slot or live payload changed during comparison")
                    result = PresetComparison(session_id, "complete", live, stored,
                                              compare_bytes(live, stored))
                # A matching reply can precede an already queued preset change.
                dev.drain_pending()
                check_context()
                if not bank and self.kind == "bluetooth":
                    logger.info("Bluetooth Compare slot=%d offsets=%s", live.index + 1,
                                [diff.offset for diff in result.differences])
        except (OSError, _ReadContextChanged) as exc:
            try:
                check_context()
            except _ReadContextChanged as changed:
                context_error = str(changed)
            else:
                context_error = ""
            lost = not isinstance(exc, TimeoutError) or bool(context_error)
            reason = str(exc)
            if isinstance(exc, OSError) and context_error:
                reason = f"{reason} ({context_error})"
            if bank:
                if lost:
                    slots = [BankSlot(s.index, "stale", s.snapshot) if s.snapshot else s for s in slots]
                result = PresetBank(session_id, tuple(slots), "partial", reason)
            else:
                status = "stale" if lost else "failed"
                result = PresetComparison(session_id, status, live, stored, None, reason)
            if isinstance(exc, OSError):
                self.stop.set()
            return result, exc
        return result, None

    def _plan_command(self, request):
        if not request.future.set_running_or_notify_cancel():
            return
        try:
            if request.plan is None:
                result = self._executor.baseline()
                self.publish(self._executor.device, result.live)
            else:
                result = self._executor.execute(request.plan)
                if self.kind == "bluetooth" and result.status != "completed" and (
                        result.confirmed or result.unconfirmed):
                    result = replace(result, can_replan_after_read=False)
                    if result.confirmed and self.stored:
                        self._display_snapshot(result.confirmed[-1].trial.final)
        except Exception as exc:
            request.future.set_exception(exc)
            raise
        try:
            if request.plan is not None and result.status == "completed":
                self.publish(self._executor.device, result.snapshot)
        finally:
            # A display/transport failure cannot undo confirmed writes.
            request.future.set_result(result)
        if request.plan is not None and not result.can_replan_after_read and not self.stop.is_set():
            raise OSError(result.reason)

    def connection(self):
        if self.demo:
            return nullcontext(self.factory())
        if self.kind == "bluetooth":
            if not self.target or (self.expected_ports and self.expected_ports != self.target):
                raise ValueError("Select the Bluetooth device in Connection Settings")
            self.identity = self.target

            def progress(stage):
                self.bluetooth_stage = stage
                logger.debug("Bluetooth lifecycle %s", stage)
                self.progress.emit(stage)

            return bluetooth.connect(expected=self.target, stop=self.stop, progress=progress)
        backend = mido.Backend(transport.BACKEND)
        if self.expected_ports is not None:
            self.identity = self.expected_ports
            return transport.connect(backend, expected=self.expected_ports)
        inputs, outputs = transport.candidates(backend)
        if not inputs or not outputs:
            if len(inputs) > 1 or len(outputs) > 1:
                raise OSError("Ambiguous or incomplete MIDI ports. Reconnect manually.")
            raise transport.PortsUnavailable("NUX NGA-8BT MIDI ports unavailable")
        if len(inputs) == len(outputs) == 1:
            self.identity = transport.identity(inputs[0], outputs[0])
            return transport.connect(backend, inputs[0], outputs[0])
        self.choose.emit(inputs, outputs)
        while not self.stop.is_set():
            try:
                i, o = self.selection.get(timeout=.05)
                return transport.connect(backend, i, o)
            except Empty:
                continue
        raise InterruptedError("Connection cancelled")

    def observe(self, event):
        logger.debug("Incoming %s %s=%s raw=%s", event.kind, event.name, event.value, event.raw.hex(" "))
        if protocol.is_tuner_cc(event.raw):
            with self._tuner_lock:
                if len(self._telemetry) == self._telemetry.maxlen:
                    self._telemetry.clear()
                    self._telemetry.append(None)  # Discontinuity, discard partial note.
                generation = self.tuner_generation if self.tuner_owned else None
                self._telemetry.append((event.raw, time(), monotonic(), generation))
            return
        # Unsolicited SysEx can also carry evidence of a changed preset.
        if event.kind in ("control_change", "program_change", "sysex"):
            self._save_revision += 1
        preset_event = event.kind in ("control_change", "program_change")
        if preset_event:
            self._midi_revision += 1
        drum = protocol.decode_drum_event(event.raw)
        if drum is not None:
            self._drum_changed(drum)
            return
        if (self.kind == "bluetooth" and event.kind == "control_change"
                and drum_control.conflicts(event.raw)):
            self._drum_changed()
            return
        # A queued snapshot cannot confirm a request. Invalidate pending edits
        # even if a physical Stop was observed only through an unsolicited 19 02.
        if event.raw.startswith(protocol.DRUM_STATE_PREFIX):
            try:
                protocol.decode_drum_state(event.raw)
            except ValueError:
                pass
            else:
                self._drum_changed()
            return
        if len(event.raw) == 2 and event.raw[0] >> 4 == 12:
            self._drum_changed()
        if preset_event:
            now = monotonic()
            if event.kind == "program_change":
                self.pc_serial += 1
                if self.kind == "bluetooth":
                    self.stored = None
                self.preset_invalidated.emit()
            if self.due is None:
                self.burst_start = now
                self.comparison_invalidated.emit()
            self.due = min(now + .20, self.burst_start + .50)

    def _observe_live(self, state):
        if self._issued_save is not None and state != self._issued_save.live:
            self._issued_save = None
        if self._executor is not None:
            self._executor.observe_live(state)

    def publish(self, dev, state):
        self._observe_live(state)
        serial = self.pc_serial
        if self.stored is None or self.stored.index != state.index:
            self.stored = dev.stored(state.index)
        if self.kind == "bluetooth":
            dev.drain_pending()
            if serial != self.pc_serial:
                self.stored = None
                raise OSError("Preset changed during Bluetooth synchronization")
        self._display_snapshot(state)
        self.last_read = monotonic()
        logger.debug("Live slot=%d parameters=%s heads=%s", state.index+1, state.parameters,
                     {k:b.raw for k,b in state.blocks.items()})

    def _display_snapshot(self, state):
        if not self.stop.is_set():
            self._displayed = state
            self.updated.emit(state, state.payload != self.stored.payload, self.pc_serial)

    def bluetooth_context(self, state):
        stored = self.stored
        return bool(self.kind == self.connected_kind == "bluetooth" and self.session_id
                    and not self.stop.is_set() and state is not None and state is self._displayed
                    and stored and stored.index == state.index)

    def bluetooth_scalars(self, state):
        return scalar_fields(state) if self.bluetooth_context(state) else {}

    def can_write_scalar(self, state, key):
        if "scalar" not in CAPABILITIES[self.kind]:
            return False
        if self.kind != "bluetooth":
            return True
        return key in self.bluetooth_scalars(state)

    def command(self, dev, cmd):
        limited = self.kind == "bluetooth"
        if limited and not isinstance(cmd, (_PresetRead, _PlanRequest, _TunerRequest, _ActiveSave)):
            if not isinstance(cmd, tuple) or len(cmd) != 6:
                raise PermissionError("Unsupported Bluetooth operation")
            action, key, value, context, block, serial = cmd
            if (not self.bluetooth_context(context) or serial != self.pc_serial
                    or self._executor.device is not dev):
                raise PermissionError("Unsupported Bluetooth edit")
            revision = self.midi_revision
            if action == "scalar":
                self.require("scalar")
                scalar = self.bluetooth_scalars(context).get(key)
                if not scalar or block != scalar.block:
                    raise PermissionError("Unsupported Bluetooth scalar")
                validate_value(scalar.field, value)
                offset, target = scalar.field["offset"], value
            elif action in ("enable", "disable"):
                self.require("block")
                if (key not in catalog() or key != block or value is not None
                        or not context.blocks[key].model_name):
                    raise PermissionError("Unsupported Bluetooth block")
                offset = catalog()[key]["offset"]
                target = target_value(key, action, value, context.payload[offset])
            elif action == "preset":
                self.require("preset")
                if key != "" or block != "":
                    raise PermissionError("Invalid preset request")
                protocol.program_change(value)
            else:
                raise PermissionError("Unsupported Bluetooth edit")

            def baseline(actual):
                guard(actual)
                if actual != context or self.midi_revision != revision or self.due is not None:
                    raise RuntimeError("Bluetooth LIVE changed before edit")

            def inspect(actual):
                if self.stop.is_set() or self.pc_serial != serial:
                    raise RuntimeError("Bluetooth session or preset changed")
                if action == "preset":
                    if actual.index != value and actual != context:
                        raise RuntimeError("Unexpected preset during activation")
                    return
                before, after = context.payload, actual.payload
                if (actual.index != context.index or after[:offset] != before[:offset]
                        or after[offset+1:] != before[offset+1:] or after[offset] not in (before[offset], target)):
                    raise RuntimeError("Unexpected Bluetooth LIVE change")

        elif not limited and not isinstance(cmd, _PresetRead):
            self.require("edit")
        if isinstance(cmd, _TunerRequest):
            self.require("tuner")
            self._tuner_command(dev, cmd)
            return
        if isinstance(cmd, _ActiveSave):
            self._save_command(dev, cmd)
            return
        if isinstance(cmd, _PresetRead):
            self._preset_read(dev, cmd)
            return
        if not isinstance(cmd, _PlanRequest) or cmd.plan is not None:
            self._save_revision += 1
            self._issued_save = None
        if isinstance(cmd, _PlanRequest):
            self.require("model")
            if cmd.plan is not None:
                self.require("plan")
            self._plan_command(cmd)
            return
        if self._executor is not None:
            self._executor.invalidate()
        action, key, value, context, block, serial = cmd

        def guard(actual):
            if (self.stop.is_set() or actual.index != context.index or self.pc_serial != serial
                    or (block and actual.blocks[block].raw != context.blocks[block].raw)):
                raise RuntimeError("Control context changed; request cancelled")
        try:
            trial = WriteTrial()
            if action == "preset":
                self._drum_changed()
                if limited:
                    with dev.transport.activation(value) as send:
                        state = dev.select(value, baseline, inspect=inspect, preset_sender=send, trial=trial)
                        self.pc_serial += 1
                        self._midi_revision += 1
                        self.stored = None
                        self.preset_invalidated.emit()
                        self.publish(dev, state)
                else:
                    state = dev.select(value, guard)
            elif action == "scalar":
                if limited:
                    if value == context.payload[offset]:
                        self._command_running.clear()
                        self.completed.emit(f"{key} · unchanged")
                        return
                    dev.write_parameter(key, value, trial, baseline, inspect=inspect,
                                        scalar_sender=dev.transport.send_scalar)
                else:
                    dev.write_parameter(key, value, trial, guard)
                state = trial.final
            elif action in ("enable", "disable"):
                if limited:
                    def send_block(packet, field, initial):
                        dev.transport.send_block(packet, field, initial, action)
                    dev.write_block(key, action, value, trial, baseline, inspect=inspect, block_sender=send_block)
                else:
                    dev.write_block(key, action, value, trial, guard)
                state = trial.final
            else:
                raise ValueError("Model selection requires a reviewed plan")
            if trial.initial and trial.final:
                logger.info("Readback slot=%d attempts=%d observed=%s changed_offsets=%s",
                            state.index+1, trial.attempts, trial.observed,
                            [i for i,(a,b) in enumerate(zip(trial.initial.payload,state.payload)) if a != b])
            if not (limited and action == "preset"):
                self.publish(dev, state)
            result = f"{key or 'Preset'} · {trial.result if action != 'preset' else 'confirmed'}"
        except (ValueError, RuntimeError) as exc:
            if limited and trial.outgoing:
                raise OSError(f"Unconfirmed Bluetooth edit · {exc}") from exc
            logger.warning("Unconfirmed operation: %s", exc)
            result = f"Unconfirmed · {exc}"
            try:
                self.publish(dev, dev.live())
            except OSError as refresh_error:
                raise OSError(f"{result} · {refresh_error}") from refresh_error
        logger.info("%s %s %s: %s", action, key, value, result)
        # The queued Qt completion may re-arm controls immediately.
        self._command_running.clear()
        self.completed.emit(result)

    def run(self):
        logger.info("Opening %s session", self.kind)
        try:
            scope = nullcontext() if self.demo else save_guard.lock(session=True, editing=True)
            with scope, self.connection() as midi:
                if self.kind == "bluetooth":
                    midi.allow_idle_pc = True
                dev = Device(midi, on_event=self.observe)
                if self.stop.is_set():
                    return
                self.progress.emit("READING")
                try:
                    initial = dev.live()
                except TimeoutError:
                    self.initial_timeout = self.kind == "bluetooth"
                    raise
                with self._plan_lock:
                    self._executor = SessionExecutor(dev, self.profile_id, "demo" if self.demo else "real",
                                                     lambda: self._midi_revision, self.stop.is_set,
                                                     plan_sender=midi.send_step if self.kind == "bluetooth" else None)
                self.publish(dev, initial)
                self.connected_kind = self.kind
                self.notice.emit(midi.info.input_port)
                while not self.stop.is_set():
                    for _ in range(64):
                        packet = midi.receive(0)
                        if packet is None:
                            break
                        dev.observe(packet)
                    now = monotonic()
                    periodic = (not self.tuner_owned and self.refresh_interval
                                and now - self.last_read >= self.refresh_interval)
                    if (not self.stop.is_set() and self.commands.empty()
                            and (now >= self.due if self.due is not None else periodic)):
                        self.due = None
                        self.publish(dev, dev.live())
                    try:
                        drum = self._drums.get_nowait()
                    except Empty:
                        drum = None
                    if drum is not None:
                        self._drum_command(dev, drum)
                    try:
                        cmd = self.commands.get_nowait()
                    except Empty:
                        self.stop.wait(.015)
                    else:
                        if isinstance(cmd, (_PlanRequest, _PresetRead, _ActiveSave)) or not self.stop.is_set():
                            self._command_running.set()
                            try:
                                if (self.kind == "bluetooth" and isinstance(cmd, tuple)
                                        and len(cmd) == 6 and cmd[0] in ("scalar", "enable", "disable", "preset")
                                        and (cmd[5] != self.pc_serial or cmd[3] is not self._displayed)):
                                    # A PC or background refresh won the race with the GUI.
                                    self.due = None
                                    self.publish(dev, dev.live())
                                    self._command_running.clear()
                                    self.completed.emit("Control context changed · edit cancelled")
                                else:
                                    self.command(dev, cmd)
                            finally:
                                self._command_running.clear()
                            self.command_finished.emit()
        except Exception as exc:
            if (self.kind == "bluetooth" and not self.connected_kind and self.stop.is_set()
                    and isinstance(exc, InterruptedError)):
                # The helper context has exited. OwnershipError must still surface.
                logger.info("Bluetooth connection cancelled")
                return
            self.unavailable = isinstance(exc, (transport.PortsUnavailable, TimeoutError))
            self.connection_lost = isinstance(exc, OSError) and not isinstance(exc, bluetooth.OwnershipError)
            if self.kind == "bluetooth":
                # Discovery may wait. A failed Connect or uncertain cleanup must stop.
                self.initial_timeout = (self.initial_timeout and isinstance(exc, TimeoutError)
                                        and self.bluetooth_stage == "DISCONNECT_CONFIRMED")
                self.unavailable = self.unavailable and self.bluetooth_stage == "DISCOVERY_COMPLETE"
            if self.unavailable:
                logger.debug("MIDI unavailable: %s", exc)
            else:
                logger.exception("Device session ended")
            self.failed.emit(str(exc))
        else:
            # Save and bank reads can expire the session via stop, without raising.
            self.connection_lost = self.stop.is_set()
        finally:
            self.connected_kind = None
            with self._plan_lock:
                executor = self._executor
                self._executor = None
                try:
                    pending = self.commands.get_nowait()
                except Empty:
                    pending = None
            self._issued_save = None
            try:
                drum = self._drums.get_nowait()
            except Empty:
                pass
            else:
                drum.future.cancel()
            if isinstance(pending, _ActiveSave):
                self._save_command(dev, pending)
            if isinstance(pending, _PresetRead):
                # The context check resolves a queued request before any I/O.
                self._preset_read(dev, pending)
            if isinstance(pending, _PlanRequest) and pending.future.set_running_or_notify_cancel():
                reason = "Session closed before request started"
                if pending.plan is None:
                    pending.future.set_exception(RuntimeError(reason))
                else:
                    pending.future.set_result(ExecutionResult(
                        status="failed_before_write", confirmed=(), failed_step=None, unconfirmed=None,
                        remaining=pending.plan.changes, snapshot=executor.device.last_live,
                        snapshot_uncertain=True, expected=pending.plan.baseline.live, reason=reason,
                        can_replan_after_read=False,
                    ))
            logger.info("Session closed")
