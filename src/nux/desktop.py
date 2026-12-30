"""Qt mixer view for one confirmed device session."""
import sys

from PySide6.QtCore import QByteArray, QEvent, QPointF, QSettings, QSize, Qt, Signal, QTimer, Slot
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFrame, QGridLayout, QHBoxLayout,
    QInputDialog, QLabel, QMainWindow, QMenu, QPushButton, QScrollArea,
    QSizePolicy, QRadioButton, QVBoxLayout, QWidget,
)

from . import identity
from .blocks import catalog, definitions, parameters
from . import gui_theme as theme
from .gui_theme import STRIPS, STYLE
from .gui_parameters import ParameterControl, Parameter, Check
from .gui_geometry import WindowFit
from .gui_rack import StripFrame, ParameterGrid, combo, grouped, patch_column
from .preset_preview import patch_level_raw, patch_level_text
from .gui_presets import PresetManager, confirm_activation
from .gui_save_settings import edit_backup_policy
from .gui_save import ActivePresetSaveController
from .gui_session import CAPABILITIES, Session
from . import gui_connection
from .gui_drum import DrumWindow
from .tempo_trainer import TempoCooldown
from .gui_audio_tuner import Tuner
from .gui_policy import ACTIONS, PolicyEditor
from .models import LiveState, READABLE

_rack_sizes = {}

SCALARS = {
    block: {p["name"]: p["core"] for key, p in definitions()["parameter_definitions"].items()
            if key.startswith(block + ".") and p["core"]}
    for block in catalog()
}

class BlockEditorWidget(StripFrame):
    edit = Signal(str, str, object)

    def __init__(self, key, title, accent, kind="slider"):
        super().__init__(key, title, accent)
        self.kind = kind
        self.state = None
        # Reserve the parameter area even before the first confirmed snapshot.
        self.body = QWidget()
        self.layout_box.addWidget(self.body, 1)
        self.controls = {}
        self.numeric = {}
        self.toggle.clicked.connect(self.toggle_block)
        self.menu = QMenu(self.actions)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        for action, label in ACTIONS.items():
            item = self.menu.addAction(label)
            item.triggered.connect(lambda checked=False, cmd=action: self.edit.emit(cmd, key, None))
            self.addAction(item)
        self.actions.setMenu(self.menu)
        self.models.activated.connect(lambda _: self.edit.emit("select", key, self.models.currentText()))

    def toggle_block(self):
        if self.state:
            self.toggle.setChecked(self.state.enabled)
            self.edit.emit("disable" if self.state.enabled else "enable", self.key, None)

    def build(self, block):
        self.layout_box.removeWidget(self.body)
        self.body.setEnabled(False)
        self.body.hide()
        self.body.deleteLater()
        self.body = QWidget()
        self.layout_box.addWidget(self.body, 1)
        grid = ParameterGrid(self.body, self.kind)
        self.controls.clear()
        self.numeric.clear()
        self.models.clear()
        for model in catalog()[self.key]["models"]:
            if not model["name"]:
                continue
            self.models.addItem(model["name"])
            item = self.models.model().item(self.models.count() - 1)
            if model["client_selection"] == "UNVERIFIED":
                item.setEnabled(False)
                item.setToolTip("Read-only")
        current = block.model_name or f"Unknown ID {block.model_id}"
        if self.models.findText(current) < 0:
            current = f"{current} · {block.name_status.lower()}"
            self.models.addItem(current)
            self.models.model().item(self.models.count()-1).setEnabled(False)
        self.known_selection = current
        self.models.setCurrentText(current)
        self.models.setEnabled(self.key != "gate" and self.models.count()>1)
        aliases = SCALARS.get(self.key, {})
        fields = block.parameters or {name: {} for name in aliases}
        for name, meta in grouped(fields):
            core = meta.get("core", aliases.get(name))
            kind = meta.get("type", "numeric")
            title = core.capitalize() if core and not meta else name
            if core and kind == "numeric":
                spec = Parameter(title, *(meta.get("input_range") or READABLE[core].input_range))
                control = ParameterControl(spec, spec.minimum, self.kind, self.accent)
                self.numeric[name] = control
                control.requested.connect(lambda n, k=core: self.edit.emit("scalar", k, n))
                widget, out = control.track, control.field
                grid.add_control(kind, control)
            else:
                out = QLabel()
                if kind == "boolean":
                    widget = Check(name)
                    widget.clicked.connect(lambda checked, k=core: self.edit.emit("scalar", k, int(checked)))
                    grid.add_control(kind, widget)
                elif kind == "enum":
                    widget = combo(name, [])
                    for raw, text in meta["choices"].items():
                        widget.addItem(text, int(raw))
                    widget.activated.connect(lambda i, w=widget, k=core: self.edit.emit("scalar", k, w.itemData(i)))
                    grid.add_control(kind, widget, QLabel(name))
                else:
                    widget = None
                    out.setToolTip(f"Read-only raw value · {meta['status']}")
                    grid.add_control("raw", out, QLabel(title))
            if widget:
                widget.setEnabled(bool(core))
                widget.setAccessibleName(f"{self.key} {name}")
                if meta.get("status") == "SHARED_SCHEMA":
                    widget.setToolTip("Shared schema · tested on " + meta["tested_model"])
            self.controls[name] = (core, widget, out)
        self.controls = {name: self.controls[name] for name in fields}
        if not self.controls:
            grid.addWidget(QLabel("Parameters unavailable", objectName="meta", wordWrap=True), 0, 0)

    def display(self, state, *, rebuild=False, requested=None):
        block = state.blocks[self.key]
        if rebuild or self.state is None or self.state.model_id != block.model_id:
            self.build(block)
        self.state = block
        self.toggle.setChecked(block.enabled)
        self.tint()
        self.toggle.setAccessibleName(f"{self.key}: {'disable' if block.enabled else 'enable'}")
        self.models.setCurrentText(self.known_selection)
        for name, (core, widget, out) in self.controls.items():
            n = block.parameters[name]["raw"] if name in block.parameters else state.parameters[core]
            if name in self.numeric:
                show_numeric(self.numeric[name], n, requested.get(core) if requested else None)
            elif isinstance(widget, QCheckBox):
                widget.setTristate(n not in (0, 1))
                widget.setCheckState(Qt.PartiallyChecked if n not in (0, 1) else
                                     Qt.Checked if n else Qt.Unchecked)
                widget.setText(name if n in (0, 1) else f"{name} · raw {n}")
                widget.setToolTip(f"Raw {n}")
            elif isinstance(widget, QComboBox):
                index = widget.findData(n)
                if index < 0:
                    widget.setPlaceholderText(f"Unknown · raw {n}")
                widget.setCurrentIndex(index)
                widget.setToolTip(f"Raw {n}")
            else:
                suffix = " candidate" if block.parameters[name]["status"] == "HYPOTHESIS" else ""
                out.setText(f"{n} raw{suffix}")
        self.models.setToolTip(f"{self.known_selection} · Model ID {block.model_id} · {block.name_status.lower()}")


