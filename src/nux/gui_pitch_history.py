"""Scrolling tuner pitch history for the tuner dialog."""
from collections import deque
from dataclasses import dataclass
from itertools import groupby
from statistics import median
from time import monotonic

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from . import gui_theme as theme


@dataclass(frozen=True)
class PitchPoint:
    timestamp: float
    pitch: tuple[str, float] | None  # Note (octave when available), and cents


class PitchHistory(QWidget):
    seconds = 20

    def __init__(self, parent=None, *, clock=monotonic):
        super().__init__(parent)
        self.clock = clock
        # Bounded histories with room for bursts between GUI timer ticks.
        self.audio_points = deque(maxlen=256)
        self.native_points = deque(maxlen=1024)
        self.combo = self.native = False
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.advance)
        self.setMinimumSize(350, 364)
        self.setAccessibleName("Pitch in cents over the last 20 seconds")

    @property
    def points(self):
        return self.native_points if self.native else self.audio_points

    def clear(self, *, native=None):
        for stream in (False, True):
            if native is None or stream == native:
                (self.native_points if stream else self.audio_points).clear()
        self.advance()

    def append(self, timestamp, pitch, *, native=False, stale=None):
        points = self.native_points if native else self.audio_points
        point = PitchPoint(timestamp, pitch)
        if points and point == points[-1]:
            return
        if stale and pitch and points and points[-1].pitch and timestamp - points[-1].timestamp >= stale:
            points.append(PitchPoint(timestamp, None))
        points.append(point)
        self.advance()
        if points and not self.timer.isActive():
            self.timer.start()

    def advance(self):
        cutoff = self.clock() - self.seconds
        for points in (self.audio_points, self.native_points):
            while points and points[0].timestamp < cutoff:
                points.popleft()
        if not self.audio_points and not self.native_points:
            self.timer.stop()
        self.update()

    def pitch_segments(self, stream=None):
        if stream is None:
            stream = self.points
        for name, points in groupby(stream, key=lambda p: p.pitch[0] if p.pitch else None):
            if name is not None:
                segment = list(points)
                cents = [point.pitch[1] for point in segment]
                smoothed = cents.copy()
                if not self.combo:
                    for i in range(1, len(segment) - 1):
                        smoothed[i] = median(cents[i - 1:i + 2])
                yield [(point.timestamp, value) for point, value in zip(segment, smoothed)]

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(theme.INSET_BG))
        fm = painter.fontMetrics()
        line = fm.height()
        left = fm.horizontalAdvance("−100") + 14
        right = self.width() - 12
        top = line + 12
        bottom = self.height() - (line + 10 if self.combo else 16)
        now = self.clock()
        grid, text = QColor(theme.BORDER), QColor(theme.PITCH_LABEL)
        pitch_color = QColor(theme.PITCH_TRACE)

        def x_at(age):
            return right - age / self.seconds * (right - left)

        def guide(y, label, color=grid):
            painter.setPen(color)
            painter.drawLine(left, y, right, y)
            painter.setPen(text)
            painter.drawText(left - 7 - fm.horizontalAdvance(label), y + fm.ascent() // 2, label)

        painter.setPen(pitch_color)
        painter.drawText(left, line, "Pitch (cents)")
        if self.combo:
            x = left + fm.horizontalAdvance("Pitch (cents)  ")
            for label, color, style in (("Audio", theme.PITCH_AUDIO, Qt.SolidLine),
                                        ("Native", theme.PITCH_NATIVE, Qt.DashLine)):
                painter.setPen(QPen(QColor(color), 2, style))
                painter.drawLine(x, line * 2 // 3, x + 28, line * 2 // 3)
                painter.drawText(x + 34, line, label)
                x += 48 + fm.horizontalAdvance(label)
        for cents in (50, 25, 0, -25, -50):
            y = round(top + (50 - cents) / 100 * (bottom - top))
            guide(y, f"{cents:+d}" if cents else "0", QColor(theme.PITCH_ZERO) if cents == 0 else grid)
        for age in range(0, self.seconds + 1, 5):
            x = round(x_at(age))
            painter.setPen(grid)
            painter.drawLine(x, top, x, bottom)
            if self.combo:
                label = f"−{age} s" if age else "Now"
                painter.setPen(text)
                painter.drawText(max(left, x - fm.horizontalAdvance(label)), bottom + line, label)

        painter.setClipRect(left, top - 1, right - left + 1, bottom - top + 3)
        if self.combo:
            self.draw_trace(painter, self.audio_points, QPen(QColor(theme.PITCH_AUDIO), 4),
                            x_at, now, top, bottom)
            self.draw_trace(painter, self.native_points, QPen(QColor(theme.PITCH_NATIVE), 2, Qt.DashLine),
                            x_at, now, top, bottom)
        else:
            self.draw_trace(painter, self.points, QPen(pitch_color, 2), x_at, now, top, bottom)

    def draw_trace(self, painter, stream, pen, x_at, now, top, bottom):
        painter.setPen(pen)
        for segment in self.pitch_segments(stream):
            polygon = QPolygonF([QPointF(x_at(now - timestamp), top + (50 - cents) / 100 * (bottom - top))
                                 for timestamp, cents in segment])
            if len(polygon) == 1:
                painter.drawPoint(polygon[0])
            else:
                painter.drawPolyline(polygon)
