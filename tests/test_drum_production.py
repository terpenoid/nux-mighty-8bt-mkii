"""Production domains exercised entirely in memory."""
from contextlib import nullcontext
import json

import pytest

from nux import cli, transport
from nux.demo import DemoTransport
from nux.device import Device
from nux.drum import RHYTHM_BY_ID


@pytest.mark.parametrize("name,domain", [
    ("rhythm", RHYTHM_BY_ID), ("tempo", range(60, 201)), ("playback", (True, False)),
    *((key, range(101)) for key in ("volume", "bass", "middle", "treble")),
])
def test_approved_domain(name, domain):
    link = DemoTransport()
    dev = Device(link)
    guitar = dev.live()
    previous = dev.drum_state()
    for value in domain:
        result = getattr(dev, "set_drum_"+name)(value, previous=previous)
        assert result.status in ("confirmed", "no_op")
        previous = dev.drum_state()
        assert result.expected == previous
        attr = {"playback": "playing", "rhythm": "rhythm_id", "tempo": "tempo_bpm"}.get(name, name)
        assert getattr(previous, attr) == value
    assert dev.last_live is guitar and dev.live() == guitar


def test_production_during_playback():
    link = DemoTransport()
    dev = Device(link)
    with pytest.raises(TypeError):
        dev.set_drum_volume(35, experimental=True)
    assert dev.set_drum_volume(35).status == "confirmed"
    with pytest.raises(TypeError):
        dev.set_drum_playback(True, experimental=True)
    assert dev.set_drum_playback(True).status == "confirmed"
    for field, value in (("volume", 0), ("bass", 75), ("rhythm", 66)):
        assert getattr(dev, "set_drum_"+field)(value).status == "confirmed"
    assert dev.set_drum_tempo(137).status == "confirmed"
    assert dev.drum_state().playing is True
    assert dev.set_drum_playback(False).status == "confirmed"
    assert dev.set_drum_tempo(137, cancelled=lambda: True).status == "context_conflict"
    assert dev.drum_state().tempo_bpm == 137


@pytest.mark.parametrize("field,value", [
    ("tempo", 59), ("tempo", 201), ("rhythm", 67), ("volume", 101), ("playback", 1),
    ("bass", -1), ("treble", None), ("middle", True), ("tempo", 120.0), ("volume", "5"),
])
def test_invalid_before_io(field, value):
    link = DemoTransport()
    link.send = lambda _: pytest.fail("invalid request reached transport")
    assert getattr(Device(link), "set_drum_"+field)(value).status == "rejected"


def test_cli_production(monkeypatch, capsys):
    link = DemoTransport()
    monkeypatch.setattr(transport, "connect", lambda *a: nullcontext(link))
    for action in ("volume 0", "bass 2", "middle 89", "treble 100", "rhythm 66", "tempo 200",
                   "play", "stop"):
        assert cli.main(["drum", *action.split()]) == 0
        assert "confirmed" in capsys.readouterr().out
    assert cli.main(["drum", "state", "--json"]) == 0
    state = json.loads(capsys.readouterr().out)
    assert state["schema_version"] == 1 and state["payload"] == [0, 66, 0, 2, 89, 100, 1, 72]
    assert cli.main(["drum", "stop"]) == 0
    assert "no_op" in capsys.readouterr().out
    link.drum[0] = 1
    assert cli.main(["drum", "tempo", "125"]) == 0
    assert "confirmed" in capsys.readouterr().out
    assert link.drum == bytes([1, 66, 0, 2, 89, 100, 0, 125])
    link.drum[0] = 2
    assert cli.main(["drum", "tempo", "124"]) == 1
    assert "Unknown drum playback" in capsys.readouterr().err
    monkeypatch.setattr(cli.mido, "Backend", lambda *a: pytest.fail("unexpected backend"))
    for action in ("tempo 201", "rhythm 67", "volume -1", "bass 5.0", "raw 10"):
        with pytest.raises(SystemExit):
            cli.main(["drum", *action.split()])
