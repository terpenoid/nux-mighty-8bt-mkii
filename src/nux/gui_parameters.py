"""Integer parameter gestures and presentation, independent of confirmation policy."""
from dataclasses import dataclass
from math import cos, radians, sin, trunc

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox, QDial, QGridLayout, QLabel, QLineEdit, QSizePolicy, QSlider, QStyle, QStyleOptionButton, QWidget,
)

from . import gui_theme as theme


@dataclass(frozen=True)
class Parameter:
    name: str
    minimum: int
    maximum: int
    step: int = 1
    unit: str = ""

    def __post_init__(self):
        if (any(type(n) is not int for n in (self.minimum, self.maximum, self.step))
                or self.minimum >= self.maximum or self.step <= 0
                or (self.maximum - self.minimum) % self.step):
            raise ValueError("Invalid integer range or step")

    def accepts(self, value):
        return (type(value) is int and self.minimum <= value <= self.maximum
                and (value - self.minimum) % self.step == 0)

    def format(self, value):
        return f"{value} {self.unit}".rstrip()


class FocusCue(QObject):
    """Track keyboard intent locally without consuming input or moving focus."""

    def __init__(self, widget):
        super().__init__(widget)
        widget.setProperty("keyboardFocus", False)
        widget.installEventFilter(self)

    def eventFilter(self, widget, event):
        if event.type() == QEvent.FocusIn:
            if event.reason() in (Qt.PopupFocusReason, Qt.ActiveWindowFocusReason):
                return False
            visible = event.reason() != Qt.MouseFocusReason
        elif event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick):
            visible = False
        elif event.type() == QEvent.KeyPress:
            # Pressing Shift during a pointer gesture only changes sensitivity.
            if event.key() in (Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta):
                return False
            visible = True
        else:
            return False
        if visible != widget.property("keyboardFocus"):
            widget.setProperty("keyboardFocus", visible)
            widget.style().polish(widget)
            widget.update()
        return False


def keyboard_focus(widget):
    return widget.hasFocus() and widget.isEnabled() and widget.property("keyboardFocus")


class Check(QCheckBox):
    """Use one tick shape for standard booleans and accent-colored headers."""

    def __init__(self, text, accent=None):
        super().__init__(text)
        FocusCue(self)
        self.accent = QColor(accent) if accent else None
        if self.accent:
            self.muted = QColor.fromHsv(self.accent.hue(), self.accent.saturation() // 2,
                                        round(self.accent.value() * .80))
            self.setStyleSheet(f"""
                QCheckBox {{color:{self.muted.name()};font-size:{theme.READING_SIZE}px;font-weight:700}}
                QCheckBox:checked {{color:{self.accent.name()}}}
                QCheckBox::indicator {{background:transparent;border:2px solid {self.muted.name()}}}
                QCheckBox::indicator:checked {{background:{self.accent.name()};border:2px solid {self.accent.name()}}}
            """)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.checkState() == Qt.Checked:
            option = QStyleOptionButton()
            self.initStyleOption(option)
            rect = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, self)
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(theme.ON_PRIMARY), 2))
            painter.translate(rect.center())
            painter.drawLine(-5, 0, -1, 4)
            painter.drawLine(-1, 4, 6, -4)


