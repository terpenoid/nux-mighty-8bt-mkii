"""Lossless Drum Machine state and the reviewed Editor rhythm catalogue."""

from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True, slots=True)
class DrumState:
    """Eight seven-bit data bytes. Unknown values remain available verbatim."""

    payload: bytes

    def __post_init__(self):
        if not isinstance(self.payload, bytes) or len(self.payload) != 8 or max(self.payload) > 127:
            raise ValueError("Expected eight seven-bit drum payload bytes")

    @property
    def raw_flag(self) -> int:
        return self.payload[0]

    @property
    def playing(self) -> bool | None:
        return bool(self.raw_flag) if self.raw_flag in (0, 1) else None

    @property
    def rhythm_id(self) -> int:
        return self.payload[1]

    @property
    def volume(self) -> int:
        return self.payload[2]

    @property
    def bass(self) -> int:
        return self.payload[3]

    @property
    def middle(self) -> int:
        return self.payload[4]

    @property
    def treble(self) -> int:
        return self.payload[5]

    @property
    def tempo_bpm(self) -> int:
        return self.payload[6] * 128 + self.payload[7]


@dataclass(frozen=True, slots=True)
class Rhythm:
    raw_id: int
    category: str
    position: int
    name: str


# Editor menu order. IDs follow reviewed CC78 observations.
RHYTHMS = (
    Rhythm(0, "ROCK", 1, "Standard"),
    Rhythm(1, "ROCK", 2, "Swing Rock"),
    Rhythm(2, "ROCK", 3, "Power Beat"),
    Rhythm(3, "ROCK", 4, "Smooth"),
    Rhythm(4, "ROCK", 5, "Mega Drive"),
    Rhythm(5, "ROCK", 6, "Hard Rock"),
    Rhythm(6, "ROCK", 7, "Boogie"),
    Rhythm(7, "CTRY", 1, "Walk Line"),
    Rhythm(8, "CTRY", 2, "Blue Grass"),
    Rhythm(9, "CTRY", 3, "Country"),
    Rhythm(10, "CTRY", 4, "Waltz"),
    Rhythm(11, "CTRY", 5, "Train"),
    Rhythm(12, "CTRY", 6, "Ctry Rock"),
    Rhythm(13, "CTRY", 7, "Slowly"),
    Rhythm(14, "BLUES", 1, "Slow Blues"),
    Rhythm(15, "BLUES", 2, "Chicago"),
    Rhythm(16, "BLUES", 3, "R&B"),
    Rhythm(17, "BLUES", 4, "Blues Rock"),
    Rhythm(18, "BLUES", 5, "Road Train"),
    Rhythm(19, "BLUES", 6, "Shuffle"),
    Rhythm(20, "METAL", 1, "2X Bass"),
    Rhythm(21, "METAL", 2, "Close Beat"),
    Rhythm(22, "METAL", 3, "Heavy Bass"),
    Rhythm(23, "METAL", 4, "Fast"),
    Rhythm(24, "METAL", 5, "Holy Case"),
    Rhythm(25, "METAL", 6, "Open Hat"),
    Rhythm(26, "METAL", 7, "Epic"),
    Rhythm(27, "FUNK", 1, "Bouns"),
    Rhythm(28, "FUNK", 2, "East Coast"),
    Rhythm(29, "FUNK", 3, "New Mann"),
    Rhythm(30, "FUNK", 4, "R&B Funk"),
    Rhythm(31, "FUNK", 5, "80 Funk"),
    Rhythm(32, "FUNK", 6, "Soul"),
    Rhythm(33, "FUNK", 7, "Uncle Jam"),
    Rhythm(34, "JAZZ", 1, "Blues Jazz"),
    Rhythm(35, "JAZZ", 2, "Classic 1"),
    Rhythm(36, "JAZZ", 3, "Classic 2"),
    Rhythm(37, "JAZZ", 4, "Easy Jazz"),
    Rhythm(38, "JAZZ", 5, "Fast"),
    Rhythm(39, "JAZZ", 6, "Walking"),
    Rhythm(40, "JAZZ", 7, "Smooth"),
    Rhythm(41, "BALD", 1, "Bluesy"),
    Rhythm(42, "BALD", 2, "Grooves"),
    Rhythm(43, "BALD", 3, "Bald Rock"),
    Rhythm(44, "BALD", 4, "Slow Rock"),
    Rhythm(45, "BALD", 5, "Tutorial"),
    Rhythm(46, "BALD", 6, "R&B Bald"),
    Rhythm(47, "BALD", 7, "Gospel"),
    Rhythm(48, "POP", 1, "Beach Side"),
    Rhythm(49, "POP", 2, "Big City"),
    Rhythm(50, "POP", 3, "Funky Pop"),
    Rhythm(51, "POP", 4, "Modern"),
    Rhythm(52, "POP", 5, "School Pop"),
    Rhythm(53, "POP", 6, "Motown"),
    Rhythm(54, "POP", 7, "Resistor"),
    Rhythm(55, "REGGAE", 1, "Sherriff"),
    Rhythm(56, "REGGAE", 2, "Santeria"),
    Rhythm(57, "REGGAE", 3, "Reggae 3"),
    Rhythm(58, "REGGAE", 4, "Reggae 4"),
    Rhythm(59, "REGGAE", 5, "Reggae 5"),
    Rhythm(60, "REGGAE", 6, "Reggae 6"),
    Rhythm(61, "REGGAE", 7, "Reggae 7"),
    Rhythm(62, "ELEC", 1, "Elec 1"),
    Rhythm(63, "ELEC", 2, "Elec 2"),
    Rhythm(64, "ELEC", 3, "Elec 3"),
    Rhythm(65, "ELEC", 4, "ELEC-EDM"),
    Rhythm(66, "ELEC", 5, "ELEC-TECH"),
)
RHYTHM_BY_ID = MappingProxyType({r.raw_id: r for r in RHYTHMS})


@dataclass(frozen=True, slots=True)
class DrumEvent:
    """An observation only, never a state response."""

    field: str
    value: int | bool
    raw: bytes


@dataclass(frozen=True, slots=True)
class DrumFrame:
    timestamp: float
    direction: str
    raw: bytes


@dataclass(frozen=True, slots=True)
class DrumResult:
    operation: str
    requested: int | bool
    status: str
    reason: str
    started: float
    ended: float
    baseline: DrumState | None
    expected: DrumState | None
    attempted: bytes
    sent: bool
    frames: tuple[DrumFrame, ...]
    replies: tuple[float, ...]
    readbacks: tuple[DrumState, ...]
    # For each readback, all (offset, baseline, expected, actual) differences.
    differences: tuple[tuple[tuple[int, int, int, int], ...], ...]

    @property
    def unconfirmed(self) -> bool:
        return bool(self.attempted) and self.status != "confirmed"
