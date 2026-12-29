"""Monophonic pitch and level analysis of integer PCM audio."""
import math
import struct
import wave
from dataclasses import dataclass
from operator import mul
from typing import Literal

MIN_HZ = 25.0
MAX_HZ = 2000.0
DEFAULT_THRESHOLD_DBFS = -60.0
MIN_PERIODICITY = 0.85
# One reference per bin; stagger the phase so high notes cannot repeatedly
# land on the same sample phase. Every candidate uses at most 128 pairs.
_REFERENCE_POSITIONS = tuple((i + (i * 79 % 128) / 128) / 128 for i in range(128))


@dataclass(frozen=True)
class PitchEstimate:
    status: Literal["pitched", "no_signal", "ambiguous", "clipped", "below_range", "above_range"]
    frequency_hz: float | None
    rms_dbfs: float
    peak_dbfs: float
    confidence: float  # Normalized periodicity, not a calibrated probability.


def _dbfs(amplitude):
    return 20 * math.log10(amplitude) if amplitude else -math.inf


def _short_sine_period(samples, rate):
    # Near Nyquist, linear interpolation between samples can favor an integer
    # multiple of the true delay. A sinusoid obeys x[n-1]+x[n+1]=2*cos(w)*x[n].
    # First differences remove DC; require the recurrence to fit the waveform.
    diff = [b - a for a, b in zip(samples, samples[1:])]
    middle = diff[1:-1]
    neighbors = [a + b for a, b in zip(diff, diff[2:])]
    energy = sum(map(mul, middle, middle))
    if not energy:
        return None
    coefficient = sum(map(mul, middle, neighbors)) / energy
    if abs(coefficient) >= 2:
        return None
    residual = sum((a - coefficient * b) ** 2 for a, b in zip(neighbors, middle))
    if residual > 0.001 * energy:
        return None
    return rate * math.acos(coefficient / 2) / math.tau, 1 - residual / energy


def _lag_correlation(samples, mean, lag, *, check_ends=False):
    whole = int(lag)
    fraction = lag - whole
    span = len(samples) - whole - 1
    positions = [int(f * span) for f in _REFERENCE_POSITIONS]
    ref = [samples[i] - mean for i in positions]
    shifted = [samples[i + whole] - mean +
               fraction * (samples[i + whole + 1] - samples[i + whole]) for i in positions]
    # Score each end independently so a loud attack cannot mask a noisy tail.
    if check_ends:
        half = len(ref) // 2
        return min(_correlation(ref[:half], shifted[:half]), _correlation(ref[half:], shifted[half:]))
    return _correlation(ref, shifted)


def _correlation(a, b):
    norm = math.sqrt(sum(map(mul, a, a)) * sum(map(mul, b, b)))
    return sum(map(mul, a, b)) / norm if norm else 0.0


def _period(samples, rate, *, confirm=False):
    # Each period repeats an upward crossing of the mean. Compare candidate
    # delays from a steep crossing (least timing jitter) near the start.
    mean = sum(samples) / len(samples)
    crossings = [i + (mean - a) / (b - a)
                 for i, (a, b) in enumerate(zip(samples, samples[1:])) if a <= mean < b]
    if len(crossings) < 2:
        return None, 0.0
    if crossings[-1] - crossings[0] < 12 * (len(crossings) - 1):
        sine = _short_sine_period(samples, rate)
        if sine is not None:
            return sine
    first = crossings[0]
    anchors = (c for c in crossings if c <= first + len(samples) / 8)
    anchor = max(anchors, key=lambda c: samples[int(c) + 1] - samples[int(c)])
    last_lag = len(samples) / 2 + 1
    peaks = []
    for crossing in crossings:
        lag = crossing - anchor
        if lag < 2:
            continue
        if lag > last_lag:
            break
        score = _lag_correlation(samples, mean, lag)
        # A plucked string changes waveform as its harmonics decay. A crossing
        # is a candidate delay; refine a promising match around that crossing.
        if MIN_PERIODICITY <= score < 0.998:
            delta = max(0.5, lag * 0.01)
            left = _lag_correlation(samples, mean, lag - delta)
            right = _lag_correlation(samples, mean, lag + delta)
            curvature = 2 * score - left - right
            if curvature > 0:
                shift = max(-1, min(1, (right - left) / (2 * curvature)))
                trial = lag + shift * delta
                refined = _lag_correlation(samples, mean, trial)
                if refined > score:
                    lag, score = trial, refined
        peaks.append((lag, score))
        # No later peak can improve a nearly perfect match by the tie margin.
        if score >= 0.998:
            break
    if not peaks:
        return None, 0.0
    best = max(score for _, score in peaks)
    lag, score = next(p for p in peaks if p[1] >= best - 0.002)
    if score < MIN_PERIODICITY:
        return None, max(0.0, score)

    # Average crossing timing over multiple cycles of the selected period.
    # Use a nearby repeat only if it lands within a quarter of one period.
    cycles = min(12, int((crossings[-1] - anchor) / lag))
    if cycles > 1:
        expected = anchor + cycles * lag
        repeat = min(crossings, key=lambda c: abs(c - expected))
        if abs(repeat - expected) < lag / 4:
            lag = (repeat - anchor) / cycles
    # Recheck the final delay across several cycles: a short stretch of
    # ringing can correlate at one lag but lose phase after a few repeats.
    if lag < 2:
        return None, 0.0
    repeats = min(3, max(1, int(last_lag / lag)))
    # Allow ordinary changes in harmonic balance at either end while
    # rejecting a tail that has lost periodicity altogether.
    if _lag_correlation(samples, mean, lag, check_ends=True) < 0.75:
        return None, 0.0
    score = min(score, _lag_correlation(samples, mean, lag))
    if confirm:
        score = min(score, _lag_correlation(samples, mean, repeats * lag))
    if score < MIN_PERIODICITY:
        return None, max(0.0, score)
    return rate / lag, min(1.0, score)


