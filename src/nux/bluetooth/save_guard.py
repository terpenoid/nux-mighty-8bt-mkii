"""Local exclusion and pre-transmission evidence for real preset saves."""
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
from threading import local
from uuid import uuid4

from ..save_backup import VerifiedCopy as BankCopy, sync_directory

_owner = local()


def pending_path():
    return Path.home() / ".local/state/nux-controller/bluetooth-save.pending"


def markers():
    path = pending_path()
    return path, path.with_suffix(".hold")


def present(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def blocked():
    try:
        return any(map(present, markers()))
    except OSError:
        return True


def digest(data):
    return sha256(data).hexdigest()


def fingerprint(operation, address):
    if address:
        return digest(f"{operation}:random:{address.upper()}".encode())


def read_file(path, limit=2**20):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError("Expected a bounded regular file")
        data = stream.read(limit + 1)
        after = path.lstat()
        if (len(data) != info.st_size or not os.path.samestat(info, after)
                or info.st_ctime_ns != after.st_ctime_ns):
            raise ValueError("Evidence changed while reading")
        return data


def publish(path, data):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(fd)
    sync_directory(path.parent)
    if read_file(path, len(data)) != data:
        raise ValueError("Evidence failed readback")


@contextmanager
def lock(*, session=False, editing=False):
    """Shared editors exclude verification. A separate lock serializes saves and reviews."""
    root = pending_path().parent
    if session:
        root = root.parent
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if root.is_symlink() or root.stat().st_uid != os.getuid():
        raise ValueError("Unsafe state directory")
    path = root / (".mighty-session.lock" if session else "save.lock")
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError("Unsafe lock file")
        try:
            fcntl.flock(fd, (fcntl.LOCK_SH if editing else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("OPERATION_BUSY: Close other sessions or wait for Save or review.") from exc
        yield
    finally:
        os.close(fd)


def generation():
    path = pending_path().with_suffix(".generation")
    return read_file(path, 64) if present(path) else b""


def invalidate_plans():
    path = pending_path().with_suffix(".generation")
    temp = path.with_name(uuid4().hex)
    publish(temp, uuid4().hex.encode())
    temp.replace(path)
    sync_directory(path.parent)


def available():
    if blocked():
        raise ValueError("Unresolved Bluetooth Save. Review it in Preset Manager.")
    return generation()


@contextmanager
def saving(epoch, backup, peer=None):
    with lock():
        current = available()
        if epoch is not None and epoch != current:
            raise ValueError("Save preview is stale after recovery")
        _owner.peer = peer
        _owner.backup = backup
        try:
            yield
        finally:
            _owner.peer = _owner.backup = None
            _owner.packet = None


def authorize(packet):
    if not getattr(_owner, "backup", None):
        raise PermissionError("Missing Save lock")
    available()
    _owner.packet = packet


def consume(packet):
    if packet != getattr(_owner, "packet", None):
        raise PermissionError("Missing one-use Save authorization")
    _owner.packet = None
    available()


class VerifiedCopy(BankCopy):
    """Only a short locator is mirrored locally. LIVE stays next to the bank."""

    def reserve(self):
        self.verify(self.plan, sync=True)
        path, hold = markers()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        for directory in (self.path.parent.parent, path.parent, path.parent.parent, path.parent.parent.parent):
            sync_directory(directory)
        operation = uuid4().hex
        sidecar = self.path.with_name(f".save-{operation}.live")
        record = dict(version=1, operation=operation, created=datetime.now(timezone.utc).isoformat(),
                      transport="bluetooth", status="pending", slot=self.plan.intent.target_slot,
                      backup=str(self.path.absolute()), bank_sha256=digest(self.contents),
                      live_sha256=digest(self.plan.live.payload),
                      peer=fingerprint(operation, getattr(_owner, "peer", None)))
        record["checksum"] = digest(json.dumps(record, sort_keys=True).encode())
        raw = json.dumps(record, sort_keys=True).encode()
        object.__setattr__(self, "_reservation", (raw, sidecar))
        publish(path, raw)
        publish(hold, raw)
        publish(sidecar, self.plan.live.payload)
        object.__setattr__(self, "_live_file", sidecar.lstat())

    def check_reservation(self):
        raw, sidecar = self._reservation
        if (any(read_file(path) != raw for path in markers())
                or read_file(sidecar) != self.plan.live.payload):
            raise ValueError("Bluetooth Save reservation changed")

    def complete(self):
        self.check_reservation()
        raw, sidecar = self._reservation
        clear(raw)
        try:
            if (os.path.samestat(self._live_file, sidecar.lstat())
                    and self._live_file.st_ctime_ns == sidecar.lstat().st_ctime_ns
                    and read_file(sidecar) == self.plan.live.payload):
                sidecar.unlink()
        except (ValueError, OSError):
            pass  # The confirmed Save is durable even if cleanup fails.


def clear(raw):
    for path in markers():
        if read_file(path) != raw:
            raise ValueError("Bluetooth Save reservation changed")
        path.unlink()
        try:
            sync_directory(path.parent)
        except OSError:
            if not blocked():
                publish(path, raw)
            raise


def require_owner(backup):
    if getattr(_owner, "backup", None) is not backup:
        raise PermissionError("Missing Bluetooth Save lock")
