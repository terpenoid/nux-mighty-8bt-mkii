"""Only the isolated demo editor from test_desktop is used here."""
from threading import Event, get_ident
from time import monotonic

import pytest
from test_desktop import editor, exact, qt_app, settings, until
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from nux import protocol as p
from nux.gui_drum import TapSeries
from nux.drum import RHYTHMS

READ = p.DRUM_STATE_REQUEST
TAP = bytes.fromhex("F0 43 58 70 7E 02 19 02 01 09 00 00 00 00 F7")


@pytest.fixture
def drums(editor):
    w, link = editor
    link.sent.clear()
    w.drum_action.trigger()
    d = w.drum
    until(lambda: d.phase == "confirmed")
    return w, link, d


def test_open_browse_select_and_close(drums):
    w, m, d = drums
    assert m.sent == [READ] and d.category.count() == 10
    w.open_drum()
    assert w.drum is d
    ids = []
    for i in range(10):
        d.category.setCurrentIndex(i)
        ids.extend(d.rhythm.itemData(j) for j in range(d.rhythm.count()))
    assert ids == [r.raw_id for r in RHYTHMS]
    d.category.setCurrentText("METAL")
    assert d.rhythm.currentIndex() == -1 and m.sent == [READ]
    d.rhythm.activated.emit(2)
    until(lambda: d.phase == "confirmed" and d.state.rhythm_id == 22)
    assert d.rhythm.currentText() == "03 — Heavy Bass"
    d.refresh_button.click()
    until(lambda: d.phase == "confirmed")
    assert m.writes() == [p.drum_rhythm(22)]
    compact = d.size()
    d.resize(640, 520)
    assert d.size() == compact
    d.move(-4000, -4000)
    d.close()
    assert w.drum is None and w.worker.isRunning()
    w.open_drum()
    until(lambda: w.drum.phase == "confirmed")
    assert w.drum.size() == compact and w.drum.screen().availableGeometry().intersects(w.drum.geometry())
    assert m.writes() == [p.drum_rhythm(22)]


def test_unknown_values(drums):
    w, m, d = drums
    m.drum[:] = bytes([3, 100, 126, 40, 50, 60, 2, 1])
    d.refresh()
    until(lambda: d.phase == "confirmed")
    assert not d.play.isEnabled() and d.play.text() == "—"
    assert "100" in d.rhythm.placeholderText() and d.tempo.text() == "257"
    assert d.labels["volume"].text() == "126"
    assert not d.tap.isEnabled() and not m.writes() and m.sent == [READ, READ]


def test_play_stop_and_reconnect(drums):
    w, m, d = drums
    d.play.click()
    d.play.click()
    until(lambda: d.state.playing)
    assert d.play.text() == "STOP" and d.tempo.isEnabled() and d.tap.isEnabled()
    assert m.writes() == [p.drum_playback(True)]
    exact(d.levels["volume"], str(25))
    d.play.click()
    until(lambda: d.phase == "confirmed" and not d.state.playing)
    assert m.writes() == [p.drum_playback(True), p.drum_playback(False)]
    exact(d.levels["bass"], str(45))
    w.connect_btn.click()
    until(lambda: w.worker is None)
    assert d.phase == "disconnected" and not d.play.isEnabled()
    m.drum[3] = 15
    w.connect_btn.click()
    until(lambda: d.phase == "confirmed")
    assert d.state.bass == 15 and len(m.writes()) == 2
    d.play.click()
    until(lambda: d.state.playing)
    d.close()
    QTest.qWait(80)
    assert m.drum[0] == 1 and len(m.writes()) == 3


def test_physical_bursts_and_guards(drums):
    w, m, d = drums
    m.sent.clear()
    worker = w.worker
    old = worker._save_revision, worker._midi_revision
    m.drum[2] = 28
    for value in range(9, 29):
        m.queue.append(p.drum_volume(value))
    until(lambda: d.phase == "stale" and d.labels["volume"].text() == "28")
    until(lambda: d.phase == "confirmed" and d.state.volume == 28)
    assert m.sent == [READ] and worker._save_revision > old[0] and worker._midi_revision > old[1]
    m.queue.append(TAP[:6]+b"\x03"+TAP[7:])
    QTest.qWait(350)
    assert m.sent == [READ] and d.state.tempo_bpm == 120
    d.tap.click()
    m.drum[0] = 1
    m.queue.append(p.drum_playback(True))
    until(lambda: d.play.text() == "STOP")
    assert d.tap_series.last is None
    until(lambda: d.phase == "confirmed")
    m.drum[6:] = TAP[8:10]
    # Identical TAPs need separate delivery checks. Keep the 400 ms burst
    # cadence to catch a premature normal (300 ms) refresh before settling.
    delivered = []
    worker.drum_event.connect(delivered.append, Qt.QueuedConnection)
    for count in (1, 2):
        deadline = monotonic() + .4
        m.queue.append(TAP)
        until(lambda: len(delivered) == count and d.phase == "stale"
              and d.tempo.text() == "137" and monotonic() >= deadline)
        assert delivered[-1] == p.decode_drum_event(TAP)
    assert d.tempo.text() == "137" and m.sent == [READ, READ]
    until(lambda: d.state.tempo_bpm == 137)
    assert m.sent.count(READ) == 3 and not m.writes()


