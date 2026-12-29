"""MIDI diagnostics bound to the session present when the tuner opens."""
import logging
from datetime import datetime
from queue import Full
from threading import Event

from PySide6.QtCore import QTimer, Signal, Slot
from PySide6.QtWidgets import QGridLayout, QLabel, QVBoxLayout, QWidget

from .native_tuner import NOTE_CLASSES, NativeTuner


class MidiDiagnostics(QWidget):
    settled = Signal()
    note_changed = Signal()
    native_changed = Signal()
    status_changed = Signal(str)

    def __init__(self, parent, worker):
        super().__init__(parent)
        self.worker = worker
        self.pending = None
        self.native = NativeTuner()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.drain)
        self.on_sent = False
        self.off_attempted = False
        self.closing = False
        layout = QVBoxLayout(self)
        self.exchange = QLabel()
        layout.addWidget(self.exchange)
        layout.addWidget(QLabel("Hardware tuner state · unknown"))
        grid = QGridLayout()
        layout.addLayout(grid)
        for col, title in enumerate(("CC", "Last raw value", "Count", "Duplicates")):
            grid.addWidget(QLabel(title), 0, col)
        self.rows = {}
        self.counts = {}
        for row, cc in enumerate(range(112, 116), start=1):
            value, count = QLabel("—"), QLabel("0")
            for col, widget in enumerate((QLabel(str(cc)), value, count)):
                grid.addWidget(widget, row, col)
            duplicate = QLabel("0")
            grid.addWidget(duplicate, row, 3)
            self.rows[cc] = value, count, duplicate
            self.counts[cc] = 0
        self.note_class = QLabel("No data")
        grid.addWidget(QLabel("CC 113 note class"), 5, 0)
        grid.addWidget(self.note_class, 5, 1)
        layout.addWidget(QLabel("Note classes follow the Mighty Lite client mapping, partially confirmed on 8BT."))
        self.previous_cc115 = None
        self.raw_change = QLabel("—")
        grid.addWidget(QLabel("CC 115 raw change"), 6, 0)
        grid.addWidget(self.raw_change, 6, 1)
        self.last = QLabel("Last CC frame · —")
        layout.addWidget(self.last)
        self.comparison = QLabel()
        layout.addWidget(self.comparison)
        if worker is not None:
            worker.take_telemetry()
            worker.tuner_cc.connect(self.receive_cc)
            self.timer.start(90)
            worker.tuner_progress.connect(self.progress)
            worker.finished.connect(self.session_lost)

    def drain(self):
        if self.worker is None:
            return
        for frame in self.worker.take_telemetry():
            if frame is None:
                self.native = NativeTuner()
                self.native_changed.emit()
                continue
            raw, wall_time, stamp, generation = frame
            if generation is not None and generation == self.worker.tuner_generation and not self.closing:
                previous = self.native.reading
                self.native.feed(raw, stamp)
                if self.native.reading is not previous:
                    self.native_changed.emit()
            self.worker.tuner_cc.emit(raw, wall_time)

    def request(self, opening):
        token = Event()
        try:
            self.worker.request_tuner(opening, token)
        except (Full, RuntimeError) as exc:
            self.record(f"Request not sent · {exc or 'session queue busy'}")
        else:
            self.pending = token
            self.status_changed.emit("Waiting for reply")

    def record(self, message):
        logging.getLogger(__name__).info("Tuner MIDI: %s", message)
        history = self.exchange.text()
        self.exchange.setText(f"{history}\n{message}" if history else message)
        self.status_changed.emit(message)

    @Slot(object, str, str)
    def progress(self, token, stage, detail):
        if token is not self.pending:
            return
        if stage in ("sent", "sent_on"):
            if stage == "sent_on":
                self.on_sent = True
            self.record(f"Sent · {detail}")
        elif stage == "parameters":
            self.record(f"Parameters reply · {detail}")
        else:
            self.pending = None
            self.record(f"Reply · {detail}" if stage == "reply" else f"Error · {detail}")
            if self.closing:
                self.finish_exchange()

    def begin_close(self):
        self.closing = True
        if self.pending is not None:
            self.pending.set()
        self.finish_exchange()

    def finish_exchange(self):
        if self.pending is not None:
            return
        if self.on_sent and not self.off_attempted and self.worker is not None:
            self.off_attempted = True
            self.request(False)
        if self.pending is None:
            self.settled.emit()

    @Slot()
    def session_lost(self):
        self.timer.stop()
        self.native = NativeTuner()
        self.worker = None
        self.pending = None
        self.note_class.setText("No data")
        self.note_changed.emit()
        self.record("Session lost · hardware state unknown")
        logging.getLogger(__name__).warning("Tuner MIDI session lost (ON sent: %s, OFF attempted: %s)",
                                            self.on_sent, self.off_attempted)
        if self.closing:
            self.settled.emit()

    @Slot(object, float)
    def receive_cc(self, raw, timestamp):
        if self.worker is None:
            return
        cc = raw[1]
        value, count, duplicate = self.rows[cc]
        if value.text() == str(raw[2]):
            duplicate.setText(str(int(duplicate.text()) + 1))
        self.counts[cc] += 1
        value.setText(str(raw[2]))
        count.setText(str(self.counts[cc]))
        if cc == 113:
            code = raw[2]
            self.note_class.setText(NOTE_CLASSES[code] if code < len(NOTE_CLASSES) else "Unknown code")
            self.note_changed.emit()
        elif cc == 115:
            if self.previous_cc115 is not None:
                self.raw_change.setText(str(raw[2] - self.previous_cc115))
            self.previous_cc115 = raw[2]
        stamp = datetime.fromtimestamp(timestamp).astimezone().isoformat(timespec="milliseconds")
        self.last.setText(f"Last CC frame · {stamp} · {raw.hex(' ').upper()}")
