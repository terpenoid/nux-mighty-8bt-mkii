"""Non-modal Drum Machine view backed by the shared desktop session."""
from collections import deque
import logging
from queue import Full
from threading import Event
from time import monotonic

from PySide6.QtCore import QEvent, QByteArray, QPoint, QSignalBlocker, Qt, QTimer, Slot
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from . import gui_theme as theme
from .drum import RHYTHMS, RHYTHM_BY_ID
from .drum_control import CANCELLED_BEFORE_SEND
from .gui_geometry import WindowFit
from .gui_parameters import Parameter, ParameterControl, WheelSteps, FocusCue
from .gui_tempo_trainer import TrainerPanel

logger = logging.getLogger(__name__)
CENTER = Qt.AlignmentFlag.AlignCenter
LEVELS = ("volume", "bass", "middle", "treble")
STYLE = f"""
QDialog#drums {{background:{theme.BACKGROUND}}}
QLabel#mode {{color:{theme.MODE};font-weight:600}}
QLineEdit {{font-size:{theme.TEMPO_SIZE}px;font-weight:bold}}
QPushButton#transport {{
    background:{theme.PRIMARY};color:{theme.ON_PRIMARY};font-size:{theme.ACTION_SIZE}px;font-weight:bold
}}
QPushButton#transport[playing="true"] {{background:{theme.STOP};color:{theme.ON_STOP}}}
QPushButton#transport[playing="true"]:disabled, QPushButton#transport:disabled {{
    background:{theme.TRANSPORT_DISABLED};color:{theme.SECONDARY}
}}
QPushButton#transport:hover {{border:2px solid {theme.BRIGHT}}}
QPushButton#transport:pressed {{border-color:{theme.ON_PRIMARY}}}
"""


class PlaybackButton(QPushButton):
    def mouseDoubleClickEvent(self, event):
        # A second press must not reverse a fast first confirmation.
        event.accept()


class TapSeries:
    def __init__(self):
        self.last = None
        self.intervals = deque(maxlen=4)

    def press(self, now):
        if self.last is None or now-self.last > 1.001:
            self.last = now
            self.intervals.clear()
            return None
        elapsed = now-self.last
        if elapsed < .299999:
            return None
        self.last = now
        self.intervals.append(elapsed)
        return round(60 * len(self.intervals) / sum(self.intervals))


