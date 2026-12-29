import json
from contextlib import nullcontext

import pytest

from nux import cli, files, protocol
from nux.blocks import target_value
from nux.device import Device, WriteTrial
from nux.usbmon import analyze
from support import Fake, live
from support import Clock

@pytest.mark.parametrize("action,value,raw,expected", [
    ("disable",None,4,68), ("enable",None,68,4), ("select","Tape Echo",65,68),
    ("enable",None,4,4), ("select","Tape Echo",68,68)])
def test_block_encoding(action,value,raw,expected):
    initial = bytearray(live())
    initial[14] = raw
    final = initial.copy()
    final[14] = expected
    responses = iter([bytes(initial),bytes(initial),bytes(final)])
    midi = Fake(lambda pkt: [next(responses)] if pkt == protocol.LIVE_REQUEST else [])
    clock = Clock()
    t = WriteTrial()
    Device(midi, clock=clock.now, pause=clock.advance).write_block("delay",action,value,t)
    if raw == expected:
        assert t.result == "no-op" and midi.sent == [protocol.LIVE_REQUEST]
    else:
        assert t.observed == [raw,expected]
        assert midi.sent.count(bytes([176,7,expected])) == 1
        assert t.result == "confirmed"


@pytest.mark.parametrize("kind", ["immediate","mismatch","preset","timeout"])
def test_block_logging(kind,monkeypatch,tmp_path):
    initial = bytearray(live())
    initial[14] = 65
    def respond(pkt):
        if pkt != protocol.LIVE_REQUEST:
            return []
        if not midi.queue and len(midi.sent) == 1:
            return [bytes(initial)]
        if kind == "timeout":
            return []
        final = initial.copy()
        final[14] = 65 if kind=="mismatch" else 68
        final[6] = int(kind=="preset")
        final[57] ^= 1
        return [bytes(final)]
    midi = Fake(respond)
    monkeypatch.setattr(cli.transport,"connect",lambda *a: nullcontext(midi))
    path = tmp_path / "result"
    assert cli.main(["model","select","delay","Tape Echo","--log",str(path)]) == int(kind!="immediate")
    result = json.loads(path.read_text())
    assert result["result"] == {"immediate":"confirmed","mismatch":"readback_mismatch",
                                "preset":"unexpected_preset","timeout":"timeout"}[kind]
    assert result["outgoing"] == [176,7,68] and midi.sent.count(bytes(result["outgoing"])) == 1
    if kind != "timeout":
        assert any(d["offset"]==50 for d in result["differences"])


@pytest.mark.parametrize("key,name", [("amp","Class A15"), ("ir","37"), ("delay","4"), ("ir","")])
def test_reject_unbound_names(key,name):
    with pytest.raises(ValueError):
        target_value(key,"select",name,1)


def test_unknown_id():
    raw = bytearray(live())
    raw[14] = 127
    state = protocol.snapshot(bytes(raw),12)
    assert state.blocks["delay"].model_name is None and state.blocks["delay"].model_id == 63
    assert target_value("delay","enable",None,127) == 63
