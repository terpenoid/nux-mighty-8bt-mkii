"""Offline drum transactions with captured frames and adversarial fake queues."""

from concurrent.futures import ThreadPoolExecutor
import importlib.util
from io import StringIO
import json
from threading import Event

import pytest

from nux import protocol as p
from nux.device import Device
from nux.drum import DrumState, RHYTHMS
from test_drum_state import INITIAL, CONTROL, REQUEST, REPLY, SET
from support import Fake, live, preset

TAP = bytes.fromhex("F0 43 58 70 7E 02 19 02 01 09 00 00 00 00 F7")
PLAY = b"\xb0\x4d\x01"
VOL = b"\xb0\x4f\x05"
PC = b"\xc0\x02"
SET137 = INITIAL[:5] + b"\x01" + INITIAL[6:12] + b"\x01\x09\xf7"
TEMPO137 = INITIAL[:12] + b"\x01\x09\xf7"


def changed(offset, value, frame=INITIAL):
    return frame[:6+offset] + bytes([value]) + frame[7+offset:]


def test_observations():
    for cc, value, field in [(77, 1, "playback"), (77, 0, "playback"), (79, 5, "volume")]:
        event = p.decode_drum_event(bytes([176, cc, value]))
        assert (event.field, event.value) == (field, value)
    for flag, expected in [(0, False), (1, True), (2, None), (127, None)]:
        state = p.decode_drum_state(changed(0, flag))
        assert state.playing is expected and state.raw_flag == flag
    assert p.decode_drum_event(TAP).value == 137
    assert p.decode_drum_event(VOL[:2] + b"\x7f").value == 127


@pytest.mark.parametrize("raw", [
    PLAY[:2], PLAY + b"\x00", b"\xb1\x4d\x01", b"\xb0\x4d\x02", b"\xb0\x4f\x80",
    b"\xb1\x4f\x05", TAP[:-1], TAP+b"\xf7", changed(0, 3, TAP), INITIAL, SET, REPLY,
    *(TAP[:i] + bytes([TAP[i] ^ 128]) + TAP[i+1:] for i in range(15)),
])
def test_non_events(raw):
    assert p.decode_drum_event(raw) is None


def test_encoders():
    assert p.drum_playback(True) == PLAY and p.drum_playback(False) == PLAY[:2]+b"\x00"
    for rhythm in RHYTHMS:
        assert p.drum_rhythm(rhythm.raw_id) == bytes([176, 78, rhythm.raw_id])
    for fn, cc in [(p.drum_volume, 79), (p.drum_bass, 104),
                   (p.drum_middle, 105), (p.drum_treble, 106)]:
        for value in (0, 5, 100):
            assert fn(value) == bytes([176, cc, value])
    assert REPLY == p.DRUM_SET_REPLY
    assert p.drum_tempo(p.decode_drum_state(CONTROL), 137) == SET
    base = p.decode_drum_state(changed(1, 44, CONTROL))
    for bpm, pair in [(60, "00 3C"), (127, "00 7F"), (128, "01 00"),
                      (129, "01 01"), (137, "01 09"), (200, "01 48")]:
        assert p.drum_tempo(base, bpm) == SET[:6] + base.payload[:6] + bytes.fromhex(pair+" F7")


@pytest.mark.parametrize("bad", [True, False, None, 5.0, "5", -1, 201])
def test_numeric_validation(bad):
    for fn in (p.drum_rhythm, p.drum_volume, p.drum_bass, p.drum_middle, p.drum_treble,
               lambda x: p.drum_tempo(p.decode_drum_state(INITIAL), x)):
        with pytest.raises(ValueError):
            fn(bad)


def test_limits():
    for fn, bad in [(p.drum_rhythm, 67), (p.drum_volume, 101), (p.drum_bass, 101),
                    (p.drum_middle, 101), (p.drum_treble, 101),
                    (p.drum_playback, 1), (p.drum_playback, 0),
                    (lambda x: p.drum_tempo(p.decode_drum_state(INITIAL), x), 59)]:
        with pytest.raises(ValueError):
            fn(bad)


@pytest.mark.parametrize("offset,value", [
    (0, 2), (1, 67), (2, 101), (3, 101), (4, 101), (5, 101), (6, 2), (7, 59),
])
def test_unsafe_tempo(offset, value):
    link = Fake(lambda _: [changed(offset, value)])
    result = Device(link).set_drum_tempo(137)
    assert result.status == "rejected" and link.sent == [REQUEST]


def test_noop_and_previous_guard():
    link = Fake(lambda _: [INITIAL])
    dev = Device(link)
    assert dev.set_drum_tempo(120).status == "no_op"
    assert dev.set_drum_bass(50).status == "no_op"
    assert dev.set_drum_volume(5, previous=p.decode_drum_state(CONTROL)).status == "context_conflict"
    assert link.sent == [REQUEST]*3


