import math
import os
import struct
import wave
from pathlib import Path
from queue import Empty, Queue
from time import monotonic, sleep

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from nux import audio_capture as capture
from nux.audio_tuner import estimate_wav
from nux.gui_audio_tuner import Tuner


def until(predicate):
    deadline = monotonic() + 3
    while not predicate() and monotonic() < deadline:
        QTest.qWait(10)
    assert predicate()


@pytest.fixture
def monitor():
    app = QApplication.instance() or QApplication([])
    queue = Queue()
    opened = []
    devices = [capture.CaptureDevice("hw:CARD=Fake", "NUX NGA-8BT"),
               capture.CaptureDevice("hw:CARD=Other", "NUX second")]

    def source(device, stopped):
        opened.append(device)
        while not stopped():
            try:
                window = queue.get(timeout=.02)
            except Empty:
                continue
            if isinstance(window, Exception):
                raise window
            yield window

    dialog = Tuner(discover=lambda: devices, source=source)
    dialog.show()
    until(lambda: dialog.discovery is None)
    yield dialog, queue, opened, devices
    dialog.reject()
    until(lambda: dialog.worker is None)
    app.processEvents()


def test_selection_start_stop_threshold_and_loss(monitor):
    dialog, queue, opened, devices = monitor
    dialog.refresh.click()
    until(lambda: dialog.discovery is None)
    assert dialog.inputs.currentIndex() == -1 and dialog.worker is None
    assert not opened
    dialog.inputs.setCurrentIndex(1)
    dialog.inputs.activated.emit(dialog.inputs.currentIndex())
    until(lambda: len(opened) == 1)
    assert opened == ["hw:CARD=Other"] and not dialog.inputs.isEnabled()
    tone = b"".join(struct.pack("<ii", int(2**29 * math.sin(math.tau * 110 * i / capture.RATE)), 0)
                    for i in range(capture.RATE // 5))

    def pitched():
        queue.put(tone)
        until(lambda: dialog.pitch.text() == "A2")
        assert dialog.status.text().startswith("110.00 Hz")
        assert not dialog.rms.isVisible()

    pitched()
    from nux.desktop import STYLE
    dialog.setStyleSheet(STYLE)
    dialog.settings.click()
    assert dialog.settings_dialog.isVisible()
    field = dialog.threshold.lineEdit()
    assert field.width() >= field.fontMetrics().horizontalAdvance("-120.00 dBFS")
    dialog.threshold.setValue(-3)
    assert dialog.worker.threshold == -3
    dialog.settings_dialog.close()
    queue.put(tone)
    until(lambda: dialog.status.text() == "Signal below threshold")
    assert dialog.pitch.text() == "—"
    dialog.threshold.setValue(-60)
    pitched()
    queue.put(struct.pack("<ii", 2**31 - 1, 0) * (capture.RATE // 5))
    until(lambda: dialog.status.text() == "Input is clipping")
    assert dialog.pitch.text() == "—"
    pitched()
    queue.put(tone[:len(tone)//2] + bytes(len(tone)//2))
    until(lambda: dialog.status.text() == "Pitch is unstable")
    assert dialog.pitch.text() == "—"
    pitched()
    queue.put(bytes(len(tone)))
    until(lambda: dialog.status.text() == "Signal below threshold")
    assert dialog.pitch.text() == "—" and "-inf dBFS" in dialog.rms.text()
    frames = list(dialog.history.points)
    assert [p.pitch is None for p in frames] == [False, True] * 4
    assert [len(segment) for segment in dialog.history.pitch_segments()] == [1] * 4
    queue.put(OSError("Device busy"))
    until(lambda: "Device busy" in dialog.status.text())
    assert dialog.refresh.isEnabled() and dialog.pitch.text() == "—"


def test_chromatic_display_and_range_messages(monitor):
    dialog, queue, _, devices = monitor
    devices.pop()
    dialog.refresh.click()
    until(lambda: dialog.worker is not None)
    for hz, note, message in [(30.8677, "B0", "Hz"), (20, "—", "below 25 Hz"),
                              (1318.51, "E6", "Hz"), (2400, "—", "above 2000 Hz")]:
        queue.put(b"".join(struct.pack("<ii", round(2**28 * math.sin(math.tau * hz * i / capture.RATE)), 0)
                           for i in range(capture.RATE // 5)))
        until(lambda: dialog.pitch.text() == note and message in dialog.status.text())
    assert [p.pitch[0] if p.pitch else None for p in dialog.history.points] == ["B0", None, "E6", None]


def test_pitch_history_segments_and_scrolling(monitor):
    history = monitor[0].history
    now = 100.0
    history.clock = lambda: now
    for timestamp, pitch in [(80, ("A2", 0)), (80.5, ("A2", 40)), (81, ("A2", -4)), (82, None),
                             (83, ("A2", 3)), (84, ("A3", 6)), (85, ("B3", -8))]:
        history.append(timestamp, pitch)
    assert list(history.pitch_segments()) == [
        [(80, 0), (80.5, 0), (81, -4)], [(83, 3)], [(84, 6)], [(85, -8)]]
    assert history.points[1].pitch == ("A2", 40)
    assert not history.grab().toImage().isNull()
    now = 101
    history.advance()
    assert [p.timestamp for p in history.points] == [81, 82, 83, 84, 85]
    now = 106
    until(lambda: not history.points)
    assert not history.timer.isActive()


def test_tuner_layout_uses_extra_space_for_graph(monitor):
    dialog = monitor[0]
    assert dialog.inputs.geometry().center().y() == pytest.approx(dialog.refresh.geometry().center().y(), abs=1)
    assert not dialog.settings_dialog.isVisible()
    assert not dialog.rms.isVisible()
    height = dialog.history.height()
    assert height >= 364
    assert 0 < dialog.history.y() - dialog.status.geometry().bottom() <= dialog.layout().spacing() + 1
    dialog.resize(dialog.width() + 240, dialog.height() + 180)
    QApplication.processEvents()
    assert dialog.history.height() == height + 180
    assert dialog.history.width() >= dialog.width() - 32


def test_pitch_history_bounds_delivery_bursts(monitor):
    history = monitor[0].history
    history.clock = lambda: 100
    for i in range(400):
        history.append(99 + i / 400, ("A2", 1))
    assert 0 < len(history.points) < 400
    assert history.points[-1].timestamp == 99 + 399 / 400


def test_no_automatic_fallback(monitor):
    dialog, _, opened, devices = monitor
    devices[:] = [capture.CaptureDevice("hw:CARD=Generic", "Onboard microphone")]
    dialog.refresh.click()
    until(lambda: dialog.discovery is None)
    assert dialog.inputs.currentIndex() == -1 and dialog.inputs.isEnabled()
    devices.clear()
    dialog.refresh.click()
    until(lambda: dialog.discovery is None)
    assert not opened and dialog.status.text() == "No ALSA capture devices found"


@pytest.mark.parametrize("frequency", [110.1, 110.5, 110.9])
def test_synthetic_dry_display(monitor, tmp_path, frequency):
    from test_audio_tuner import tone, write_pcm
    path = write_pcm(tmp_path / "display.wav", tone(frequency), channels=2, width=4)
    start = 0
    dialog, queue, _, devices = monitor
    devices.pop()
    dialog.refresh.click()
    until(lambda: dialog.discovery is None)
    with wave.open(str(path), "rb") as wav:
        wav.setpos(round(start * wav.getframerate()))
        data = wav.readframes(capture.RATE // 5)
    hz = estimate_wav(path, start_s=start).frequency_hz
    assert 109 < hz < 113
    queue.put(data)
    until(lambda: dialog.pitch.text() == "A2")
    assert dialog.status.text() == f"{hz:.2f} Hz · {1200 * math.log2(hz / 110):+.1f} cents"


def test_capture_pipe_reassembles_short_reads_and_reaps_process(monkeypatch):
    import subprocess
    import sys
    from contextlib import closing

    popen = subprocess.Popen
    children = []

    def start(args, **kwargs):
        assert args == ["arecord", "-q", "-D", "hw:CARD=Fake,DEV=0", "-t", "raw",
                        "-f", "S32_LE", "-r", "48000", "-c", "2"]
        code = "import sys,time;sys.stdout.buffer.write(b'x'*76800);sys.stdout.flush();time.sleep(10)"
        child = popen([sys.executable, "-c", code], **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(capture.subprocess, "Popen", start)
    with closing(capture.capture_windows("hw:CARD=Fake,DEV=0", lambda: False)) as windows:
        assert next(windows) == b"x" * capture.WINDOW_BYTES
    assert children[0].poll() is not None


def test_main_window_close_stops_audio_without_midi(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from nux import desktop

    app = QApplication.instance() or QApplication([])
    finished = []

    def source(address, stopped):
        try:
            while not stopped():
                sleep(0.01)
                yield bytes(capture.WINDOW_BYTES)
        finally:
            finished.append(True)

    def audio_dialog(parent, session):
        return Tuner(parent, session, discover=lambda: [capture.CaptureDevice("fake", "NUX")], source=source)

    monkeypatch.setattr(desktop, "Tuner", audio_dialog)
    settings = QSettings(str(tmp_path / "window.ini"), QSettings.Format.IniFormat)
    window = desktop.Window(settings=settings, session_type=lambda *_: pytest.fail("Unexpected MIDI session"))
    window.show()
    window.tuner_action.trigger()
    dialog = window.tuner
    until(lambda: dialog.status.text() == "Signal below threshold")
    window.close()
    until(lambda: window.tuner is None and not window.isVisible())
    assert finished
    assert window.worker is None and window.tuner is None
    app.processEvents()


def test_close_during_input_discovery_does_not_open_audio():
    from threading import Event

    app = QApplication.instance() or QApplication([])
    release = Event()
    opened = []
    closed = []

    def discover():
        release.wait(2)
        return [capture.CaptureDevice("fake", "NUX")]

    dialog = Tuner(discover=discover, source=lambda *_: opened.append(True))
    dialog.finished.connect(lambda _: closed.append(True))
    dialog.show()
    dialog.close()
    assert not closed and dialog.close_result is not None
    release.set()
    until(lambda: bool(closed))
    assert not opened
    app.processEvents()
