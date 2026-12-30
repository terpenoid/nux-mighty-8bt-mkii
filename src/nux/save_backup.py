"""Pre-Save evidence shared by the editor and serialized Save worker."""
from dataclasses import dataclass, field
import os
from pathlib import Path
import stat

from . import files
from .preset_save import PresetSavePlan


def sync_directory(path):
    directory = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@dataclass(frozen=True)
class VerifiedCopy:
    path: Path
    document: files.BankDocument
    contents: bytes
    plan: PresetSavePlan
    _identity: tuple = field(init=False, repr=False)

    def __post_init__(self):
        info = self.path.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Expected a regular backup file")
        object.__setattr__(self, "_identity", _identity(info))

    def check_path(self):
        if _identity(self.path.lstat()) != self._identity:
            raise ValueError("Pre-Save backup was replaced or modified")

    def verify(self, plan, *, sync=False):
        if self.plan is not plan or files.BankDocument.from_read(plan.bank).presets != self.document.presets:
            raise ValueError("Pre-Save backup belongs to another preview or bank")
        # Do not follow a substituted symlink or block opening a substituted FIFO.
        fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if _identity(os.fstat(fd)) != self._identity:
                raise ValueError("Pre-Save backup changed since publication")
            if sync:
                os.fsync(fd)
                sync_directory(self.path.parent)
            data = stream.read(len(self.contents) + 1)
            if data != self.contents or files.parse_bank(data) != self.document:
                raise ValueError("Pre-Save backup contents changed")
            self.check_path()


def publish_bank(path, plan):
    """Create a new pre-Save file and reopen it before showing the preview."""
    document = files.BankDocument.from_read(plan.bank)
    files.export_bank(document, path)
    contents = path.read_bytes()
    if files.load_bank(path) != document:
        raise ValueError("Reopened backup differs from the device bank")
    return document, contents


@dataclass(frozen=True, init=False)
class UsbBackup(VerifiedCopy):
    """USB and Demo evidence can only be constructed by publishing a new copy."""

    def __init__(self, path, plan):
        document, contents = publish_bank(path, plan)
        super().__init__(path, document, contents, plan)
