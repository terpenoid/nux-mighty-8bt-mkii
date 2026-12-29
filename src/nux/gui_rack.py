"""Rack presentation for the guitar editor."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QToolButton,
    QVBoxLayout, QWidget,
)

from . import gui_theme as theme
from .gui_parameters import Check, FocusCue, Parameter, ParameterControl


def combo(name, items):
    box = QComboBox()
    FocusCue(box)
    box.setAccessibleName(name)
    box.addItems(items)
    box.setSizeAdjustPolicy(QComboBox.AdjustToContents)
    return box


class StripFrame(QFrame):
    def __init__(self, key, title, accent):
        super().__init__(objectName="strip")
        self.key, self.accent = key, accent
        self.layout_box = QVBoxLayout(self)
        self.layout_box.setContentsMargins(6, 10, 6, 10)
        self.layout_box.setSpacing(9)
        self.rule = QFrame()
        self.rule.setFixedHeight(3)
        self.layout_box.addWidget(self.rule)
        header = QHBoxLayout()
        self.toggle = Check(title, accent)
        self.toggle.setAccessibleName(f"{title} enabled")
        self.toggle.setToolTip(f"Enable or bypass {title} · parameters remain editable")
        header.addWidget(self.toggle)
        header.addStretch()
        self.actions = QToolButton()
        FocusCue(self.actions)
        self.actions.setText("⋮")
        self.actions.setFixedSize(30, 30)
        self.actions.setAccessibleName(f"{title} model menu")
        self.actions.setToolTip(f"{title} model actions")
        self.actions.setPopupMode(QToolButton.InstantPopup)
        header.addWidget(self.actions)
        self.layout_box.addLayout(header)
        self.models = combo(title + " model", [])
        self.layout_box.addWidget(self.models)
        self.tint()

    def minimumSizeHint(self):
        size = super().minimumSizeHint()
        size.setWidth(max(135, size.width(), self.models.sizeHint().width() + 14))
        return size

    def tint(self):
        active = self.toggle.isChecked()
        color = self.toggle.accent if active else self.toggle.muted
        self.rule.setStyleSheet(f"background:{color.name()}")
        self.toggle.setAccessibleDescription("Enabled" if active else "Bypassed")


class ParameterGrid(QGridLayout):
    def __init__(self, parent, kind):
        super().__init__(parent)
        self.setContentsMargins(0, 0, 0, 0)
        self.setHorizontalSpacing(4)
        self.setVerticalSpacing(theme.INSET)
        self.setAlignment(Qt.AlignTop)
        self.columns = 2 if kind == "knob" else 1
        self.position = 0
        self.previous = None
        for column in range(self.columns):
            self.setColumnStretch(column, 1)

    def add_control(self, kind, widget, label=None):
        columns = self.columns
        if kind == "numeric":
            self.addWidget(widget, self.position // columns, self.position % columns)
            self.position += 1
        else:
            row = (self.position + columns - 1) // columns
            if columns == 1 and row and kind != self.previous:
                self.setRowMinimumHeight(row, 5)
                row += 1
            if label:
                self.addWidget(label, row, 0, 1, columns)
                row += 1
            alignment = Qt.AlignHCenter if isinstance(widget, Check) else Qt.AlignmentFlag(0)
            self.addWidget(widget, row, 0, 1, columns, alignment)
            self.position = (row + 1) * columns
        self.previous = kind


def grouped(fields):
    order = {"numeric": 0, "enum": 1, "boolean": 2}
    return sorted(fields.items(), key=lambda item: order[item[1].get("type", "numeric")])


def patch_column(metadata, value, **options):
    patch = QFrame(objectName="strip")
    column = QVBoxLayout(patch)
    column.setContentsMargins(6, 10, 6, 10)
    rule = QFrame()
    rule.setFixedHeight(3)
    rule.setStyleSheet(f"background:{theme.PRIMARY}")
    column.addWidget(rule)
    ticks = [f"{db:+d} dB".replace("-", "−") if db else "0" for raw, db in reversed(metadata["calibration"])]
    fader = ParameterControl(Parameter("Patch Level", *metadata["input_range"]),
                             value, "fader", theme.PRIMARY, scale=ticks, **options)
    fader.label.setText("PATCH\nLEVEL")
    fader.label.setAlignment(Qt.AlignCenter)
    fader.label.setObjectName("patchTitle")
    column.addWidget(fader)
    patch.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
    return patch, fader
