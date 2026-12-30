"""A verified pre-Save bank and durable exclusion until full confirmation."""
import json
import os
from pathlib import Path

from ..save_backup import VerifiedCopy as BankCopy, sync_directory as _sync_directory


def pending_path():
    return Path.home() / ".local/state/nux-controller/bluetooth-save.pending"


class VerifiedCopy(BankCopy):
    """Bluetooth additionally reserves the operation until full bank confirmation."""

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