def test_coalescing_and_concurrent_guitar(drums):
    w, m, d = drums
    entered, release = Event(), Event()
    send = m.send
    gui_thread = get_ident()
    def delayed(packet):
        assert get_ident() != gui_thread
        if packet == p.drum_volume(13):
            entered.set()
            assert release.wait(3)
        send(packet)
    m.send = delayed
    exact(d.levels["volume"], str(13))
    try:
        until(entered.is_set)
        for value in range(14, 71):
            exact(d.levels["volume"], str(value))
        exact(d.levels["bass"], str(77))
        w.slots[0].setFocus()
        exact(w.strips["delay"].numeric["Mix"], "35")
        assert d.labels["volume"].text() == "70"
    finally:
        release.set()
    until(lambda: d.phase == "confirmed" and not w.pending)
    assert d.state.volume == 70 and d.state.bass == 77
    assert w.confirmed.parameters["delay"] == 35
    assert [v for v in m.writes() if v[1] == 79] == [p.drum_volume(13), p.drum_volume(70)]
    assert m.writes().count(p.drum_bass(77)) == 1


def test_cancel_before_send(drums):
    w, m, d = drums
    entered, release = Event(), Event()
    send = m.send
    def delayed(packet):
        if packet == READ:
            entered.set()
            assert release.wait(3)
        send(packet)
    m.send = delayed
    d.play.click()
    try:
        until(entered.is_set)
        d.close()
    finally:
        release.set()
    QTest.qWait(150)
    assert not m.writes() and w.worker.isRunning()


@pytest.fixture
def drum_clock(drums, monkeypatch):
    # Let Qt and the worker run normally. Only device deadlines and retry
    # pauses use virtual time, independent of Python thread scheduling.
    device = drums[0].worker._executor.device
    now = 0.0

    def advance(seconds):
        nonlocal now
        now += seconds

    monkeypatch.setattr(device, "clock", lambda: now)
    monkeypatch.setattr(device, "pause", advance)
    return advance


def test_failed_write_drops_pending(drums, drum_clock):
    w, m, d = drums
    m.drop_write = True
    exact(d.levels["middle"], str(17))
    exact(d.levels["treble"], str(28))
    until(lambda: d.phase == "failed")
    assert m.writes() == [p.drum_middle(17)] and not d.desired
    assert d.labels["middle"].text() == "50" and not d.play.isEnabled()
    assert m.sent.count(READ) == 12  # Initial state, baseline and ten mismatches.
    d.refresh_button.click()
    until(lambda: d.phase == "confirmed")


def test_late_drum_readback_expires_session(drums, drum_clock, monkeypatch):
    w, m, d = drums
    receive = m.receive

    def late_reply(timeout):
        packet = receive(timeout)
        if packet is not None and m.writes():
            # The first post-write snapshot arrives after the confirmation deadline.
            drum_clock(timeout + 0.001)
        return packet

    monkeypatch.setattr(m, "receive", late_reply)
    errors = []
    w.worker.failed.connect(errors.append, Qt.QueuedConnection)
    m.drop_write = True
    exact(d.levels["middle"], str(17))
    exact(d.levels["treble"], str(28))
    until(lambda: w.worker is None and d.phase == "disconnected" and errors)
    assert errors == ["Drum session expired. Reconnect to refresh."]
    assert m.sent == [READ, READ, p.drum_middle(17), READ]
    assert not d.desired and d.future is None and d.worker is None
    assert not d.play.isEnabled() and not d.refresh_button.isEnabled()


def test_tap_series():
    taps = TapSeries()
    assert taps.press(0) is taps.press(.1) is None
    assert taps.press(.5) == 120
    for i in range(1, 5):
        bpm = taps.press(.5+i*.4)
    assert bpm == 150
    assert taps.press(5) is None and taps.press(6) == 60


def test_tap_and_numeric(drums, monkeypatch):
    w, m, d = drums
    ticks = iter([0, .4, .8, 1.2])
    monkeypatch.setattr("nux.gui_drum.monotonic", lambda: next(ticks))
    for _ in range(4):
        d.tap.click()
    assert d.tempo.text() == "150" and m.sent == [READ]
    until(lambda: d.state.tempo_bpm == 150)
    assert len([pkt for pkt in m.sent if pkt.startswith(p.PREFIX+b"\x19\x01")]) == 1
    assert not m.writes()
    d.tempo.selectAll()
    QTest.keyClicks(d.tempo, "13")
    assert d.phase == "confirmed"
    QTest.keyClicks(d.tempo, "7")
    QTest.keyClick(d.tempo, Qt.Key.Key_Return)
    until(lambda: d.state.tempo_bpm == 137)
    d.plus.click()
    until(lambda: d.state.tempo_bpm == 138)