def show_numeric(control, raw, pending=None):
    if not control.spec.accepts(raw):
        control.cancel_local()
        control.setEnabled(False)
        control.field.setText(f"raw {raw}")
    elif pending is not None:
        control.reconcile(raw, pending)
    elif control.confirmed != raw or not control.isEnabledTo(control.parentWidget()) or (
            not control.drag and control.field.isReadOnly()):
        control.setEnabled(True)
        control.set_confirmed(raw)


class PresetButton(QPushButton):
    """A click requests a preset. Only a confirmed snapshot checks the button."""

    def __init__(self, index):
        super().__init__(str(index + 1))
        self.setAccessibleName(f"Preset {index + 1}")
        self.setCheckable(True)
        self.setFixedSize(theme.PRESET_SIZE, theme.PRESET_SIZE)
        self.accent = QColor(theme.PRESET_COLORS[index])

    def nextCheckState(self):
        # QPushButton still emits clicked, without optimistically toggling.
        pass

    def paintEvent(self, event):
        active = self.isChecked()
        enabled = self.isEnabled() or self.property("monitor")
        center = QPointF(self.width() / 2, self.height() / 2)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.hasFocus() and enabled:
            painter.setPen(QPen(QColor(theme.FOCUS), 2))
            painter.drawEllipse(center, center.x() - 1, center.y() - 1)

        if not enabled:
            rim = QColor(theme.DISABLED if active else theme.CONTROL_BORDER)
            fill = QColor(theme.DISABLED if active else theme.DISABLED_BG)
        elif active:
            rim = self.accent.lighter(120)
            fill = self.accent
            if self.isDown():
                rim = QColor(theme.BRIGHT)
            elif self.underMouse():
                fill = fill.lighter(112)
        else:
            rim = self.accent
            fill = QColor(theme.CONTROL if self.underMouse() else theme.INSET_BG)
            if self.isDown():
                fill = QColor(theme.PRESSED)

        width = 3 if active else 1.5
        radius = center.x() - 2 - width / 2
        painter.setPen(QPen(rim, width))
        painter.setBrush(fill)
        painter.drawEllipse(center, radius, radius)
        font = self.font()
        font.setPixelSize(theme.ACTION_SIZE if active else theme.BODY_SIZE)
        font.setBold(active)
        painter.setFont(font)
        painter.setPen(QColor(theme.PRESET_INK if active else theme.BRIGHT if enabled else theme.DISABLED))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())


class ConnectionButton(QPushButton):
    """Allow explicit Return activation without making this a default button."""

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.hasFocus():
            if not event.isAutoRepeat():
                self.click()
            event.accept()
            return
        super().keyPressEvent(event)