class DrumWindow(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.setObjectName("drums")
        self.setWindowTitle("Drum Machine")
        self.setWindowFlags(Qt.Dialog | Qt.CustomizeWindowHint | Qt.WindowTitleHint
                            | Qt.WindowSystemMenuHint | Qt.WindowMinimizeButtonHint | Qt.WindowCloseButtonHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setStyleSheet(STYLE)
        self.settings = owner.settings
        self.worker = self.state = self.future = None
        self.training_action = None
        self.active = None
        self.revision = -1
        self.cancel = Event()
        self.desired = {}
        self.phase = "unknown"
        self.tap_series = TapSeries()
        self.tap_bpm = None
        self.observed = {}
        self.poll = QTimer(self, interval=15)
        self.poll.timeout.connect(self._complete)
        self.dispatch = QTimer(self, singleShot=True, interval=40)
        self.dispatch.timeout.connect(self._pump)
        self.settle = QTimer(self, singleShot=True)
        self.settle.timeout.connect(self.refresh)
        self.tap_end = QTimer(self, singleShot=True, interval=1150)
        self.tap_end.timeout.connect(self._commit_tap)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        viewport = QScrollArea()
        viewport.setWidgetResizable(True)
        viewport.setFrameShape(QFrame.Shape.NoFrame)
        content = self.content = QWidget(objectName="root")
        viewport.setWidget(content)
        outer.addWidget(viewport)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(theme.SECTION_GAP)
        header = QHBoxLayout()
        header.addWidget(QLabel("Drum Machine", objectName="title"))
        header.addStretch()
        header.addWidget(QLabel("DEMO MODE" if owner.demo else "MIGHTY 8BT MKII", objectName="mode"))
        layout.addLayout(header)

        panel = QFrame(objectName="strip")
        layout.addWidget(panel)
        controls = QVBoxLayout(panel)
        controls.setContentsMargins(16, 14, 16, 16)
        controls.setSpacing(16)
        selectors = QGridLayout()
        self.category = QComboBox()
        self.rhythm = QComboBox()
        self.category.addItems(list(dict.fromkeys(r.category for r in RHYTHMS)))
        self.category.setCurrentIndex(-1)
        self.category.currentIndexChanged.connect(self._browse)
        self.rhythm.activated.connect(self._select)
        for i, (name, box) in enumerate((("Category", self.category), ("Rhythm", self.rhythm))):
            box.setAccessibleName(name)
            box.setMinimumHeight(36)
            selectors.addWidget(QLabel(name, objectName="caption"), 0, i)
            selectors.addWidget(box, 1, i)
        self.rhythm.setMinimumWidth(max(self.rhythm.fontMetrics().horizontalAdvance(self._label(r))
                                        for r in RHYTHMS) + 60)
        selectors.setColumnStretch(0, 2)
        selectors.setColumnStretch(1, 3)
        controls.addLayout(selectors)
        row = QHBoxLayout()
        self.minus = self._button("−", lambda: self._step(-1))
        self.plus = self._button("+", lambda: self._step(1))
        self.tempo = QLineEdit(alignment=CENTER)
        self.tempo_drag = None
        self.tempo_wheel = WheelSteps()
        self.tempo.installEventFilter(self)
        FocusCue(self.tempo)
        self.tempo.setFocusPolicy(Qt.StrongFocus)
        self.tempo.setValidator(QIntValidator(60, 200, self.tempo))
        self.tempo.setAccessibleName("Tempo in BPM")
        self.tempo.setFixedSize(108, 44)
        self.tempo.returnPressed.connect(self._enter)
        self.tempo.textEdited.connect(self._editing)
        self.tempo.setToolTip("Enter 60–200 BPM and press Enter")
        self.play = self._button("PLAY", self._play, PlaybackButton)
        self.play.setObjectName("transport")
        self.play.setMinimumWidth(116)
        self.tap = self._button("TAP", self._tap)
        self.tap.setMinimumWidth(72)
        for widget in (self.minus, self.tempo, self.plus, QLabel("BPM", objectName="caption")):
            row.addWidget(widget)
        row.addSpacing(16)
        row.addWidget(self.play, 2)
        row.addWidget(self.tap, 1)
        controls.addLayout(row)

        self.trainer = TrainerPanel(self)
        layout.addWidget(self.trainer)
        mixer = QFrame(objectName="strip")
        layout.addWidget(mixer, 1)
        grid = QGridLayout(mixer)
        grid.setContentsMargins(12, 16, 12, 14)
        self.dials, self.labels, self.levels = {}, {}, {}
        for i, name in enumerate(LEVELS):
            control = ParameterControl(Parameter(name.title(), 0, 100), 0, "dial")
            self.levels[name] = control
            dial = self.dials[name] = control.track
            self.labels[name] = control.field
            grid.addWidget(control, 0, i, CENTER)
            # Keep continuous drag coalescing and flush the final target on release.
            control.previewed.connect(lambda v, key=name: self._queue(key, v))
            control.requested.connect(lambda v, key=name: self._queue(key, v))
            control.drag_finished.connect(self._pump)
        footer = QHBoxLayout()
        self.status = QLabel()
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status.setWordWrap(True)
        self.refresh_button = self._button("Refresh", self.refresh)
        self.refresh_button.setMinimumHeight(34)
        footer.addWidget(self.status, 1)
        footer.addWidget(self.refresh_button)
        layout.addLayout(footer)
        self.finished.connect(self._close)
        self.window_fit = WindowFit(self, self._drum_size, fixed=True)
        self._phase("unknown", "Waiting for connection")
        saved = self.settings.value("drum/geometry")
        if isinstance(saved, QPoint):
            self.move(saved)
        elif isinstance(saved, QByteArray):
            # Decode legacy Qt geometry without restoring its size or window state.
            legacy = QWidget()
            if legacy.restoreGeometry(saved):
                self.move(legacy.pos())
        self.ensurePolished()
        self.setFixedSize(self._drum_size())

    def _drum_size(self):
        trainer = self.trainer
        # The collapsed run summary uses an arrow that can select a taller fallback font.
        line = trainer.toggle.fontMetrics().size(0, "▾ ▸ Tempo Trainer · 60 → 120 BPM")
        trainer.toggle.setMinimumHeight(line.height() + 2 * theme.PADDING)
        trainer.layout().activate()
        self.content.layout().invalidate()
        self.content.layout().activate()
        size = self.content.minimumSizeHint()
        # Include the hidden form's width when collapsed.
        margins = trainer.layout().contentsMargins() + self.content.layout().contentsMargins()
        size.setWidth(max(size.width(), trainer.pages.minimumSizeHint().width()
                          + margins.left() + margins.right()))
        return size

    def fit_trainer(self):
        self.window_fit.fit()

    def event(self, event):
        handled = super().event(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange, QEvent.DevicePixelRatioChange):
            if hasattr(self, "window_fit"):
                self.window_fit.schedule()
        return handled

    def showEvent(self, event):
        super().showEvent(event)
        self.window_fit.shown()

    @staticmethod
    def _button(text, callback, cls=QPushButton):
        button = cls(text)
        button.setAutoDefault(False)
        button.setMinimumSize(40, 44)
        button.clicked.connect(callback)
        return button

    @staticmethod
    def _label(rhythm):
        return f"{rhythm.position:02d} — {rhythm.name}"

    def _close(self):
        self.settings.setValue("drum/geometry", self.pos())
        self.attach(None)

    def _clear(self):
        self.cancel.set()
        self.cancel = Event()
        self.desired.clear()
        self.tempo.setModified(False)
        for control in self.levels.values():
            control.cancel_local()
        self.tempo_drag = None
        self.tempo_wheel = WheelSteps()
        self.dispatch.stop()
        self.settle.stop()
        self._cancel_tap()
        self.poll.stop()
        if self.future and not self.future.cancel() and self.training_action and self.active == "tempo":
            # The worker may still be confirming a send after this view closes.
            self.trainer.run.cooldown.awaiting_snapshot = True
        self.future = self.active = self.training_action = None

    def attach(self, worker):
        bluetooth = self.worker and self.worker.kind == "bluetooth"
        self._clear()
        self.trainer.end()
        if self.worker:
            self.worker.drum_event.disconnect(self._observe)
        self.worker = None
        self.state = None
        self.observed.clear()
        self._render()
        if worker and worker.session_id and not worker.stop.is_set():
            self.worker = worker
            worker.drum_event.connect(self._observe)
            self.refresh()
        else:
            self._phase("disconnected", "Disconnected · playback may still be active" if bluetooth
                        else "Disconnected")

    def _phase(self, phase, message):
        self.phase = phase
        self.status.setText(message)
        ready = phase in ("confirmed", "pending")
        playing = self.state.playing if self.state else None
        busy = self.active == "playback" or "playback" in self.desired
        for widget in (self.category, self.rhythm, *self.levels.values()):
            widget.setEnabled(ready and not busy and playing is not None)
        # Stop may preempt pending edits. Play must wait for a requested volume change.
        self.play.setEnabled(ready and not busy and playing is not None
                             and (playing or phase == "confirmed"))
        self.refresh_button.setEnabled(self.worker is not None and phase not in ("pending", "loading"))
        safe = playing is not None and self.state.rhythm_id in RHYTHM_BY_ID and max(self.state.payload[2:6]) <= 100
        safe = safe and 60 <= self.state.tempo_bpm <= 200
        for widget in (self.tempo, self.minus, self.plus, self.tap):
            widget.setEnabled(ready and not busy and safe)
            widget.setToolTip("Refresh a valid drum state to change tempo."
                              if not safe else "Enter 60–200 BPM and press Enter" if widget is self.tempo
                              else "Tap a steady beat" if widget is self.tap else "Change tempo by 1 BPM")

        self.trainer.render()

    def _browse(self):
        self.rhythm.clear()
        for r in RHYTHMS:
            if r.category == self.category.currentText():
                self.rhythm.addItem(self._label(r), r.raw_id)
        self.rhythm.setPlaceholderText("Choose rhythm…")
        self.rhythm.setCurrentIndex(-1)

    def _select(self, index):
        if index >= 0:
            self._queue("rhythm", self.rhythm.itemData(index))

    def _show_play(self, playing):
        self.play.setText({None: "—", True: "STOP", False: "PLAY"}[playing])
        self.play.setProperty("playing", playing is True)
        self.play.style().unpolish(self.play)
        self.play.style().polish(self.play)

    def _render_rhythm(self, state):
        raw = self.desired.get("rhythm", state.rhythm_id if state else None)
        r = RHYTHM_BY_ID.get(raw)
        with QSignalBlocker(self.category):
            self.category.setCurrentIndex(self.category.findText(r.category) if r else -1)
        self._browse()
        if r:
            self.rhythm.setCurrentIndex(self.rhythm.findData(raw))
        else:
            self.rhythm.setPlaceholderText(f"Unknown ({raw})" if state else "—")

    def _render(self, *, keep_browse=False):
        state = self.state
        if not keep_browse:
            self._render_rhythm(state)
        self._show_play(state.playing if state else None)
        if not self.tempo.isModified() or not state:
            self.tempo.setText(str(self.tap_bpm or self.desired.get("tempo", state.tempo_bpm if state else "—")))
        for key, control in self.levels.items():
            control.reconcile(getattr(state, key, None), self.desired.get(key))

    def refresh(self):
        if not self.worker or self.future:
            return
        self._clear()
        self.revision = self.worker.drum_revision
        self._phase("loading", "Reading drum state…")
        self._start("state", None)

    def supersede_training_target(self, target):
        action = self.training_action
        if (action and action.operation == "tempo" and action.value != target
                and self.future.cancel()):
            self.trainer.run.pending = None
            self._drop_training_job()

    def cancel_training_action(self):
        if self.training_action is None:
            return
        self.cancel.set()
        self.cancel = Event()
        if self.future.cancel():
            self._drop_training_job()

    def _drop_training_job(self):
        self.poll.stop()
        self.future = self.active = self.training_action = None
        if self.desired:
            self._pump()
        else:
            self._phase("confirmed", "Connected")

    def _start(self, key, value, *, training=None):
        try:
            self.future = self.worker.request_drum(key, value, previous=self.state, cancel=self.cancel)
        except Full:
            if training:
                self.trainer.run.pending = None
                return
            if key == "state":
                self.settle.start(40)
            else:
                self.desired[key] = value
                self.dispatch.start()
            return
        except RuntimeError:
            self.attach(None)
            return
        self.active = key
        self.training_action = training
        if training:
            self._phase("pending", "Trainer · waiting for readback…")
        self.poll.start()

    def _queue(self, key, value):
        if self.phase not in ("confirmed", "pending") or not self.worker:
            return
        # Replace an unstarted job even when another subsystem owns the worker.
        if self.future and not self.training_action and (self.active == key or key == "playback") and self.future.cancel():
            self.poll.stop()
            self.active = self.future = None
        self.desired[key] = value
        if key in LEVELS:
            self.labels[key].setText(str(value))
        if key == "tempo":
            self.tempo.setText(str(value))
        self._phase("pending", "Applying changes…")
        if key == "playback":
            self.play.setText("Starting…" if value else "Stopping…")
        if key in LEVELS:
            if not self.dispatch.isActive():
                self.dispatch.start()
        else:
            self._pump()

    def _pump(self):
        if self.future or not self.desired or not self.worker:
            return
        if self.revision != self.worker.drum_revision:
            self._stale()
            return
        key = "playback" if "playback" in self.desired else next(iter(self.desired))
        self._start(key, self.desired.pop(key))

    def _stale(self):
        if self.trainer.run.pending:
            self.trainer.end(failed=True)
        self._clear()
        self._phase("stale", "State changed · refreshing…")
        self.settle.start(300)

    def _complete(self):
        if not self.future or not self.future.done():
            return
        self.poll.stop()
        future, key, action = self.future, self.active, self.training_action
        self.future = self.active = self.training_action = None
        if self.revision != self.worker.drum_revision:
            if action and key == "tempo":
                self.trainer.run.cooldown.defer(self.trainer.clock())
            self._stale()
            return
        try:
            result = future.result()
            if key == "state":
                cooldown = self.trainer.run.cooldown
                if cooldown.awaiting_snapshot:
                    cooldown.defer(self.trainer.clock())
                    cooldown.awaiting_snapshot = False
                if self.trainer.run.active and self.state and (
                        result.playing != self.state.playing or result.tempo_bpm != self.state.tempo_bpm):
                    self.trainer.end()
                self.state = result
                self.observed.clear()
            elif action and result.reason == CANCELLED_BEFORE_SEND and action is not self.trainer.run.pending:
                pass  # Local cancellation before any write, keep the confirmed state.
            elif (key == "tempo" and result.reason == CANCELLED_BEFORE_SEND
                  and self.desired.get("playback") is False):
                # Stop superseded the tempo request during its baseline read.
                self._pump()
                return
            elif result.status in ("confirmed", "no_op"):
                self.state = result.readbacks[-1] if result.readbacks else result.baseline
                if action:
                    self.trainer.run.confirm(action, self.trainer.clock(), self.state.tempo_bpm,
                                             self.state.playing, sent=result.sent)
            else:
                raise RuntimeError(result.status)
        except Exception as exc:
            if action and key == "tempo":
                self.trainer.run.cooldown.defer(self.trainer.clock())
            logger.warning("Drum %s failed: %s", key, exc)
            self.trainer.end(failed=True)
            self._clear()
            self._render()
            self._phase("failed", "Change unconfirmed · refresh before editing" if key != "state"
                        else "Unable to read drum state · refresh or reconnect")
            return
        self._render(keep_browse=action is not None)
        if self.desired:
            self._phase("pending", "Applying changes…")
            self._pump()
        else:
            self._phase("confirmed", "Connected" if self.state.playing is not None
                        else "Unknown playback · refresh")

    @Slot(object)
    def _observe(self, event):
        if self.sender() is not self.worker or not self.worker:
            return
        if not event or event.field != "volume":
            self.trainer.end()
        elif self.future and self.active != "state":
            self.trainer.end(failed=True)
        first = self.phase != "stale"
        self._stale()
        if first:
            self._render()
        if not event:
            self.observed.clear()
            self._render()
            return
        self.observed[event.field] = event.value
        if "playback" in self.observed:
            self._show_play(self.observed["playback"])
        if "volume" in self.observed:
            with QSignalBlocker(self.dials["volume"]):
                self.dials["volume"].setValue(self.observed["volume"])
            self.labels["volume"].setText(str(self.observed["volume"]))
        if "tempo" in self.observed:
            self.tempo.setText(str(self.observed["tempo"]))
            self.settle.start(1350)
        else:
            self.tempo.setText(str(self.state.tempo_bpm) if self.state else "—")
        self.status.setText("Physical change · awaiting readback")

    def _play(self):
        self.desired.clear()
        self.trainer.end()
        if self.state.playing and self.active == "tempo":
            self.cancel.set()
            self.cancel = Event()
        self._cancel_tap()
        self._queue("playback", not self.state.playing)

    def eventFilter(self, widget, event):
        if widget is getattr(self, "tempo", None) and widget.isEnabled():
            key = event.key() if event.type() == QEvent.KeyPress else None
            if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                if widget.hasAcceptableInput() and not widget.isModified():
                    self.tempo_drag = event.globalPosition().y(), float(widget.text()), int(widget.text())
            elif event.type() == QEvent.MouseMove and self.tempo_drag and event.buttons() & Qt.LeftButton:
                previous, value, start = self.tempo_drag
                y = event.globalPosition().y()
                value = max(60, min(200, value + (previous - y) / (5 if event.modifiers() & Qt.ShiftModifier else 1)))
                self.tempo_drag = y, value, start
                widget.setText(str(round(value)))
                widget.setModified(True)
                return True
            elif event.type() == QEvent.MouseButtonRelease and self.tempo_drag:
                _, value, start = self.tempo_drag
                self.tempo_drag = None
                if widget.isModified():
                    widget.setModified(False)
                    if round(value) != start:
                        self._enter()
                    return True
            if event.type() == QEvent.FocusOut or key == Qt.Key_Escape:
                self.tempo_drag = None
                if widget.isModified() and self.state:
                    widget.setText(str(self.desired.get("tempo", self.state.tempo_bpm)))
                    if self.phase == "confirmed":
                        self.status.setText("Connected")
                return key == Qt.Key_Escape
            if event.type() == QEvent.Wheel:
                delta = self.tempo_wheel.steps(event)
                if delta and not widget.isModified():
                    self._step(delta)
                return True
            if key in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Left, Qt.Key_Right) and not widget.isModified():
                self._step(1 if key in (Qt.Key_Up, Qt.Key_Right) else -1)
                return True
        return super().eventFilter(widget, event)

    def _editing(self):
        self.trainer.end()
        self._cancel_tap()
        self.status.setText("Tempo preview · press Enter to apply")

    def _enter(self):
        self.trainer.end()
        if self.tempo.hasAcceptableInput():
            self._cancel_tap()
            target = int(self.tempo.text())
            self.tempo.setModified(False)
            if target != self.state.tempo_bpm or self.active == "tempo" or "tempo" in self.desired:
                self._queue("tempo", target)

    def _step(self, delta):
        self.trainer.end()
        self._cancel_tap()
        current = int(self.tempo.text()) if self.tempo.hasAcceptableInput() else self.state.tempo_bpm
        target = min(200, max(60, current + delta))
        if target != current:
            self._queue("tempo", target)

    def _cancel_tap(self):
        self.tap_end.stop()
        self.tap_series = TapSeries()
        self.tap_bpm = None

    def _tap(self):
        self.trainer.end()
        now = monotonic()
        if self.tap_series.last is not None and now-self.tap_series.last > 1.001:
            self._cancel_tap()
            self.tempo.setText(str(self.state.tempo_bpm))
        bpm = self.tap_series.press(now)
        if bpm is not None:
            self.tap_bpm = bpm
            self.tempo.setText(str(bpm))
            self.tap_end.start()
            self.status.setText("Tap tempo · waiting for last beat")

    def _commit_tap(self):
        bpm = self.tap_bpm
        self._cancel_tap()
        if bpm is not None:
            self._queue("tempo", bpm)
