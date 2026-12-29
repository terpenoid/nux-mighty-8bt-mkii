"""Exercise the real Session worker with an isolated Demo transport and explicit clock."""
from threading import Event

import pytest
from test_gui_drum import READ, TAP, exact, drums, editor, qt_app, settings, until
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QScrollArea

from nux import protocol as p
from nux.gui_tempo_trainer import PREFIX, load_config
from nux.tempo_trainer import Completion, Mode, Phase, TrainingConfig


def tempos(m):
    return [packet[12]*128 + packet[13] for packet in m.sent if packet[4:6] == b"\x19\x01"]


@pytest.fixture
def panel(drums):
    w, m, d = drums
    t = d.trainer
    assert not t.toggle.isChecked() and not t.timer.isActive()
    t.toggle.click()
    t.delay.setCurrentIndex(0)
    t.clock = lambda: t.now
    t.now = 0
    m.sent.clear()
    return t


def begin(t):
    t.start_button.click()
    until(lambda: t.run.phase is Phase.RUNNING)


def advance(t, now):
    t.now = now
    t.tick()


@pytest.mark.parametrize("mode", list(Mode))
def test_training_sizes_are_independent_of_progress(drums, panel, mode):
    _, midi, d = drums
    t = panel
    t.mode.setCurrentText(mode.value)
    area = d.findChild(QScrollArea)

    def measured():
        QTest.qWait(30)
        assert not area.horizontalScrollBar().maximum() and not area.verticalScrollBar().maximum()
        return d.size()

    expanded = measured()
    t.toggle.click()
    compact = measured()
    t.toggle.click()
    assert measured() == expanded and not midi.sent
    begin(t)
    assert measured() == expanded and t.stats.isVisible()
    sent = list(midi.sent)
    t.toggle.click()
    assert measured() == compact
    t.toggle.click()
    assert measured() == expanded and midi.sent == sent
    t.end_button.click()
    assert measured() == expanded and t.form.isVisible()


def test_invalid_and_countdown_cancel(drums, panel):
    w, m, d = drums
    t = panel
    expanded = d.size()
    t.end_bpm.setText("60")
    assert not t.start_button.isEnabled() and "different" in t.hint.text()
    t.end_bpm.setText("100")
    t.duration.setText("01:60")
    assert not t.start_button.isEnabled()
    t.duration.setText("00:10")
    t.delay.setCurrentIndex(2)
    t.start_button.click()
    advance(t, 3)
    assert t.run.phase is Phase.COUNTDOWN and "2" in t.count.text()
    assert d.size() == expanded and t.count.isVisible()
    t.end_button.click()
    advance(t, 9)
    assert t.run.phase is Phase.CANCELLED and not t.timer.isActive() and not m.sent
    assert d.size() == expanded and t.form.isVisible()


@pytest.mark.parametrize("policy", list(Completion))
def test_progress_pause_collapse_completion(drums, panel, policy):
    w, m, d = drums
    t = panel
    t.policy.setCurrentText(policy.value)
    expanded = d.size()
    begin(t)
    assert d.size() == expanded and t.stats.isVisible()
    assert tempos(m) == [60] and m.writes() == [p.drum_playback(True)]
    advance(t, 60)
    until(lambda: d.state.tempo_bpm == 90)
    t.toggle.click()
    assert "50%" in t.toggle.text() and t.run.active
    assert d.height() < expanded.height() and d.width() == expanded.width()
    t.toggle.click()
    t.pause_button.click()
    advance(t, 90)
    assert d.size() == expanded
    assert t.run.phase is Phase.PAUSED and t.bar.value() == 50 and tempos(m) == [60, 90]
    t.pause_button.click()
    advance(t, 150)
    until(lambda: d.state.tempo_bpm == 120)
    assert tempos(m) == [60, 90, 120]
    if policy is Completion.REPEAT:
        assert t.run.phase is Phase.COMPLETING
        advance(t, 151)
        until(lambda: t.run.cycle == 2)
        assert tempos(m)[-1] == 60 and t.run.elapsed(151) == 0
        t.end_button.click()
    else:
        until(lambda: t.run.phase is Phase.COMPLETED)
    assert not t.timer.isActive()
    assert d.size() == expanded and t.form.isVisible()
    stop = policy is Completion.STOP_PLAYBACK
    assert m.writes() == [p.drum_playback(True)] + ([p.drum_playback(False)] if stop else [])
    assert d.state.playing is not stop


