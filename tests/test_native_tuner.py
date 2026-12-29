"""MIDI replay and synthetic transitions. No ports or capture devices."""
import json
import math
from pathlib import Path
from statistics import median

import pytest

from nux import protocol as p
from nux.audio_tuner import estimate_wav, note_and_cents
from nux.bluetooth.transport import open_ports
from nux.device import Device
from nux.native_tuner import NativeTuner, STALE_SECONDS
from test_bluetooth_transport import Fake, parts


def cc(number, value):
    return bytes([176, number, value])


@pytest.mark.parametrize("note,code,midi", [
    ("E2", 7, 40), ("A2", 0, 45), ("D3", 5, 50), ("G3", 10, 55),
    ("B3", 2, 59), ("E3", 7, 52), ("E4", 7, 64),
])
@pytest.mark.parametrize("offset", [-23, 0, 24])
def test_candidate_scale(note, code, midi, offset):
    hz = 440 * 2 ** ((midi - 69 + offset / 100) / 12)
    name, cents = note_and_cents(hz)
    decoder = NativeTuner()
    decoder.feed(cc(113, code), 1)
    decoder.feed(cc(115, offset + 50), 2)
    result = decoder.current(2)
    assert name == note and result.note == name[:-1]
    assert result.deviation == pytest.approx(cents, abs=.01)
    assert result.octave is result.reference_hz is result.string_number is None


def test_order_duplicates_silence_and_stale():
    d = NativeTuner()
    for frame in (cc(115, 21), cc(113, 12), cc(115, 50), cc(114, 4), cc(112, 1),
                  b"\xbf\x71\x00", b"\xb0\x71", cc(115, 127)):
        d.feed(frame, 1)
        assert not d.current(1).note
    d.feed(cc(113, 0), 2)
    d.feed(cc(115, 21), 2)
    d.feed(cc(115, 21), 3)
    assert d.current(4).deviation == -29
    d.feed(cc(113, 2), 4)
    d.feed(cc(115, 40), 3)
    assert not d.current(4).note
    d.feed(cc(115, 50), 5)
    assert d.current(5).note == "B"
    assert not d.current(5 + STALE_SECONDS).note
    d.feed(cc(112, 0), 7)
    d.feed(cc(115, 41), 8)
    assert not d.current(8).note


def test_bluetooth_mixed_and_scoped(monkeypatch):
    fake = Fake(monkeypatch)
    frames = parts()
    fake.respond = {p.TUNER_QUERY: [cc(112, 1), p.TUNER_PARAMETERS],
                    p.TUNER_ON: [cc(113, 2), p.TUNER_REPLY, cc(115, 50)],
                    p.stored_request(0): [frames[0], cc(115, 50), *frames[1:]],
                    p.TUNER_OFF: [cc(112, 0), p.TUNER_REPLY]}.__getitem__
    with open_ports(fake.link) as midi:
        dev = Device(midi)
        for raw in (p.TUNER_OFF, p.TUNER_ON, p.TUNER_REPLY, p.TUNER_ON[:-2] + b"\x01\xf7"):
            with pytest.raises(PermissionError):
                midi.send_tuner(raw)
        for opening in (True, False):
            assert dev.request_tuner(opening, sent=lambda _: None, cancelled=lambda: False) == p.TUNER_REPLY
            if opening:
                dev.stored(0)
        assert [e.raw[1] for e in dev.events if p.is_tuner_cc(e.raw)] == [112, 113, 115, 115, 112]
        with pytest.raises(PermissionError):
            midi.send_tuner(p.TUNER_OFF)


@pytest.mark.parametrize("reply", [p.TUNER_REPLY, p.TUNER_PARAMETERS[:-2] + b"\x01\xf7",
                                   p.TUNER_PARAMETERS[:6] + b"\x01" + p.TUNER_PARAMETERS[7:]])
def test_unknown_settings_never_write(monkeypatch, reply):
    fake = Fake(monkeypatch)
    fake.respond = lambda _: [reply]
    with open_ports(fake.link) as midi, pytest.raises(ValueError):
        Device(midi).request_tuner(True, sent=lambda _: None, cancelled=lambda: False)
    assert fake.actions[2:-2] == [p.TUNER_QUERY]


def test_on_timeout_allows_one_owned_close(monkeypatch):
    fake = Fake(monkeypatch)
    fake.respond = {p.TUNER_QUERY: [p.TUNER_PARAMETERS], p.TUNER_ON: [],
                    p.TUNER_OFF: [p.TUNER_REPLY]}.__getitem__
    with open_ports(fake.link) as midi:
        dev = Device(midi, timeout=.04)
        with pytest.raises(TimeoutError):
            dev.request_tuner(True, sent=lambda _: None, cancelled=lambda: False)
        dev.request_tuner(False, sent=lambda _: None, cancelled=lambda: False)
        assert fake.actions[2:] == [p.TUNER_QUERY, p.TUNER_ON, p.TUNER_OFF]
        with pytest.raises(PermissionError):
            midi.send_tuner(p.TUNER_OFF)


def test_bluetooth_resumes_same_class_without_repeating_cc113():
    # First physical Bluetooth tuner log, 03:37:38.931 to 03:37:44.503.
    d = NativeTuner()
    d.feed(cc(113, 5), 38.931)
    d.feed(cc(112, 0), 42.210)
    assert d.current(44).status == "No signal"
    d.feed(cc(112, 1), 44.473)
    assert not d.reading.note
    d.feed(cc(115, 47), 44.473)
    assert (d.reading.note, d.reading.deviation) == ("D", -3)
    d.feed(cc(115, 48), 44.503)
    assert d.reading.deviation == -2
    d.feed(cc(112, 0), 45)
    d.feed(cc(115, 60), 45.1)
    assert not d.reading.note
    d.feed(cc(112, 1), 46)
    d.feed(cc(113, 7), 46)
    d.feed(cc(115, 51), 46)
    assert (d.reading.note, d.reading.deviation) == ("E", 1)


def test_usb_first_attack_without_note():
    # USB input at 13:10:14.700. The first CC113 only arrived at 13:10:30.834.
    d = NativeTuner()
    d.feed(cc(112, 1), 1)
    d.feed(cc(115, 36), 1)
    assert d.reading.note is None and d.reading.deviation == -14
    assert d.current(1 + STALE_SECONDS).deviation is None
    d.feed(cc(115, 50), 3)
    assert d.reading.note is None and d.reading.deviation == 0
    d.feed(cc(112, 0), 4)
    assert d.reading.deviation is None
    d.feed(cc(112, 1), 5)
    d.feed(cc(113, 5), 5)
    assert d.reading.deviation is None
    d.feed(cc(115, 54), 6)
    assert d.reading.note == "D" and d.reading.deviation == 4
