"""USB Save authorization with a real Session and an exclusively in-memory connection."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace
import os
from queue import Full
import stat
from threading import Barrier, Event
from time import monotonic, sleep

import pytest

pytest.importorskip("PySide6.QtCore")
from nux import files, protocol
from nux.gui_session import Session
from nux.save_backup import UsbBackup
from test_active_save import Endpoint


@pytest.fixture
def usb(monkeypatch, tmp_path):
    midi = Endpoint()
    worker = Session(False, kind="usb")
    monkeypatch.setattr(worker, "connection", lambda: nullcontext(midi))
    worker.start()
    try:
        end = monotonic() + 3
        while not worker.session_id:
            assert monotonic() < end
            sleep(.005)
        plan = worker.prepare_active_save(6).result(3)
        copy = UsbBackup(tmp_path / "usb.json", plan)
        midi.sent.clear()
        yield worker, midi, plan, copy
    finally:
        worker.stop.set()
        assert worker.wait(3000)


def rejected(midi, result):
    assert result.status == "failed_before_send" and result.send_status == "not_attempted"
    assert result.reason and not midi.saves
    assert all(p == protocol.LIVE_REQUEST or p in [protocol.stored_request(i) for i in range(7)] for p in midi.sent)


@pytest.mark.parametrize("fault", ["missing", "object", "deleted", "changed", "truncated", "invalid",
                                   "replaced", "identical replacement", "unreadable", "symlink",
                                   "other bank", "equal plan", "other slot changed"])
def test_backup_guard(usb, monkeypatch, fault):
    worker, midi, plan, copy = usb
    path = copy.path
    if fault == "missing":
        copy = None
    elif fault == "object":
        copy = object()
    elif fault == "deleted":
        path.unlink()
    elif fault == "changed":
        path.write_bytes(copy.contents + b" ")
    elif fault == "truncated":
        path.write_bytes(copy.contents[:-1])
    elif fault == "invalid":
        path.write_bytes(b"!" * len(copy.contents))
    elif fault in ("replaced", "identical replacement", "symlink"):
        other = path.with_suffix(".new")
        if fault == "replaced":
            files.export_bank(replace(copy.document, timestamp="replacement"), other)
        else:
            other.write_bytes(copy.contents)
        if fault == "symlink":
            path.unlink()
            path.symlink_to(other)
        else:
            other.replace(path)
    elif fault == "unreadable":
        original = os.open

        def deny(file, *args, **kw):
            if file == path:
                raise PermissionError("backup inaccessible")
            return original(file, *args, **kw)
        monkeypatch.setattr(os, "open", deny)
    elif fault == "other bank":
        midi.bank[3] = bytes(128)
        plan = worker.prepare_active_save(6).result(3)
        assert plan.bank != copy.plan.bank
    elif fault == "equal plan":
        plan = worker.prepare_active_save(6).result(3)
        assert plan == copy.plan and plan is not copy.plan
    elif fault == "other slot changed":
        midi.bank[4] = bytes(128)
    rejected(midi, worker.submit_active_save(plan, backup=copy).result(3))
    # A valid replacement must not revive the consumed plan.
    fresh = UsbBackup(path.with_suffix(".retry"), plan)
    result = worker.submit_active_save(plan, backup=fresh).result(3)
    rejected(midi, result)
    assert "consumed" in result.reason


@pytest.mark.parametrize("fault", ["file", "directory", "unplugged"])
def test_sync_required(usb, monkeypatch, fault):
    worker, midi, plan, copy = usb
    fsync = os.fsync
    seen = []

    def fail(fd):
        kind = "directory" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file"
        seen.append(kind)
        if fault == kind:
            raise OSError("sync failed")
        if fault == "unplugged":
            raise OSError("medium unavailable")
        fsync(fd)

    monkeypatch.setattr(os, "fsync", fail)
    result = worker.submit_active_save(plan, backup=copy).result(3)
    rejected(midi, result)
    assert "backup" in result.reason and not worker.stop.is_set()
    assert seen == (["file", "directory"] if fault == "directory" else ["file"])


@pytest.mark.parametrize("fault", ["replace", "disconnect", "revision", "session", "pc"])
def test_during_final_snapshot(usb, monkeypatch, fault):
    worker, midi, plan, copy = usb
    parse = files.parse_bank
    entered, release = Event(), Event()

    def hold(data):
        assert data == copy.contents
        entered.set()
        assert release.wait(3)
        return parse(data)

    monkeypatch.setattr(files, "parse_bank", hold)
    future = worker.submit_active_save(plan, backup=copy)
    try:
        assert entered.wait(3) and not future.cancel()
        assert not midi.saves and midi.sent[-1] == protocol.LIVE_REQUEST
        if fault == "replace":
            other = copy.path.with_suffix(".new")
            other.write_bytes(copy.contents)
            other.replace(copy.path)
        elif fault == "disconnect":
            worker.stop.set()
        elif fault == "session":
            worker._executor.session_id = "replacement"
        elif fault == "pc":
            midi.queue.append(protocol.program_change(0))
        else:
            worker._save_revision += 1
    finally:
        release.set()
    rejected(midi, future.result(3))


def test_cancel_queued_submission_consumes_preview(usb, monkeypatch):
    worker, midi, plan, copy = usb
    entered, release = Event(), Event()
    dispatch = worker._save_command

    def hold(dev, request):
        entered.set()
        assert release.wait(3)
        dispatch(dev, request)

    monkeypatch.setattr(worker, "_save_command", hold)
    future = worker.submit_active_save(plan, backup=copy)
    try:
        assert entered.wait(3) and future.cancel()
        duplicate = worker.submit_active_save(plan, backup=copy)
    finally:
        release.set()
    rejected(midi, duplicate.result(3))
    assert future.cancelled() and not midi.sent


def test_competing_submissions(usb):
    worker, midi, plan, copy = usb
    start = Barrier(2)

    def submit():
        start.wait(3)
        try:
            future = worker.submit_active_save(plan, backup=copy)
        except Full:
            return "full"
        return future.result(3).status

    with ThreadPoolExecutor(2) as pool:
        results = [pool.submit(submit) for _ in range(2)]
        states = [result.result(5) for result in results]
    assert states.count("confirmed") == 1
    assert set(states) <= {"confirmed", "full", "failed_before_send"}
    assert len(midi.saves) == 1


def test_usb_final_order_and_readback(usb, monkeypatch):
    worker, midi, plan, copy = usb
    original = midi.bank.copy()
    events = []
    parse, send, sync = files.parse_bank, midi.send, os.fsync

    def record_parse(data):
        events.append("parse")
        return parse(data)

    def record_send(packet):
        events.append(packet)
        send(packet)

    def record_sync(fd):
        events.append("directory" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file")
        sync(fd)

    monkeypatch.setattr(files, "parse_bank", record_parse)
    monkeypatch.setattr(os, "fsync", record_sync)
    monkeypatch.setattr(midi, "send", record_send)
    result = worker.submit_active_save(plan, backup=copy).result(3)
    assert result.status == "confirmed" and result.readback.payload == plan.live.payload
    assert len(midi.saves) == 1
    assert events[-6:] == [protocol.LIVE_REQUEST, "file", "directory", "parse",
                           midi.saves[0], protocol.stored_request(5)]
    assert [i for i in range(7) if original[i] != midi.bank[i]] == [5]
    assert files.load_bank(copy.path).presets == tuple(s.snapshot for s in plan.bank.slots)