def test_playing_noop_then_step_down_and_preserve_changes(drums, panel):
    w, m, d = drums
    d.play.click()
    until(lambda: d.state.playing)
    m.sent.clear()
    t = panel
    t.mode.setCurrentText("Step")
    t.end_bpm.setText("112")
    t.start_bpm.setText("120")
    assert "2 steps" in t.hint.text() and "01:00" in t.hint.text()
    begin(t)
    assert m.sent == [READ]
    for key, value in zip(("volume", "bass", "middle", "treble"), (6, 43, 54, 51)):
        exact(d.levels[key], str(value))
        until(lambda: d.phase == "confirmed")
    d.category.setCurrentText("METAL")
    advance(t, 30)
    until(lambda: d.state.tempo_bpm == 115)
    assert d.category.currentText() == "METAL"
    d.rhythm.activated.emit(2)
    until(lambda: d.state.rhythm_id == 22)
    m.drum[2] = 7
    m.queue.append(p.drum_volume(7))
    until(lambda: d.state.volume == 7)
    advance(t, 60)
    until(lambda: t.run.phase is Phase.COMPLETED)
    assert m.drum == bytes([1, 22, 7, 43, 54, 51, 0, 112])
    assert tempos(m) == [115, 112]


@pytest.mark.parametrize("override", ["tap", "step", "entry", "physical tap", "physical stop", "stop"])
def test_explicit_override(drums, panel, override):
    w, m, d = drums
    begin(panel)
    m.sent.clear()
    if override == "tap":
        d.tap.click()
    elif override == "step":
        d.plus.click()
    elif override == "entry":
        d.tempo.selectAll()
        QTest.keyClicks(d.tempo, "138")
        QTest.keyClick(d.tempo, Qt.Key.Key_Return)
    elif override == "physical tap":
        m.drum[6:] = TAP[8:10]
        m.queue.append(TAP)
    elif override == "physical stop":
        m.drum[0] = 0
        m.queue.append(p.drum_playback(False))
    else:
        d.play.click()
    until(lambda: panel.run.phase is Phase.CANCELLED)
    advance(panel, 120)
    until(lambda: d.phase == "confirmed")
    assert tempos(m) == {"step": [61], "entry": [138]}.get(override, [])
    assert m.writes() == ([p.drum_playback(False)] if override == "stop" else [])


@pytest.mark.parametrize("stage", ["baseline", "sent", "play", "stop", "live"])
def test_end_while_worker_busy(drums, panel, stage):
    w, m, d = drums
    entered, release = Event(), Event()
    send = m.send
    t = panel
    if stage in ("live", "stop"):
        t.policy.setCurrentText("Stop playback")
        begin(t)
        m.sent.clear()
    reads = 0

    def hold(packet):
        nonlocal reads
        send(packet)
        reads += packet == READ
        if ((stage == "sent" and tempos(m)) or
                (stage != "sent" and reads == (3 if stage in ("play", "stop") else 1))):
            entered.set()
            assert release.wait(3)

    m.send = hold
    try:
        if stage in ("live", "stop"):
            advance(t, 120)
        else:
            t.start_button.click()
        until(entered.is_set)
        if stage == "sent":
            assert d.tempo.text() == "120"
        if stage == "live":
            d.play.click()
        else:
            t.end_button.click()
    finally:
        release.set()
    until(lambda: d.phase == "confirmed")
    advance(t, 300)
    assert t.run.phase is Phase.CANCELLED
    assert m.writes() == ([p.drum_playback(False)] if stage == "live" else [])
    assert tempos(m) == {"sent": [60], "play": [60], "stop": [120]}.get(stage, [])


