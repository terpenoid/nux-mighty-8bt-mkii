"""Short drum exchanges over simulated Bluetooth MIDI ports."""
import pytest

from nux import protocol as p
from nux.bluetooth.transport import open_ports
from nux.demo import DemoTransport
from nux.device import Device
from nux.drum import RHYTHM_BY_ID
from test_bluetooth_transport import Fake, parts


@pytest.fixture
def link(monkeypatch):
    radio = Fake(monkeypatch)
    amp = DemoTransport()

    def reply(packet):
        amp.send(packet)
        raw = amp.receive(0)
        return [] if raw is None else [raw]

    radio.respond = reply
    with open_ports(radio.link) as midi:
        yield Device(midi, timeout=.08), radio, amp


@pytest.mark.parametrize("rhythm", RHYTHM_BY_ID)
def test_rhythm(link, rhythm):
    dev, radio, amp = link
    amp.drum[1] = int(rhythm == 0)
    result = dev.set_drum_rhythm(rhythm)
    assert result.status == "confirmed" and result.readbacks[-1].rhythm_id == rhythm
    assert radio.actions[2:] == [p.DRUM_STATE_REQUEST, p.drum_rhythm(rhythm), p.DRUM_STATE_REQUEST]
    assert dev.set_drum_rhythm(rhythm).status == "no_op"
    assert len(radio.actions) == 6


@pytest.mark.parametrize("bpm", [60, 127, 128, 200])
@pytest.mark.parametrize("echo", [False, True])
def test_playing_and_stopped(link, bpm, echo):
    dev, radio, amp = link
    reply = radio.respond

    def respond(raw):
        frames = reply(raw)
        if echo and raw != p.DRUM_STATE_REQUEST:
            return [raw, *frames]
        return frames

    radio.respond = respond
    for key, value in (("volume", 7), ("bass", 45), ("middle", 55), ("treble", 48),
                       ("tempo", 80), ("playback", True), ("tempo", bpm), ("playback", False)):
        result = getattr(dev, "set_drum_" + key)(value)
        assert result.status == "confirmed" and result.readbacks == (result.expected,)
        assert result.expected.payload == bytes(amp.drum)
        if key == "tempo":
            assert len(result.replies) == 1
            assert result.expected.payload[:6] == result.baseline.payload[:6]
            assert result.expected.tempo_bpm == value
    assert dev.last_live is None and not amp.drum[0]


def test_unknown_and_wrong_packet(link):
    dev, radio, amp = link
    amp.drum[:] = bytes([127] * 8)
    assert dev.drum_state().payload == bytes(amp.drum)
    assert dev.set_drum_playback(True).status == "rejected"
    amp.drum[0] = 0
    assert dev.set_drum_tempo(90).status == "rejected"
    baseline = dev.drum_state()
    with pytest.raises(PermissionError):
        dev.transport.send_drum(p.drum_volume(1), "bass", 1, baseline)
    assert set(radio.actions[2:]) == {p.DRUM_STATE_REQUEST}


@pytest.mark.parametrize("case", ["ack_only", "malformed", "wrong", "event", "disconnect", "collateral"])
def test_no_retry_after_send(link, case):
    dev, radio, amp = link
    reply = radio.respond
    baseline = dev.drum_state()
    command = p.drum_tempo(baseline, 128)

    def respond(packet):
        if packet == command:
            return [command, p.DRUM_SET_REPLY]
        if command not in radio.actions:
            return reply(packet)
        if case == "disconnect":
            raise OSError("lost route")
        if case == "ack_only":
            return [p.DRUM_SET_REPLY]
        if case == "malformed":
            return [reply(packet)[0][:-2] + b"\xf7"]
        if case == "wrong":
            return parts(0, 12)
        if case == "event":
            return [p.drum_volume(7), *reply(packet)]
        amp.drum[3] += 1
        return reply(packet)

    radio.respond = respond
    result = dev.set_drum_tempo(128, previous=baseline)
    assert result.sent and result.unconfirmed and radio.actions.count(command) == 1
    assert result.status == {"ack_only": "timeout", "event": "context_conflict",
                             "disconnect": "transport_error", "collateral": "collateral_change"}.get(
                                 case, "unconfirmed")


def test_notifications_during_guitar_read(link):
    dev, radio, amp = link
    tap = p.PREFIX + bytes.fromhex("7E 02 19 02 01 00 00 00 00 00 F7")
    a, b, c = parts(0, 12)
    radio.respond = lambda _: [a, tap, b, p.DRUM_SET_REPLY, c]
    assert dev.live().index == 0
    assert [event.raw for event in dev.events] == [tap, p.DRUM_SET_REPLY]


def test_idle_state_between_drain_and_send_cannot_confirm(link):
    dev, radio, amp = link
    radio.link.check = lambda: radio.emit(p.DRUM_STATE_PREFIX + bytes(amp.drum) + b"\xf7")
    with pytest.raises(OSError, match="Pending Bluetooth data"):
        dev.drum_state()
    assert radio.actions == [0, 1]


