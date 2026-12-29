"""CLI logs must be ready before sending a write."""
from contextlib import nullcontext
import json
import os
from pathlib import Path

import pytest

from nux import cli
from nux.demo import DemoTransport


@pytest.fixture
def endpoint(monkeypatch, tmp_path):
    midi = DemoTransport()
    sent = []
    original = midi.send

    def send(raw):
        sent.append(raw)
        original(raw)

    midi.send = send
    monkeypatch.setattr(cli.transport, "connect", lambda *args: nullcontext(midi))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    return sent


@pytest.mark.parametrize("xdg", [None, "relative", "absolute"])
def test_state_paths(endpoint, tmp_path, monkeypatch, xdg):
    root = tmp_path / "logs · Ω" if xdg == "absolute" else tmp_path / ".local/state"
    if xdg is None:
        monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    else:
        monkeypatch.setenv("XDG_STATE_HOME", str(root) if xdg == "absolute" else xdg)
    old = os.umask(0)
    try:
        for action in ("enable", "disable"):
            assert cli.main(["block", action, "amp"]) == 0
        assert cli.main(["model", "select", "amp", "Hiwire"]) == 0
    finally:
        os.umask(old)
    folder = root / "nux-controller/logs"
    logs = list(folder.glob("block_*.jsonl"))
    assert len(logs) == 3 and not folder.stat().st_mode & 0o077
    for log in logs:
        assert not log.stat().st_mode & 0o077
        assert json.loads(log.read_text())["result"] in ("confirmed", "no-op")
    assert not (tmp_path / "research").exists()


def test_no_clobber_or_send(endpoint, tmp_path, monkeypatch):
    occupied = tmp_path / "existing"
    occupied.write_text("keep")
    monkeypatch.setenv("XDG_STATE_HOME", str(occupied))
    assert cli.main(["block", "disable", "amp"]) == 1
    assert cli.main(["set", "level", "10", "--log", str(occupied)]) == 1
    assert not endpoint and occupied.read_text() == "keep"
    log = tmp_path / "explicit Ω.jsonl"
    assert cli.main(["set", "level", "20", "--log", str(log)]) == 0
    assert not log.stat().st_mode & 0o077


@pytest.mark.parametrize("command", ["block enable amp", "model select amp Hiwire", "set level 10", "set gate.sens 25"])
def test_no_trial_flag(endpoint, command):
    with pytest.raises(SystemExit) as error:
        cli.main(command.split() + ["--experimental"])
    assert error.value.code == 2 and not endpoint
