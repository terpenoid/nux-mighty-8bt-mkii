import argparse
from pathlib import Path
from uuid import uuid4
from .blocks import catalog, definitions, model_named, parameters
import json
import logging

from .research import interactive, private_file
import os
import sys
from dataclasses import asdict
from datetime import datetime, timezone

import mido

from . import files, transport
from .device import Device, WriteTrial
from .drum import RHYTHM_BY_ID, RHYTHMS
from .models import READABLE, DIRECT_CONTROLS
from contextlib import nullcontext
from .protocol import decode


def scoped_write_names():
    contexts = [m for b in catalog().values() for m in b["models"]] + [definitions()["patch"]]
    return sorted({key for ctx in contexts for key, p in parameters(ctx).items() if p["write_key"]})


def parser():
    p = argparse.ArgumentParser(description="NUX Mighty 8BT MKII MIDI controller")
    p.add_argument("--transport", choices=("usb", "bluetooth"), default="usb")
    p.add_argument("--input", help="exact ALSA sequencer input name")
    p.add_argument("--output", dest="port", help="exact ALSA sequencer output name")
    p.add_argument("--verbose", action="store_true", help="show confirmation diagnostics on stderr")
    commands = p.add_subparsers(dest="cmd", required=True)
    for name, help_text in [
        ("devices", "list ports and auto-selection candidates"),
        ("info", "open the selected ports and show connection details"),
        ("monitor", "print incoming events until Ctrl+C"),
    ]:
        commands.add_parser(name, help=help_text)
    commands.add_parser("research", help="interactive read-only research").add_argument("--log", metavar="FILE")
    for noun, actions in (("block", ("list", "show", "enable", "disable")),
                          ("model", ("list", "select"))):
        group = commands.add_parser(noun).add_subparsers(dest="action", required=True)
        for action in actions:
            sub = group.add_parser(action)
            if (noun, action) != ("block", "list"):
                sub.add_argument("block", choices=catalog())
            if action == "select":
                sub.add_argument("value", metavar="MODEL_NAME")
            if action in ("enable", "disable", "select"):
                sub.add_argument("--log", help="new JSONL file (default: XDG state logs)")
    inspection = commands.add_parser("parameter").add_subparsers(dest="action", required=True)
    listing = inspection.add_parser("list")
    listing.add_argument("block", nargs="?", choices=[*catalog(), "patch"])
    listing.add_argument("--model")
    analysis = commands.add_parser("analyze").add_subparsers(dest="format", required=True)
    usb = analysis.add_parser("usbmon", help="decode a text bulk USB-MIDI capture offline")
    usb.add_argument("capture")
    usb.add_argument("--bus", type=int)
    usb.add_argument("--device", type=int)
    usb.add_argument("--endpoint", type=int)
    usb.add_argument("--direction", choices=("in", "out"))
    usb.add_argument("--json", action="store_true")
    drum = commands.add_parser("drum", help="control the Drum Machine")
    drum_actions = drum.add_subparsers(dest="action", required=True)
    drum_actions.add_parser("list", help="list reviewed rhythms offline")
    drum_state = drum_actions.add_parser("state", help="request drum state once")
    drum_state.add_argument("--json", action="store_true", help="print a versioned drum state")
    for name in ("play", "stop"):
        drum_actions.add_parser(name)
    for name in ("rhythm", "volume", "bass", "middle", "treble", "tempo"):
        domain = RHYTHM_BY_ID if name == "rhythm" else range(60, 201) if name == "tempo" else range(101)
        drum_actions.add_parser(name).add_argument("value", type=int, choices=domain,
                                                  metavar={"rhythm": "ID", "tempo": "BPM"}.get(name, "VALUE"))
    state = commands.add_parser("state", help="read the live snapshot")
    presets = commands.add_parser("preset").add_subparsers(dest="action", required=True)
    presets.add_parser("list", help="read all stored slots")
    dump = presets.add_parser("dump", help="read a stored slot")
    select = presets.add_parser("select", help="activate a slot and verify by readback")
    for sub in (dump, select):
        sub.add_argument("slot", type=int, choices=range(1, 8))
    for sub in (state, dump):
        fmt = sub.add_mutually_exclusive_group()
        fmt.add_argument("--raw", action="store_true", help="print hexadecimal payload")
        fmt.add_argument("--json", action="store_true", help="print a versioned snapshot")
    for name in ("get", "set"):
        sub = commands.add_parser(name)
        sub.add_argument("parameter", choices=[*READABLE, *(definitions()["parameter_definitions"] if name == "get" else scoped_write_names())])
        if name == "set":
            sub.add_argument("--log", help="new write confirmation JSONL file")
            sub.add_argument("value", type=int, choices=range(101), metavar="0..100")
    commands.add_parser("backup", help="read seven stored slots into a new JSON file").add_argument("--output", required=True)
    bank = commands.add_parser("bank", help="inspect local preset banks offline")
    actions = bank.add_subparsers(dest="action", required=True)
    extract = actions.add_parser("extract", help="export one stored slot to a new snapshot file")
    preview = actions.add_parser("preview", help="compare a bank slot with a local stored target snapshot")
    for sub in (extract, preview):
        sub.add_argument("file")
        sub.add_argument("slot", type=int, choices=range(1, 8))
    extract.add_argument("--output", required=True)
    preview.add_argument("target", help="stored target snapshot file")
    diff = commands.add_parser("diff", help="compare two snapshot files offline")
    diff.add_argument("left")
    diff.add_argument("right")
    return p


