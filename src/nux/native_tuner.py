"""8BT MIDI telemetry. No audio capture, tuning commands or inferred octave."""
from dataclasses import dataclass

from .protocol import is_tuner_cc

NOTE_CLASSES = ("A", "B♭", "B", "C", "C♯", "D", "E♭", "E", "F", "F♯", "G", "G♯")
STALE_SECONDS = 1.5


@dataclass(frozen=True)
class NativeReading:
    timestamp: float
    status: str
    note: str | None = None
    deviation: int | None = None
    octave: int | None = None
    string_number: int | None = None
    reference_hz: float | None = None
    source: str = "Native Tuner"


class NativeTuner:
    """CCs can arrive independently and unchanged fields need not repeat."""

    def __init__(self):
        self.note = None
        self.active = None
        self.last_event = 0
        self.reading = NativeReading(0, "Waiting for MIDI")

    def feed(self, raw, stamp):
        if not is_tuner_cc(raw) or raw[0] != 0xB0 or stamp < self.last_event:
            return
        self.last_event = stamp
        _, cc, value = raw
        if cc == 112:
            # The 8BT can resume with 112=1 and 115 alone. Keep the class
            # across a quiet interval, never the old deviation.
            if value == 1 and self.active is not True:
                self.reading = NativeReading(stamp, "Waiting for pitch")
            self.active = value == 1
            if value > 1:
                self.note = None
            if not self.active:
                self.reading = NativeReading(stamp, "No signal" if value == 0 else "Unknown state")
        elif cc == 113:
            note = NOTE_CLASSES[value] if value < len(NOTE_CLASSES) else None
            if note != self.note or note is None:
                self.note = note
                if self.active is not False:
                    self.reading = NativeReading(stamp, "Waiting for pitch" if note else "Unknown note")
        elif cc == 115 and self.active is not False:
            if value > 100:
                self.reading = NativeReading(stamp, "Unknown deviation")
            elif self.note or self.active:
                # The first USB attack can lack CC113. Never invent a class.
                status = "pitched" if self.note else "Deviation only"
                self.reading = NativeReading(stamp, status, self.note, value - 50)

    def current(self, now):
        if self.reading.deviation is not None and now - self.reading.timestamp >= STALE_SECONDS:
            # Preserve the class for sparse, change-only telemetry.
            self.reading = NativeReading(now, "Stale · play a note")
        return self.reading
