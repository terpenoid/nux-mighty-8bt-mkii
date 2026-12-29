"""Tempo Trainer settings and presentation within the shared drum window."""
from dataclasses import asdict, fields
import json
import logging
from math import ceil
import re
from time import monotonic

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QProgressBar, QPushButton, QStackedLayout, QVBoxLayout, QWidget,
)

from . import gui_theme as theme
from .tempo_trainer import Completion, Mode, Phase, Trainer, TrainingConfig


logger = logging.getLogger(__name__)
PREFIX = "drum/trainer/"
STYLE = f"""
QFrame#trainer {{
    background:{theme.TRAINER_BG};border:1px solid {theme.TRAINER_BORDER};border-radius:{theme.PANEL_RADIUS}px
}}
QPushButton#section {{text-align:left;background:transparent;border:none;
                      padding:{theme.PADDING}px {theme.INSET}px;font-weight:bold;color:{theme.TRAINER_TITLE}}}
QPushButton#section:focus, QPushButton#section:hover {{color:{theme.FOCUS};background:{theme.CONTROL}}}
QFrame#trainer QLineEdit {{font-size:{theme.ACTION_SIZE}px;padding:5px}}
QPushButton#begin:enabled {{background:{theme.PRIMARY};color:{theme.ON_PRIMARY};font-weight:bold}}
QPushButton#begin:pressed {{border-color:{theme.ON_PRIMARY}}}
QLabel#count {{color:{theme.PRIMARY};font-size:{theme.COUNT_SIZE}px;font-weight:bold}}
QLabel#current {{font-size:{theme.TRAINING_SIZE}px;font-weight:bold;color:{theme.PRIMARY}}}
"""


def minutes(seconds):
    return f"{seconds//60:02d}:{seconds%60:02d}"


def seconds(text):
    if not re.fullmatch(r"[0-9]{2}:[0-5][0-9]", text):
        raise ValueError("Enter time as MM:SS, from 00:01 to 99:59.")
    return int(text[:2])*60 + int(text[3:])


def load_config(settings):
    try:
        values = json.loads(settings.value(PREFIX+"config", ""))
        if not isinstance(values, dict) or values.keys() != {f.name for f in fields(TrainingConfig)}:
            return TrainingConfig()
        values["mode"] = Mode(values["mode"])
        values["completion_policy"] = Completion(values["completion_policy"])
        return TrainingConfig(**values)
    except (TypeError, KeyError, ValueError):
        return TrainingConfig()


def button(text, callback):
    widget = QPushButton(text)
    widget.setAutoDefault(False)
    widget.clicked.connect(callback)
    return widget


