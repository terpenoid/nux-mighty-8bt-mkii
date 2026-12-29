"""Exhaustive offline coverage of the editor's model-specific wire mappings."""
import csv
from collections import Counter
from pathlib import Path

import pytest

from nux import protocol
from nux.blocks import catalog, definitions, parameters
from nux.bluetooth import transport
from nux.bluetooth.scalars import scalar_fields
from nux.demo import DemoTransport
from nux.device import Device, WriteTrial
from nux.models import LiveState
from test_bluetooth_transport import Fake


def cases():
    for block, spec in catalog().items():
        for model in spec["models"]:
            if model["name"]:
                for name, field in parameters(model).items():
                    yield block, model, name, field
    patch = definitions()["patch"]
    yield None, patch, "patch.level", parameters(patch)["patch.level"]


def targets(field):
    if field["type"] == "enum":
        return sorted(map(int, field["choices"]))
    return field["input_range"]


def matrix():
    yield ["block", "model", "parameter", "write_key", "type", "USB mapping",
           "CC decimal", "offset", "raw domain", "offline Bluetooth"]
    for block, model, name, field in cases():
        domain = ("..".join(map(str, targets(field))) if field["type"] == "numeric" else
                  " | ".join(f'{v}={field["choices"][str(v)]}' for v in targets(field)))
        yield [block or "preset", model["name"] if block else "", name, field["write_key"],
               field["type"], field["offset_status"], str(field["cc"]), str(field["offset"]),
               domain, "supported"]


def test_coverage_matrix():
    rows = list(cases())[:-1]
    assert len({(b, m["name"]) for b, m, _, _ in rows}) == 98
    assert Counter(p["type"] for *_, p in rows) == {"numeric": 333, "boolean": 3, "enum": 4}
    assert Counter(p["offset_status"] for *_, p in rows) == {"VERIFIED": 74, "SHARED_SCHEMA": 266}
    path = Path(__file__).resolve().parent / "fixtures/parameters.csv"
    with path.open(encoding="utf-8", newline="") as f:
        assert list(csv.reader(f)) == list(matrix())


@pytest.mark.parametrize("block,model,name,field", [
    pytest.param(b, m, k, f, id=f'{m["name"] if b else "preset"}-{k}')
    for b, m, k, f in cases()
])
def test_catalog_write(monkeypatch, block, model, name, field):
    fake = Fake(monkeypatch)
    amp = DemoTransport()
    offset = field["offset"]
    key = field["write_key"]
    amp.index = offset % 7
    if block:
        # All seven heads must also work while bypassed.
        amp.payload[catalog()[block]["offset"]] = model["id_candidate"] | 64
    values = targets(field)
    amp.payload[offset] = values[-1]

    def respond(packet):
        amp.send(packet)
        if packet[0] == 176:
            return []
        raw = amp.receive(0)
        return [raw[:7] + bytes([48+i]) + raw[7+a:7+b] + b"\xf7"
                for i, (a, b) in enumerate(((0, 50), (50, 100), (100, 128)))]

    fake.respond = respond
    with transport.open_ports(fake.link) as midi:
        dev = Device(midi)
        for target in values:
            before = LiveState(amp.index, bytes(amp.payload))
            scalar = scalar_fields(before)[key]
            assert scalar.block == block and scalar.field == field
            if block:
                assert before.blocks[block].model_name == model["name"]
                assert not before.blocks[block].enabled
            trial = WriteTrial()
            dev.write_parameter(key, target, trial, scalar_sender=midi.send_scalar)
            expected = bytearray(before.payload)
            expected[offset] = target
            assert trial.initial == before and trial.final == LiveState(amp.index, bytes(expected))
            assert trial.result == "confirmed" and trial.attempts == 1
            assert fake.actions[-3:] == [protocol.LIVE_REQUEST, bytes([176, field["cc"], target]),
                                         protocol.LIVE_REQUEST]
        assert len(fake.actions) == 2 + 3 * len(values)


@pytest.mark.parametrize("attribute,bad", [
    ("write_key", None), ("offset_status", "HYPOTHESIS"), ("input_range", None),
    ("cc", None), ("offset", None), ("input_range", 100), ("type", "raw"), ("cc", 128), ("offset", -1), ("cc", 3), ("offset", 3),
    ("cc", 26), ("offset", 30), ("write_key", "amp.middle"),
])
def test_reject_invalid_or_ambiguous_mapping(monkeypatch, attribute, bad):
    from nux.bluetooth import scalars

    def altered(context):
        fields = parameters(context)
        if "amp.bass" in fields:
            if bad is None:
                fields["amp.bass"].pop(attribute)
            else:
                fields["amp.bass"][attribute] = bad
        return fields

    monkeypatch.setattr(scalars, "parameters", altered)
    fields = scalar_fields(Device(DemoTransport()).live())
    assert "amp.bass" not in fields and "gain" in fields
    if bad in (26, 30, "amp.middle"):
        assert "amp.middle" not in fields


def test_unknown_model_and_unknown_value_are_local():
    amp = DemoTransport()
    amp.payload[3] = 63
    amp.payload[84] = 127
    fields = scalar_fields(Device(amp).live())
    assert "gain" not in fields and "patch.level" not in fields
    assert "gate.sens" in fields
