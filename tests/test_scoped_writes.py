from collections import Counter
from contextlib import nullcontext
import json
from pathlib import Path
import tarfile

import pytest

from nux import cli, protocol
from nux.blocks import catalog, definitions, model_named, parameters, target_value, validate_value
from nux.demo import DemoTransport
from nux.device import Device, WriteTrial
from support import Clock


class Endpoint(DemoTransport):
    def __init__(self, fault=None):
        super().__init__()
        self.offsets.update({p["cc"]: p["offset"] for p in definitions()["parameter_definitions"].values()})
        self.sent = []
        self.fault = fault
        self.after = None

    def send(self, packet):
        self.sent.append(packet)
        if packet[:2] == bytes((176, 43)):
            self.after = 0
            if self.fault == "ignore":
                return
        if self.after is not None and packet == protocol.LIVE_REQUEST:
            self.after += 1
            if self.fault == "timeout":
                return
            if self.fault == "model":
                self.payload[5] ^= 1
            if self.fault == "preset":
                self.index ^= 1
        super().send(packet)


def device(midi):
    clock = Clock()
    return Device(midi, clock=clock.now, pause=clock.advance)


def test_context_and_domains():
    jazz = parameters(model_named("amp", "Jazz Clean"))
    hiwire = parameters(model_named("amp", "Hiwire"))
    assert jazz["amp.bright"]["type"] == "boolean"
    assert hiwire["amp.presence"]["offset"] == jazz["amp.bright"]["offset"]
    assert model_named("ir", "JZ120")["schema"] == model_named("ir", "M1936")["schema"]
    assert parameters(model_named("ir", "JZ120"))["ir.low_cut"]["offset_status"] == "SHARED_SCHEMA"
    enum = dict(type="enum", name="Mode", choices={"2": "A", "4": "B"}, input_range=[2, 4])
    for p, good, bad in [(jazz["amp.bright"], 1, 99), (jazz["amp.bass"], 40, 127), (enum, 4, 3)]:
        validate_value(p, good)
        for value in (bad, True, str(good), float(good)):
            with pytest.raises(ValueError):
                validate_value(p, value)
    midi = Endpoint()
    midi.payload[3] = 6
    with pytest.raises(ValueError):
        device(midi).write_parameter("amp.bright", 1, WriteTrial())
    assert midi.sent == [protocol.LIVE_REQUEST]


def test_offline_commands(monkeypatch, capsys):
    monkeypatch.setattr(cli.mido, "Backend", lambda *a: pytest.fail("offline command touched MIDI"))
    assert cli.main(["parameter", "list", "efx", "--model", "Morning Drv"]) == 0
    assert "efx.volume" in capsys.readouterr().out
    assert cli.main(["model", "list", "amp"]) == 0
    assert cli.main(["model", "select", "amp", "6"]) == 1


@pytest.mark.parametrize("fault,result", [
    (None, "confirmed"), ("ignore", "readback_mismatch"),
    ("model", "unexpected_model_change"), ("preset", "unexpected_preset"), ("timeout", "timeout")])
def test_scoped_readbacks(fault, result):
    midi = Endpoint(fault)
    dev = device(midi)
    trial = WriteTrial()
    with (pytest.raises((RuntimeError, TimeoutError)) if fault else nullcontext()):
        dev.write_parameter("gate.sens", 25, trial)
    assert trial.result == result
    assert [pkt for pkt in midi.sent if pkt[0] == 176] == [bytes((176, 43, 25))]
    assert trial.initial
    if fault == "timeout":
        with pytest.raises(RuntimeError, match="Reopen"):
            dev.live()
    else:
        assert trial.final and len(trial.snapshots) == trial.attempts


def test_reviewed_scope_required_for_normal_write(monkeypatch):
    midi = Endpoint()
    dev = device(midi)
    with pytest.raises(ValueError, match="verification"):
        dev.write_parameter("amp.presence", 50, WriteTrial())
    assert midi.sent == [protocol.LIVE_REQUEST]
    # Simulate a separately reviewed future capability in the in-memory fixture only.
    evidence = model_named("gate", "Noise Gate")["observations"]["gate.sens"]
    for key, value in dict(offset_status="VERIFIED", client_write_status="VERIFIED", input_range=[20, 40]).items():
        monkeypatch.setitem(evidence, key, value)
    trial = WriteTrial()
    dev.write_parameter("gate.sens", 30, trial)
    assert trial.final.blocks["gate"].parameters["Sens"]["core"] == "gate.sens"
    assert trial.final.payload[49] == 30
    with pytest.raises(ValueError, match="range"):
        dev.write_parameter("gate.sens", 41, WriteTrial())


@pytest.mark.parametrize("key,model,value,success", [
    ("efx.type", "Touch Wah", 2, True), ("efx.type", "Touch Wah", 3, True),
    ("efx.type", "Touch Wah", 4, False), ("efx.type", "RC Boost", 2, False),
    ("mod.mode", "S.C.F.", 2, True), ("mod.mode", "S.C.F.", 3, False),
    ("mod.mode", "Flanger", 2, False),
    ("gate.sens", None, 43, True), ("amp.bass", "Jazz Clean", 60, True),
    ("amp.middle", "Hiwire", 35, True), ("amp.bright", "Hiwire", 1, False),
    ("amp.presence", "Hiwire", 50, True), ("amp.bright", "Jazz Clean", 2, False),
    ("delay.repeat", "Analog", 25, True), ("ir.high_cut", "JZ120", 88, True),
    ("ir.high_cut", "G-J15", 88, True), ("patch.level", None, 50, True)])
def test_normal_scoped_cli(monkeypatch, key, model, value, success):
    midi = Endpoint()
    monkeypatch.setattr(cli.transport, "connect", lambda *args: nullcontext(midi))
    if model:
        block = key.split(".")[0]
        midi.payload[catalog()[block]["offset"]] = model_named(block, model)["id_candidate"]
    assert cli.main(["set", key, str(value)]) == int(not success)
    assert len([p for p in midi.sent if p[0] == 176]) == int(success)
