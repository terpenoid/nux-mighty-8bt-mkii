import io
import json

import pytest

from nux import protocol as p
from nux.device import Device
from nux.research import Research, interactive
from support import Fake, live


from support import Clock


@pytest.mark.parametrize("sequence", [[25], [40, 25], [40, 40, 25]])
def test_confirmation(sequence):
    clock = Clock()
    values = iter(sequence)
    midi = Fake(lambda pkt: [live(next(values))] if pkt == p.LIVE_REQUEST else [])
    dev = Device(midi, clock=clock.now, pause=clock.advance)
    assert dev.set_gain(25).gain == 25
    assert midi.sent == [p.gain_change(25)] + [p.LIVE_REQUEST] * len(sequence)
    assert clock.t == pytest.approx(.05 * (len(sequence)-1))


def test_confirmation_deadline():
    clock = Clock()
    midi = Fake(lambda pkt: [live()] if pkt == p.LIVE_REQUEST else [])
    dev = Device(midi, clock=clock.now, pause=clock.advance)
    with pytest.raises(RuntimeError, match="mismatch.*40"):
        dev.set_gain(25)
    assert 0.44 < clock.t <= 0.5
    assert midi.sent.count(p.gain_change(25)) == 1
    assert dev.live().gain == 40


def test_confirmation_transport_timeout():
    midi = Fake(lambda _: [])
    dev = Device(midi)
    with pytest.raises(TimeoutError):
        dev.select(3)
    with pytest.raises(RuntimeError, match="Reopen"):
        dev.live()
    assert midi.sent == [p.program_change(3), p.LIVE_REQUEST]


def test_watch_session():
    clock = Clock()
    answers = iter([[live()], [p.gain_change(95), live(90)], [live(91)], [live(50, 1)]])
    midi = Fake(lambda _: next(answers))
    log = io.StringIO()
    session = Research(Device(midi), log, clock.now)
    session.capture()
    assert session.baseline.gain == 40
    session.command("watch")
    for value in (91, 92):
        session.device.observe(p.gain_change(value))
        clock.advance(.15)
        session.tick()
    assert len(midi.sent) == 1
    clock.advance(.11)
    session.tick()
    assert session.previous.gain == 40 and session.current.gain == 90
    records = [json.loads(line) for line in log.getvalue().splitlines()]
    assert records[-2]["raw"] == [176, 23, 95]
    assert records[-1]["differences"][0]["offset"] == 27
    assert records[-1]["snapshot"]["payload"][27] == 90
    session.command("baseline")
    assert session.baseline.gain == 91
    session.command("stop")
    session.device.observe(p.program_change(1))
    clock.advance(.26)
    session.tick()
    assert session.baseline.index == 1
    assert json.loads(log.getvalue().splitlines()[-1])["differences"] == []
    assert midi.sent == [p.LIVE_REQUEST] * 4


def test_interactive_quit(monkeypatch, tmp_path):
    dev = Device(Fake(lambda _: [live()]))
    from nux import research
    monkeypatch.setattr(research.select, "select", lambda *args: ([1], [], []))
    monkeypatch.setattr(research.sys, "stdin", io.StringIO("quit\n"))
    path = tmp_path / "log"
    interactive(dev, path)
    assert dev.on_event is None
    assert len(path.read_text().splitlines()) == 1
    with pytest.raises(FileExistsError):
        interactive(dev, path)
