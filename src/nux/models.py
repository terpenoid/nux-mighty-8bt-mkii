from dataclasses import dataclass
from .blocks import catalog, decode_block


@dataclass(frozen=True)
class Parameter:
    name: str
    cc: int
    limits: tuple[int, int] | None = None
    offset: int | None = None
    writable: bool = False
    event_status: str = "VERIFIED"
    source: str = "Physical control experiment on NGA-8BT"


    @property
    def input_range(self):
        return (0, 100) if self.writable else None

    @property
    def payload_status(self):
        return "VERIFIED" if self.offset is not None else None

    @property
    def outgoing_status(self):
        return "VERIFIED" if self.writable else None


GAIN = Parameter("gain", 23, (0, 100), 27, True)
PARAMETERS = {p.cc: p for p in (
    GAIN, Parameter("level", 24, (0, 100), 28, True), Parameter("tone", 27, (0, 99), 31, True),
    Parameter("delay", 55, (0, 100), 63, True), Parameter("reverb", 62, (0, 99), 71, True), Parameter("drum play/stop", 77, (0, 1)),
    Parameter("drum volume", 79, (0, 100)), Parameter("mic level", 84, (0, 98)), Parameter("mic reverb send", 111, (0, 98)),
)}


READABLE = {p.name: p for p in PARAMETERS.values() if p.offset is not None}
DIRECT_CONTROLS = frozenset(("level", "tone", "delay", "reverb"))
EFFECT_FIELDS = {"delay": 7, "reverb": 8}


@dataclass(frozen=True)
class Snapshot:
    index: int
    payload: bytes

    def __post_init__(self):
        if type(self.index) is not int or not 0 <= self.index <= 6:
            raise ValueError("Preset index must be 0–6")
        if not isinstance(self.payload, bytes) or len(self.payload) != 128 or max(self.payload) > 127:
            raise ValueError("Expected 128 seven-bit payload bytes")

    @property
    def parameters(self):
        return {name: self.payload[p.offset] for name, p in READABLE.items()}

    @property
    def blocks(self):
        return {key: decode_block(key, self.payload) for key in catalog()}

    @property
    def effects(self):
        fields = {}
        for name, offset in EFFECT_FIELDS.items():
            raw = self.payload[offset]
            fields[name] = dict(raw=raw, bypass_candidate=bool(raw & 64), model_id_candidate=raw & 63)
        return fields

    @property
    def gain(self):
        return self.payload[GAIN.offset]


class StoredPreset(Snapshot):
    pass


class LiveState(Snapshot):
    pass


@dataclass(frozen=True)
class Event:
    raw: bytes
    kind: str
    name: str = ""
    value: int | None = None


@dataclass(frozen=True)
class DeviceInfo:
    input_port: str
    output_port: str
    backend: str
