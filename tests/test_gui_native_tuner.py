"""Qt offscreen, one simulated Session per window."""
from contextlib import contextmanager

import pytest

pytest.importorskip("PySide6.QtWidgets")

from nux import protocol as p
from nux.bluetooth import connection
from nux.desktop import Window
from nux.gui_audio_tuner import Tuner
from nux.gui_session import Session
from test_desktop import qt_app, settings, until
from test_gui_bluetooth import radio, configure, connected_window, LIVE, stored
from test_native_tuner import cc
from test_gui_connection import backend


@pytest.mark.parametrize("end", ["close", "disconnect", "lost", "quit"])
def test_native_bluetooth(settings, radio, monkeypatch, end):
    settings.setValue("connection/auto_reconnect", True)
    w = connected_window(settings, radio)
    monkeypatch.setattr(Tuner, "refresh_inputs", lambda _: pytest.fail("Unexpected audio discovery"))
    revision = w.worker.midi_revision
    w.tuner_action.trigger()
    t = w.tuner
    until(lambda: t.diagnostics.pending is None)
    assert radio.actions[-2:] == [p.TUNER_QUERY, p.TUNER_ON]
    assert t.native and not t.inputs.isVisible() and not t.settings.isEnabled()
    assert not t.worker and not t.discovery and t.history.height() >= 364
    for raw in (cc(112, 1), cc(113, 7), cc(114, 0), cc(115, 47), cc(115, 47)):
        radio.emit(raw)
    until(lambda: t.pitch.text() == "E")
    assert "-3 cents" in t.status.text() and "Hz" not in t.status.text()
    assert t.diagnostics.counts[115] == 2
    assert w.worker.midi_revision == revision and not w.modified
    until(lambda: "Stale" in t.status.text())
    assert t.pitch.text() == "—"
    assert radio.actions == [0, 1, LIVE, stored(0), p.TUNER_QUERY, p.TUNER_ON]
    radio.emit(cc(113, 2))
    radio.emit(cc(115, 50))
    until(lambda: t.pitch.text() == "B")
    if end == "lost":
        radio.pair[0] = None
        until(lambda: w.worker is None and not t.history.points)
        assert not w.retry.isActive() and "mute" in w.status.text()
        assert t.pitch.text() == "—" and not w.confirmed_context()
        t.close()
        assert p.TUNER_OFF not in radio.actions
    elif end == "close":
        t.close()
        until(lambda: not w.tuner)
        assert radio.actions[-1] == p.TUNER_OFF
        w.open_tuner()
        until(lambda: w.tuner.diagnostics.pending is None)
        assert w.tuner.pitch.text() == "—" and len(radio.links) == 1
        w.tuner.close()
        until(lambda: not w.tuner)
        assert radio.actions.count(p.TUNER_OFF) == 2
    else:
        w.connection_click() if end == "disconnect" else w.close()
        until(lambda: w.worker is None)
        assert radio.actions[-3:] == [p.TUNER_OFF, "close1", "close0"]


def test_usb_source_toggle(settings, backend):
    from nux.audio_capture import CaptureDevice
    from time import sleep

    def source(address, stopped):
        while not stopped():
            sleep(.01)
            yield bytes(76800)

    w = Window(settings=settings)
    w.show()
    w.connection_click()
    until(lambda: w.confirmed_context())
    midi = backend.midi
    t = Tuner(w, w.worker, discover=lambda: [CaptureDevice("fake", "NUX")], source=source)
    t.show()
    until(lambda: t.worker and t.diagnostics.pending is None)
    assert not t.native
    assert t.inputs.toolTip() == t.inputs.currentText()
    size = t.size()
    width = t.minimumSizeHint().width()
    t.sources.setCurrentIndex(1)
    midi.queue.extend([cc(112, 1), cc(115, 36)])
    until(lambda: "Note pending" in t.status.text())
    assert t.pitch.text() == "—" and "-14 cents" in t.status.text()
    midi.queue.extend([cc(113, 5), cc(115, 53)])
    until(lambda: not t.worker and t.pitch.text() == "D")
    assert t.sources.isEnabled() and t.history.points[-1].pitch == ("D", 3)
    assert t.size() == size and t.minimumSizeHint().width() == width
    t.sources.setCurrentIndex(0)
    until(lambda: t.worker and t.status.text() == "Signal below threshold")
    assert not any(point.pitch for point in t.history.points) and t.pitch.text() == "—"
    finished = []
    t.finished.connect(finished.append)
    t.close()
    until(lambda: finished)
    assert midi.sent.count(p.TUNER_ON) == midi.sent.count(p.TUNER_OFF) == 1
    w.close()
    until(lambda: w.worker is None)


@pytest.mark.parametrize("failure", ["clean", "uncertain", "cancel", "repeat"])
def test_initial_live_retry(settings, radio, monkeypatch, failure):
    configure(settings)
    settings.setValue("connection/auto_connect", True)
    settings.setValue("connection/auto_reconnect", True)
    original = radio.respond
    cleaned = []

    @contextmanager
    def manager(**opts):
        assert len(cleaned) == len(radio.links)
        radio.links.append(opts["stop"])
        opts["progress"]("MIDI_READY")
        try:
            yield radio.link
        finally:
            cleaned.append(True)
            opts["progress"]("OWNERSHIP_UNCERTAIN" if failure == "uncertain" else "DISCONNECT_CONFIRMED")

    def respond(packet):
        if len(radio.links) == 1 or failure == "repeat":
            assert packet == LIVE
            raise TimeoutError("initial LIVE")
        return original(packet)

    radio.respond = respond
    monkeypatch.setattr(connection, "manager", manager)
    w = Window(settings=settings)
    w.show()
    until(lambda: bool(cleaned) and w.worker is None)
    if failure == "uncertain":
        assert not w.retry.isActive()
        return
    assert w.retry.isActive()
    if failure == "cancel":
        w.cancel_retry.click()
        w._retry_connection()
        assert len(radio.links) == 1 and not w.retry.isActive()
        return
    w._retry_connection()
    w._start_connection()
    if failure == "repeat":
        until(lambda: len(cleaned) == 2 and not w.worker)
        assert not w.retry.isActive()
    else:
        until(lambda: w.confirmed_context())
        assert radio.actions[-4:] == [0, 1, LIVE, stored(0)]
    assert len(radio.links) == 2


def test_bounded_queue_without_gui_delivery(qt_app):
    worker = Session(True)
    for i in range(1000):
        worker.observe(p.decode(cc(115, i % 101)))
    frames = worker.take_telemetry()
    assert len(frames) <= 256 and frames[0] is None
    assert frames[-1][0] == cc(115, 999 % 101)
    assert worker.save_revision == worker.midi_revision == 0 and worker.due is None


@pytest.mark.parametrize("uncertain", [False, True])
def test_user_cancel_keeps_ownership_failure_visible(settings, radio, monkeypatch, uncertain):
    from threading import Event
    started = Event()
    configure(settings)

    @contextmanager
    def manager(**opts):
        started.set()
        assert opts["stop"].wait(3)
        if uncertain:
            raise connection.OwnershipError("ownership uncertain · le-connection-abort-by-local")
        raise InterruptedError("Cancelled")
        yield

    monkeypatch.setattr(connection, "manager", manager)
    w = Window(settings=settings)
    w.show()
    w.connection_click()
    until(started.is_set)
    failures = []
    w.worker.failed.connect(failures.append)
    w.connection_click()
    until(lambda: w.worker is None)
    assert bool(failures) == uncertain
    assert ("ownership uncertain" in w.statusBar().currentMessage()) == uncertain
    assert not w.retry.isActive() and not radio.actions
