"""One-shot model transition execution for the worker owning a Device."""
from dataclasses import dataclass
from uuid import uuid4

from .blocks import catalog, model_named, parameters, target_value, validate_value
from .device import WriteTrial
from .models import LiveState
from .planner import Confirmed, Field, Plan


class StaleContext(RuntimeError):
    pass


@dataclass(frozen=True)
class StepResult:
    step: Field
    trial: WriteTrial


@dataclass(frozen=True)
class ExecutionResult:
    status: str
    confirmed: tuple[StepResult, ...]
    failed_step: Field | None
    unconfirmed: StepResult | None
    remaining: tuple[Field, ...]
    snapshot: LiveState | None
    snapshot_uncertain: bool
    expected: LiveState | None
    reason: str
    can_replan_after_read: bool
    baseline_accepted: bool = False


@dataclass(frozen=True)
class _Operation:
    step: Field
    action: str
    argument: str | int | None
    before: LiveState
    after: LiveState


def _named(block, ident):
    if type(ident) is not int:
        raise ValueError("Expected a catalog model ID")
    for model in catalog()[block]["models"]:
        if model["name"] and model["id_candidate"] == ident:
            return model["name"]
    raise ValueError(f"Unknown {block} model ID {ident}")


def _resolve_step(state, step, primary, target):
    """Resolve a projected step using the installed production write catalog."""
    block = step.block
    if block != primary and not (primary == "amp" and block == "ir"):
        raise ValueError("Step outside target blocks")
    offset = catalog()[block]["offset"]
    head = state.payload[offset]
    active = head & 63
    if block != primary and (state.payload[catalog()[primary]["offset"]] & 63 != target or step.key == "bypass"):
        raise ValueError("Paired IR step outside the selected AMP context")
    if type(step.model_id) is not int:
        raise ValueError("Missing model context")
    if step.key == "model":
        if step.model_id != step.value or (block == primary and step.value != target):
            raise ValueError("Model selection does not match target")
        before = active
        action, arg = "select", _named(block, step.value)
        raw = target_value(block, action, arg, head)
    else:
        if active != step.model_id:
            raise ValueError("Step model differs from projected model")
        if step.key == "bypass":
            if type(step.value) is not bool:
                raise ValueError("Expected boolean bypass")
            before = bool(head & 64)
            action, arg = ("disable" if step.value else "enable"), None
            raw = target_value(block, action, arg, head)
        else:
            if block == primary and active != target:
                raise ValueError("Scalar step precedes the target model selection")
            if not isinstance(step.key, str) or not step.key.startswith(block + "."):
                raise ValueError("Expected scoped parameter key")
            model = model_named(block, _named(block, active))
            field = parameters(model).get(step.key)
            if not field or not field["write_key"]:
                raise ValueError("Parameter lacks reviewed write support")
            validate_value(field, step.value)
            offset = field["offset"]
            before = state.payload[offset]
            action, arg, raw = "scalar", step.value, step.value
    if type(step.before) is not type(before) or step.before != before:
        raise ValueError(f"Invalid planned initial value for {block}/{step.key}")
    payload = bytearray(state.payload)
    payload[offset] = raw
    after = LiveState(state.index, bytes(payload))
    return _Operation(step, action, arg, state, after)


class SessionExecutor:
    """Worker-owned; a fresh, explicitly requested baseline authorizes one attempt."""

    def __init__(self, dev, profile_id, namespace, revision, stopped, *, plan_sender=None):
        self.plan_sender = plan_sender
        self.device = dev
        self.profile_id = profile_id
        self.namespace = namespace
        self.session_id = uuid4().hex
        self.revision = revision
        self.stopped = stopped
        self._lost = False
        self.invalidate()

    def invalidate(self):
        self._baseline = None
        self._generation = None

    def observe_live(self, live):
        if self._baseline is not None and live != self._baseline.live:
            self.invalidate()

    def baseline(self):
        self.invalidate()
        if self._lost or self.stopped():
            raise StaleContext("Session unavailable")
        live = self.device.live()
        if self.stopped():
            raise StaleContext("Session stopped")
        self._baseline = Confirmed(self.profile_id, self.namespace, self.session_id, live)
        self._generation = self.revision()
        return self._baseline

    def execute(self, plan: Plan):
        baseline, generation = self._baseline, self._generation
        baseline_accepted = False
        confirmed = []
        step = None
        trial = None
        expected = None
        remaining = plan.changes
        dev = self.device

        def session_guard():
            if self.stopped() or generation != self.revision():
                raise StaleContext("Session stopped or MIDI context changed")

        def guard(actual):
            session_guard()
            if actual != expected:
                raise StaleContext("Live preset or payload differs from the expected baseline")

        try:
            if baseline is None or plan.baseline is not baseline:
                raise StaleContext("Baseline belongs to another attempt or session")
            self.invalidate()
            if ((plan.scope.mode == "per_preset" and plan.scope.preset_index != baseline.live.index)
                    or (plan.scope.mode == "current_session_only" and plan.scope.session_id != baseline.session_id)):
                raise StaleContext("Plan memory scope differs from session context")
            session_guard()
            primary, target = plan.target
            if primary not in catalog():
                raise ValueError("Invalid target block")
            expected = baseline.live
            offset = catalog()[primary]["offset"]
            target_value(primary, "select", _named(primary, target), expected.payload[offset])
            operations = []
            projected = expected
            for step in plan.changes:
                op = _resolve_step(projected, step, primary, target)
                operations.append(op)
                projected = op.after
            if projected.payload[offset] & 63 != target:
                raise ValueError("Plan does not reach target model")
            step = None
            with dev.serialized():
                guard(dev.live())
                baseline_accepted = True
                for index, op in enumerate(operations):
                    step, trial = op.step, WriteTrial()
                    remaining = plan.changes[index + 1:]
                    expected = op.before

                    def inspect(actual):
                        session_guard()
                        if actual != op.before and actual != op.after:
                            raise StaleContext("Unexpected payload or preset during readback")

                    def send_step(packet, key, baseline):
                        self.plan_sender(packet, key, baseline, op.action, op.argument)

                    sender = send_step if self.plan_sender else None
                    if op.before == op.after:
                        trial.initial = trial.final = dev.live()
                        guard(trial.final)
                        trial.result = "no-op"
                    elif op.action == "scalar":
                        dev.write_parameter(step.key, op.argument, trial, guard, inspect=inspect,
                                            scalar_sender=sender)
                    else:
                        dev.write_block(step.block, op.action, op.argument, trial, guard, inspect=inspect,
                                        block_sender=sender)
                    expected = op.after
                    guard(trial.final)
                    confirmed.append(StepResult(step, trial))
            return ExecutionResult("completed", tuple(confirmed), None, None, (), dev.last_live,
                                   False, expected, "", True, baseline_accepted)
        except (RuntimeError, ValueError, OSError) as exc:
            if isinstance(exc, OSError):
                self._lost = True
            attempted = trial is not None and bool(trial.outgoing)
            if attempted:
                expected = op.after
                if trial.result == "confirmed":
                    trial.result = "context_changed"
            if confirmed:
                status = "partial"
            elif attempted:
                status = "failed"
            elif isinstance(exc, StaleContext):
                status = "rejected_stale_context"
            else:
                status = "failed_before_write"
            return ExecutionResult(status, tuple(confirmed), step, StepResult(step, trial) if attempted else None,
                                   remaining, dev.last_live, True, expected, str(exc),
                                   not self._lost and not self.stopped(), baseline_accepted)