class TrainerPanel(QFrame):
    def __init__(self, drum):
        super().__init__(objectName="trainer")
        self.setStyleSheet(STYLE)
        self.drum = drum
        self.clock = monotonic
        self.run = Trainer(drum.parent().tempo_cooldown)
        self._logged_phase = Phase.IDLE
        self.timer = QTimer(self, interval=50)
        self.timer.timeout.connect(self.tick)
        self.config = cfg = load_config(drum.settings)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 3, 6, 3)
        layout.setSpacing(0)
        self.toggle = button("Tempo Trainer", self.expand)
        self.toggle.setObjectName("section")
        self.toggle.setCheckable(True)
        layout.addWidget(self.toggle)
        # Both pages contribute to the expanded minimum, including during a run.
        self.pages = QWidget()
        layout.addWidget(self.pages)
        self.stack = QStackedLayout(self.pages)
        self.form = QWidget()
        self.stack.addWidget(self.form)
        grid = QGridLayout(self.form)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(7)

        def field(label, widget, row, col, span=1):
            caption = QLabel(label, objectName="caption")
            grid.addWidget(caption, row, col, 1, span)
            grid.addWidget(widget, row+1, col, 1, span)
            widget.setAccessibleName(label)
            if isinstance(widget, QLineEdit):
                widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
                widget.setMinimumWidth(68)
                widget.textChanged.connect(self.validate)
            else:
                widget.currentIndexChanged.connect(self.validate)
            return caption

        self.mode = QComboBox()
        self.mode.addItems([m.value for m in Mode])
        self.mode.setCurrentText(cfg.mode.value)
        self.start_bpm = QLineEdit(str(cfg.start_bpm))
        self.end_bpm = QLineEdit(str(cfg.end_bpm))
        self.duration = QLineEdit(minutes(cfg.duration_seconds))
        self.step = QLineEdit(str(cfg.step_bpm))
        self.interval = QLineEdit(minutes(cfg.interval_seconds))
        self.delay = QComboBox()
        for value in (0, 3, 5, 10):
            self.delay.addItem(f"{value} sec" if value else "Off", value)
        self.delay.setCurrentIndex(self.delay.findData(cfg.start_delay))
        self.policy = QComboBox()
        self.policy.addItems([m.value for m in Completion])
        self.policy.setCurrentText(cfg.completion_policy.value)
        field("Mode", self.mode, 0, 0)
        field("Start BPM", self.start_bpm, 0, 1)
        field("End BPM", self.end_bpm, 0, 2)
        field("Delay", self.delay, 0, 3)
        self.duration_label = field("Duration · MM:SS", self.duration, 2, 0, span=2)
        self.step_label = field("Step BPM", self.step, 2, 0)
        self.interval_label = field("Interval · MM:SS", self.interval, 2, 1)
        # Linear and Step fields occupy the same grid cells.
        for widget in (self.duration_label, self.duration, self.step_label, self.step,
                       self.interval_label, self.interval):
            policy = widget.sizePolicy()
            policy.setRetainSizeWhenHidden(True)
            widget.setSizePolicy(policy)
        grid.addWidget(QLabel("After completion", objectName="caption"), 2, 2, 1, 2)
        grid.addWidget(self.policy, 3, 2, 1, 2)
        self.policy.setAccessibleName("After completion")
        self.policy.currentIndexChanged.connect(self.validate)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.start_button = button("Start Training", self.start)
        self.start_button.setObjectName("begin")
        grid.addWidget(self.hint, 4, 0, 1, 3)
        grid.addWidget(self.start_button, 4, 3)
        self.progress = QWidget()
        self.stack.addWidget(self.progress)
        box = QVBoxLayout(self.progress)
        self.count = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, objectName="count")
        box.addWidget(self.count)
        self.stats = QWidget()
        stats = QVBoxLayout(self.stats)
        stats.setContentsMargins(0, 0, 0, 0)
        self.bpm = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, objectName="current")
        self.bar = QProgressBar(textVisible=False)
        self.bar.setFixedHeight(9)
        self.timing = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        for widget in (self.bpm, self.bar, self.timing):
            stats.addWidget(widget)
        box.addWidget(self.stats)
        actions = QHBoxLayout()
        self.pause_button = button("Pause", self.pause_resume)
        self.end_button = button("End Training", self.end)
        actions.addWidget(self.pause_button)
        actions.addWidget(self.end_button)
        box.addLayout(actions)
        self.toggle.setChecked(drum.settings.value(PREFIX+"expanded", False) in (True, "true"))
        self.validate()

    def expand(self):
        self.drum.settings.setValue(PREFIX+"expanded", self.toggle.isChecked())
        self.render()
        self.drum.fit_trainer()

    def validate(self):
        linear = self.mode.currentText() == Mode.LINEAR.value
        for widget in (self.duration_label, self.duration):
            widget.setVisible(linear)
        for widget in (self.step_label, self.step, self.interval_label, self.interval):
            widget.setVisible(not linear)
        try:
            for widget in (self.start_bpm, self.end_bpm, self.step):
                if widget is self.step and linear:
                    continue
                if not re.fullmatch("[0-9]{1,3}", widget.text()):
                    raise ValueError("Enter whole numbers for BPM.")
            cfg = TrainingConfig(
                mode=Mode(self.mode.currentText()), start_bpm=int(self.start_bpm.text()),
                end_bpm=int(self.end_bpm.text()), start_delay=self.delay.currentData(),
                completion_policy=Completion(self.policy.currentText()),
                duration_seconds=seconds(self.duration.text()) if linear else self.config.duration_seconds,
                step_bpm=self.config.step_bpm if linear else int(self.step.text()),
                interval_seconds=self.config.interval_seconds if linear else seconds(self.interval.text()))
        except ValueError as exc:
            self.error = str(exc)
        else:
            self.config = cfg
            self.error = ""
            values = asdict(cfg)
            values.update(mode=cfg.mode.value, completion_policy=cfg.completion_policy.value)
            self.drum.settings.setValue(PREFIX+"config", json.dumps(values))
        self.render()

    def available(self):
        d = self.drum
        return bool(d.worker and not d.worker.stop.is_set() and d.worker.session_id
                    and d.state and d.phase == "confirmed" and d.tempo.isEnabled()
                    and not d.future and not d.desired and d.revision == d.worker.drum_revision)

    def start(self):
        if self.run.active or self.error or not self.available():
            return
        self.drum._cancel_tap()
        self.drum.tempo.setText(str(self.drum.state.tempo_bpm))
        self.run.start(self.config, self.clock())
        logger.debug("Tempo Trainer start %r", self.config)
        self.timer.start()
        self.tick()

    def end(self, *, failed=False):
        if self.run.active:
            self.run.cancel(failed=failed)
            self.drum.cancel_training_action()
            self.render()

    def pause_resume(self):
        if self.run.phase is Phase.PAUSED:
            self.run.resume(self.clock())
        else:
            self.run.pause(self.clock())
            self.drum.cancel_training_action()
        self.render()

    def tick(self):
        d = self.drum
        if not self.run.active:
            return
        if (not d.worker or d.worker.stop.is_set() or not d.worker.session_id
                or d.phase == "failed" or (d.phase == "confirmed" and not d.tempo.isEnabled())):
            self.end(failed=True)
            return
        if self.run.phase is Phase.RUNNING and self.run.pending:
            d.supersede_training_target(self.run.config.target(self.run.elapsed(self.clock())))
        if self.available():
            action = self.run.next_action(self.clock(), d.state.tempo_bpm, d.state.playing)
            if action:
                d._start(action.operation, action.value, training=action)
        self.render()

    def render(self):
        run, now = self.run, self.clock()
        phase = run.phase
        if phase != self._logged_phase:
            logger.debug("Tempo Trainer %s cycle=%d elapsed=%.3f", phase.name, run.cycle, run.elapsed(now))
            self._logged_phase = phase
        expanded = self.toggle.isChecked()
        self.pages.setVisible(expanded)
        self.stack.setCurrentWidget(self.progress if run.active else self.form)
        title = ("▾" if expanded else "▸") + "  Tempo Trainer"
        if not run.active:
            self.timer.stop()
            cfg = self.config
            if cfg.mode is Mode.LINEAR:
                sign = "+" if cfg.start_bpm < cfg.end_bpm else "−"
                period = cfg.duration / cfg.distance
                description = f"{sign}1 BPM every {period:.2f} s"
                if period < 1:
                    description += " · intermediate values may be skipped"
            else:
                description = f"{cfg.steps} steps · {minutes(cfg.duration)} total"
            self.start_button.setEnabled(not self.error and self.available())
            self.hint.setText(self.error or (description if self.available() else "Waiting for confirmed drum state"))
            if phase is not Phase.IDLE:
                title += "    ·    " + phase.name.title()
        else:
            cfg = run.config
            elapsed = run.elapsed(now)
            percent = int(100*elapsed/cfg.duration)
            remaining = minutes(ceil(cfg.duration-elapsed))
            countdown = phase in (Phase.COUNTDOWN, Phase.STARTING)
            self.count.setVisible(countdown)
            self.stats.setVisible(not countdown)
            self.pause_button.setVisible(phase in (Phase.RUNNING, Phase.PAUSED))
            self.pause_button.setText("Resume" if phase is Phase.PAUSED else "Pause")
            self.end_button.setText("Cancel" if countdown else "End Training")
            if countdown:
                status = f"Starting in {run.countdown(now)}" if phase is Phase.COUNTDOWN else "Starting…"
                self.count.setText(status)
            else:
                status = phase.name.title()
                if cfg.completion_policy is Completion.REPEAT:
                    status += f" · Cycle {run.cycle}"
                current = self.drum.state.tempo_bpm
                self.bpm.setText(f"{cfg.start_bpm}    →    {current} BPM    →    {cfg.end_bpm}")
                self.bar.setValue(percent)
                self.timing.setText(f"{minutes(int(elapsed))} elapsed    ·    {percent}%    ·    {remaining} left")
                if not expanded:
                    status = f"{cfg.start_bpm} → {cfg.end_bpm} BPM   {percent}%   {remaining}   {status}"
            title += "    ·    " + status
        self.toggle.setText(title)
