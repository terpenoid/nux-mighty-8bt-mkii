"""Deterministic practice sessions, in monotonic seconds."""
import pytest

from nux.tempo_trainer import Completion, Mode, Phase, Trainer, TrainingConfig


@pytest.mark.parametrize("reverse", [False, True])
def test_linear(reverse):
    cfg = TrainingConfig(start_bpm=120, end_bpm=60) if reverse else TrainingConfig()
    times = [-1, 0, 1.99, 2, 20, 60, 118, 119.999, 120, 200]
    expected = [60, 60, 60, 61, 70, 90, 119, 119, 120, 120]
    assert [cfg.target(t) for t in times] == [180-x if reverse else x for x in expected]


def test_fractional_interval_and_fast_ramp():
    cfg = TrainingConfig(end_bpm=63, duration_seconds=7)
    assert [cfg.target(t) for t in range(8)] == [60, 60, 60, 61, 61, 62, 62, 63]
    cfg = TrainingConfig(start_bpm=200, end_bpm=60, duration_seconds=1)
    assert cfg.target(.5) == 130 and cfg.target(.999) == 61


@pytest.mark.parametrize("start,end,targets", [(60, 73, [60, 65, 70, 73]),
                                               (73, 60, [73, 68, 63, 60])])
def test_steps(start, end, targets):
    cfg = TrainingConfig(Mode.STEP, start, end)
    assert cfg.duration == 90 and cfg.steps == 3
    assert [cfg.target(t) for t in (0, 30, 60, 90)] == targets
    assert cfg.target(89.99) == targets[-2] and cfg.target(999) == end
    assert TrainingConfig(Mode.STEP).duration == 360


@pytest.mark.parametrize("options", [
    dict(start_bpm=59), dict(end_bpm=201), dict(end_bpm=60), dict(start_bpm=True),
    dict(end_bpm=65.5), dict(mode="Linear"), dict(completion_policy=None),
    dict(step_bpm=0), dict(step_bpm=False), dict(duration_seconds=6000),
    dict(interval_seconds=0), dict(duration_seconds=0), dict(start_delay=2), dict(start_delay=False),
])
def test_invalid(options):
    with pytest.raises(ValueError):
        TrainingConfig(**options)


def running(**options):
    run = Trainer()
    run.start(TrainingConfig(start_delay=0, **options), 0)
    a = run.next_action(0, 60, True)
    run.confirm(a, 0, 60, True, sent=False)
    assert run.phase is Phase.RUNNING
    return run


def test_countdown_and_startup_excluded():
    r = Trainer()
    r.start(TrainingConfig(), 0)
    assert r.countdown(2.1) == 3 and r.next_action(4.99, 80, False) is None
    r.cancel()
    assert r.next_action(9, 80, False) is None
    r.start(TrainingConfig(), 10)
    a = r.next_action(15, 80, False)
    assert a.value == 60 and r.next_action(20, 80, False) is None
    r.confirm(a, 22, 60, False, sent=True)
    play = r.next_action(23, 60, False)
    assert play.value is True
    r.confirm(play, 25, 60, True, sent=True)
    assert r.elapsed(27) == 2


def test_late_ticks_and_confirmation_rate_limit():
    r = running(duration_seconds=2)
    a = r.next_action(.5, 60, True)
    assert a.value == 75
    assert r.next_action(1.5, 60, True) is None
    r.confirm(a, 1.6, 75, True, sent=True)
    assert r.next_action(2.59, 75, True) is None
    final = r.next_action(2.61, 75, True)
    assert final.value == 120 and r.phase is Phase.RUNNING
    assert r.next_action(5, 75, True) is None
    r.confirm(final, 6, 120, True, sent=True)
    assert r.phase is Phase.COMPLETED and r.elapsed(10) == 2


def test_pause_and_resume_after_inflight_final():
    r = running()
    r.pause(1)
    assert r.next_action(40, 60, True) is None and r.elapsed(40) == 1
    r.resume(50)
    assert r.next_action(50, 60, True) is None
    assert r.elapsed(51) == 2
    a = r.next_action(169, 60, True)
    r.pause(170)
    r.confirm(a, 171, 120, True, sent=True)
    assert r.phase is Phase.PAUSED
    r.resume(180)
    assert r.next_action(180, 120, True) is None and r.phase is Phase.COMPLETED


def test_generation_invalidates_old_stop():
    r = running(completion_policy=Completion.STOP_PLAYBACK)
    r.confirm(r.next_action(120, 60, True), 121, 120, True, sent=True)
    stop = r.next_action(121, 120, True)
    assert stop.value is False
    r.cancel()
    r.start(TrainingConfig(start_delay=0), 123)
    fresh = r.next_action(123, 120, True)
    assert fresh.generation != stop.generation
    r.confirm(stop, 124, 120, False, sent=True)
    assert r.pending is fresh and r.phase is Phase.STARTING
    r.confirm(fresh, 125, 61, True, sent=True)
    assert r.phase is Phase.FAILED and r.next_action(126, 61, True) is None


def test_repeat_requires_confirmed_reset_and_never_plays():
    r = running(completion_policy=Completion.REPEAT)
    r.confirm(r.next_action(120, 60, True), 121, 120, True, sent=True)
    assert r.next_action(121.9, 120, True) is None
    reset = r.next_action(122, 120, True)
    assert reset.operation == "tempo" and reset.value == 60 and r.cycle == 1
    r.confirm(reset, 123, 60, True, sent=True)
    assert r.phase is Phase.RUNNING and r.cycle == 2 and r.elapsed(124) == 1
    assert r.next_action(124, 60, False) is None and r.phase is Phase.FAILED