class LevelDial(QDial):
    def __init__(self, name):
        super().__init__()
        self.setAccessibleName(name.title())
        self.setRange(0, 100)
        self.setSingleStep(1)
        self.setFixedSize(84, 84)
        self.setCursor(Qt.CursorShape.SizeVerCursor)
        self.color = QColor(theme.VOLUME if name == "volume" else theme.ACCENT)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        accent = self.color if self.isEnabled() else QColor(theme.DIAL_DISABLED)
        painter.translate(42, 42)
        for color, span in ((QColor(theme.DIAL_TRACK), 270), (accent, 2.7*self.value())):
            painter.setPen(QPen(color, 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(QRectF(-35, -35, 70, 70), 225*16, -round(span*16))
        painter.setBrush(QColor(theme.INSET_BG))
        painter.setPen(QPen(QColor(theme.BRIGHT if keyboard_focus(self) else theme.DIAL_RIM), 1.5))
        painter.drawEllipse(QPointF(), 27, 27)
        angle = radians(135 + 2.7*self.value())
        painter.setPen(QPen(accent, 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(12*cos(angle), 12*sin(angle)), QPointF(23*cos(angle), 23*sin(angle)))


class CompactKnob(LevelDial):
    """LevelDial adapted to a smaller face and arbitrary integer endpoints."""

    def __init__(self, name, accent):
        super().__init__(name)
        self.color = QColor(accent)
        self.setFixedSize(60, 60)

    def paintEvent(self, event):
        # Keep LevelDial's 270-degree sweep, rim and radial indicator.
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(self.width() / 2, self.height() / 2 - 1)
        accent = self.color if self.isEnabled() else QColor(theme.DIAL_DISABLED)
        sweep = 270 * (self.value() - self.minimum()) / (self.maximum() - self.minimum())
        for color, span in ((QColor(theme.DIAL_TRACK), 270), (accent, sweep)):
            painter.setPen(QPen(color, 3, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(QRectF(-27, -27, 54, 54), 225 * 16, -round(span * 16))
        painter.setBrush(QColor(theme.INSET_BG))
        painter.setPen(QPen(QColor(theme.FOCUS if keyboard_focus(self) else theme.DIAL_RIM),
                            2 if keyboard_focus(self) else 1))
        painter.drawEllipse(QPointF(), 20, 20)
        painter.rotate(135 + sweep)
        painter.setPen(QPen(accent, 3, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(9, 0, 16, 0)


class VerticalFader(QSlider):
    """Draw a position scale and handle on the same logical coordinate system."""

    def __init__(self, accent, labels):
        super().__init__(Qt.Vertical)
        self.accent = QColor(accent)
        self.labels = labels or ()
        self.setMinimumHeight(230)

    def sizeHint(self):
        label = max((self.fontMetrics().horizontalAdvance(t) for t in self.labels), default=0)
        return QSize(44 + label if self.labels else 32, 230)

    def minimumSizeHint(self):
        return self.sizeHint()

    @property
    def inset(self):
        return max(10, (self.fontMetrics().height() + 3) // 2)

    @property
    def travel(self):
        return self.height() - 2 * self.inset

    def y_at(self, fraction):
        return self.inset + (1 - fraction) * self.travel

    def handle_y(self):
        return self.y_at((self.value() - self.minimum()) / (self.maximum() - self.minimum()))

    def marks(self):
        # The six unlabelled divisions are raw fractions, not dB samples.
        if not self.labels:
            return
        for i in range(9):
            y = self.y_at(1 - i / 8)
            if i % 4 == 0:
                yield y, self.labels[i // 4], 0
            else:
                yield y, None, 6 * abs(i - 4)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        x = self.width() - 16
        top, bottom, y = self.y_at(1), self.y_at(0), self.handle_y()
        if self.labels:
            p.setPen(QColor(theme.SECONDARY))
            for pos, text, length in self.marks():
                if text:
                    p.drawText(QRectF(0, pos - self.inset, x - 22, 2 * self.inset),
                               Qt.AlignRight | Qt.AlignVCenter, text)
                    p.setBrush(QColor(theme.SECONDARY))
                    p.drawEllipse(QPointF(x - 17, pos), 1.6, 1.6)
                else:
                    p.drawLine(QPointF(x - 17 - length, pos), QPointF(x - 17, pos))
        p.setPen(QPen(QColor(theme.INPUT_BG), 9, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(x, top), QPointF(x, bottom))
        accent = self.accent if self.isEnabled() else QColor(theme.DIAL_DISABLED)
        p.setPen(QPen(accent, 5, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(x, bottom), QPointF(x, y))
        p.setBrush(QColor(theme.BRIGHT if self.isEnabled() else theme.SECONDARY))
        p.setPen(QPen(QColor(theme.INPUT_BG), 1))
        p.drawRoundedRect(QRectF(x - 13, y - 7, 26, 14), 3, 3)
        p.drawLine(QPointF(x - 8, y), QPointF(x + 8, y))
        if keyboard_focus(self):
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(theme.FOCUS), 2))
            p.drawRoundedRect(QRectF(x - 15, y - 9, 30, 18), 4, 4)


class WheelSteps:
    def __init__(self):
        self.remainder = 0
        self.wheel_mode = None

    def steps(self, event):
        angle = event.angleDelta()
        pixel = event.pixelDelta()
        fine = bool(event.modifiers() & Qt.ShiftModifier)
        mode = (fine, angle.isNull())
        delta = (pixel.y() or pixel.x()) if angle.isNull() else (angle.y() or angle.x())
        if mode != self.wheel_mode or self.remainder * delta < 0 or event.phase() == Qt.ScrollBegin:
            self.remainder = 0
        self.wheel_mode = mode
        # Use only one source per event. Pixel-only devices use 40 px per detent.
        self.remainder += delta * (1 if fine else 3)
        divisor = 40 if angle.isNull() else 120
        steps = trunc(self.remainder / divisor)
        self.remainder -= steps * divisor
        event.accept()
        return steps


class ParameterControl(QWidget):
    """Preview gestures locally. Only set_confirmed advances the confirmed value."""

    requested = Signal(int)
    previewed = Signal(int)
    drag_finished = Signal()

    def __init__(self, spec, value, kind="slider", accent=theme.ACCENT, *, read_only=False,
                 formatter=None, scale=None, parser=int, edit_text=str):
        super().__init__()
        self.spec = spec
        self.kind = kind
        self.formatter = formatter or spec.format
        self.parser = parser
        self.edit_text = edit_text
        self.read_only = read_only
        self.drag = None
        self.wheel = WheelSteps()
        self.label = QLabel(spec.name)
        self.field = QLineEdit()
        self.field.setAccessibleName(f"{spec.name} exact value")
        self.field.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.field.setReadOnly(True)
        self.field.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.field.setFixedHeight(26)
        self.field.setStyleSheet(f"""
            QLineEdit {{padding:1px;border-radius:{theme.RADIUS}px;font-weight:600}}
            QLineEdit:read-only {{background:transparent;border-color:transparent;color:{theme.BRIGHT}}}
            QLineEdit:read-only:hover {{border-color:{theme.HOVER}}}
            QLineEdit:focus:!read-only {{border-color:{theme.FOCUS}}}
            QLineEdit[invalid="true"] {{border-color:{theme.ERROR}}}
        """)
        self.field.setToolTip(f"Double-click or press Enter · {spec.minimum} to {spec.maximum}, step {spec.step}")
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(1)
        center = Qt.AlignmentFlag.AlignCenter
        if kind == "dial":
            self.track = LevelDial(spec.name.lower())
            self.label.setObjectName("caption")
            self.field.setStyleSheet(self.field.styleSheet() + f"QLineEdit {{font-size:{theme.READING_SIZE}px}}")
            grid.setVerticalSpacing(6)
            for row, widget in enumerate((self.label, self.track, self.field)):
                grid.addWidget(widget, row, 0, center)
        elif kind == "knob":
            grid.setVerticalSpacing(0)
            self.track = CompactKnob(spec.name, accent)
            # The bottom 8 px below the 270° arc are unpainted. Use that space
            # for the top of the full-size value editor, including its hit area.
            grid.addWidget(self.label, 0, 0, center)
            grid.setRowMinimumHeight(1, 4)
            grid.setRowMinimumHeight(2, self.track.height() - 8)
            grid.setRowMinimumHeight(3, 8)
            grid.setRowMinimumHeight(4, self.field.height() - 8)
            grid.addWidget(self.track, 2, 0, 2, 1, center)
            grid.addWidget(self.field, 3, 0, 2, 1, center)
            self.field.raise_()
            self.field.setTextMargins(0, 0, 0, 6)
        elif kind == "slider":
            self.track = QSlider(Qt.Orientation.Horizontal)
            self.track.setFixedHeight(24)
            grid.addWidget(self.label, 0, 0)
            grid.addWidget(self.field, 0, 1, Qt.AlignmentFlag.AlignRight)
            grid.addWidget(self.track, 1, 0, 1, 2)
        elif kind == "fader":
            self.track = VerticalFader(accent, scale)
            grid.setVerticalSpacing(theme.INSET)
            grid.addWidget(self.label, 0, 0, center)
            grid.addWidget(self.track, 1, 0, Qt.AlignHCenter)
            grid.setRowStretch(1, 1)
            # Use the full scale width for both single-line display and editing.
            self.field.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            grid.addWidget(self.field, 2, 0)
        else:
            raise ValueError(kind)
        self.track.setRange(spec.minimum, spec.maximum)
        self.track.setSingleStep(spec.step)
        self.track.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.track.setAccessibleName(spec.name)
        self.track.setToolTip("Read-only" if read_only else
                              "Wheel · Shift for fine adjustment · Enter for exact value")
        if read_only:
            self.field.setToolTip("Read-only")
            self.track.setCursor(Qt.ArrowCursor)
        self.setFocusProxy(self.track)
        for child in (self.track, self.field, self.label):
            child.installEventFilter(self)
        FocusCue(self.track)
        self.set_confirmed(value)

    def reconcile(self, confirmed, pending=None):
        """Update continuous controls without interrupting a newer local gesture."""
        if self.spec.accepts(confirmed):
            self.confirmed = confirmed
        if not self.drag and self.field.isReadOnly():
            self._display(self.confirmed if pending is None else pending)
            if not self.spec.accepts(confirmed):
                self.field.setText("—" if confirmed is None else str(confirmed))

    def cancel_local(self):
        self.wheel = WheelSteps()
        self.set_confirmed(self.confirmed)

    def set_confirmed(self, value):
        if not self.spec.accepts(value):
            raise ValueError(value)
        self.confirmed = value
        self.drag = None
        if not self.field.isReadOnly():
            self._finish()
        self._display(value)

    def _display(self, value):
        self.value = value
        with QSignalBlocker(self.track):
            self.track.setValue(value)
        text = self.formatter(value)
        self.track.setAccessibleDescription(text)
        width = max(46, self.field.fontMetrics().horizontalAdvance(text) + 14)
        if self.kind == "fader":
            self.field.setMinimumWidth(width)
        else:
            self.field.setFixedWidth(width)
        if self.field.isReadOnly():
            self.field.setText(text)

    def _change(self, value, *, preview=False):
        value = max(self.spec.minimum, min(self.spec.maximum, value))
        if value != self.value:
            self._display(value)
            (self.previewed if preview else self.requested).emit(value)

    def wheelEvent(self, event):
        if self.isEnabled() and not self.read_only and not self.drag and self.field.isReadOnly():
            self._change(self.value + self.wheel.steps(event) * self.spec.step)
        else:
            event.accept()

    def edit_value(self):
        if self.read_only or not self.isEnabled() or self.drag:
            return
        self.field.setReadOnly(False)
        self.field.setText(self.edit_text(self.value))
        self.field.setFocus()
        self.field.selectAll()

    def _finish(self, apply=False):
        if apply:
            text = self.field.text().strip()
            try:
                value = self.parser(text)
            except ValueError:
                value = None
            if "_" in text or not self.spec.accepts(value):
                self._invalid(True)
                self.field.selectAll()
                return
        self._invalid(False)
        self.field.setReadOnly(True)
        self.field.setText(self.formatter(self.value))
        if apply:
            self._change(value)

    def _invalid(self, invalid):
        self.field.setProperty("invalid", invalid)
        self.field.style().polish(self.field)

    def changeEvent(self, event):
        if event.type() == QEvent.EnabledChange and not self.isEnabled() and hasattr(self, "confirmed"):
            if self.drag:
                self.cancel_local()
            elif not self.field.isReadOnly():
                self._finish()
        super().changeEvent(event)

    def eventFilter(self, obj, event):
        t = event.type()
        if obj is self.field and not self.field.isReadOnly():
            if t == QEvent.FocusOut:
                self._finish()
            elif t == QEvent.KeyPress and event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape):
                self._finish(event.key() != Qt.Key_Escape and self.isEnabled() and not self.read_only)
                if self.field.isReadOnly():
                    self.track.setFocus()
                return True
            return False
        if t == QEvent.Wheel:
            self.wheelEvent(event)
            return True
        if obj is self.field and t == QEvent.MouseButtonDblClick and event.button() == Qt.LeftButton:
            if self.isEnabled() and not self.read_only:
                self.edit_value()
            return True
        if obj is not self.track:
            return False
        if t == QEvent.KeyPress:
            if event.key() in (Qt.Key_Tab, Qt.Key_Backtab):
                return False
            if self.read_only or not self.isEnabled() or self.drag:
                return True
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.edit_value()
            elif event.key() in (Qt.Key_Left, Qt.Key_Down, Qt.Key_Right, Qt.Key_Up):
                direction = 1 if event.key() in (Qt.Key_Right, Qt.Key_Up) else -1
                self._change(self.value + direction * self.spec.step)
            else:
                event.ignore()
            return True
        if t not in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick,
                     QEvent.MouseMove, QEvent.MouseButtonRelease):
            return False
        if self.read_only or not self.isEnabled():
            return True
        point = event.globalPosition()
        axis = point.x() if self.kind == "slider" else -point.y()
        if t in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick) and event.button() == Qt.LeftButton:
            self.track.setFocus(Qt.MouseFocusReason)
            self.drag = (axis, float(self.value), self.value)
        elif t == QEvent.MouseMove and self.drag:
            previous, position, initial = self.drag
            s = self.spec
            length = self.track.width() if self.kind == "slider" else self.track.height()
            if self.kind == "fader":
                travel = self.track.travel
            else:
                travel = 100 if self.kind in ("knob", "dial") else max(1, length - 14)
            speed = (s.maximum - s.minimum) / travel
            position += (axis - previous) * speed / (5 if event.modifiers() & Qt.ShiftModifier else 1)
            position = max(s.minimum, min(s.maximum, position))
            self.drag = (axis, position, initial)
            self._change(s.minimum + round((position - s.minimum) / s.step) * s.step, preview=True)
        elif t == QEvent.MouseButtonRelease and self.drag:
            initial = self.drag[2]
            self.drag = None
            # Drum dials already dispatched their preview samples.
            if initial != self.value and self.kind != "dial":
                self.requested.emit(self.value)
            self.drag_finished.emit()
        return True
