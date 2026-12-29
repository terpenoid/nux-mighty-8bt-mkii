"""A verified pre-Save bank and durable exclusion until full confirmation."""
from dataclasses import dataclass
import json
import os
from pathlib import Path

from .. import files
from ..preset_save import PresetSavePlan


def pending_path():
    return Path.home() / ".local/state/nux-controller/bluetooth-save.pending"


def _sync_directory(path):
    directory = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


@dataclass(frozen=True)
class VerifiedCopy:
    path: Path
    document: files.BankDocument
    contents: bytes
    plan: PresetSavePlan

    def verify(self, plan):
        if (self.plan is not plan or self.path.read_bytes() != self.contents
                or files.load_bank(self.path) != self.document
                or files.BankDocument.from_read(plan.bank).presets != self.document.presets):
            raise ValueError("Pre-Save backup changed or belongs to another preview")

    def _record(self):
        context = self.plan.intent.context
        return json.dumps(dict(session=context.session_id, revision=context.revision,
                               slot=self.plan.intent.target_slot, backup=str(self.path),
                               expected_live=self.plan.live.payload.hex()))

    def reserve(self):
        path = pending_path()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _sync_directory(self.path.parent)
        with path.open("x") as stream:
            stream.write(self._record())
            stream.flush()
            os.fsync(stream.fileno())
        _sync_directory(path.parent)

    def check_reservation(self):
        path = pending_path()
        if path.read_text() != self._record():
            raise ValueError("Bluetooth Save reservation changed")
        return path

    def complete(self):
        path = self.check_reservation()
        path.unlink()
        _sync_directory(path.parent)
