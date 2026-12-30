"""Local backup destinations. Reading settings never creates directories."""
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QRadioButton, QVBoxLayout,
)


@dataclass(frozen=True)
class BackupPolicy:
    automatic: bool
    directory: Path
    confirm: bool = True

    @classmethod
    def read(cls, settings):
        root = settings.value("save/directory", "", type=str)
        if not root:
            data = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
            root = Path(data) / "Mighty Controller" / "preset-backups"
        return cls(settings.value("save/automatic", True, type=bool), Path(root),
                   settings.value("save/confirm", True, type=bool))

    def destination(self, demo, suggested):
        if not self.directory.is_absolute():
            raise ValueError("Choose an absolute backup directory in Preset Save Settings.")
        folder = self.directory / ("demo" if demo else "real")
        default = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation))
        if self.directory != default / "Mighty Controller" / "preset-backups":
            if not self.directory.is_dir():
                raise ValueError("Backup directory unavailable. Reconnect the drive or choose a directory.")
            folder.mkdir(exist_ok=True)
        else:
            folder.mkdir(parents=True, exist_ok=True)
        return folder / f"{suggested}-{uuid4().hex}.json"


def edit_backup_policy(window):
    policy = BackupPolicy.read(window.settings)
    dialog = QDialog(window, objectName="saveSettings")
    dialog.setWindowTitle("Preset Save Settings")
    layout = QVBoxLayout(dialog)
    backup = QGroupBox("Backup")
    layout.addWidget(backup)
    options = QVBoxLayout(backup)
    automatic = QRadioButton("Automatic backup")
    manual = QRadioButton("Ask for backup location")
    (automatic if policy.automatic else manual).setChecked(True)
    options.addWidget(automatic)
    row = QHBoxLayout()
    path = QLineEdit(str(policy.directory), readOnly=True)
    path.setAccessibleName("Automatic backup directory")
    browse = QPushButton("Browse…")

    def choose():
        directory = QFileDialog.getExistingDirectory(dialog, "Automatic backup directory", path.text())
        if directory:
            path.setText(directory)
            automatic.setChecked(True)

    browse.clicked.connect(choose)
    row.addWidget(path)
    row.addWidget(browse)
    options.addLayout(row)
    options.addWidget(QLabel("Automatic backups go into separate demo and real subfolders."))
    options.addWidget(manual)
    options.addWidget(QLabel("Every Save requires a verified backup. All copies are kept."))
    behavior = QGroupBox("Save behavior")
    layout.addWidget(behavior)
    behavior_layout = QVBoxLayout(behavior)
    confirm = QCheckBox("Confirm before saving preset")
    confirm.setChecked(policy.confirm)
    behavior_layout.addWidget(confirm)
    note = QLabel("When unchecked, clicking Save authorizes overwriting the active preset "
                  "after backup verification. There is no automatic undo.")
    note.setWordWrap(True)
    behavior_layout.addWidget(note)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog.ensurePolished()
    dialog.resize(580, max(380, layout.heightForWidth(580)))
    if dialog.exec() == QDialog.DialogCode.Accepted:
        window.settings.setValue("save/confirm", confirm.isChecked())
        window.settings.setValue("save/automatic", automatic.isChecked())
        if path.text() != str(policy.directory):
            window.settings.setValue("save/directory", path.text())
        window.saver.update_action()
    dialog.deleteLater()
