"""Wire contracts from the paired editor captures, exercised without MIDI ports."""
from collections import deque

import pytest

from nux import protocol
from nux.device import Device

QUERY = bytes.fromhex("F0 43 58 70 6F 00 00 00 00 00 00 00 00 00 F7")
PARAMETERS = bytes.fromhex("F0 43 58 70 6F 02 00 00 0A 00 00 00 00 00 F7")
ON = bytes.fromhex("F0 43 58 70 6F 01 01 00 0A 00 00 00 00 00 F7")
OFF = bytes.fromhex("F0 43 58 70 6F 01 00 00 0A 00 00 00 00 00 F7")
REPLY = bytes.fromhex("F0 43 58 70 6F 03 01 00 00 00 00 00 00 00 F7")


class Script:
    info = None

    def __init__(self, replies):
        self.replies = replies
        self.sent = []
        self.incoming = deque()
        self.elapsed = 0.
        self.progress = []
        self.dev = Device(self, timeout=.05, clock=lambda: self.elapsed, pause=self.advance)

    def advance(self, seconds):
        self.elapsed += seconds

    def send(self, packet):
        self.sent.append(packet)
        self.incoming.extend(self.replies.get(packet, ()))

    def receive(self, timeout):
        return self.incoming.popleft() if self.incoming else None

    def request(self, opening=True, cancelled=lambda: False):
        return self.dev.request_tuner(opening, sent=self.progress.append, cancelled=cancelled)


def test_serial_exchange_preserves_unsolicited_events_and_duplicates():
    cc = bytes.fromhex("B0 73 34")
    other = bytes.fromhex("F0 7D 05 F7")
    wire = Script({QUERY: [cc, cc, other, PARAMETERS], ON: [REPLY], OFF: [REPLY]})
    assert wire.request() == REPLY
    assert wire.request(False) == REPLY
    assert wire.sent == wire.progress == [QUERY, ON, OFF]
    assert [e.raw for e in wire.dev.events] == [cc, cc, other, PARAMETERS, REPLY, REPLY]


@pytest.mark.parametrize("opening,replies,expected,error", [
    (True, {}, [QUERY], TimeoutError),
    (True, {QUERY: [PARAMETERS]}, [QUERY, ON], TimeoutError),
    (False, {}, [OFF], TimeoutError),
    (True, {QUERY: [REPLY, PARAMETERS]}, [QUERY], ValueError),
    (True, {QUERY: [PARAMETERS], ON: [PARAMETERS]}, [QUERY, ON], ValueError),
    (False, {OFF: [REPLY[:-2] + b"\x01\xf7"]}, [OFF], ValueError),
])
def test_no_retry_or_unvalidated_next_step(opening, replies, expected, error):
    wire = Script(replies)
    wire.incoming.extend([PARAMETERS, REPLY])  # stale replies before this request
    with pytest.raises(error):
        wire.request(opening)
    assert wire.sent == wire.progress == expected


@pytest.mark.parametrize("opaque", [0x00, 0x01, 0x45, 0x7f])
def test_open_requires_known_inactive_context(opaque):
    response = PARAMETERS[:6] + bytes([opaque]) + PARAMETERS[7:]
    wire = Script({QUERY: [response], ON: [REPLY]})
    if opaque:
        with pytest.raises(ValueError, match="already be active"):
            wire.request()
        assert wire.sent == [QUERY]
        return
    assert wire.request() == REPLY
    assert wire.sent == wire.progress == [QUERY, ON]


@pytest.mark.parametrize("bad", [
    *(PARAMETERS[:i] + bytes([value ^ 1]) + PARAMETERS[i+1:]
      for i, value in enumerate(PARAMETERS) if i != 6),
    PARAMETERS[:6] + bytes([0x80]) + PARAMETERS[7:],
    PARAMETERS[:-1], PARAMETERS[:-2] + PARAMETERS[-1:], PARAMETERS + bytes([0]),
])
def test_bad_parameter_frame_aborts_even_if_valid_reply_follows(bad):
    wire = Script({QUERY: [bad, PARAMETERS], ON: [REPLY]})
    with pytest.raises(ValueError, match="Unexpected tuner reply"):
        wire.request()
    assert wire.sent == wire.progress == [QUERY]


def test_cancel_between_query_and_on():
    wire = Script({QUERY: [PARAMETERS]})
    with pytest.raises(InterruptedError):
        wire.request(cancelled=lambda: any(e.raw == PARAMETERS for e in wire.dev.events))
    assert wire.sent == [QUERY]


@pytest.mark.parametrize("packet,match", [
    ("B0 70 00", True), ("BF 73 7F", True), ("B1 72 03", True),
    ("90 73 20", False), ("B0 74 01", False), ("B0 6F 01", False),
    ("B0 73 FF", False), ("B0 73", False), ("F0 70 73 F7", False),
])
def test_raw_cc_filter(packet, match):
    assert protocol.is_tuner_cc(bytes.fromhex(packet)) is match
