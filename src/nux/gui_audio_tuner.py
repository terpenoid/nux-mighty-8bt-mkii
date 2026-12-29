"""Shared PCM and native MIDI tuner."""
import subprocess
from contextlib import closing
from time import monotonic

from PySide6.QtCore import Qt, QThread, Signal, Slot
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
    QPushButton, QSizePolicy, QVBoxLayout,
)

from . import gui_theme as theme
from .gui_pitch_history import PitchHistory
from .gui_tuner import MidiDiagnostics
from .native_tuner import STALE_SECONDS
from . import audio_capture as capture
from .audio_tuner import DEFAULT_THRESHOLD_DBFS, MAX_HZ, MIN_HZ, estimate_pcm, note_and_cents


# Allow three complete windows before retiring an interrupted PCM estimate.
AUDIO_STALE = 3 * capture.WINDOW_BYTES / (capture.RATE * capture.CHANNELS * capture.WIDTH)


class AudioWorker(QThread):
    estimate = Signal(object, float)

    def __init__(self, address, threshold, source):
        super().__init__()
        self.address = address
        self.threshold = threshold
        self.source = source
        self.error = ""

    def run(self):
        try:
            with closing(self.source(self.address, self.isInterruptionRequested)) as windows:
                for window in windows:
                    if self.isInterruptionRequested():
                        break
                    # Host delivery of the complete 200 ms window, before estimation.
                    timestamp = monotonic()
                    result = estimate_pcm(window, rate=capture.RATE, channels=capture.CHANNELS,
                                          width=capture.WIDTH, threshold_dbfs=self.threshold)
                    self.estimate.emit(result, timestamp)
        except (OSError, ValueError) as exc:
            self.error = str(exc)


class InputDiscovery(QThread):
    def __init__(self, discover):
        super().__init__()
        self.discover = discover
        self.devices = []
        self.error = ""

    def run(self):
        try:
            self.devices = self.discover()
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.error = str(exc)


