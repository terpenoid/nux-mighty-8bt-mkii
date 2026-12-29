import math
import random
import wave

import pytest

from nux.audio_tuner import estimate_wav, note_and_cents


def write_pcm(path, signal, *, channels=1, rate=48000, width=2):
    scale = 1 << (8 * width - 1)
    data = bytearray()
    for i in range(rate // 4):
        for ch in range(channels):
            sample = max(-scale, min(scale - 1, round(signal(i / rate, ch) * scale)))
            if width == 1:
                sample += 128
            data.extend(sample.to_bytes(width, "little", signed=width != 1))
    with wave.open(str(path), "wb") as wav:
        wav.setparams((channels, width, rate, 0, "NONE", "not compressed"))
        wav.writeframes(data)
    return path


def tone(hz, amp=0.3):
    return lambda t, ch: amp * math.sin(math.tau * hz * t)


@pytest.mark.parametrize("hz", [80, 82.4069, 108.42, 110, 111.60, 329.6276, 337])
def test_open_strings_and_detuning(tmp_path, hz):
    result = estimate_wav(write_pcm(tmp_path / "tone.wav", tone(hz)))
    assert result.status == "pitched" and result.confidence > 0.98
    assert abs(result.frequency_hz - hz) < 0.15
    assert result.rms_dbfs == pytest.approx(-13.47, abs=0.1)
    assert result.peak_dbfs == pytest.approx(-10.46, abs=0.02)


@pytest.mark.parametrize("fundamental", [0.08, 0])
def test_strong_higher_harmonics(tmp_path, fundamental):
    def pluck(t, ch):
        phase = math.tau * 110 * t
        return fundamental * math.sin(phase) + 0.4 * math.sin(2 * phase) + 0.2 * math.sin(3 * phase)
    result = estimate_wav(write_pcm(tmp_path / "pluck.wav", pluck))
    assert result.frequency_hz == pytest.approx(110, abs=0.15)


@pytest.mark.parametrize("width", [1, 2, 3, 4])
def test_channel_selection_and_pcm_width(tmp_path, width):
    path = write_pcm(tmp_path / "stereo.wav", lambda t, ch: tone(110)(t, ch) * ch,
                     channels=2, width=width, rate=96000)
    assert estimate_wav(path).status == "no_signal"
    assert estimate_wav(path, channel=1).frequency_hz == pytest.approx(110, abs=0.15)


def test_noise_gate_and_clipping(tmp_path):
    noise = random.Random(12)
    path = write_pcm(tmp_path / "noise.wav", lambda t, ch: noise.uniform(-0.1, 0.1))
    result = estimate_wav(path)
    assert result.status == "ambiguous" and result.frequency_hz is None
    path = write_pcm(tmp_path / "quiet.wav", tone(110, 0.0005), width=3)
    assert estimate_wav(path).status == "no_signal"
    assert estimate_wav(path, threshold_dbfs=-80).status == "pitched"
    result = estimate_wav(write_pcm(tmp_path / "clip.wav", tone(110, 1.4)))
    assert result.status == "clipped" and result.frequency_hz is None and result.peak_dbfs == 0


def test_invalid_wav_and_windows(tmp_path):
    path = write_pcm(tmp_path / "bad.wav", tone(110), channels=3)
    with pytest.raises(ValueError, match="mono/stereo"):
        estimate_wav(path)
    path = write_pcm(tmp_path / "mono.wav", tone(110))
    with pytest.raises(ValueError, match="beyond WAV"):
        estimate_wav(path, start_s=1)
    with pytest.raises(ValueError, match="Channel"):
        estimate_wav(path, channel=1)
    data = bytearray(path.read_bytes())
    data[20:22] = b"\x03\x00"  # IEEE float format tag
    path.write_bytes(data)
    with pytest.raises(ValueError, match="unsupported PCM WAV"):
        estimate_wav(path)


def test_mute_with_ringing_harmonic(tmp_path):
    def muted(t, ch):
        if t < 0.09:
            return tone(110)(t, ch)
        return tone(330, 0.01)(t, ch)
    result = estimate_wav(write_pcm(tmp_path / "mute.wav", muted))
    assert result.status == "ambiguous" and result.frequency_hz is None


@pytest.mark.parametrize("hz,status", [(15, "below_range"), (24.9, "below_range"),
                                        (2001, "above_range"), (5100, "above_range")])
def test_out_of_range(tmp_path, hz, status):
    result = estimate_wav(write_pcm(tmp_path / "outside.wav", tone(hz)))
    assert result.status == status and result.frequency_hz is None


@pytest.mark.parametrize("hz,midi,name", [
    (25, 19, "G0"), (25.12, 19, "G0"), (30.8677, 23, "B0"), (73.416, 38, "D2"),
    (82.4069, 40, "E2"), (110, 45, "A2"), (146.832, 50, "D3"), (195.998, 55, "G3"),
    (246.9417, 59, "B3"), (329.6276, 64, "E4"), (440, 69, "A4"),
    (1318.51, 88, "E6"), (1998, 95, "B6"), (2000, 95, "B6"),
])
def test_chromatic_audio_range(tmp_path, hz, midi, name):
    result = estimate_wav(write_pcm(tmp_path / "tone.wav", tone(hz)))
    assert result.status == "pitched"
    reference = 440 * 2 ** ((midi - 69) / 12)
    actual_name, cents = note_and_cents(result.frequency_hz)
    assert actual_name == name
    assert cents == pytest.approx(1200 * math.log2(hz / reference), abs=0.2)


@pytest.mark.parametrize("hz,status", [(1960, "pitched"), (2233, "above_range")])
def test_short_sampled_period(tmp_path, hz, status):
    result = estimate_wav(write_pcm(tmp_path / "tone.wav", tone(hz), rate=8000))
    assert result.status == status
    if status == "pitched":
        assert result.frequency_hz == pytest.approx(hz, abs=.1)


@pytest.mark.parametrize("hz", [25.3, 30.8677, 1318.51, 1980])
def test_chromatic_harmonics(tmp_path, hz):
    def harmonics(t, ch):
        phase = math.tau * hz * t
        return .08 * math.sin(phase) + .35 * math.sin(2 * phase) + .17 * math.sin(3 * phase)
    result = estimate_wav(write_pcm(tmp_path / "partials.wav", harmonics))
    assert result.status == "pitched"
    assert abs(1200 * math.log2(result.frequency_hz / hz)) < 1


@pytest.mark.parametrize("hz,name,cents", [(440, "A4", 0), (110, "A2", 0),
                                         (110 * 2 ** (25 / 1200), "A2", 25),
                                         (329.6275569, "E4", 0), (261.0, "C4", -4.14)])
def test_audio_note_and_cents(hz, name, cents):
    from nux.audio_tuner import note_and_cents
    actual_name, actual_cents = note_and_cents(hz)
    assert actual_name == name
    assert actual_cents == pytest.approx(cents, abs=0.02)


@pytest.mark.parametrize("hz,partials", [(247, 12), (329, 5)])
def test_harmonic_rich_upper_strings_keep_shortest_period(tmp_path, hz, partials):
    def pluck(t, channel):
        phase = math.tau * hz * t
        return 0.08 * sum(math.sin(phase * k) / math.sqrt(k) for k in range(1, partials + 1))

    result = estimate_wav(write_pcm(tmp_path / "upper-string.wav", pluck))
    assert result.status == "pitched"
    assert result.frequency_hz == pytest.approx(hz, abs=0.2)


def test_quiet_period_must_persist_through_decay(tmp_path):
    noise = random.Random(58)

    def decay(t, channel):
        if t >= 0.15:
            return 0.001 * noise.uniform(-1, 1)
        return 0.003 * math.sin(math.tau * 247 * t)

    result = estimate_wav(write_pcm(tmp_path / "decay.wav", decay, width=3))
    assert -60 < result.rms_dbfs < -50
    assert result.status == "ambiguous" and result.frequency_hz is None

    held = estimate_wav(write_pcm(tmp_path / "held.wav", tone(110, 0.003), width=3))
    assert -60 < held.rms_dbfs < -50
    assert held.frequency_hz == pytest.approx(110, abs=0.1)


@pytest.mark.parametrize("hz", [246.94165, 329.62756])
@pytest.mark.parametrize("cents", [-18, 0, 17])
def test_decay_and_native_timing(tmp_path, hz, cents):
    from nux.native_tuner import NativeTuner, STALE_SECONDS
    target = hz * 2 ** (cents / 1200)
    def signal(t, ch):
        phase = math.tau * target * t
        return math.exp(-5*t) * (.2*math.sin(phase) + .3*math.sin(2*phase) + .08*math.sin(3*phase))
    estimate = estimate_wav(write_pcm(tmp_path / "decay.wav", signal, width=3))
    assert estimate.status == "pitched"
    decoder = NativeTuner()
    decoder.feed(bytes([176, 113, 2 if hz < 300 else 7]), 1.02)
    decoder.feed(bytes([176, 115, cents + 50]), 1.08)
    reading = decoder.current(1.2)
    assert reading.note == ("B" if hz < 300 else "E")
    assert abs(1200 * math.log2(estimate.frequency_hz / hz) - reading.deviation) < 2
    assert decoder.current(1.09 + STALE_SECONDS).deviation is None
