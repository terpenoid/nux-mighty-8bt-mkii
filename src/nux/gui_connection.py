"""Connection preferences and cancellable, discovery-only device selection."""
import re
from threading import Event

from PySide6.QtCore import QThread, Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QLabel,
                               QPushButton, QVBoxLayout)

from .bluetooth import connection, endpoints

DEVICE_KEY = "connection/bluetooth/device"


def selected(settings):
    value = settings.value("connection/transport", "usb")
    return value if value in ("usb", "bluetooth") else "invalid"


def target(settings):
    value = settings.value(DEVICE_KEY)
    if isinstance(value, str) and re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", value):
        return value


def profile_key(address):
    return "bluetooth/share_usb/" + address.replace(":", "")


def profile_id(settings):
    address = target(settings)
    if selected(settings) == "bluetooth" and address and not enabled(settings, profile_key(address)):
        return "bt_" + address.replace(":", "")
    return "default"


def connecting(settings):
    name = settings.value(DEVICE_KEY + "_name")
    if target(settings) and isinstance(name, str) and name.strip():
        return f"Connecting to {name.strip()}…"
    return "Connecting via Bluetooth…"


def enabled(settings, key):
    return str(settings.value("connection/" + key, False)).lower() in ("1", "true")


class Scan(QThread):
    def __init__(self, parent):
        super().__init__(parent)
        self.stop = Event()
        self.devices = []
        self.error = ""

    def run(self):
        try:
            with connection.manager(True, stop=self.stop, devices=True) as devices:
                self.devices = devices
        except Exception as exc:
            self.error = str(exc)


class ConnectionSettings(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("Connection Settings")
        layout = QVBoxLayout(self)
        self.transport = QComboBox()
        self.transport.addItems(["USB", "Bluetooth"])
        self.transport.setCurrentIndex(int(selected(window.settings) == "bluetooth"))
        self.devices = QComboBox()
        self.devices.setMinimumContentsLength(34)
        self.devices.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.devices.addItem("Select a device…")
        address = target(window.settings)
        if address:
            self.add_device(address)
            self.devices.setCurrentIndex(1)
        self.share = QCheckBox("Same amplifier as USB · use USB editor profile")
        self.devices.currentIndexChanged.connect(self.load_profile)
        self.load_profile()
        self.scan = QPushButton("Find devices")
        self.scan.clicked.connect(self.search)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.PlainText)
        self.auto = QCheckBox("Connect automatically on startup")
        self.auto.setChecked(enabled(window.settings, "auto_connect"))
        self.recover = QCheckBox("Reconnect automatically after connection loss")
        self.recover.setChecked(enabled(window.settings, "auto_reconnect"))
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        for widget in (QLabel("Connection type"), self.transport, QLabel("Bluetooth device"),
                       self.devices, self.scan, self.share, self.note, self.auto, self.recover, self.buttons):
            layout.addWidget(widget)
        self.locked = bool(window.demo or window.worker or window.retry_authorized
                           or window.tuner or window.drum or window.saver.busy or window.manager_busy)
        if window.demo:
            self.note.setText("Demo stays offline.")
        elif window.retry_authorized:
            cancel = "Cancel waiting" if window.startup_wait else "Cancel reconnect"
            self.note.setText(f"To change connection type, close this dialog, click {cancel} "
                              "in the editor, then reopen Connection Settings.")
        elif self.locked:
            self.note.setText("Disconnect and close Drum Machine and Tuner to change transport.")
        else:
            self.note.setText("Startup options apply on next normal launch.")
        self.transport.currentIndexChanged.connect(self.sync)
        self.devices.currentIndexChanged.connect(self.sync)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.finished.connect(self.finish)
        self.sync()

    def add_device(self, address):
        self.devices.addItem(f"{endpoints.CLIENT} · {address}", address)

    def load_profile(self):
        address = self.devices.currentData()
        self.share.setChecked(bool(address and enabled(self.window.settings, profile_key(address))))

    def sync(self):
        scanning = self.window.scan is not None
        bluetooth = self.transport.currentIndex() == 1
        self.transport.setEnabled(not self.locked and not scanning)
        self.devices.setEnabled(self.transport.isEnabled() and bluetooth)
        self.share.setVisible(bluetooth)
        self.share.setEnabled(self.devices.isEnabled() and bool(self.devices.currentData()))
        self.scan.setEnabled(not self.locked and bluetooth)
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(
            not scanning and (self.locked or not bluetooth or bool(self.devices.currentData())))

    def search(self):
        if self.window.scan:
            self.window.scan.stop.set()
            return
        self.window.scan = Scan(self.window)
        self.scan.setText("Cancel discovery")
        self.note.setText("Searching for Bluetooth devices…")
        self.sync()
        self.window.scan.finished.connect(self.scanned)
        self.window.scan.start()

    def scanned(self):
        job = self.window.scan
        self.window.scan = None
        job.deleteLater()
        if self.isVisible():
            self.scan.setText("Find devices")
            if not job.stop.is_set() and not job.error:
                while self.devices.count() > 1:
                    self.devices.removeItem(1)
                for address in job.devices:
                    self.add_device(address)
                self.note.setText(f"Found {len(job.devices)}. Choose explicitly, then press OK.")
            else:
                self.note.setText(job.error or "Discovery cancelled")
            self.sync()
        else:
            self.deleteLater()
        if self.window.policy.closing:
            self.window.close()

    def finish(self, result):
        w = self.window
        if w.scan:
            w.scan.stop.set()
            return
        self.deleteLater()
        if result != QDialog.Accepted or not self.buttons.button(QDialogButtonBox.Ok).isEnabled():
            return
        if not self.locked and not w.worker and not w.retry_authorized:
            kind = self.transport.currentText().lower()
            w.settings.setValue("connection/transport", kind)
            if kind == "bluetooth":
                w.settings.setValue("connection/" + profile_key(self.devices.currentData()), self.share.isChecked())
                w.settings.setValue(DEVICE_KEY, self.devices.currentData())
                w.settings.setValue(DEVICE_KEY + "_name", endpoints.CLIENT)
            w.select_transport()
        w.settings.setValue("connection/auto_connect", self.auto.isChecked())
        w.settings.setValue("connection/auto_reconnect", self.recover.isChecked())
        if not self.recover.isChecked():
            w._stop_recovery()