def trial(queue, after=(), stale=()):
    reads = iter(queue)
    link = Fake(lambda packet: next(reads) if packet == REQUEST else after)
    link.queue.extend(stale)
    dev = Device(link, pause=lambda _: None)
    dev.last_live = original = p.snapshot(live(), 12)
    result = dev.set_drum_tempo(137)
    assert dev.last_live is original
    assert [f.raw for f in result.frames if f.direction == "out"] == link.sent
    assert [raw for raw in link.sent if raw != REQUEST] in ([], [SET137])
    return result, link, dev


@pytest.mark.parametrize("early,late", [((), ()), ((REPLY, REPLY), ()), ((), (REPLY,))])
def test_ack_and_stale(early, late):
    other = [b"\xb0\x17\x0a", b"\xf0\x01\xf7", changed(0, 3, TAP)]
    result, link, dev = trial([[INITIAL], [INITIAL], [*late, *other, TEMPO137]], early, [TEMPO137])
    assert result.status == "confirmed" and not result.unconfirmed
    assert result.sent and result.attempted == SET137
    assert result.baseline.payload == INITIAL[6:-1]
    assert result.expected == result.readbacks[-1]
    assert len(result.replies) == len(early)+len(late)
    assert len(result.readbacks) == 2 and result.differences[-1] == ((6, 0, 1, 1), (7, 120, 9, 9))
    assert link.sent == [REQUEST, SET137, REQUEST, REQUEST]
    assert [e.raw for e in dev.events] == [TEMPO137, *early, *late, *other]


def test_readback_failure():
    result, link, _ = trial([[INITIAL]] * 11)
    assert result.status == "readback_mismatch" and result.unconfirmed
    assert len(result.readbacks) == 10
    result, link, _ = trial([[INITIAL], [changed(3, 49, TEMPO137)]])
    assert result.status == "collateral_change" and result.differences[0][0] == (3, 50, 50, 49)
    result, link, dev = trial([[INITIAL], [REPLY]])
    assert result.status == "timeout" and result.unconfirmed and not result.readbacks
    assert dev.set_drum_tempo(137).status == "rejected"
    assert link.sent == [REQUEST, SET137, REQUEST]


@pytest.mark.parametrize("event", [PC, PLAY, VOL, TAP, b"\xc1\x7f", CONTROL])
def test_conflict(event):
    result, link, _ = trial([[INITIAL, event]])
    assert result.status == "context_conflict" and link.sent == [REQUEST]
    result, _, _ = trial([[INITIAL], [TEMPO137, event]])
    assert result.status == "context_conflict" and result.unconfirmed


def test_disconnect_and_expired():
    def respond(packet):
        if packet != REQUEST:
            raise OSError("Disconnected")
        return [INITIAL]
    link = Fake(respond)
    dev = Device(link)
    result = dev.set_drum_tempo(137)
    assert result.status == "transport_error" and result.unconfirmed and not result.sent
    assert dev.set_drum_tempo(137).status == "rejected"
    assert link.sent == [REQUEST, SET137]


def test_serialized():
    wait, release, started = Event(), Event(), Event()
    def respond(packet):
        if packet == VOL:
            wait.set()
            assert release.wait(3)
            return []
        if packet == p.LIVE_REQUEST:
            return [live()]
        return [changed(2, 5) if wait.is_set() else INITIAL]
    link = Fake(respond)
    dev = Device(link)
    def read():
        started.set()
        return dev.live()
    with ThreadPoolExecutor(2) as pool:
        write = pool.submit(dev.set_drum_volume, 5)
        try:
            assert wait.wait(2)
            other = pool.submit(read)
            assert started.wait(2) and not other.done()
        finally:
            release.set()
        assert write.result().status == "confirmed"
        assert other.result() == dev.last_live
    assert link.sent == [REQUEST, VOL, REQUEST, p.LIVE_REQUEST]


def test_session_switch_during_baseline():
    link = Fake(lambda _: [INITIAL])
    dev = Device(link)
    def switch(packet):
        dev.transport = Fake(lambda _: pytest.fail("session changed"))
        return INITIAL
    link.receive = lambda timeout: switch(timeout) if timeout else None
    assert dev.set_drum_tempo(137).status == "context_conflict"
    assert link.sent == [REQUEST]


def test_late_readback():
    now = 0
    link = Fake(lambda packet: [INITIAL if len(link.sent) == 1 else TEMPO137]
                if packet == REQUEST else [])
    receive = link.receive
    def late(timeout):
        nonlocal now
        if timeout and len(link.sent) == 3:
            now += 0.51
        return receive(timeout)
    link.receive = late
    dev = Device(link, clock=lambda: now)
    result = dev.set_drum_tempo(137)
    assert result.unconfirmed and result.status == "timeout"
    assert result.frames[-1].raw == TEMPO137
    assert link.sent == [REQUEST, SET137, REQUEST]