def test_reopen_settings_and_shutdown(drums, panel):
    w, m, d = drums
    t = panel
    t.duration.setText("01:10")
    t.mode.setCurrentText("Step")
    t.step.setText("7")
    t.interval.setText("00:02")
    t.policy.setCurrentText("Repeat")
    begin(t)
    m.sent.clear()
    d.close()
    assert not t.run.active and not t.timer.isActive()
    w.open_drum()
    until(lambda: w.drum.phase == "confirmed")
    t = w.drum.trainer
    assert t.toggle.isChecked() and t.run.phase is Phase.IDLE
    assert t.config == TrainingConfig(Mode.STEP, 60, 120, 70, 7, 2, 0, Completion.REPEAT)
    assert m.sent == [READ] and m.drum[0] == 1
    t.delay.setCurrentIndex(3)
    t.start_button.click()
    w.close()
    assert not t.run.active and not t.timer.isActive() and m.sent == [READ]


@pytest.mark.parametrize("bad", ["{", "[]", '{"mode":"Step","completion_policy":"Repeat"}', "null"])
def test_corrupt(settings, bad):
    settings.setValue(PREFIX+"config", bad)
    assert load_config(settings) == TrainingConfig()


@pytest.mark.parametrize("failure", ["disconnect", "timeout", "mismatch"])
def test_failure_never_resumes(drums, panel, failure):
    w, m, d = drums
    begin(panel)
    m.sent.clear()
    send = m.send

    def faulty(packet):
        if failure == "timeout" and packet == READ:
            return
        if failure == "mismatch" and packet[4:6] == b"\x19\x01":
            m.sent.append(packet)
            return
        send(packet)

    m.send = faulty
    if failure == "disconnect":
        w.connect_btn.click()
    else:
        advance(panel, 60)
    until(lambda: not panel.run.active)
    if failure != "mismatch":
        until(lambda: w.worker is None)
        m.send = send
        w.connect_btn.click()
        until(lambda: d.phase == "confirmed")
    else:
        assert panel.run.phase is Phase.FAILED
    advance(panel, 300)
    assert not panel.timer.isActive() and not m.writes()
    assert tempos(m) == ([90] if failure == "mismatch" else [])


def test_queued_targets_are_superseded(drums, panel, monkeypatch):
    from concurrent.futures import Future

    w, m, d = drums
    begin(panel)
    queued = []

    def defer(operation, value, **kwargs):
        future = Future()
        queued.append((operation, value, future))
        return future

    with monkeypatch.context() as patch:
        patch.setattr(w.worker, "request_drum", defer)
        for at in (2, 2.1, 4, 20):
            advance(panel, at)
        assert [item[1] for item in queued] == [61, 62, 70]
        assert all(item[2].cancelled() for item in queued[:-1])
    advance(panel, 40)
    until(lambda: d.state.tempo_bpm == 80)
    assert queued[-1][2].cancelled() and tempos(m) == [60, 80]


def test_cooldown_survives_reopening(drums, panel):
    w, m, d = drums
    begin(panel)
    d.close()
    w.open_drum()
    until(lambda: w.drum.phase == "confirmed")
    t = w.drum.trainer
    t.now = .5
    t.clock = lambda: t.now
    t.start_bpm.setText("70")
    t.start_button.click()
    assert t.run.phase is Phase.STARTING and w.drum.future is None
    advance(t, 1)
    until(lambda: t.run.phase is Phase.RUNNING)
    assert tempos(m) == [60, 70] and m.writes() == [p.drum_playback(True)]


def test_unsafe_refresh_ends_run(drums, panel):
    w, m, d = drums
    begin(panel)
    m.sent.clear()
    m.drum[2] = 110
    d.refresh()
    until(lambda: d.phase == "confirmed")
    until(lambda: panel.run.phase is Phase.FAILED)
    assert not panel.timer.isActive() and m.sent == [READ]


def test_physical_stop_during_automatic_baseline(drums, panel):
    w, m, d = drums
    begin(panel)
    m.sent.clear()
    send = m.send

    def physical(packet):
        send(packet)
        if packet == READ and m.sent.count(READ) == 1:
            m.drum[0] = 0
            m.queue.append(p.drum_playback(False))

    m.send = physical
    advance(panel, 20)
    until(lambda: not panel.run.active)
    until(lambda: d.phase == "confirmed" and not d.state.playing)
    advance(panel, 120)
    assert not m.writes() and not tempos(m)
