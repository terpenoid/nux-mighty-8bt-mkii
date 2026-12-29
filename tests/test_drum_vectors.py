"""Physical control and editor wire vectors, independent of hardware."""
import pytest
from nux import protocol
from nux.models import PARAMETERS


@pytest.mark.parametrize("cc,offset", [(104, 3), (105, 4), (106, 5)])
def test_eq_and_guitar_isolation(cc, offset):
    assert cc not in PARAMETERS
    for value in (0, 25, 50, 75, 100):
        packet = bytes([176, cc, value])
        assert protocol.decode(packet).kind == "control_change"
        raw = bytearray.fromhex("F0 43 58 70 19 02 00 00 0A 32 32 32 00 78 F7")
        raw[6+offset] = value
        state = protocol.decode_drum_state(bytes(raw))
        assert (state.bass, state.middle, state.treble)[offset-3] == value
        with pytest.raises(ValueError):
            protocol.snapshot(bytes(raw), 12)


def test_event_series():
    for flag in (1, 0, 1, 0):
        assert protocol.decode_drum_event(bytes([176, 77, flag])).value is bool(flag)
    for volume in (8, 10, 18, 20, 8, 5):
        assert protocol.decode_drum_event(bytes([176, 79, volume])).value == volume
    for pair, bpm in [("00 7D", 125), ("00 7F", 127), ("01 00", 128), ("01 09", 137)]:
        raw = bytes.fromhex("F0 43 58 70 7E 02 19 02 " + pair + " 00 00 00 00 F7")
        assert protocol.decode_drum_event(raw).value == bpm
