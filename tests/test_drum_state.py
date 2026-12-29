"""Native reader contracts exercised only with captured bytes and fake transports."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import FrozenInstanceError
import json
from pathlib import Path
from threading import Event

import pytest

from nux import cli, protocol, transport
from nux.device import Device
from nux.drum import DrumState, RHYTHMS, RHYTHM_BY_ID
from support import Fake, live, preset

EDITOR = {'B': 'F0 43 58 70 19 02 00 0A 05 32 32 32 00 78 F7', 'E': 'F0 43 58 70 19 02 00 2C 05 32 32 32 00 78 F7'}
REQUEST = bytes.fromhex("F0 43 58 70 19 00 F7")
INITIAL = bytes.fromhex("F0 43 58 70 19 02 00 00 03 32 32 32 00 78 F7")
CONTROL = bytes.fromhex("F0 43 58 70 19 02 00 00 0A 28 37 3C 01 09 F7")
SET = bytes.fromhex("F0 43 58 70 19 01 00 00 0A 28 37 3C 01 09 F7")
REPLY = bytes.fromhex("F0 43 58 70 19 03 01 00 00 00 00 00 00 00 F7")
UNKNOWN = INITIAL[:6] + bytes([127, 99, 126, 125, 124, 123, 127, 127]) + b"\xf7"


@pytest.mark.parametrize("raw,values", [
    (INITIAL, (0, 0, 3, 50, 50, 50, 120)),
    (CONTROL, (0, 0, 10, 40, 55, 60, 137)),
    (UNKNOWN, (127, 99, 126, 125, 124, 123, 16383)),
])
def test_lossless_state(raw, values):
    state = protocol.decode_drum_state(raw)
    assert state.payload == raw[6:-1]
    assert (state.raw_flag, state.rhythm_id, state.volume, state.bass,
            state.middle, state.treble, state.tempo_bpm) == values
    with pytest.raises(FrozenInstanceError):
        state.payload = bytes(8)
    with pytest.raises(ValueError):
        DrumState(bytearray(state.payload))


@pytest.mark.parametrize("segment,raw_id,name", [("B", 10, "Waltz"), ("E", 44, "Slow Rock")])
def test_other_startups(segment, raw_id, name):
    state = protocol.decode_drum_state(bytes.fromhex(EDITOR[segment]))
    assert state.rhythm_id == raw_id
    assert RHYTHM_BY_ID[state.rhythm_id].name == name


@pytest.mark.parametrize("pair,bpm", [("00 00", 0), ("00 7F", 127), ("01 00", 128), ("01 01", 129)])
def test_synthetic_tempo(pair, bpm):
    assert protocol.decode_drum_state(INITIAL[:12] + bytes.fromhex(pair) + b"\xf7").tempo_bpm == bpm


@pytest.mark.parametrize("raw", [
    b"", REQUEST, SET, REPLY, INITIAL[:-1], INITIAL + b"\xf7", live(), preset(0),
    *(INITIAL[:i] + bytes([value]) + INITIAL[i+1:]
      for i, value in [(0, 0), (1, 1), (2, 1), (3, 1), (4, 0x7E), (5, 0), (14, 0)]),
    *(INITIAL[:i] + b"\x80" + INITIAL[i+1:] for i in range(6, 14)),
])
def test_reject_non_state(raw):
    with pytest.raises(ValueError):
        protocol.decode_drum_state(raw)


def test_read_dispatch_and_guitar_isolation():
    assert protocol.DRUM_STATE_REQUEST == REQUEST
    unrelated = [b"\xb0\x4f\x01", b"\xc0\x02", SET, REPLY, live(), preset(0), INITIAL[:-1]]
    midi = Fake(lambda _: [*unrelated, CONTROL])
    midi.queue.append(INITIAL)
    observed = []
    dev = Device(midi, on_event=observed.append)
    dev.last_live = baseline = protocol.snapshot(live(), 12)
    assert not midi.sent
    assert dev.drum_state().payload == CONTROL[6:-1]
    assert dev.last_live is baseline
    assert [event.raw for event in observed] == [INITIAL, *unrelated]
    assert list(dev.events) == observed
    assert midi.sent == [REQUEST]


def test_one_deadline_includes_drain_and_expires_session():
    midi = Fake(lambda _: [REPLY, SET])
    midi.queue.append(INITIAL)
    now = 0
    waits = []
    receive = midi.receive

    def timed_receive(timeout):
        nonlocal now
        waits.append(timeout)
        now += 1
        return receive(timeout)

    midi.receive = timed_receive
    dev = Device(midi, timeout=4, clock=lambda: now)
    with pytest.raises(TimeoutError):
        dev.drum_state()
    assert waits == [0, 0, 2, 1]
    for read in (dev.drum_state, dev.live):
        with pytest.raises(RuntimeError, match="Reopen"):
            read()
    assert midi.sent == [REQUEST]


def test_expired_drain_sends_nothing():
    midi = Fake(lambda _: pytest.fail("request after drain timeout"))
    midi.queue.extend([INITIAL, REPLY])
    ticks = iter([0, 1, 2])
    dev = Device(midi, timeout=2, clock=lambda: next(ticks))
    with pytest.raises(TimeoutError, match="queue"):
        dev.drum_state()
    with pytest.raises(RuntimeError, match="Reopen"):
        dev.drum_state()
    assert not midi.sent


def test_drum_read_serializes_with_guitar_read():
    sent, release, started = Event(), Event(), Event()

    midi = Fake(lambda packet: [INITIAL] if packet == REQUEST else [live()])
    receive = midi.receive

    def wait_for_reply(timeout):
        if timeout and midi.sent == [REQUEST]:
            sent.set()
            assert release.wait(3)
        return receive(timeout)

    midi.receive = wait_for_reply
    dev = Device(midi, timeout=5)

    def guitar():
        started.set()
        return dev.live()

    with ThreadPoolExecutor(max_workers=2) as pool:
        drum = pool.submit(dev.drum_state)
        try:
            assert sent.wait(2)
            other = pool.submit(guitar)
            assert started.wait(2)
            assert not other.done() and midi.sent == [REQUEST]
        finally:
            release.set()
        assert drum.result().payload == INITIAL[6:-1]
        assert other.result() == dev.last_live
    assert midi.sent == [REQUEST, protocol.LIVE_REQUEST]


def test_reviewed_rhythms_match_all_menu_positions_and_recorded_ids():
    rows = (Path(__file__).parent / "fixtures/rhythms.tsv").read_text().splitlines()
    assert len(rows) == len(RHYTHMS) == len(RHYTHM_BY_ID) == 67
    assert len({r.category for r in RHYTHMS}) == 10
    for r, row in zip(RHYTHMS, rows, strict=True):
        category, pos, name, ident = row.split("\t")
        assert (r.category, r.position, r.name, r.raw_id) == (category, int(pos), name, int(ident))
        assert RHYTHM_BY_ID[int(ident)] is r
        assert protocol.drum_rhythm(r.raw_id) == bytes([176, 78, int(ident)])


@pytest.fixture
def connected(monkeypatch):
    midi = Fake(lambda _: [INITIAL])
    monkeypatch.setattr(transport, "connect", lambda *args: nullcontext(midi))
    return midi


def test_cli_state(connected, capsys):
    assert cli.main(["drum", "state"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "Drum Machine", "Rhythm: ROCK 01 — Standard", "Rhythm ID: 0",
        "Volume: 3", "Bass: 50", "Middle: 50", "Treble: 50", "Tempo: 120 BPM",
        "Raw flag: 0x00 (stopped)", "Raw payload: 00 00 03 32 32 32 00 78"]
    assert connected.sent == [REQUEST]


def test_cli_json(connected, capsys):
    assert cli.main(["drum", "state", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "schema_version": 1, "kind": "drum", "payload": list(INITIAL[6:-1]),
        "raw_flag": 0, "rhythm_id": 0, "volume": 3, "bass": 50, "middle": 50,
        "treble": 50, "tempo_bpm": 120,
        "rhythm": {"raw_id": 0, "name": "Standard", "category": "ROCK", "position": 1}}
    assert connected.sent == [REQUEST]


def test_cli_unknown(connected, capsys):
    connected.respond = lambda _: [UNKNOWN]
    assert cli.main(["drum", "state"]) == 0
    text = capsys.readouterr().out
    assert "Rhythm: Unknown" in text and "Rhythm ID: 99" in text and "Playback" not in text
    assert cli.main(["drum", "state", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["rhythm"] is None and data["rhythm_id"] == 99
    assert data["payload"] == list(UNKNOWN[6:-1])


def test_cli_timeout(connected, capsys):
    connected.respond = lambda _: [SET, REPLY]
    assert cli.main(["drum", "state", "--json"]) == 1
    result = capsys.readouterr()
    assert "Timed out" in result.err and not result.out
    assert connected.sent == [REQUEST]


def test_cli_list_and_invalid_actions_stay_offline(monkeypatch, capsys):
    monkeypatch.setattr(cli.mido, "Backend", lambda *a: pytest.fail("unexpected MIDI access"))
    assert cli.main(["drum", "list"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"{r.raw_id:2d}  {r.category} {r.position:02d} — {r.name}" for r in RHYTHMS]
    for action in ("set", "raw", "tap", "tempo", "volume"):
        with pytest.raises(SystemExit) as exc:
            cli.main(["drum", action])
        assert exc.value.code == 2
