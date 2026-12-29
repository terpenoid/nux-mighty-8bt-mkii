import json
from collections import Counter
from contextlib import nullcontext

import pytest

from nux import cli, files, protocol
from nux.models import READABLE
from support import Fake, live


@pytest.mark.parametrize("name,cc,offset", [
    ("level",24,28), ("tone",27,31), ("delay",55,63), ("reverb",62,71)])
def test_trial_and_get(name, cc, offset, monkeypatch, tmp_path, capsys):
    initial = live()
    changed = bytearray(initial)
    changed[offset + 7] = 25
    changed[14] ^= 64
    replies = iter([initial, initial, bytes(changed), bytes(changed)])
    midi = Fake(lambda pkt: [next(replies)] if pkt == protocol.LIVE_REQUEST else [])
    monkeypatch.setattr(cli.transport,"connect", lambda *args: nullcontext(midi))
    path = tmp_path / "trial"
    assert cli.main(["set",name,"25","--log",str(path)]) == 0
    rec = json.loads(path.read_text())
    assert rec["observed"] == [initial[offset + 7],25]
    assert rec["result"] == "confirmed" and rec["final"]["payload"] == list(changed[7:-1])
    assert [d["offset"] for d in rec["differences"]] == [7,offset]
    assert midi.sent == [protocol.LIVE_REQUEST, bytes([176,cc,25]), protocol.LIVE_REQUEST, protocol.LIVE_REQUEST]
    capsys.readouterr()
    assert cli.main(["get",name]) == 0
    assert capsys.readouterr().out.strip() == "25"


@pytest.mark.parametrize("outcome", ["confirmed","readback_mismatch","timeout","unexpected_preset"])
def test_logged_outcomes(outcome, monkeypatch, tmp_path):
    initial = live()
    def respond(packet):
        if packet != protocol.LIVE_REQUEST:
            return []
        if len(midi.sent) == 1 or outcome == "readback_mismatch":
            return [initial]
        if outcome == "timeout":
            return []
        frame = bytearray(initial)
        frame[35] = 25
        frame[6] = int(outcome == "unexpected_preset")
        return [bytes(frame)]
    midi = Fake(respond)
    monkeypatch.setattr(cli.transport, "connect", lambda *args: nullcontext(midi))
    path = tmp_path / "trial"
    assert cli.main(["set","level","25","--log",str(path)]) == int(outcome!="confirmed")
    rec = json.loads(path.read_text())
    assert rec["result"] == outcome and rec["attempts"] >= 1
    assert midi.sent.count(bytes.fromhex("b01819")) == 1


@pytest.mark.parametrize("name,value", [("gain",5), ("mic level",25), ("level",101), ("tone",-1)])
def test_direct_allowlist(name,value):
    with pytest.raises(ValueError):
        protocol.direct_change(name,value)