def test_external_change_during_confirmation(drums):
    w, m, d = drums
    send = m.send
    def external(packet):
        send(packet)
        if packet == p.drum_bass(39):
            m.drum[2] = 37
            m.queue.append(p.drum_volume(37))
    m.send = external
    exact(d.levels["bass"], str(39))
    exact(d.levels["treble"], str(58))
    until(lambda: d.phase == "stale")
    until(lambda: d.phase == "confirmed" and d.state.volume == 37)
    assert d.state.bass == 39 and d.state.treble == 50
    assert m.writes() == [p.drum_bass(39)]


def test_pc_cancels_tap_and_disconnect_clears_pending(drums, monkeypatch):
    w, m, d = drums
    ticks = iter([0, .4])
    monkeypatch.setattr("nux.gui_drum.monotonic", lambda: next(ticks))
    d.tap.click()
    d.tap.click()
    m.queue.append(p.program_change(0))
    until(lambda: d.phase == "stale")
    assert d.tap_bpm is None and not d.tap_end.isActive()
    until(lambda: d.phase == "confirmed")
    m.lost = True
    exact(d.levels["volume"], str(85))
    until(lambda: w.worker is None)
    assert d.phase == "disconnected" and not d.desired and not m.writes()


def test_delay_readback_and_no_feedback(drums):
    w, m, d = drums
    send = m.send
    old = bytes(m.drum)
    def delayed(packet):
        send(packet)
        if packet == READ and m.writes() and m.sent.count(READ) == 3:
            m.queue.pop()
            m.queue.append(p.PREFIX+b"\x19\x02"+old+b"\xf7")
    m.send = delayed
    exact(d.levels["treble"], str(21))
    until(lambda: d.phase == "confirmed" and d.state.treble == 21)
    assert m.sent.count(READ) == 4 and m.writes() == [p.drum_treble(21)]


def test_play_waits_for_final_volume_and_release(drums):
    w, m, d = drums
    dial = d.dials["volume"]
    center = dial.rect().center()
    QTest.mousePress(dial, Qt.LeftButton, pos=center)
    QTest.mouseMove(dial, center - QPoint(0, 4))
    QTest.mouseMove(dial, center + QPoint(0, 4))
    assert not d.play.isEnabled() and d.labels["volume"].text() == "4"
    QTest.mouseRelease(dial, Qt.LeftButton, pos=center + QPoint(0, 4))
    until(lambda: d.phase == "confirmed" and d.state.volume == 4)
    assert d.play.isEnabled() and m.writes() == [p.drum_volume(4)]


def test_timeout_ends_session(drums):
    w, m, d = drums
    send = m.send
    def timeout(packet):
        if packet != READ:
            send(packet)
    m.send = timeout
    d.refresh()
    until(lambda: w.worker is None and d.phase == "disconnected")
    assert not m.writes()


def test_stop_event_cancels_pending_tempo_and_local_tap(drums, monkeypatch):
    w, m, d = drums
    d.play.click()
    until(lambda: d.state.playing)
    m.sent.clear()
    entered, release = Event(), Event()
    send = m.send

    def hold_baseline(packet):
        send(packet)
        if packet == READ and not entered.is_set():
            entered.set()
            assert release.wait(3)

    m.send = hold_baseline
    ticks = iter([0, .4])
    monkeypatch.setattr("nux.gui_drum.monotonic", lambda: next(ticks))
    d.plus.click()
    try:
        until(entered.is_set)
        d.plus.click()
        d.tap.click()
        d.tap.click()
        assert d.tap_end.isActive() and d.desired["tempo"] == 122
        m.drum[0] = 0
        m.queue.append(p.drum_playback(False))
    finally:
        release.set()
    until(lambda: d.phase == "stale")
    assert not d.tap_end.isActive() and not d.desired
    until(lambda: d.phase == "confirmed")
    assert d.state.tempo_bpm == 120 and all(packet == READ for packet in m.sent)


def test_stop_priority_with_inflight_operation(drums):
    w, m, d = drums
    d.play.click()
    until(lambda: d.state.playing)
    assert d.tap.isEnabled() and d.tempo.isEnabled()
    entered, release = Event(), Event()
    send = m.send

    def hold_write(packet):
        send(packet)
        if packet == p.drum_bass(41):
            entered.set()
            assert release.wait(3)

    m.send = hold_write
    exact(d.levels["bass"], str(41))
    try:
        until(entered.is_set)
        exact(d.levels["volume"], str(7))
        exact(d.levels["treble"], str(37))
        d.play.click()
        assert d.desired == {"playback": False}
    finally:
        release.set()
    until(lambda: d.phase == "confirmed" and not d.state.playing)
    assert m.writes() == [p.drum_playback(True), p.drum_bass(41), p.drum_playback(False)]


