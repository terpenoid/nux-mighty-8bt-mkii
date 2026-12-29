"""Elapsed-time drum practice planning. All timestamps are monotonic seconds."""
from dataclasses import dataclass
from enum import Enum, auto
from math import ceil


class Mode(Enum):
    LINEAR = "Linear"
    STEP = "Step"


class Completion(Enum):
    KEEP_FINAL_TEMPO = "Keep final tempo"
    STOP_PLAYBACK = "Stop playback"
    REPEAT = "Repeat"


class Phase(Enum):
    IDLE = auto()
    COUNTDOWN = auto()
    STARTING = auto()
    RUNNING = auto()
    PAUSED = auto()
    COMPLETING = auto()
    COMPLETED = auto()
    CANCELLED = auto()
    FAILED = auto()


@dataclass(frozen=True, slots=True)
class TrainingConfig:
    mode: Mode = Mode.LINEAR
    start_bpm: int = 60
    end_bpm: int = 120
    duration_seconds: int = 120
    step_bpm: int = 5
    interval_seconds: int = 30
    start_delay: int = 5
    completion_policy: Completion = Completion.KEEP_FINAL_TEMPO

    def __post_init__(self):
        if not isinstance(self.mode, Mode) or not isinstance(self.completion_policy, Completion):
            raise ValueError("Choose a mode and a completion policy.")
        for value in (self.start_bpm, self.end_bpm):
            if type(value) is not int or not 60 <= value <= 200:
                raise ValueError("Start and end must be whole numbers from 60 to 200 BPM.")
        if self.start_bpm == self.end_bpm:
            raise ValueError("Choose different start and end BPM.")
        for value in (self.duration_seconds, self.interval_seconds):
            if type(value) is not int or not 1 <= value <= 5999:
                raise ValueError("Use a time from 00:01 to 99:59.")
        if type(self.step_bpm) is not int or self.step_bpm < 1:
            raise ValueError("Step must be a positive whole number.")
        if type(self.start_delay) is not int or self.start_delay not in (0, 3, 5, 10):
            raise ValueError("Choose a valid start delay.")

    @property
    def distance(self):
        return abs(self.end_bpm - self.start_bpm)

    @property
    def steps(self):
        return (self.distance + self.step_bpm - 1) // self.step_bpm

    @property
    def duration(self):
        return self.duration_seconds if self.mode is Mode.LINEAR else self.steps * self.interval_seconds

    def target(self, elapsed):
        if elapsed >= self.duration:
            return self.end_bpm
        elapsed = max(0, elapsed)
        if self.mode is Mode.LINEAR:
            change = min(self.distance - 1, int(elapsed * self.distance / self.duration))
        else:
            change = int(elapsed // self.interval_seconds) * self.step_bpm
        return self.start_bpm + (change if self.end_bpm > self.start_bpm else -change)


@dataclass(frozen=True, slots=True)
class Action:
    generation: int
    operation: str
    value: int | bool


@dataclass
class TempoCooldown:
    """Shared by successive panels in one editor, never persisted."""

    ready_at: float = 0
    awaiting_snapshot: bool = False

    def defer(self, now):
        self.ready_at = max(self.ready_at, now + 1)


class Trainer:
    """One outstanding intent. The caller supplies only confirmed observations."""

    def __init__(self, cooldown=None):
        self.config = TrainingConfig()
        self.generation = 0
        self.phase = Phase.IDLE
        self.pending = None
        self.cycle = 0
        self.cooldown = cooldown or TempoCooldown()
        self._anchor = self._frozen = 0

    @property
    def active(self):
        return self.phase in (Phase.COUNTDOWN, Phase.STARTING, Phase.RUNNING,
                              Phase.PAUSED, Phase.COMPLETING)

    def start(self, config, now):
        if self.active or not isinstance(config, TrainingConfig):
            raise ValueError("A new run requires an idle trainer and valid settings.")
        self.config = config
        self.generation += 1
        self.cycle = 1
        self._frozen = 0
        self._prepared = False
        self._count_until = now + config.start_delay
        self.phase = Phase.COUNTDOWN if config.start_delay else Phase.STARTING

    def countdown(self, now):
        return max(0, ceil(self._count_until - now)) if self.phase is Phase.COUNTDOWN else 0

    def elapsed(self, now):
        if self.phase is Phase.RUNNING:
            return min(self.config.duration, max(0, now - self._anchor))
        return self._frozen

    def cancel(self, *, failed=False):
        if self.active:
            self.generation += 1
            self.pending = None
            self.phase = Phase.FAILED if failed else Phase.CANCELLED

    def pause(self, now):
        if self.phase is Phase.RUNNING:
            self._frozen = self.elapsed(now)
            self.pending = None
            self.phase = Phase.PAUSED

    def resume(self, now):
        if self.phase is Phase.PAUSED:
            self._anchor = now - self._frozen
            self.phase = Phase.RUNNING

    def _begin_cycle(self, now):
        self._anchor = now
        self._frozen = 0
        self.phase = Phase.RUNNING

    def next_action(self, now, bpm, playing):
        if not self.active or self.pending or self.phase is Phase.PAUSED:
            return None
        if self.phase is Phase.COUNTDOWN:
            if self.countdown(now):
                return None
            self.phase = Phase.STARTING
        if type(playing) is not bool or (not playing and self.phase is not Phase.STARTING):
            self.cancel(failed=True)
            return None

        cfg = self.config
        operation = "tempo"
        if self.phase is Phase.STARTING:
            # Even a matching displayed BPM needs a fresh, guarded no-op.
            if self._prepared:
                if bpm != cfg.start_bpm or playing:
                    self.cancel(failed=True)
                    return None
                operation, target = "playback", True
            else:
                target = cfg.start_bpm
        elif self.phase is Phase.RUNNING:
            target = cfg.target(self.elapsed(now))
            if target == bpm:
                # A SET already on the wire can finish during Pause.
                if bpm == cfg.end_bpm:
                    self._finish_cycle()
                return None
        elif cfg.completion_policy is Completion.STOP_PLAYBACK:
            operation, target = "playback", False
        else:
            target = cfg.start_bpm
        if operation == "tempo" and now < self.cooldown.ready_at:
            return None
        self.pending = Action(self.generation, operation, target)
        return self.pending

    def confirm(self, action, now, bpm, playing, *, sent):
        # Keep the cooldown across cancellation, pause and subsequent runs.
        if sent and action.operation == "tempo":
            self.cooldown.defer(now)
        if action is not self.pending or action.generation != self.generation:
            return
        self.pending = None
        if (type(playing) is not bool or
                (action.operation == "tempo" and bpm != action.value) or
                (action.operation == "playback" and playing is not action.value)):
            self.cancel(failed=True)
            return
        if self.phase is Phase.STARTING:
            if playing:
                self._begin_cycle(now)
            else:
                self._prepared = True
        elif self.phase is Phase.COMPLETING:
            if action.operation == "playback":
                self.phase = Phase.COMPLETED
            elif playing:
                self.cycle += 1
                self._begin_cycle(now)
            else:
                self.cancel(failed=True)
        elif not playing:
            self.cancel(failed=True)
        elif bpm == self.config.end_bpm:
            self._finish_cycle()

    def _finish_cycle(self):
        self._frozen = self.config.duration
        self.phase = (Phase.COMPLETED if self.config.completion_policy is Completion.KEEP_FINAL_TEMPO
                      else Phase.COMPLETING)
