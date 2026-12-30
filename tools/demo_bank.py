"""Build the in-memory Demo bank from named editor controls, without device data."""
import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))

from nux.blocks import catalog, definitions, model_named, parameters, target_value, validate_value
from nux.models import StoredPreset

OUTPUT = ROOT / "src/nux/demo_bank.json"


@dataclass(frozen=True)
class Tone:
    name: str
    level: int
    bypass: tuple[str, ...]
    blocks: dict


def block(model, **controls):
    return model, controls


TONES = (
    Tone("Crystal Clean", 73, ("gate", "mod", "delay"), dict(
        gate=block("Noise Gate", sens=22, decay=45),
        efx=block("Rose Comp", sustain_11=34, level=56),
        amp=block("Jazz Clean", gain=32, master=68, bass=46, middle=53, treble=62, bright=1),
        ir=block("JZ120", level=54, low_cut=12, high_cut=89),
        mod=block("CE-2", rate_2f=24, depth=32),
        delay=block("Analog", time=28, repeat=19, mix=14),
        reverb=block("Room", decay=27, level=18, tone=61))),
    Tone("Blues Drive", 71, ("gate", "mod", "delay"), dict(
        gate=block("Noise Gate", sens=24, decay=52),
        efx=block("Blues Drv", level_11=58, tone_12=44, gain_13=26),
        amp=block("Deluxe Rvb", gain=43, master=62, bass=51, middle=59, treble=48),
        ir=block("DR112", level=52, low_cut=15, high_cut=77),
        mod=block("Tremolo", rate_2f=31, depth=28),
        delay=block("Tape Echo", time=17, repeat=12, mix=15),
        reverb=block("Spring", decay=39, level=26))),
    Tone("Classic Rock", 69, ("efx", "mod", "delay"), dict(
        gate=block("Noise Gate", sens=32, decay=41),
        efx=block("RC Boost", gain=22, volume_12=64, bass=45, treble=54),
        amp=block("Plexi 100", gain=56, master=59, bass=42, middle=68, treble=57, presence=48),
        ir=block("GB412", level=51, low_cut=19, high_cut=81),
        mod=block("Phase 90", speed_2f=26),
        delay=block("Analog", time=34, repeat=23, mix=18),
        reverb=block("Plate", decay=32, level=17))),
    Tone("Heavy Rhythm", 66, ("mod", "delay", "reverb"), dict(
        gate=block("Noise Gate", sens=67, decay=19),
        efx=block("T Screamer", drive_11=9, tone_12=56, level_13=76),
        amp=block("Dual Rect", gain=71, master=48, bass=39, middle=44, treble=61, presence=53),
        ir=block("RECT 412", level=48, low_cut=28, high_cut=73),
        mod=block("Flanger", level=23, rate_30=16, width=41, f_back=25),
        delay=block("Digital", time=22, repeat=14, mix=11),
        reverb=block("Damp", decay=16, level=9))),
    Tone("Metal Lead", 75, ("mod",), dict(
        gate=block("Noise Gate", sens=49, decay=47),
        efx=block("Katana", boost=1, volume_12=54),
        amp=block("Slo 100", gain=78, master=51, bass=43, middle=73, treble=56, presence=45),
        ir=block("SLO412", level=50, low_cut=22, high_cut=76),
        mod=block("U-Vibe", rate_2f=32, depth=24, mode_31=1),
        delay=block("Digital", time=41, repeat=36, mix=27),
        reverb=block("Plate", decay=46, level=22))),
    Tone("Ambient Space", 70, ("gate", "efx"), dict(
        gate=block("Noise Gate", sens=16, decay=72),
        efx=block("Morning Drv", volume=52, drive=18, tone=48),
        amp=block("Class A30", gain=27, master=67, bass=48, treble=63, cut=38),
        ir=block("A212", level=53, low_cut=14, high_cut=86),
        mod=block("ST Chorus", intensity=46, width_30=76, rate=21),
        delay=block("Mod Delay", time=63, repeat=59, mix=44, mod=32),
        reverb=block("Hall", decay=84, level=47, tone=54))),
    Tone("Bass Groove", 72, ("mod", "delay", "reverb"), dict(
        gate=block("Noise Gate", sens=29, decay=56),
        efx=block("K Comp", sustain_11=48, level=57, clipping=21),
        amp=block("AGL", gain=38, master=64, bass=64, middle=54, treble=42, mid_freq=37),
        ir=block("AGL_DB810", level=55, low_cut=5, high_cut=69),
        mod=block("CE-1", intensity=26, depth=21, rate=18),
        delay=block("Phi Delay", time=25, repeat=17, mix=12),
        reverb=block("Room", decay=21, level=12, tone=43))),
)


def encode(tone, pairs):
    # Zero is simulation padding, including the non-written tail at 127.
    payload = bytearray(128)
    if tone.blocks.keys() != catalog().keys() or set(tone.bypass) - catalog().keys():
        raise ValueError("Invalid block selection")
    ids = {}
    for key, (name, controls) in tone.blocks.items():
        model = model_named(key, name)
        ident = ids[key] = model["id_candidate"]
        head = target_value(key, "select", name, ident)
        action = "disable" if key in tone.bypass else "enable"
        payload[catalog()[key]["offset"]] = target_value(key, action, None, head)
        fields = parameters(model)
        if fields.keys() != {f"{key}.{control}" for control in controls}:
            raise ValueError(f"Incomplete or unknown controls for {name}")
        for control, value in controls.items():
            field = fields[f"{key}.{control}"]
            validate_value(field, value)
            payload[field["offset"]] = value
    if (ids["amp"], ids["ir"]) not in pairs:
        raise ValueError("Unobserved AMP/IR pair")
    level = parameters(definitions()["patch"])["patch.level"]
    validate_value(level, tone.level)
    payload[level["offset"]] = tone.level
    return bytes(payload)


def build(tones=TONES):
    semantic = json.loads(OUTPUT.with_name("semantic_catalog.json").read_bytes())
    pairs = {(p["amp_id"], p["ir_id"]) for p in semantic["observed_amp_ir"] if p["status"] == "OBSERVED"}
    if len(tones) != 7:
        raise ValueError("Expected seven slots")
    bank = [StoredPreset(i, encode(tone, pairs)).payload.hex() for i, tone in enumerate(tones)]
    if len(set(bank)) != 7:
        raise ValueError("Duplicate preset")
    return bank


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--emit", action="store_true", help="print the reproducible JSON to stdout")
    mode.add_argument("--check", action="store_true", help="check the packaged bank (default)")
    args = parser.parse_args()
    rendered = json.dumps(build(), indent=2) + "\n"
    if args.emit:
        sys.stdout.write(rendered)
    elif not OUTPUT.exists() or OUTPUT.read_bytes() != rendered.encode():
        raise SystemExit("Demo bank missing or stale. Regenerate with --emit.")
    else:
        print("Demo bank matches all seven configurations.")


if __name__ == "__main__":
    main()
