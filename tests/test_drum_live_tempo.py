"""Offline live SET validation. No MIDI discovery or wall-clock listening waits."""
from io import StringIO
import json

import pytest

from nux import protocol as p
from nux.demo import DemoTransport
from nux.device import Device
from nux.drum import DrumState
from support import Fake, live

PLAYING = DrumState(bytes.fromhex("01 2C 07 28 37 3C 00 7F"))
STOPPED = DrumState(bytes.fromhex("00 2C 07 28 37 3C 00 7F"))
NEXT = DrumState(bytes.fromhex("01 2C 07 28 37 3C 01 00"))
SET = bytes.fromhex("F0 43 58 70 19 01 01 2C 07 28 37 3C 01 00 F7")
READ = p.DRUM_STATE_REQUEST
STOP = p.drum_playback(False)
ACK = p.DRUM_SET_REPLY


def response(state):
    return p.PREFIX + b"\x19\x02" + state.payload + b"\xf7"


def test_live_pair_boundary_and_demo():
    assert p.drum_tempo(PLAYING, 128) == SET
    assert p.drum_tempo(NEXT, 127) == SET[:12]+b"\x00\x7f\xf7"
    assert p.drum_tempo(STOPPED, 128) == SET[:6]+b"\x00"+SET[7:]
    link = DemoTransport()
    link.drum[:] = PLAYING.payload
    dev = Device(link)
    guitar = dev.live()
    assert dev.set_drum_tempo(127).status == "no_op"
    for previous, wanted in ((PLAYING, NEXT), (NEXT, PLAYING)):
        r = dev.set_drum_tempo(wanted.tempo_bpm, previous=previous)
        assert r.status == "confirmed" and r.readbacks == (wanted,)
        assert r.baseline == previous and r.expected == wanted
        assert dev.drum_state() == wanted and dev.last_live is guitar
    assert dev.live() == guitar


@pytest.mark.parametrize("offset,value", [
    (0, 2), (1, 67), (2, 101), (3, 101), (4, 101), (5, 101), (6, 3), (7, 0),
])
def test_invalid_live_baseline(offset, value):
    bad = DrumState(PLAYING.payload[:offset]+bytes([value])+PLAYING.payload[offset+1:])
    with pytest.raises(ValueError):
        p.drum_tempo(bad, 128)
    link = Fake(lambda _: [response(bad)])
    assert Device(link).set_drum_tempo(128, previous=bad).status == "rejected"
    assert link.sent in ([], [READ])


def trial(reads, after=(), cancelled=None):
    replies = iter(reads)
    link = Fake(lambda packet: next(replies) if packet == READ else after)
    dev = Device(link, pause=lambda _: None)
    dev.last_live = guitar = p.snapshot(live(), 12)
    result = dev.set_drum_tempo(128, previous=PLAYING, cancelled=cancelled)
    assert dev.last_live is guitar
    assert [out for out in link.sent if out != READ] in ([], [SET])
    return result, link.sent


def test_noop():
    link = Fake(lambda _: [response(PLAYING)])
    result = Device(link).set_drum_tempo(127, previous=PLAYING)
    assert result.status == "no_op" and link.sent == [READ]


@pytest.mark.parametrize("early,late", [((), ()), ((ACK, ACK), ()), ((), (ACK,))])
def test_single_live_set_delayed_read(early, late):
    r, sent = trial([[response(PLAYING)], [response(PLAYING)], [*late, response(NEXT)]], early)
    assert r.status == "confirmed" and sent == [READ, SET, READ, READ]
    assert r.readbacks == (PLAYING, NEXT) and len(r.replies) == len(early)+len(late)
    assert r.differences[-1] == ((6, 0, 1, 1), (7, 127, 0, 0))


@pytest.mark.parametrize("packets", [
    [response(STOPPED)], [response(PLAYING), STOP], [STOP, response(PLAYING)],
    [response(PLAYING), response(STOPPED)], [response(PLAYING), b"\xc0\x02"],
])
def test_stale_or_physical_stop_before_send(packets):
    result, sent = trial([packets])
    assert result.status == "context_conflict" and sent == [READ]
    assert not result.attempted


def test_cancel_after_baseline():
    result, sent = trial([[response(PLAYING)]], cancelled=lambda: True)
    assert result.status == "context_conflict" and sent == [READ]


def test_conflict_or_timeout_after_send():
    for actual in (STOPPED, DrumState(bytes.fromhex("01 2C 08 28 37 3C 01 00"))):
        r, sent = trial([[response(PLAYING)], [response(actual)]])
        assert r.status == "collateral_change" and r.unconfirmed and sent == [READ, SET, READ]
    r, sent = trial([[response(PLAYING)], [response(NEXT), STOP]])
    assert r.status == "context_conflict" and r.unconfirmed and sent == [READ, SET, READ]
    r, sent = trial([[response(PLAYING)], [ACK]])
    assert r.status == "timeout" and r.unconfirmed and sent == [READ, SET, READ]


def test_unexpected_start_and_disconnect():
    responses = iter([[response(STOPPED)], [response(NEXT)]])
    link = Fake(lambda packet: next(responses) if packet == READ else [])
    result = Device(link).set_drum_tempo(128)
    assert result.status == "collateral_change" and len(link.sent) == 3

    def disconnect(packet):
        if packet == SET:
            raise OSError("Disconnected")
        return [response(PLAYING)]
    link = Fake(disconnect)
    result = Device(link).set_drum_tempo(128, previous=PLAYING)
    assert result.status == "transport_error" and result.unconfirmed and link.sent == [READ, SET]


def test_already_queued_stopped_snapshot_blocks_tempo():
    link = Fake(lambda _: [response(PLAYING)])
    link.queue.append(response(STOPPED))
    r = Device(link).set_drum_tempo(128, previous=PLAYING)
    assert r.status == "context_conflict" and link.sent == [READ]


def test_unexpected_third_tempo_aborts():
    other = DrumState(PLAYING.payload[:6] + bytes([0, 99]))
    r, sent = trial([[response(PLAYING)], [response(other)]])
    assert r.status == "context_conflict" and r.unconfirmed and sent == [READ, SET, READ]


def test_ordinary_live_domain_and_stale_guard():
    link = DemoTransport()
    link.drum[:] = PLAYING.payload
    dev = Device(link)
    for bpm in range(60, 201):
        r = dev.set_drum_tempo(bpm)
        assert r.status == "confirmed"
        assert r.attempted == p.drum_tempo(PLAYING, bpm)
        assert r.readbacks[-1].payload[:6] == PLAYING.payload[:6]
    prior = dev.drum_state()
    link.drum[0] = 0
    r = dev.set_drum_tempo(125, previous=prior)
    assert r.status == "context_conflict" and not r.attempted
    assert dev.drum_state().playing is False
    link.queue.append(response(PLAYING))
    assert dev.set_drum_tempo(125).status == "context_conflict"