class Tuner(QDialog):
    def __init__(self, parent=None, session=None, *, discover=capture.capture_devices, source=capture.capture_windows):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Tuner")
        self.started = False
        self.close_result = None
        self.midi_finished = False
        self.audio_class = None
        self.audio_time = None
        self.audio_cents = None
        self.compatible_inputs = set()
        self.restart_capture = False
        self.worker = None
        self.discover = discover
        self.discovery = None
        self.source = source
        layout = QVBoxLayout(self)
        self.inputs = QComboBox()
        self.inputs.setPlaceholderText("Choose a capture device")
        toolbar = QHBoxLayout()
        layout.addLayout(toolbar)
        self.sources = QComboBox()
        self.sources.setAccessibleName("Tuner source")
        kind = session.kind if session else None
        self.bluetooth = kind == "bluetooth"
        self.sources.addItem("Audio Tuner")
        if kind in ("bluetooth", "usb"):
            self.sources.addItems(["Native Tuner", "Combo Tuner"])
            if self.bluetooth:
                self.sources.setCurrentIndex(1)
            # Keep the original dialog width even with long ALSA labels.
            self.inputs.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            self.inputs.currentTextChanged.connect(self.inputs.setToolTip)
        self.sources.setVisible(kind in ("bluetooth", "usb"))
        self.sources.setEnabled(kind in ("bluetooth", "usb"))
        toolbar.addWidget(self.sources)
        toolbar.addWidget(self.inputs, 1)
        self.refresh = QPushButton("Refresh")
        self.refresh.setAutoDefault(False)
        self.refresh.clicked.connect(self.refresh_inputs)
        toolbar.addWidget(self.refresh)
        self.settings = QPushButton("Settings")
        self.settings.setAutoDefault(False)
        toolbar.addWidget(self.settings)
        self.settings_dialog = QDialog(self)
        self.settings_dialog.setWindowTitle("Tuner settings")
        settings_layout = QFormLayout(self.settings_dialog)
        self.threshold = QDoubleSpinBox()
        self.threshold.setStyleSheet("QDoubleSpinBox::up-button,QDoubleSpinBox::down-button {width:0px}")
        self.threshold.lineEdit().setTextMargins(6, 0, 2, 0)
        self.threshold.setRange(-120, 0)
        self.threshold.setValue(DEFAULT_THRESHOLD_DBFS)
        self.threshold.setSuffix(" dBFS")
        threshold_row = QHBoxLayout()
        threshold_row.addWidget(self.threshold)
        for symbol, label, step in (("−", "Decrease threshold", self.threshold.stepDown),
                                    ("+", "Increase threshold", self.threshold.stepUp)):
            button = QPushButton(symbol, accessibleName=label)
            button.setFixedWidth(32)
            button.setAutoDefault(False)
            button.clicked.connect(step)
            threshold_row.addWidget(button)
        threshold_label = QLabel("USB audio RMS threshold")
        threshold_label.setBuddy(self.threshold)
        settings_layout.addRow(threshold_label, threshold_row)
        explanation = QLabel("Level is measured at the USB audio input. Internal tuner sensitivity is unknown.")
        explanation.setWordWrap(True)
        settings_layout.addRow(explanation)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.settings_dialog.close)
        settings_layout.addRow(close)
        self.settings.clicked.connect(self.settings_dialog.open)

        self.pitch = QLabel("—", alignment=Qt.AlignmentFlag.AlignCenter)
        self.status = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.status.setStyleSheet(f"font-size:{theme.READING_SIZE}px")
        self.readings = QHBoxLayout()
        layout.addLayout(self.readings)
        self.audio_title = QLabel("Audio · USB PCM · 200 ms", alignment=Qt.AlignCenter)
        self.native_title = QLabel("Native · MIDI", alignment=Qt.AlignCenter)
        self.native_pitch = QLabel("—", alignment=Qt.AlignCenter)
        self.native_status = QLabel(alignment=Qt.AlignCenter)
        self.audio_level = QLabel(alignment=Qt.AlignCenter)
        self.detector = QLabel(alignment=Qt.AlignCenter)
        for title, pitch, status, detail, color in (
            (self.audio_title, self.pitch, self.status, self.audio_level, theme.PITCH_AUDIO),
            (self.native_title, self.native_pitch, self.native_status, self.detector, theme.PITCH_NATIVE),
        ):
            column = QVBoxLayout()
            self.readings.addLayout(column, 1)
            title.setStyleSheet(f"color:{color};font-weight:bold")
            for label in (title, pitch, status, detail):
                column.addWidget(label)
        self.delta = QLabel(alignment=Qt.AlignCenter)
        self.delta.setStyleSheet(f"font-size:{theme.READING_SIZE}px")
        layout.addWidget(self.delta)
        self.history = PitchHistory(self)
        layout.addWidget(self.history, 1)
        self.diagnostics = MidiDiagnostics(self, session)
        self.rms = QLabel()
        self.diagnostics.layout().insertWidget(0, self.rms)
        self.toggle = QPushButton("MIDI diagnostics")
        self.toggle.setAutoDefault(False)
        self.toggle.setCheckable(True)
        layout.addWidget(self.toggle)
        layout.addWidget(self.diagnostics)
        self.diagnostics.hide()
        self.toggle.toggled.connect(self.diagnostics.setVisible)
        self.diagnostics.status_changed.connect(self.midi_status)
        self.diagnostics.settled.connect(self.exchange_finished)
        self.diagnostics.note_changed.connect(self.compare_classes)
        self.threshold.valueChanged.connect(self.update_threshold)
        self.inputs.activated.connect(self.start_capture)
        self.sources.currentIndexChanged.connect(self.switch_source)
        self.diagnostics.native_changed.connect(self.show_native)
        self.diagnostics.timer.timeout.connect(self.show_native)
        self.history.timer.timeout.connect(self.expire_audio)
        self.last_native = None
        self.source_controls()

    @property
    def native(self):
        return self.sources.currentText() == "Native Tuner"

    @property
    def combo(self):
        return self.sources.currentText() == "Combo Tuner"

    def source_controls(self):
        self.readings.setStretch(1, int(self.combo))
        self.history.combo, self.history.native = self.combo, self.native
        for widget in (self.audio_title, self.audio_level, self.native_title, self.native_pitch,
                       self.native_status, self.detector, self.delta):
            widget.setVisible(self.combo)
        for pitch, color in ((self.pitch, theme.PITCH_AUDIO), (self.native_pitch, theme.PITCH_NATIVE)):
            tint = f"color:{color}" if self.combo else ""
            pitch.setStyleSheet(f"font-size:{theme.NOTE_SIZE}px;font-weight:bold;{tint}")
        self.native_status.setStyleSheet(self.status.styleSheet())
        self.status.setMinimumWidth(265 if self.combo else 0)
        self.native_status.setMinimumWidth(265)
        for widget in (self.inputs, self.refresh, self.settings, self.rms):
            widget.setVisible(not self.native)
        self.settings.setEnabled(not self.native)
        self.controls()

    def switch_source(self):
        self.settings_dialog.close()
        self.source_controls()
        self.last_native = None
        self.history.update()
        if self.native:
            self.history.clear(native=False)
            self.clear_reading("Waiting for MIDI")
            if self.worker:
                self.worker.requestInterruption()
            self.sources.setEnabled(self.worker is None and self.discovery is None)
        elif self.worker is None:
            self.refresh_inputs()
        elif self.combo and self.worker.address not in self.compatible_inputs:
            # A manually selected Audio input cannot silently become a Combo input.
            self.restart_capture = True
            self.sources.setEnabled(False)
            self.worker.requestInterruption()
            self.history.clear(native=False)
            self.clear_reading("Looking for NUX USB audio")
        elif self.combo:
            for index in reversed(range(self.inputs.count())):
                if self.inputs.itemData(index) not in self.compatible_inputs:
                    self.inputs.removeItem(index)
        if self.combo or self.native:
            self.show_native()
        else:
            self.history.clear(native=True)
        self.compare_classes()

    def show_native(self):
        if not (self.combo or self.native) or self.close_result is not None:
            return
        pitch, status = ((self.native_pitch, self.native_status) if self.combo
                         else (self.pitch, self.status))
        decoder = self.diagnostics.native
        if self.diagnostics.worker is None or not self.diagnostics.on_sent:
            self.last_native = None
            self.history.clear(native=True)
            pitch.setText("—")
            status.setText("Session lost · check amp" if self.diagnostics.worker is None else
                           "Waiting for MIDI" if self.diagnostics.pending else "Check MIDI diagnostics")
            self.detector.setText("Detector unavailable")
            self.compare_classes()
            return
        reading = decoder.current(monotonic())
        active = {True: "active", False: "inactive", None: "unknown"}[decoder.active]
        self.detector.setText(f"Detector {active} · {reading.status}")
        if reading == self.last_native:
            return
        self.last_native = reading
        label = reading.note or "—"
        pitch.setText(label)
        prefix = "" if reading.note else "Note pending · "
        status.setText(reading.status if reading.deviation is None else
                       f"{prefix}~ {reading.deviation:+d} cents")
        point = (label, reading.deviation) if reading.deviation is not None else None
        self.history.append(reading.timestamp or monotonic(), point, native=True, stale=STALE_SECONDS)
        self.compare_classes()

    def expire_audio(self):
        if self.audio_time is not None and monotonic() - self.audio_time >= AUDIO_STALE:
            self.clear_reading("Stale · waiting for USB audio")
            self.history.append(monotonic(), None)

    def showEvent(self, event):
        super().showEvent(event)
        if not self.started:
            self.started = True
            if self.diagnostics.worker is not None:
                self.diagnostics.request(True)
            else:
                self.diagnostics.record("Unavailable")
            if self.native:
                self.clear_reading("Waiting for MIDI")
            else:
                self.refresh_inputs()

    def midi_status(self, status):
        if self.diagnostics.worker is None or status.startswith(("Error", "Request not sent")):
            self.show_native()
        self.toggle.setText(f"MIDI diagnostics · {status.split(' · ')[0]}")

    def compare_classes(self):
        if self.combo:
            now = monotonic()
            reading = self.last_native
            # ON requires the exact parameter frame used for the A440 PCM comparison.
            # No absolute native reference or frequency is inferred.
            difference = "—"
            if (self.audio_class and reading and reading.note == self.audio_class
                    and reading.deviation is not None and reading.reference_hz in (None, 440)
                    and now - reading.timestamp < STALE_SECONDS and now - self.audio_time < AUDIO_STALE):
                difference = f"{reading.deviation - self.audio_cents:+.1f} cents"
            self.delta.setText(f"Δ Native − Audio   {difference}")
            valid = "Valid · " if self.audio_class else ""
            self.audio_level.setText(valid + self.rms.text())
        midi_class = self.diagnostics.note_class.text()
        message = ""
        if self.audio_class and midi_class not in ("No data", "Unknown code", self.audio_class):
            message = f"Audio class {self.audio_class} · CC 113 class {midi_class}"
        self.diagnostics.comparison.setText(message)

    def controls(self):
        idle = not self.native and self.discovery is None and self.worker is None and self.close_result is None
        self.inputs.setEnabled(idle)
        self.refresh.setEnabled(idle)

    def clear_reading(self, status):
        self.audio_class = self.audio_cents = self.audio_time = None
        self.status.setToolTip(status)
        if self.combo and status.startswith("Capture"):
            status = "USB audio busy" if "busy" in status.lower() else "USB audio unavailable"
        self.status.setText(status)
        self.pitch.setText("—")
        self.rms.setText("USB RMS · —")
        self.compare_classes()

    def refresh_inputs(self):
        if self.native or self.discovery is not None or self.worker is not None or self.close_result is not None:
            return
        self.inputs.clear()
        self.compatible_inputs.clear()
        self.clear_reading("Looking for capture devices")
        self.discovery = InputDiscovery(self.discover)
        self.discovery.finished.connect(self.inputs_ready)
        self.controls()
        self.discovery.start()

    @Slot()
    def inputs_ready(self):
        devices, error = self.discovery.devices, self.discovery.error
        self.discovery.deleteLater()
        self.discovery = None
        if self.close_result is not None:
            self.finish_close()
            return
        if self.native:
            self.sources.setEnabled(self.sources.count() > 1)
            return
        if error:
            self.clear_reading(f"Capture unavailable · {error}")
        else:
            self.compatible_inputs = {d.address for d in devices if d.is_8bt}
            if self.combo or self.bluetooth:
                devices = [d for d in devices if d.is_8bt]
            for device in devices:
                self.inputs.addItem(device.label, device.address)
            matches = [i for i, device in enumerate(devices) if device.is_nux]
            self.inputs.setCurrentIndex(matches[0] if len(matches) == 1 else -1)
            missing = ("NUX USB audio unavailable" if self.combo or self.bluetooth else
                       "No ALSA capture devices found")
            self.clear_reading("Choose a capture device" if devices else missing)
            self.start_capture()
        self.controls()

    def start_capture(self):
        if self.native or self.close_result is not None or self.worker is not None or self.inputs.currentIndex() < 0:
            return
        if (self.combo or self.bluetooth) and self.inputs.currentData() not in self.compatible_inputs:
            return
        self.history.clear(native=False)
        self.worker = AudioWorker(self.inputs.currentData(), self.threshold.value(), self.source)
        self.worker.estimate.connect(self.show_estimate)
        self.worker.finished.connect(self.capture_finished)
        self.clear_reading("Starting")
        self.controls()
        self.worker.start()

    def update_threshold(self, value):
        if self.worker is not None:
            self.worker.threshold = value

    @Slot(object, float)
    def show_estimate(self, result, timestamp):
        if self.native or self.close_result is not None or self.worker is None or self.sender() is not self.worker:
            return
        if self.restart_capture or monotonic() - timestamp >= AUDIO_STALE:
            return
        self.status.setToolTip("")
        self.audio_time = timestamp
        self.rms.setText(f"USB RMS · {result.rms_dbfs:.1f} dBFS")
        pitch = note_and_cents(result.frequency_hz) if result.status == "pitched" else None
        self.history.append(timestamp, pitch, stale=AUDIO_STALE)
        self.audio_cents = pitch[1] if pitch else None
        if pitch is not None:
            name, cents = pitch
            self.audio_class = name.rstrip("-0123456789")
            self.pitch.setText(name)
            self.status.setText(f"{result.frequency_hz:.2f} Hz · {cents:+.1f} cents")
        else:
            self.audio_class = None
            self.pitch.setText("—")
            self.status.setText({
                "no_signal": "Signal below threshold",
                "ambiguous": "Pitch is unstable",
                "below_range": f"Pitch below {MIN_HZ:g} Hz",
                "above_range": f"Pitch above {MAX_HZ:g} Hz",
                "clipped": "Input is clipping",
            }[result.status])
        self.compare_classes()

    @Slot()
    def capture_finished(self):
        if self.sender() is self.worker:
            error = self.worker.error
            self.worker.deleteLater()
            self.worker = None
            if self.close_result is None:
                self.sources.setEnabled(self.sources.count() > 1)
            if self.restart_capture:
                self.restart_capture = False
                self.refresh_inputs()
            elif not self.native:
                self.clear_reading(f"Capture error · {error}" if error else "Stopped")
            self.controls()
            self.finish_close()

    def exchange_finished(self):
        self.midi_finished = True
        self.finish_close()

    def done(self, result):
        if self.close_result is not None:
            return
        self.close_result = result
        self.sources.setEnabled(False)
        self.controls()
        if self.worker is not None:
            self.worker.requestInterruption()
            self.clear_reading("Closing")
        self.diagnostics.begin_close()

    def finish_close(self):
        if (self.close_result is not None and self.discovery is None
                and self.worker is None and self.midi_finished):
            super().done(self.close_result)