class Window(QMainWindow):
    def __init__(self, demo=False, session_type=Session, settings=None):
        super().__init__()
        self.setWindowTitle("Mighty Controller")
        self.setStyleSheet(STYLE)
        self.settings = settings if settings is not None else QSettings("NUX Controller", "Mighty 8BT MKII")
        self.demo, self.session_type = demo, session_type
        self.scan = None
        self.worker = self.confirmed = None
        self.modified = None
        self.confirmed_worker = None
        self.serial = 0
        self.requested_values = {}
        self.pending = False
        self.uncertain = False
        self.editor_menu = self.menuBar().addMenu("Editor")
        self.policy = PolicyEditor(self)
        self.kind = "knob" if self.settings.value("appearance/controls") == "knob" else "slider"
        self.appearance_action = self.editor_menu.addAction("Appearance Settings…", self.appearance)
        self.save_settings_action = self.editor_menu.addAction(
            "Preset Save Settings…", lambda: edit_backup_policy(self))
        self.connection_settings_action = self.editor_menu.addAction(
            "Connection Settings…", self.connection_settings)
        self.port_name = ""
        self._parameter_editing = False
        self.disconnect_requested = False
        # Startup can wait without an identity. Recovery binds both endpoints.
        self.startup_wait = False
        self.recovery_ports = None
        self.initial_retry_used = False
        self.retry_delay = 1
        self.retry = QTimer(self)
        self.retry.setSingleShot(True)
        self.retry.timeout.connect(self._retry_connection)
        self.manager = None
        self.manager_action = self.menuBar().addAction("Preset Manager…", self.open_manager)
        self.drum = None
        self.tempo_cooldown = TempoCooldown()
        self.drum_action = self.menuBar().addAction("Drum Machine", self.open_drum)
        self.tuner = None
        self.close_after_tuner = False
        self.disconnect_after_tuner = False
        self.tuner_action = self.menuBar().addAction("Tuner…", self.open_tuner)
        root = QWidget(objectName="root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(16,14,16,14)
        layout.setSpacing(theme.SECTION_GAP)
        header = QWidget(root, objectName="root")
        rows = QVBoxLayout(header)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(theme.SECTION_GAP)
        toolbar = QHBoxLayout()
        toolbar.addWidget(QLabel("Mighty Controller",objectName="title"))
        toolbar.addWidget(QLabel("DEMO MODE" if demo else "NUX  ·  Mighty 8BT MKII",objectName="device"))
        toolbar.addStretch()
        self.status = QLabel("Disconnected")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        toolbar.addWidget(self.status)
        self.connect_btn = ConnectionButton("Connect")
        self.connect_btn.setAutoDefault(False)
        self.connect_btn.setDefault(False)
        self.connect_btn.clicked.connect(self.connection_click)
        self.cancel_retry = ConnectionButton("Cancel reconnect")
        self.cancel_retry.clicked.connect(self._stop_recovery)
        self.cancel_retry.hide()
        toolbar.addWidget(self.cancel_retry)
        toolbar.addWidget(self.connect_btn)
        rows.addLayout(toolbar)
        presets = QHBoxLayout()
        presets.setSpacing(4)
        presets.addWidget(QLabel("Preset"))
        presets.addSpacing(4)
        self.slots = []
        for i in range(7):
            button = PresetButton(i)
            button.clicked.connect(lambda _, n=i: self.send("preset", "", n))
            self.slots.append(button)
            presets.addWidget(button)
        presets.addSpacing(4)
        self.patch_meta = parameters(definitions()["patch"])["patch.level"]
        presets.addStretch()
        self.modifications = QLabel("",objectName="unsaved")
        self.modifications.setToolTip("Live controls differ from stored")
        presets.addWidget(self.modifications)
        self.saver = ActivePresetSaveController(self)
        presets.addWidget(self.saver.save)
        rows.addLayout(presets)
        # Reserve the numbered label even while the active slot is unknown.
        self.saver.save.ensurePolished()
        self.saver.save.setMinimumWidth(self.saver.save.sizeHint().width())
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        rack = QWidget(objectName="rack")
        grid = QGridLayout(rack)
        grid.setContentsMargins(0,0,0,0)
        grid.setSpacing(7)
        self.strips = {}
        for i,(key,title,color) in enumerate(STRIPS):
            strip = BlockEditorWidget(key, title, color, self.kind)
            strip.edit.connect(self.send)
            self.strips[key] = strip
            grid.addWidget(strip,0,i)
            grid.setColumnStretch(i,1)
        self.column, self.fader = patch_column(
            self.patch_meta, 50, formatter=patch_level_text, parser=patch_level_raw,
            edit_text=lambda raw: patch_level_text(raw).removesuffix(" dB"))
        self.patch = self.fader.track
        self.fader.field.setToolTip("Enter −12 to +12 dB · nearest 0.24 dB step")
        self.fader.field.setText("—")
        self.fader.requested.connect(lambda n: self.send("scalar", self.patch_meta["write_key"], n))
        grid.addWidget(self.column, 0, 7)
        scroll.setWidget(rack)
        self.rack_scroll = scroll
        layout.addWidget(scroll, 1)
        # Keep connection and preset actions reachable even below the toolbar width.
        bar = self.header_scroll = QScrollArea(root)
        bar.setFrameShape(QFrame.NoFrame)
        bar.setWidgetResizable(True)
        bar.setWidget(header)
        bar.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.insertWidget(0, bar)
        header.ensurePolished()

        def fit_header(low, high):
            extra = bar.horizontalScrollBar().sizeHint().height() if high > low else 0
            bar.setFixedHeight(header.sizeHint().height() + extra)

        fit_header(0, 0)
        bar.horizontalScrollBar().rangeChanged.connect(fit_header)
        self.context_hint = ""
        self.hint = QLabel()
        self.hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.statusBar().addWidget(self.hint, 1)
        for i, button in enumerate(self.slots):
            self.watch_hint(button, f"Switch to preset {i + 1}")
        for strip in self.strips.values():
            self.watch_hint(strip.toggle, "Click to enable or bypass the effect")
        self.watch_numeric(self.fader)
        self.select_transport()
        self.arm(False)
        saved = self.settings.value("window/geometry")
        restored = isinstance(saved, QByteArray) and self.restoreGeometry(saved)
        self.window_fit = WindowFit(self, self.size_for_rack)
        if not restored:
            self.resize(self.size_for_rack())
        self.status.setFocus()
        self.startup = QTimer(self)
        self.startup.setSingleShot(True)
        self.startup.timeout.connect(self._start_on_launch)
        if demo or (not self.saver.notice() and gui_connection.enabled(self.settings, "auto_connect")):
            self.startup.start(0)

    def select_transport(self):
        self.kind_selected = "demo" if self.demo else gui_connection.selected(self.settings)
        if not self.demo:
            self.policy.use_profile(gui_connection.profile_id(self.settings))
        self.capabilities = CAPABILITIES[self.kind_selected]
        self.drum_action.setEnabled("drum" in self.capabilities)
        self.tuner_action.setEnabled("tuner" in self.capabilities and self.kind_selected != "bluetooth")
        label = {"usb": "USB", "bluetooth": "Bluetooth", "demo": "Demo", "invalid": "Check settings"}
        self.status.setText("Disconnected · " + label[self.kind_selected])
        if self.confirmed:
            self.render_controls(rebuild=True)
            self.sync_editor()

    def connection_settings(self):
        if self.scan or self.policy.closing:
            return
        gui_connection.ConnectionSettings(self).open()

    @Slot(str)
    def connection_progress(self, state):
        if self.worker is not self.sender() or self.worker.stop.is_set():
            return
        connecting = gui_connection.connecting(self.settings)
        label = {"DISCOVERING": connecting,
                 "CONNECT_PENDING": connecting,
                 "RESOLVING": "Resolving Bluetooth services…",
                 "WAIT_MIDI": "Waiting for Bluetooth MIDI…",
                 "READING": "Reading amplifier state…"}
        if state in label:
            self.status.setText(label[state])

    def changeEvent(self, event):
        super().changeEvent(event)
        if (event.type() == QEvent.Type.ActivationChange and not self.isActiveWindow()
                and self.focusWidget() in (self.connect_btn, self.cancel_retry)):
            self.status.setFocus()

    def size_for_rack(self):
        """Measure each distinct schema with both sets of production controls."""
        self.ensurePolished()
        scroll = self.rack_scroll
        rack = scroll.widget()
        # Geometry depends on the catalogue and theme, never on live snapshots.
        metrics_key = (self.font().key(), self.logicalDpiX(), self.logicalDpiY(),
                       QApplication.style().name(), self.styleSheet())
        if metrics_key not in _rack_sizes:
            _rack_sizes[metrics_key] = self.measure_rack(rack)
        margins = self.centralWidget().layout().contentsMargins()
        chrome = self.sizeHint().height() - scroll.sizeHint().height()
        chrome -= self.header_scroll.height() - self.header_scroll.widget().sizeHint().height()
        return _rack_sizes[metrics_key] + QSize(margins.left() + margins.right(), chrome)

    def measure_rack(self, rack):
        grid = rack.layout()
        height = self.column.minimumSizeHint().height()
        width = self.column.minimumSizeHint().width()
        for key, title, color in STRIPS:
            probe = BlockEditorWidget(key, title, color)
            probe.setParent(rack)
            probe.hide()
            widest = 0
            schemas = set()
            for model in catalog()[key]["models"]:
                if not model["name"] or model["schema"] in schemas:
                    continue
                schemas.add(model["schema"])
                payload = bytearray(128)
                payload[catalog()[key]["offset"]] = model["id_candidate"]
                # Include inherited discrete values whose raw labels are wider than named choices.
                for field in parameters(model).values():
                    payload[field["offset"]] = field["input_range"][1] if field["type"] == "numeric" else 127
                state = LiveState(0, bytes(payload))
                for kind in ("slider", "knob"):
                    probe.kind = kind
                    probe.display(state, rebuild=True)
                    probe.ensurePolished()
                    hint = probe.minimumSizeHint()
                    height = max(height, hint.height())
                    widest = max(widest, hint.width())
            width += widest
            probe.deleteLater()
        width += len(STRIPS) * grid.horizontalSpacing()
        return QSize(width, height)

    def showEvent(self, event):
        super().showEvent(event)
        self.window_fit.shown()

    def appearance(self):
        dialog = QDialog(self, windowTitle="Appearance Settings")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Parameter controls"))
        sliders = QRadioButton("Sliders")
        knobs = QRadioButton("Knobs")
        (knobs if self.kind == "knob" else sliders).setChecked(True)
        layout.addWidget(sliders)
        layout.addWidget(knobs)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec():
            self.set_controls("knob" if knobs.isChecked() else "slider")
        dialog.deleteLater()

    def set_controls(self, kind):
        if kind == self.kind or kind not in ("slider", "knob"):
            return
        self.settings.setValue("appearance/controls", kind)
        self.kind = kind
        for strip in self.strips.values():
            strip.kind = kind
        if self.confirmed:
            self.render_controls(rebuild=True)
            self.sync_editor()

    def render_controls(self, rebuild=False):
        for strip in self.strips.values():
            previous = strip.body
            strip.display(self.confirmed, rebuild=rebuild, requested=self.requested_values)
            if previous is not strip.body:
                for control in strip.numeric.values():
                    self.watch_numeric(control)

    def clear_requested(self):
        if self.requested_values:
            self.requested_values.clear()
            self.render_controls()
            show_numeric(self.fader, self.confirmed.payload[self.patch_meta["offset"]])

    def watch_numeric(self, control):
        self.watch_hint(control.track, "Wheel or drag to adjust · Shift for fine control")
        self.watch_hint(control.field, "Double-click value to edit · Esc to cancel")

    def watch_hint(self, widget, text):
        widget.setProperty("hint", text)
        widget.installEventFilter(self)

    def eventFilter(self, widget, event):
        if (event.type() == QEvent.KeyPress and event.key() == Qt.Key_F2 and not event.modifiers()
                and self.kind_selected == "bluetooth" and self._armed and not self.pending):
            control = widget.parentWidget()
            if isinstance(control, ParameterControl) and widget is control.track:
                control.edit_value()
                return True
        if event.type() in (QEvent.Enter, QEvent.FocusIn, QEvent.Leave, QEvent.FocusOut, QEvent.Hide):
            hint = widget.property("hint")
            if hint and hasattr(self, "hint"):
                self.context_hint = hint if event.type() in (QEvent.Enter, QEvent.FocusIn) else ""
                self.update_hint()
        return super().eventFilter(widget, event)

    def update_hint(self):
        ready = self.confirmed_context() and self._armed and not self.saver.status.text()
        if ready and "edit" not in self.capabilities:
            self.hint.setText("Focus a numeric control and press F2 to edit" if self._parameter_editing
                              else "Select a preset")
            return
        self.hint.setText((self.context_hint or "Select a preset or adjust a parameter") if ready else "")

    def open_drum(self):
        if "drum" not in self.capabilities:
            return
        if self.drum is None:
            self.drum = DrumWindow(self)
            self.drum.finished.connect(self._drum_closed)
            self.drum.show()
            self.drum.attach(self.worker)
        else:
            if self.drum.isMinimized():
                self.drum.showNormal()
            self.drum.raise_()
            self.drum.activateWindow()

    def _drum_closed(self):
        self.drum = None

    def open_tuner(self):
        if "tuner" not in self.capabilities:
            return
        if self.tuner is None:
            session = self.worker
            if session and (not session.session_id or session.stop.is_set()):
                session = None
            if self.kind_selected == "bluetooth" and (not session or not self.confirmed_context()):
                return
            options = {"discover": lambda: []} if self.demo else {}
            self.tuner = Tuner(self, session, **options)
            if self.kind_selected == "bluetooth":
                self.tuner.setWindowModality(Qt.WindowModal)
            self.tuner.finished.connect(self._tuner_closed)
            self.tuner.show()
        else:
            self.tuner.raise_()
            self.tuner.activateWindow()

    def _tuner_closed(self):
        if self.tuner.diagnostics.on_sent and not self.demo:
            self.statusBar().showMessage("Tuner state unknown · check amp sound and mute")
        self.tuner = None
        if self.disconnect_after_tuner:
            self.disconnect_after_tuner = False
            if self.worker:
                self.connection_click()
        if self.close_after_tuner:
            QTimer.singleShot(0, self.close)

    def confirmed_context(self):
        worker = self.worker
        if (worker and worker is self.confirmed_worker and self.confirmed is not None
                and not worker.stop.is_set() and worker.session_id and not self.uncertain
                and self.serial == worker.pc_serial):
            return worker.session_id, self.serial, self.confirmed.index
        return None

    @property
    def manager_busy(self):
        return self.manager is not None and self.manager.busy

    def open_manager(self):
        if self.manager is not None:
            if self.manager.isMinimized():
                self.manager.showNormal()
            self.manager.raise_()
            self.manager.activateWindow()
        elif not self.saver.busy:
            self.manager = PresetManager(self)
            self.manager.finished.connect(self._manager_closed)
            self.manager.show()
            self.manager.start_initial_read()

    def _manager_closed(self):
        self.manager = None
        self.sync_editor()

    def arm(self, active):
        self._armed = active
        if self.manager:
            self.manager.context_updated()
        self.sync_editor()

    @Slot()
    def sync_editor(self):
        self.saver.update_action()
        active = (self._armed and not self.saver.busy and not self.manager_busy
                  and self.worker is not None and not self.worker.command_busy)
        context = self.confirmed_context()
        bluetooth = self.kind_selected == "bluetooth"
        # A plan Future may finish before Qt delivers the matching snapshot.
        if bluetooth and active:
            active = self.worker.bluetooth_context(self.confirmed)
        for index, button in enumerate(self.slots):
            button.setChecked(context is not None and index == context[2])
            button.setEnabled(active and context is not None and "preset" in self.capabilities)
            button.setProperty("monitor", context is not None and "preset" not in self.capabilities)
        for widget in (*self.strips.values(), self.column):
            widget.setEnabled(active and context is not None)
        monitor = "edit" not in self.capabilities
        scalars = self.worker.bluetooth_scalars(self.confirmed) if bluetooth and context else {}
        self._parameter_editing = bool(scalars)
        if bluetooth and self.port_name and context:
            mode = "Parameter editing" if scalars else "Preset selection"
            self.status.setText(f"Connected · Bluetooth · {mode}")
        self.fader.read_only = monitor and self.patch_meta["write_key"] not in scalars
        for strip in self.strips.values():
            known = not bluetooth or bool(context and strip.state and strip.state.model_name)
            models = known and {"model", "plan"} <= self.capabilities
            strip.toggle.setEnabled(known and "block" in self.capabilities)
            strip.actions.setEnabled(models)
            strip.models.setEnabled(models and strip.key != "gate" and strip.models.count() > 1)
            for item in strip.menu.actions():
                item.setEnabled(models)
            for name, (key, widget, _) in strip.controls.items():
                writable = bool(key) and (not monitor or key in scalars)
                if name in strip.numeric:
                    strip.numeric[name].read_only = not writable
                elif widget:
                    widget.setEnabled(writable)
        self.update_hint()

    def _start_on_launch(self):
        if self.saver.notice():
            return
        self.startup_wait = not self.demo and gui_connection.enabled(self.settings, "auto_reconnect")
        self._start_connection()

    @property
    def retry_authorized(self):
        return self.startup_wait or self.recovery_ports is not None

    def _hide_cancel_retry(self):
        # Hiding a focused button otherwise moves focus to Connect/Disconnect.
        if self.focusWidget() is self.cancel_retry:
            self.status.setFocus()
        self.cancel_retry.hide()

    def _stop_recovery(self):
        if not self.retry_authorized:
            return
        self.retry.stop()
        self.startup_wait = False
        self.recovery_ports = None
        self._hide_cancel_retry()
        if self.worker:
            self.disconnect_requested = True
            self.worker.stop.set()
            self.connect_btn.setEnabled(False)
        self.status.setText("Reconnect stopped · stale" if self.confirmed else "Connection stopped")

    def _wait_for_device(self):
        self.status.setText("Waiting for amplifier…" if self.startup_wait else "Waiting for amplifier… · stale")
        self.cancel_retry.setText("Cancel waiting" if self.startup_wait else "Cancel reconnect")
        self.cancel_retry.show()
        self.retry.start(self.retry_delay * 1000)
        self.retry_delay = min(10, self.retry_delay * 2)

    def _retry_connection(self):
        if not self.retry_authorized or self.worker or self.policy.closing or self.close_after_tuner:
            return
        self.retry.stop()
        self._start_connection()

    def connection_click(self):
        self.startup.stop()
        self.initial_retry_used = False
        if self.saver.submitted or (self.saver.busy and not self.worker):
            return
        self.saver.cancel_before_submission()
        self.status.setFocus()
        if self.retry_authorized:
            self._stop_recovery()
            if self.worker:
                return
        if self.worker:
            if self.tuner and not self.demo and self.tuner.diagnostics.worker is self.worker:
                self.disconnect_after_tuner = True
                self.tuner.reject()
                return
            self.disconnect_requested = True
            if self.drum:
                self.drum.attach(None)
            self.worker.stop.set()
            self.arm(False)
            self.connect_btn.setEnabled(False)
            self.status.setText("Disconnecting")
            return
        self._start_connection()

    def _start_connection(self):
        if self.scan or self.worker is not None or self.policy.closing or self.close_after_tuner:
            return
        self.disconnect_requested = False
        self.port_name = ""
        self.statusBar().clearMessage()
        if self.kind_selected == "invalid":
            self._stop_recovery()
            self.status.setText("Check Connection Settings")
            return
        if self.kind_selected == "bluetooth":
            address = gui_connection.target(self.settings)
            if not address:
                self._stop_recovery()
                self.status.setText("Select Bluetooth device in Connection Settings")
                return
            worker = self.session_type(False, kind="bluetooth", target=address,
                                       profile_id=self.policy.profile_id)
            worker.progress.connect(self.connection_progress)
        else:
            worker = self.session_type(self.demo)
        if self.recovery_ports is not None:
            worker.expected_ports = self.recovery_ports
        self.worker = worker
        self.uncertain = False
        self.pending = False
        worker.updated.connect(self.display)
        worker.comparison_invalidated.connect(self._invalidate_comparison)
        worker.command_finished.connect(self.sync_editor)
        worker.preset_invalidated.connect(self._preset_invalidated)
        worker.notice.connect(self.connected)
        worker.completed.connect(self.done)
        worker.choose.connect(self.choose_ports)
        worker.failed.connect(self.failure)
        worker.finished.connect(self.ended)
        self._hide_cancel_retry()
        self.status.setText("Reconnecting… · stale" if self.recovery_ports else "Connecting")
        self.connect_btn.setText("Disconnect")
        if self.kind_selected == "bluetooth":
            self.status.setText("Reconnecting via Bluetooth…" if self.recovery_ports else gui_connection.connecting(self.settings))
            self.connect_btn.setText("Cancel")
        worker.start()

    @Slot(object, object)
    def choose_ports(self, inputs, outputs):
        worker = self.worker
        if not worker or worker.stop.is_set():
            return
        # Explicit selection ends automatic startup, even if the user cancels.
        self.startup_wait = False
        for label, names in (("input",inputs),("output",outputs)):
            name,ok = QInputDialog.getItem(self,"Select NUX port",label,names,0,False)
            if self.worker is not worker or worker.stop.is_set():
                return
            if not ok:
                self.disconnect_requested = True
                worker.stop.set()
                self.statusBar().showMessage("Connection cancelled")
                return
            if label == "input":
                incoming = name
        worker.selection.put((incoming,name))

    @Slot(str)
    def connected(self, name):
        if self.worker and not self.worker.stop.is_set():
            if self.drum:
                self.drum.attach(self.worker)
            self.connect_btn.setText("Disconnect")
            self.port_name = name
            if self.kind_selected == "bluetooth":
                self.tuner_action.setEnabled("tuner" in self.capabilities)
                name = "Bluetooth"
            elif not self.demo:
                name = "USB · " + name
            self.status.setText(f"Connected · {name}")
            if not self.retry_authorized and self.focusWidget() is self.connect_btn:
                self.status.setFocus()
            recovered = self.recovery_ports is not None
            self.startup_wait = False
            self.recovery_ports = None
            self.retry_delay = 1
            self.initial_retry_used = False
            self.arm(True)
            if (recovered and self.manager and not self.manager.document and not self.manager.busy
                    and not self.saver.busy and not self.saver.needs_read):
                self.manager.start_initial_read()

    @Slot()
    def _preset_invalidated(self):
        self.clear_requested()
        self.sync_editor()
        if self.manager:
            self.manager.context_updated()

    @Slot()
    def _invalidate_comparison(self):
        self.modified = None
        self.saver.update_action()

    @Slot(object, bool, int)
    def display(self,state,modified,serial):
        if (not self.worker or self.worker.stop.is_set() or self.policy.closing
                or (self.sender() and self.sender() is not self.worker) or serial != self.worker.pc_serial):
            return
        if self.uncertain:
            self.uncertain = False
            self.status.setText(f"Connected · {self.port_name}")
            self.arm(not self.pending)
        context_changed = (self.confirmed_worker is not self.worker or self.confirmed is None
                           or self.confirmed.index != state.index or self.serial != serial)
        if context_changed or state != self.confirmed:
            self.requested_values.clear()
        if context_changed:
            self.fader.cancel_local()
            for strip in self.strips.values():
                for control in strip.numeric.values():
                    control.cancel_local()
        show_numeric(self.fader, state.payload[self.patch_meta["offset"]],
                     self.requested_values.get(self.patch_meta["write_key"]))
        self.confirmed_worker = self.worker
        self.confirmed, self.serial = state,serial
        self.render_controls()
        self.modified = modified
        self.sync_editor()
        if self.manager:
            self.manager.context_updated()

    def confirm_reload(self, index):
        context, live = self.confirmed_context(), self.confirmed
        revision = self.worker.midi_revision
        if not confirm_activation(self, index, self.modified):
            self.statusBar().showMessage("Activation cancelled")
            return False
        if (self.confirmed_context() != context or self.confirmed != live
                or self.worker.midi_revision != revision or self.worker.command_busy
                or self.pending or self.manager_busy):
            self.statusBar().showMessage("Activation cancelled · LIVE changed")
            return False
        return True

    @Slot(str, str, object)
    def send(self, action, key, value, *, activation_confirmed=False):
        if (self.saver.busy or self.manager_busy
                or self.pending or not self.confirmed_context()
                or self.worker.command_busy):
            return
        if self.kind_selected == "bluetooth":
            if not self.worker.bluetooth_context(self.confirmed):
                return
            if action == "scalar":
                if "scalar" not in self.capabilities or not self.worker.can_write_scalar(self.confirmed, key):
                    return
            elif action == "preset":
                if "preset" not in self.capabilities or key or type(value) is not int or not 0 <= value <= 6:
                    return
                if (not activation_confirmed and (self.modified is not False or value == self.confirmed.index)
                        and not self.confirm_reload(value)):
                    return
            elif key not in self.strips or not self.confirmed.blocks[key].model_name:
                return
            elif action in ("enable", "disable"):
                if "block" not in self.capabilities or value is not None:
                    return
            elif (action != "select" and action not in ACTIONS) or not {"model", "plan"} <= self.capabilities:
                return
        elif "edit" not in self.capabilities:
            return
        if action == "select" or action in ACTIONS:
            self.policy.start(action, key, value)
            return
        block = key
        if action == "scalar":
            block = key.split(".", 1)[0] if "." in key else next(
                b for b, params in SCALARS.items() if key in params.values())
            if block == "patch":
                current = self.confirmed.payload[self.patch_meta["offset"]]
            else:
                current = next((p["raw"] for p in self.confirmed.blocks[block].parameters.values()
                                if p.get("core") == key), self.confirmed.parameters.get(key))
            if current == value:
                return
            self.requested_values[key] = value
        self.pending = True
        self.arm(False)
        self.render_controls()
        show_numeric(self.fader, self.confirmed.payload[self.patch_meta["offset"]],
                     self.requested_values.get(self.patch_meta["write_key"]))
        if block == "patch":
            block = None
        self.statusBar().showMessage("Waiting for readback…")
        self.worker.commands.put_nowait((action,key,value,self.confirmed,block,self.serial))

    @Slot(str)
    def done(self, text):
        if self.worker and not self.worker.stop.is_set():
            self.clear_requested()
            self.pending = False
            self.arm(True)
            self.statusBar().showMessage(text, 4500 if text.endswith(" · confirmed") else 0)

    @Slot(str)
    def failure(self, error):
        if "ownership" in error.lower() or "cleanup" in error.lower():
            self.statusBar().showMessage(error)
        elif not self.disconnect_requested and not (self.retry_authorized and self.worker.unavailable):
            self.statusBar().showMessage(f"Connection failed · {error}")

    @Slot()
    def ended(self):
        if self.drum:
            self.drum.attach(None)
        worker = self.worker
        established = bool(self.port_name)
        self.port_name = ""
        self.saver.cancel_before_submission()
        self.clear_requested()
        self.policy.session_ended()
        self.modified = None
        self.uncertain = True
        self.pending = False
        self.confirmed_worker = None
        self.arm(False)
        self.worker.deleteLater()
        self.worker = None
        self.connect_btn.setText("Reconnect")
        self.connect_btn.setEnabled(True)
        if self.policy.closing or self.close_after_tuner:
            if self.policy.closing and self.kind_selected == "bluetooth":
                QTimer.singleShot(0, self.close)
            return
        if self.kind_selected == "bluetooth":
            self.tuner_action.setEnabled(False)
        if worker.tuner_uncertain:
            self._stop_recovery()
            self.status.setText("Disconnected · tuner or mute may be active · check amp")
            return
        if worker.drum_uncertain:
            self.status.setText("Disconnected · drum change unconfirmed · playback may still be active")
            return
        if self.disconnect_requested:
            if not established and worker.expected_ports is not None:
                return  # Keep the explicit cancellation message.
        elif (worker.initial_timeout and not self.initial_retry_used
              and worker.identity == gui_connection.target(self.settings)
              and gui_connection.enabled(self.settings, "auto_reconnect")):
            self.initial_retry_used = True
            self.recovery_ports = worker.identity
            self._wait_for_device()
            self.status.setText("Initial LIVE timed out · retrying Bluetooth once…")
            return
        elif self.retry_authorized:
            if worker.unavailable:
                self._wait_for_device()
            else:
                self._stop_recovery()
            return
        elif established:
            self._connection_lost(worker)
            return
        disconnected = "Disconnected · Bluetooth" if self.kind_selected == "bluetooth" else "Disconnected"
        self.status.setText(disconnected + (" · stale" if self.confirmed else ""))

    def _connection_lost(self, worker):
        self.status.setText("Connection lost · stale")
        if (self.demo or self.saver.notice() or not worker.connection_lost
                or not gui_connection.enabled(self.settings, "auto_reconnect")):
            return
        if worker.identity is None:
            self.statusBar().showMessage("Multiple MIDI ports at connection. Reconnect manually.")
            return
        self.recovery_ports = worker.identity
        self.statusBar().showMessage("Connection lost")
        self._wait_for_device()

    def closeEvent(self,event):
        if self.saver.review and self.saver.review.job:
            self.saver.review.cancel_read()
            event.ignore()
            return
        self.startup.stop()
        self._stop_recovery()
        if self.saver.busy:
            event.ignore()
            self.saver.cancel_before_submission()
            self.statusBar().showMessage("Wait for the Save result, then close again.")
            return
        if self.drum:
            self.drum.close()
        if self.tuner:
            event.ignore()
            self.close_after_tuner = True
            self.tuner_action.setEnabled(False)
            self.tuner.reject()
            return
        if self.manager:
            self.manager.reject()
        self.saver.dialog.close()
        self.policy.closing = True
        if self.policy.dialog:
            self.policy.dialog.reject()
        if self.scan:
            self.scan.stop.set()
            event.ignore()
            return
        if self.worker:
            self.worker.stop.set()
            if self.kind_selected == "bluetooth":
                self.disconnect_requested = True
                self.status.setText("Disconnecting…")
                self.setEnabled(False)
                event.ignore()
                return
            self.worker.wait()
        self.policy.poll()
        self.settings.setValue("window/geometry", self.saveGeometry())
        super().closeEvent(event)


def launch(demo, reset_window_geometry=False):
    app = QApplication.instance() or QApplication(sys.argv[:1])
    identity.configure(app)
    settings = QSettings("NUX Controller", "Mighty 8BT MKII")
    if reset_window_geometry:
        settings.remove("window/geometry")
        settings.remove("drum/geometry")
    window = Window(demo, settings=settings)
    window.show()
    return app.exec()