def test_live_numeric_steps_and_tap_have_no_playback_commands(drums, monkeypatch):
    w, m, d = drums
    d.play.click()
    until(lambda: d.state.playing)
    m.sent.clear()
    d.tempo.selectAll()
    QTest.keyClicks(d.tempo, "127")
    QTest.keyClick(d.tempo, Qt.Key.Key_Return)
    until(lambda: d.state.tempo_bpm == 127)
    d.plus.click()
    until(lambda: d.state.tempo_bpm == 128)
    d.minus.click()
    until(lambda: d.state.tempo_bpm == 127)
    ticks = iter([0, .4, .8, 1.2])
    monkeypatch.setattr("nux.gui_drum.monotonic", lambda: next(ticks))
    for _ in range(4):
        d.tap.click()
    assert d.tempo.text() == "150" and d.state.tempo_bpm == 127
    until(lambda: d.state.tempo_bpm == 150)
    assert d.state.playing and d.play.text() == "STOP"
    assert [packet for packet in m.sent if packet != READ] == [
        p.drum_tempo(d.state, bpm) for bpm in (127, 128, 127, 150)]


@pytest.mark.parametrize("sent", [False, True])
def test_gui_stop_during_tempo(drums, sent):
    w, m, d = drums
    d.play.click()
    until(lambda: d.state.playing)
    m.sent.clear()
    entered, release = Event(), Event()
    send = m.send
    command = p.drum_tempo(d.state, 121)

    def hold(packet):
        send(packet)
        if packet == (command if sent else READ) and not entered.is_set():
            entered.set()
            assert release.wait(3)

    m.send = hold
    d.plus.click()
    try:
        until(entered.is_set)
        d.plus.click()
        d.play.click()
        assert d.desired == {"playback": False}
    finally:
        release.set()
    until(lambda: d.phase == "confirmed" and not d.state.playing)
    assert d.state.tempo_bpm == (121 if sent else 120)
    assert [pkt for pkt in m.sent if pkt != READ] == ([command] if sent else []) + [p.drum_playback(False)]


def test_unsolicited_stopped_state_cancels_live_tap(drums, monkeypatch):
    w, m, d = drums
    d.play.click()
    until(lambda: d.state.playing)
    m.sent.clear()
    ticks = iter([0, .4])
    monkeypatch.setattr("nux.gui_drum.monotonic", lambda: next(ticks))
    d.tap.click()
    d.tap.click()
    assert d.tap_end.isActive()
    m.drum[0] = 0
    m.queue.append(p.PREFIX + b"\x19\x02" + bytes(m.drum) + b"\xf7")
    until(lambda: d.phase == "stale")
    assert not d.tap_end.isActive()
    until(lambda: d.phase == "confirmed" and not d.state.playing)
    assert m.sent == [READ]


def test_drum_hover_fine_exact_and_cancel(drums):
    from test_gui_parameters import wheel, drag
    w, m, d = drums
    c = d.levels["volume"]
    d.tap.setFocus()
    wheel(c.track)
    assert d.tap.hasFocus()
    until(lambda: d.state.volume == 11)
    wheel(c.track, mod=Qt.ShiftModifier)
    until(lambda: d.state.volume == 12)
    drag(c, True)
    until(lambda: d.state.volume == 17)
    exact(c, "25")
    until(lambda: d.state.volume == 25)
    assert m.writes() == [p.drum_volume(v) for v in (11, 12, 17, 25)]
    wheel(d.tempo, mod=Qt.ShiftModifier)
    until(lambda: d.state.tempo_bpm == 121)
    d.tempo.selectAll()
    QTest.keyClicks(d.tempo, "143")
    QTest.keyClick(d.tempo, Qt.Key_Escape)
    assert d.tempo.text() == "121" and d.isVisible()
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    center = d.tempo.rect().center()
    end = center - QPoint(0, 25)
    QTest.mousePress(d.tempo, Qt.LeftButton, Qt.ShiftModifier, center)
    QApplication.sendEvent(d.tempo, QMouseEvent(
        QEvent.MouseMove, QPointF(end), QPointF(d.tempo.mapToGlobal(end)),
        Qt.NoButton, Qt.LeftButton, Qt.ShiftModifier))
    assert d.tempo.text() == "126" and d.state.tempo_bpm == 121
    QTest.mouseRelease(d.tempo, Qt.LeftButton, Qt.ShiftModifier, end)
    until(lambda: d.state.tempo_bpm == 126)