def show(state, args):
    if getattr(args, "json", False):
        print(json.dumps(files.record(state)))
    elif getattr(args, "raw", False):
        print(state.payload.hex(" ").upper())
    else:
        print(f"Preset {state.index + 1}", *(f"{k}={v}" for k, v in state.parameters.items()))


def rhythm_label(rhythm):
    return f"{rhythm.category} {rhythm.position:02d} — {rhythm.name}"


def show_drum(state, as_json):
    rhythm = RHYTHM_BY_ID.get(state.rhythm_id)
    if as_json:
        print(json.dumps({
            "schema_version": 1, "kind": "drum", "payload": list(state.payload),
            "raw_flag": state.raw_flag, "rhythm_id": state.rhythm_id,
            "rhythm": asdict(rhythm) if rhythm else None,
            "volume": state.volume, "bass": state.bass, "middle": state.middle,
            "treble": state.treble, "tempo_bpm": state.tempo_bpm,
        }))
        return
    print("Drum Machine")
    print("Rhythm:", rhythm_label(rhythm) if rhythm else "Unknown")
    print("Rhythm ID:", state.rhythm_id)
    print("Volume:", state.volume)
    print("Bass:", state.bass)
    print("Middle:", state.middle)
    print("Treble:", state.treble)
    print("Tempo:", state.tempo_bpm, "BPM")
    label = {None: "unknown", True: "playing", False: "stopped"}[state.playing]
    print(f"Raw flag: 0x{state.raw_flag:02X} ({label})")
    print("Raw payload:", state.payload.hex(" ").upper())