def test_rejected_tempo_frame_is_visible_before_decode(link, caplog):
    dev, radio, amp = link
    reply = radio.respond
    command = p.drum_tempo(dev.drum_state(), 109)
    unexpected = p.DRUM_STATE_PREFIX + b"\x00\xf7"

    def respond(packet):
        if packet == command:
            amp.send(packet)
            amp.receive(0)
            return []
        if command in radio.actions:
            return [unexpected, *reply(packet)]
        return reply(packet)

    radio.respond = respond
    with caplog.at_level("DEBUG", logger="nux.bluetooth.transport"):
        result = dev.set_drum_tempo(109)
    assert result.unconfirmed and not result.readbacks
    assert radio.actions.count(command) == 1
    assert unexpected.hex(" ") in caplog.text
    assert (p.DRUM_STATE_PREFIX + bytes(amp.drum) + b"\xf7").hex(" ") in caplog.text


@pytest.mark.parametrize("first", [True, False])
def test_tempo_service_interleaved_with_readback(link, first):
    dev, radio, amp = link
    reply = radio.respond
    command = p.drum_tempo(dev.drum_state(), 111)

    def respond(packet):
        frames = reply(packet)
        if packet == command:
            assert frames == [p.DRUM_SET_REPLY]
            return []
        if command in radio.actions:
            frames.insert(0 if first else 1, p.DRUM_SET_REPLY)
        return frames

    radio.respond = respond
    result = dev.set_drum_tempo(111)
    assert result.status == "confirmed" and len(result.replies) == 1
    assert result.readbacks == (result.expected,) and radio.actions.count(command) == 1


# Normalized MIDI observed after stopped 110 -> 111 BPM on the 8BT MKII.
COMBINED = bytes.fromhex("f0 43 58 70 19 03 01 00 43 58 70 19 02 00 1a 23 2d 37 2d 00 6f f7")


@pytest.mark.parametrize("case", ["observed", "playing", "short", "extra", "service",
                                  "header", "collateral", "wrong_bpm", "duplicate"])
def test_combined_tempo_readback(link, case):
    dev, radio, amp = link
    amp.drum[:] = bytes.fromhex("00 1a 23 2d 37 2d 00 6e")
    frame = bytearray(COMBINED)
    if case == "playing":
        amp.drum[0] = frame[13] = 1
    if case in ("service", "header", "collateral", "wrong_bpm"):
        frame[{"service": 6, "header": 12, "collateral": 15, "wrong_bpm": 20}[case]] ^= 1
    if case == "short":
        del frame[7]
    if case == "extra":
        frame.insert(7, 0)
    command = p.drum_tempo(dev.drum_state(), 111)
    reply = radio.respond

    def respond(packet):
        if packet == command:
            return []
        if command in radio.actions:
            return [bytes(frame)] * (2 if case == "duplicate" else 1)
        return reply(packet)

    radio.respond = respond
    result = dev.set_drum_tempo(111)
    assert radio.actions.count(command) == 1
    if case in ("observed", "playing"):
        assert result.status == "confirmed" and result.readbacks == (result.expected,)
        assert result.expected.payload == frame[13:21]
        assert radio.actions[-3:] == [p.DRUM_STATE_REQUEST, command, p.DRUM_STATE_REQUEST]
    else:
        assert result.unconfirmed
        if case == "collateral":
            assert result.status == "collateral_change"


def test_combined_frame_is_not_a_standalone_state(link):
    dev, radio, amp = link
    with pytest.raises(ValueError):
        p.decode_drum_state(COMBINED)
    radio.respond = lambda _: [COMBINED]
    with pytest.raises(ValueError):
        dev.drum_state()


def test_combined_frame_cannot_confirm_cc(link):
    dev, radio, amp = link
    amp.drum[:] = COMBINED[13:21]
    amp.drum[2] = 36
    reply = radio.respond
    radio.respond = lambda packet: ([COMBINED] if packet == p.DRUM_STATE_REQUEST
                                    and p.drum_volume(35) in radio.actions else reply(packet))
    assert dev.set_drum_volume(35).unconfirmed


@pytest.mark.parametrize("case", ["observed", "padding", "missing", "wrong_header", "wrong_volume"])
def test_second_tempo_envelope(link, case):
    dev, radio, amp = link
    amp.drum[:] = bytes.fromhex("00 1a 3c 2d 37 2d 00 51")
    frame = bytearray.fromhex("f0 43 58 70 19 03 01 00 00 00 00 43 58 70 19 02 00 1a 3c 2d 37 2d 00 3c f7")
    if case == "missing":
        del frame[10]
    elif case != "observed":
        frame[{"padding": 9, "wrong_header": 15, "wrong_volume": 18}[case]] ^= 1
    command = p.drum_tempo(dev.drum_state(), 60)
    reply = radio.respond

    def respond(packet):
        if packet == command:
            return []
        return [bytes(frame)] if command in radio.actions else reply(packet)

    radio.respond = respond
    result = dev.set_drum_tempo(60)
    assert radio.actions.count(command) == 1
    if case == "observed":
        assert result.status == "confirmed" and result.readbacks == (result.expected,)
        assert result.expected.payload == bytes.fromhex("00 1a 3c 2d 37 2d 00 3c")
    elif case == "wrong_volume":
        assert result.status == "collateral_change"
    else:
        assert result.unconfirmed and not result.readbacks
