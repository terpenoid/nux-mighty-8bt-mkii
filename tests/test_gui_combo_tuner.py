"""Two independent streams, real Qt worker threads, simulated hardware only."""
from dataclasses import replace
import math
from queue import Empty, Queue
import struct

import pytest

pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtTest import QTest

from nux import audio_capture as capture, desktop, gui_theme as theme, protocol
from nux.gui_audio_tuner import Tuner
from test_desktop import qt_app, settings, until
from test_gui_bluetooth import connected_window, radio
from test_gui_connection import backend
from test_native_tuner import cc

TONE = b"".join(struct.pack("<ii", round(2**29 * math.sin(math.tau * 110 * i / capture.RATE)), 0)
                for i in range(capture.RATE // 5))
NUX = capture.CaptureDevice("hw:CARD=NGA8BT,DEV=0", "NUX NGA-8BT")


@pytest.fixture
def pcm(monkeypatch):
    class Input:
        queue = Queue()
        devices = [capture.CaptureDevice("mic", "Internal microphone"), NUX]
        opened = []
        closed = []

        def source(self, address, stopped):
            self.opened.append(address)
            try:
                while not stopped():
                    try:
                        window = self.queue.get(timeout=.01)
                    except Empty:
                        continue
                    if isinstance(window, Exception):
                        raise window
                    yield window
            finally:
                self.closed.append(address)

    source = Input()
    monkeypatch.setattr(desktop, "Tuner", lambda parent, session:
                        Tuner(parent, session, discover=lambda: source.devices, source=source.source))
    yield source


def combo(w):
    w.open_tuner()
    t = w.tuner
    t.sources.setCurrentText("Combo Tuner")
    until(lambda: t.discovery is None and t.diagnostics.pending is None)
    assert t.combo and t.sources.isEnabled()
    return t


def test_bluetooth_combo(settings, radio, pcm):
    w = connected_window(settings, radio)
    t = combo(w)
    assert t.inputs.count() == 1 and t.inputs.currentData() == NUX.address
    for raw in (cc(112, 1), cc(113, 0), cc(115, 52), cc(115, 54)):
        radio.emit(raw)
    until(lambda: t.native_pitch.text() == "A" and "+4 cents" in t.native_status.text())
    assert "Hz" not in t.native_status.text() and "active" in t.detector.text()
    pcm.queue.put(TONE)
    until(lambda: t.pitch.text() == "A2")
    assert "110.00 Hz" in t.status.text() and "dBFS" in t.audio_level.text()
    assert "+4.0 cents" in t.delta.text()
    t.last_native = replace(t.last_native, reference_hz=442)
    t.compare_classes()
    assert t.delta.text().endswith("—")
    history = t.history
    assert history.native_points[-1].timestamp < history.audio_points[-1].timestamp
    assert [p.pitch for p in history.native_points if p.pitch] == [("A", 2), ("A", 4)]
    radio.emit(cc(115, 47))
    until(lambda: "-3.0 cents" in t.delta.text())
    radio.emit(cc(113, 2))
    radio.emit(cc(115, 53))
    until(lambda: t.native_pitch.text() == "B")
    assert t.delta.text().endswith("—")
    radio.emit(cc(112, 0))
    until(lambda: "No signal" in t.native_status.text())
    assert t.pitch.text() == "A2"
    for raw in (cc(112, 1), cc(113, 0), cc(115, 52)):
        radio.emit(raw)
    until(lambda: t.native_pitch.text() == "A")
    pcm.queue.put(bytes(len(TONE)))
    until(lambda: "below threshold" in t.status.text())
    assert t.native_pitch.text() == "A" and t.delta.text().endswith("—")
    pcm.queue.put(TONE)
    until(lambda: t.pitch.text() == "A2")
    assert len(list(history.pitch_segments(history.audio_points))) == 2
    assert len(list(history.pitch_segments(history.native_points))) == 3
    until(lambda: "Stale" in t.status.text())
    assert t.delta.text().endswith("—") and t.native_pitch.text() == "A"
    until(lambda: "Stale" in t.native_status.text())
    pcm.queue.put(TONE)
    until(lambda: t.pitch.text() == "A2")
    assert t.delta.text().endswith("—")
    radio.emit(cc(115, 50))
    until(lambda: t.native_pitch.text() == "A")
    radio.pair[0] = None
    until(lambda: w.worker is None and "lost" in t.native_status.text())
    assert not history.native_points and history.audio_points and t.delta.text().endswith("—")
    pcm.queue.put(TONE)
    until(lambda: t.pitch.text() == "A2")
    t.close()
    until(lambda: w.tuner is None)
    assert pcm.closed == pcm.opened == [NUX.address]
    assert len(radio.links) == 1 and radio.actions.count(0) == radio.actions.count(1) == 1


def test_usb_modes_reopen_geometry(settings, backend, pcm):
    w = desktop.Window(settings=settings)
    w.show()
    w.connection_click()
    until(lambda: w.confirmed_context())
    midi = backend.midi
    try:
        t = combo(w)
        midi.queue.extend([cc(113, 0), cc(115, 50)])
        pcm.queue.put(TONE)
        until(lambda: t.native_pitch.text() == "A" and t.pitch.text() == "A2")
        t.resize(1, 1)
        QTest.qWait(40)
        for label in (t.pitch, t.status, t.audio_level, t.native_pitch, t.native_status, t.detector,
                      t.audio_title, t.native_title, t.delta):
            assert label.isVisible() and label.width() >= label.fontMetrics().horizontalAdvance(label.text())
        assert t.history.height() >= 364 and t.pitch.geometry().right() < t.native_pitch.x()
        image = t.history.grab().toImage()
        colors = {image.pixelColor(x, y).name() for y in range(int(24 * image.devicePixelRatio()))
                  for x in range(image.width())}
        assert {theme.PITCH_AUDIO, theme.PITCH_NATIVE} <= colors
        worker = t.worker
        t.sources.setCurrentText("Audio Tuner")
        QTest.qWait(30)
        assert t.pitch.geometry().center().x() == t.history.geometry().center().x()
        t.sources.setCurrentText("Combo Tuner")
        assert worker is t.worker
        t.sources.setCurrentText("Native Tuner")
        until(lambda: t.worker is None)
        assert t.pitch.text() == "A"
        assert t.pitch.geometry().center().x() == t.history.geometry().center().x()
        t.sources.setCurrentText("Combo Tuner")
        until(lambda: t.worker is not None and len(pcm.opened) == 2)
        assert t.native_pitch.text() == "A" and t.pitch.text() == "—"
        t.close()
        until(lambda: w.tuner is None)
        t = combo(w)
        until(lambda: len(pcm.opened) == 3)
        assert t.pitch.text() == t.native_pitch.text() == "—"
        t.close()
        until(lambda: w.tuner is None)
        assert midi.sent.count(protocol.TUNER_ON) == midi.sent.count(protocol.TUNER_OFF) == 2
        assert pcm.closed == pcm.opened == [NUX.address] * 3
    finally:
        w.close()
        until(lambda: w.worker is None)


def test_usb_absence_busy_and_disconnect(settings, radio, pcm):
    pcm.devices.pop()
    w = connected_window(settings, radio)
    t = combo(w)
    assert not pcm.opened and not t.inputs.count() and "unavailable" in t.status.text()
    radio.emit(cc(113, 7))
    radio.emit(cc(115, 45))
    until(lambda: t.native_pitch.text() == "E")
    pcm.devices.append(NUX)
    for i, message in enumerate(("Device busy", "USB disconnected"), 1):
        t.refresh.click()
        until(lambda: len(pcm.opened) == i)
        if i == 2:
            pcm.queue.put(TONE)
            until(lambda: t.pitch.text() == "A2")
        pcm.queue.put(OSError(message))
        until(lambda: t.worker is None and message in t.status.toolTip())
        assert t.refresh.isEnabled() and t.native_pitch.text() == "E" and t.pitch.text() == "—"
        assert len(pcm.closed) == len(pcm.opened) == i
    t.close()
    until(lambda: w.tuner is None)
    assert radio.actions.count(protocol.TUNER_ON) == radio.actions.count(protocol.TUNER_OFF) == 1


def test_independent_timing_and_history_gaps(qt_app):
    from nux.gui_audio_tuner import AUDIO_STALE
    from nux.gui_pitch_history import PitchHistory
    from nux.native_tuner import STALE_SECONDS

    now = 100.
    graph = PitchHistory(clock=lambda: now)
    graph.combo = True
    for stamp, cents in [(80., 2), (80.2, 30), (80.4, 3), (81.2, 4)]:
        graph.append(stamp, ("A2", cents), stale=AUDIO_STALE)
    for stamp, cents in [(80.1, 1), (80.3, 3), (82., 5)]:
        graph.append(stamp, ("A", cents), native=True, stale=STALE_SECONDS)
    assert list(graph.pitch_segments()) == [[(80., 2), (80.2, 30), (80.4, 3)], [(81.2, 4)]]
    assert list(graph.pitch_segments(graph.native_points)) == [[(80.1, 1), (80.3, 3)], [(82., 5)]]
    now = 100.25
    graph.advance()
    assert graph.audio_points[0].timestamp == 80.4 and graph.native_points[0].timestamp == 80.3
    graph.clear(native=False)
    assert not graph.audio_points and graph.native_points and graph.timer.isActive()
    graph.clear(native=True)
    assert not graph.timer.isActive()