def estimate_wav(path, *, start_s=0.0, duration_s=0.2, channel=0,
                 threshold_dbfs=DEFAULT_THRESHOLD_DBFS) -> PitchEstimate:
    """Analyze one 80–1000 ms window of a steady note on a zero-based channel.

    Supports mono/stereo integer PCM, 8/16/24/32-bit containers. The RMS gate
    applies to recorded digital level (USB Dry Out for an amp recording).
    A rail hit takes precedence over the gate. Confidence is zero when gated.
    """
    if not math.isfinite(start_s) or start_s < 0 or not 0.08 <= duration_s <= 1.0:
        raise ValueError("Expected nonnegative start and a window of 0.08–1.0 seconds")
    try:
        with wave.open(str(path), "rb") as wav:
            channels, width, rate, frames, compression, _ = wav.getparams()
            if compression != "NONE" or channels not in (1, 2) or width not in (1, 2, 3, 4):
                raise ValueError("Expected mono/stereo 8/16/24/32-bit integer PCM WAV")
            if rate < 8000:
                raise ValueError("Expected PCM sample rate of at least 8000 Hz")
            if type(channel) is not int or not 0 <= channel < channels:
                raise ValueError("Channel index outside WAV channel range")
            start, count = round(start_s * rate), round(duration_s * rate)
            if start + count > frames:
                raise ValueError("Requested analysis window extends beyond WAV")
            wav.setpos(start)
            data = wav.readframes(count)
    except (EOFError, wave.Error, struct.error) as exc:
        raise ValueError(f"Invalid or unsupported PCM WAV: {exc}") from exc
    if len(data) != count * channels * width:
        raise ValueError("Truncated PCM window")
    return estimate_pcm(data, rate=rate, channels=channels, width=width, channel=channel,
                        threshold_dbfs=threshold_dbfs)


def estimate_pcm(data, *, rate, channels, width, channel=0,
                 threshold_dbfs=DEFAULT_THRESHOLD_DBFS) -> PitchEstimate:
    """Analyze an interleaved little-endian PCM window, using one channel."""
    if channels not in (1, 2) or width not in (1, 2, 3, 4) or rate < 8000:
        raise ValueError("Unsupported integer PCM format")
    if type(channel) is not int or not 0 <= channel < channels:
        raise ValueError("Channel index outside PCM channel range")
    count, trailing = divmod(len(data), channels * width)
    if trailing or not round(0.08 * rate) <= count <= rate:
        raise ValueError("Expected 80–1000 ms of complete PCM frames")
    if not math.isfinite(threshold_dbfs) or threshold_dbfs > 0:
        raise ValueError("Expected a finite RMS threshold at or below 0 dBFS")
    scale = 1 << (8 * width - 1)
    samples = []
    for i in range(channel * width, len(data), channels * width):
        sample = int.from_bytes(data[i:i + width], "little", signed=width != 1)
        samples.append(sample - 128 if width == 1 else sample)
    low, high = min(samples), max(samples)
    rms = _dbfs(math.sqrt(sum(s * s for s in samples) / count) / scale)
    peak = _dbfs(max(-low, high) / scale)
    # S32_LE Dry Out has 24 significant bits, left aligned.
    rail_step = 256 if width == 4 else 1
    if low == -scale or high >= scale - rail_step:
        return PitchEstimate("clipped", None, rms, peak, 0.0)
    if rms < threshold_dbfs:
        return PitchEstimate("no_signal", None, rms, peak, 0.0)
    # A short attack or mute can leave a ringing overtone. Require sustained
    # energy: a 20 dB swing between quarter-window RMS levels is ambiguous.
    powers = []
    for part in range(4):
        quarter = samples[part * count // 4:(part + 1) * count // 4]
        powers.append(sum(s * s for s in quarter) / len(quarter))
    if max(powers) > 100 * min(powers):
        return PitchEstimate("ambiguous", None, rms, peak, 0.0)
    hz, confidence = _period(samples, rate, confirm=True)
    if hz is None:
        return PitchEstimate("ambiguous", None, rms, peak, confidence)

    # At 25 Hz each half of the live frame contains 2.5 cycles. For a lower
    # candidate or a shorter offline window, overlap the stability checks.
    check_length = max(count // 2, math.ceil(2.2 * rate / hz))
    if check_length < count:
        for part in (samples[:check_length], samples[-check_length:]):
            local_hz, local_confidence = _period(part, rate)
            if local_hz is None or abs(12 * math.log2(local_hz / hz)) > 0.5:
                return PitchEstimate("ambiguous", None, rms, peak, 0.0)
            confidence = min(confidence, local_confidence)
    # Apply the inclusive limits at the precision used by the Hz readout.
    if round(hz, 2) < MIN_HZ:
        return PitchEstimate("below_range", None, rms, peak, confidence)
    if round(hz, 2) > MAX_HZ:
        return PitchEstimate("above_range", None, rms, peak, confidence)
    return PitchEstimate("pitched", hz, rms, peak, confidence)


def note_and_cents(hz):
    """Nearest equal-tempered note and signed cents relative to it (A4 = 440 Hz)."""
    if not math.isfinite(hz) or hz <= 0:
        raise ValueError("Expected a positive finite frequency")
    position = 69 + 12 * (math.log2(hz) - math.log2(440))
    nearest = math.floor(position + 0.5)
    name = ("C", "C♯", "D", "E♭", "E", "F", "F♯", "G", "G♯", "A", "B♭", "B")[nearest % 12]
    return f"{name}{nearest // 12 - 1}", (position - nearest) * 100
