from .drum import DrumEvent, DrumState, RHYTHM_BY_ID
from .models import DIRECT_CONTROLS, READABLE, EFFECT_FIELDS, Event, GAIN, LiveState, PARAMETERS, StoredPreset

PREFIX = bytes.fromhex("F0 43 58 70")
LIVE_REQUEST = PREFIX + bytes.fromhex("0C 00 F7")
DRUM_STATE_REQUEST = PREFIX + bytes.fromhex("19 00 F7")
DRUM_STATE_PREFIX = PREFIX + b"\x19\x02"


def decode_drum_state(raw: bytes) -> DrumState:
    if len(raw) != 15 or not raw.startswith(DRUM_STATE_PREFIX) or raw[-1] != 0xF7:
        raise ValueError("Invalid drum state response")
    return DrumState(bytes(raw[6:14]))


# Observed editor frames. ON and OFF receive the same reply.
TUNER_PREFIX = PREFIX + b"\x6f"
TUNER_QUERY = TUNER_PREFIX + bytes.fromhex("00 00 00 00 00 00 00 00 00 F7")
TUNER_PARAMETERS = TUNER_PREFIX + bytes.fromhex("02 00 00 0A 00 00 00 00 00 F7")
TUNER_ON = TUNER_PREFIX + bytes.fromhex("01 01 00 0A 00 00 00 00 00 F7")
TUNER_OFF = TUNER_PREFIX + bytes.fromhex("01 00 00 0A 00 00 00 00 00 F7")
TUNER_REPLY = TUNER_PREFIX + bytes.fromhex("03 01 00 00 00 00 00 00 00 F7")


def matches_tuner_parameters(raw):
    """Offset 6 is opaque seven-bit data; both framing and other fields are fixed."""
    return (len(raw) == len(TUNER_PARAMETERS) and raw[6] < 0x80
            and raw[:6] == TUNER_PARAMETERS[:6] and raw[7:] == TUNER_PARAMETERS[7:])


def is_tuner_cc(raw):
    return (len(raw) == 3 and raw[0] >> 4 == 0xB
            and 112 <= raw[1] <= 115 and raw[2] < 128)


def bounded(value, maximum):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError(f"Expected integer 0–{maximum}, got {value!r}")
    return value


def bluetooth_save(index):
    """Only for the protected active-slot path. No payload upload."""
    return PREFIX + bytes((0x75, 1, 0x30, bounded(index, 6), 247))


def stored_request(index):
    return PREFIX + bytes((11, 2, bounded(index, 6), 247))


def program_change(index):
    return bytes((192, bounded(index, 6)))


def gain_change(value):
    return bytes((176, GAIN.cc, bounded(value, GAIN.limits[1])))


def direct_change(name, value):
    if name not in DIRECT_CONTROLS:
        raise ValueError("Unsupported direct parameter")
    return bytes((176, READABLE[name].cc, bounded(value, 100)))


def snapshot(raw, command, index=None):
    if len(raw) != 136 or not raw.startswith(PREFIX) or raw[-1] != 247:
        raise ValueError("Invalid snapshot framing, length or prefix")
    if command not in (11, 12) or raw[4:6] != bytes((command, 2)):
        raise ValueError("Unexpected snapshot command or response field")
    if index is not None and raw[6] != index:
        raise ValueError("Unexpected preset index")
    cls = StoredPreset if command == 11 else LiveState
    return cls(raw[6], raw[7:-1])


def decode(raw):
    if len(raw) == 2 and raw[0] == 192 and raw[1] <= 6:
        return Event(raw, "program_change", "preset", raw[1] + 1)
    if len(raw) == 3 and raw[0] == 176 and max(raw[1:]) < 128:
        for effect, cc in EFFECT_FIELDS.items():
            if raw[1] == cc:
                return Event(raw, "control_change", f"{effect} state/model (observed)", raw[2])
        param = PARAMETERS.get(raw[1])
        return Event(raw, "control_change", param.name if param else f"CC {raw[1]}", raw[2])
    return Event(raw, "sysex" if raw.startswith(b"\xf0") else "unknown")


DRUM_SET_REPLY = PREFIX + bytes.fromhex("19 03 01 00 00 00 00 00 00 00 F7")


def decode_drum_event(raw: bytes) -> DrumEvent | None:
    if len(raw) == 3 and raw[0] == 0xB0:
        if raw[1] == 77 and raw[2] in (0, 1):
            return DrumEvent("playback", bool(raw[2]), bytes(raw))
        if raw[1] == 79 and raw[2] < 128:
            return DrumEvent("volume", raw[2], bytes(raw))
    if (len(raw) == 15 and raw[:8] == PREFIX + b"\x7e\x02\x19\x02"
            and max(raw[8:10]) < 128 and raw[10:] == bytes(4) + b"\xf7"):
        return DrumEvent("tempo", raw[8] * 128 + raw[9], bytes(raw))
    return None


def drum_playback(playing: bool) -> bytes:
    if type(playing) is not bool:
        raise ValueError("Expected boolean playback")
    return bytes((176, 77, playing))


def drum_rhythm(raw_id: int) -> bytes:
    if type(raw_id) is not int or raw_id not in RHYTHM_BY_ID:
        raise ValueError("Unknown drum rhythm")
    return bytes((176, 78, raw_id))


def drum_volume(value: int) -> bytes:
    return bytes((176, 79, bounded(value, 100)))


def drum_bass(value: int) -> bytes:
    return bytes((176, 104, bounded(value, 100)))


def drum_middle(value: int) -> bytes:
    return bytes((176, 105, bounded(value, 100)))


def drum_treble(value: int) -> bytes:
    return bytes((176, 106, bounded(value, 100)))


def _tempo_pair(bpm: int) -> bytes:
    if bounded(bpm, 200) < 60:
        raise ValueError("Expected 60–200 BPM")
    return bytes(divmod(bpm, 128))


def drum_tempo(baseline: DrumState, bpm: int) -> bytes:
    """Preserve known playback. Device decides whether a live SET is permitted."""
    if type(baseline) is not DrumState or baseline.playing is None:
        raise ValueError("Expected known drum playback")
    drum_rhythm(baseline.rhythm_id)
    for value in baseline.payload[2:6]:
        bounded(value, 100)
    _tempo_pair(baseline.tempo_bpm)
    return PREFIX + b"\x19\x01" + baseline.payload[:6] + _tempo_pair(bpm) + b"\xf7"