def run(args):
    bluetooth = args.transport == "bluetooth"
    if bluetooth:
        from .bluetooth import connection
        allowed = (args.cmd in ("devices", "info", "state", "get")
                   or (args.cmd == "preset" and args.action in ("dump", "list")))
        if not allowed or args.input is not None or args.port is not None:
            raise ValueError("Unsupported Bluetooth operation or USB port override. "
                             "Only verified read-only commands are available.")
        if args.cmd == "devices":
            with connection.manager(list_only=True) as count:
                print(f"NUX NGA-8BT Bluetooth MIDI devices found: {count}")
            return
    if args.cmd == "drum" and args.action == "list":
        for rhythm in RHYTHMS:
            print(f"{rhythm.raw_id:2d}  {rhythm_label(rhythm)}")
        return
    if args.cmd == "bank":
        source = files.load_bank(args.file).slot(args.slot - 1)
        if args.action == "extract":
            files.export_snapshot(source, args.output)
        else:
            preview = files.preview_restore(source, files.load(args.target))
            print(f"Source: {args.file} slot {source.index + 1}; target: {args.target} slot {preview.target.index + 1}")
            print(f"{len(preview.differences)} different payload bytes (target -> source)")
            for delta in preview.differences:
                print(f"{delta.offset}: {delta.target_raw} ({delta.target_label or 'raw'}) -> "
                      f"{delta.source_raw} ({delta.source_label or 'raw'})")
        return
    if args.cmd == "diff":
        for i, a, b, name in files.differences(files.load(args.left), files.load(args.right)):
            print(f"{i} (0x{i:02X})  {a} (0x{a:02X}) -> {b} (0x{b:02X})  {name}")
        return
    if args.cmd == "analyze":
        from .usbmon import analyze
        with open(args.capture) as stream:
            rows = list(analyze(stream, args.bus, args.device, args.endpoint, args.direction))
        if args.json:
            print(json.dumps(rows))
        else:
            for row in rows:
                print(f"{row['relative_us']/1e6:9.6f}s {row['direction']:3} "
                      f"{row['bus']}:{row['device']}:{row['endpoint']} cable={row['cable']} "
                      f"{row['label']} {row['raw']} [{row['status']}] {row['action']}")
        return
    if args.cmd == "model" and args.action == "list":
        for model in catalog()[args.block]["models"]:
            print(model["position"], model["name"] or "(empty)", model["id_candidate"],
                  model["status"], model["client_selection"])
        return
    if args.cmd == "parameter":
        if args.model and args.block not in catalog():
            raise ValueError("--model requires an effect block")
        for block in [args.block] if args.block else [*catalog(), "patch"]:
            contexts = ([definitions()["patch"]] if block == "patch" else
                        [model_named(block, args.model)] if args.model else catalog()[block]["models"])
            for context in contexts:
                for key, param in parameters(context).items():
                    print(json.dumps(dict(id=key, model=context.get("name"), **param)))
        return
    scoped = args.cmd == "set" and args.parameter not in READABLE
    if args.cmd == "model":
        model = model_named(args.block, args.value)
        if model["client_selection"] not in ("VERIFIED", "NO_OP_ONLY"):
            raise ValueError("Model selection is not supported")
    backend = None if bluetooth else mido.Backend(transport.BACKEND)
    if args.cmd == "devices":
        for direction, names in zip(("input", "output"), transport.ports(backend)):
            print(direction)
            for name in names:
                print(" *" if transport.candidate(name) else "  ", name)
        return
    session = connection.connect() if bluetooth else transport.connect(backend, args.input, args.port)
    from .bluetooth import save_guard
    with save_guard.lock(session=True, editing=True), session as midi:
        device = Device(midi)
        if args.cmd in ("block", "model"):
            if args.action in ("list", "show"):
                states = device.live().blocks
                selected = states.values() if args.action == "list" else [states[args.block]]
                for state in selected:
                    print(json.dumps(asdict(state)))
            else:
                args.parameter = args.block
                if args.action != "select":
                    args.value = args.action
                if not args.log:
                    root = Path(os.environ.get("XDG_STATE_HOME", ""))
                    if not root.is_absolute():
                        root = Path.home() / ".local/state"
                    folder = root / "nux-controller" / "logs"
                    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
                    args.log = folder / f"block_{uuid4().hex}.jsonl"
                print(f"Block {args.action}; log {args.log}", file=sys.stderr)
                confirmed_write(device, args)
        elif args.cmd == "research":
            interactive(device, args.log)
        elif args.cmd == "info":
            print(json.dumps(dict(connected=True, **asdict(device.info))))
        elif args.cmd == "monitor":
            while True:
                raw = midi.receive(1)
                if raw is not None:
                    event = decode(raw)
                    print(datetime.now(timezone.utc).isoformat(), event.kind, raw.hex(" "),
                          event.name, "" if event.value is None else event.value, flush=True)
        elif args.cmd == "backup":
            files.backup(device, args.output)
        elif args.cmd == "drum":
            if args.action == "state":
                show_drum(device.drum_state(), args.json)
            else:
                if args.action in ("play", "stop"):
                    result = device.set_drum_playback(args.action == "play")
                else:
                    result = getattr(device, "set_drum_" + args.action)(args.value)
                if result.status not in ("confirmed", "no_op"):
                    raise RuntimeError(f"Drum {args.action} {result.status}: {result.reason or 'refresh state'}")
                print(f"Drum {result.operation} = {result.requested} · {result.status}")
        elif args.cmd == "state":
            show(device.live(), args)
        elif args.cmd == "get":
            state = device.live()
            if args.parameter in READABLE:
                print(state.parameters[args.parameter])
            else:
                block = args.parameter.split(".")[0]
                ctx = definitions()["patch"] if block == "patch" else model_named(block, state.blocks[block].model_name)
                p = parameters(ctx).get(args.parameter)
                if p is None:
                    raise ValueError("Parameter unavailable on the current model")
                print(json.dumps(dict(id=args.parameter, model=ctx["name"], raw=state.payload[p["offset"]],
                                      offset=p["offset"], status=p["offset_status"])))
        elif args.cmd == "set" and (scoped or args.parameter in DIRECT_CONTROLS or args.log):
            confirmed_write(device, args)
        elif args.cmd == "set":
            show(device.set_gain(args.value), args)
        elif args.action == "list":
            for i in range(7):
                show(device.stored(i), args)
        elif args.action == "dump":
            show(device.stored(args.slot - 1), args)
        else:
            show(device.select(args.slot - 1), args)


def confirmed_write(device, args):
    trial = WriteTrial()
    print(f"Write: {args.parameter}={args.value}", file=sys.stderr)
    with (private_file(args.log) if args.log else nullcontext()) as log:
        try:
            if args.cmd in ("block", "model"):
                device.write_block(args.block, args.action, args.value, trial)
            else:
                device.write_parameter(args.parameter, args.value, trial)
        finally:
            if trial.initial and trial.final:
                print(f"Preset {trial.initial.index+1} -> {trial.final.index+1}")
                for i, old, new, name in files.differences(trial.initial, trial.final):
                    print(f"offset {i}: {old} -> {new} {name}")
            print("Readback", trial.result)
            if log:
                files.journal_trial(log, trial, operation=getattr(args, "action", "set"),
                                    parameter=args.parameter, requested=args.value)


def main(argv=None):
    args = parser().parse_args(argv)
    if args.verbose:
        logging.basicConfig(level=logging.DEBUG)
    try:
        run(args)
    except KeyboardInterrupt:
        return 130
    except (RuntimeError, OSError, ValueError, ImportError, OverflowError) as exc:
        print(f"nux: {exc}", file=sys.stderr)
        return 1
    return 0
