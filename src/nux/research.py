"""Single-session read-only MIDI observation."""
import json
import os
import select
import sys
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

from .models import READABLE
from .files import differences, record

HELP = "state | raw | baseline | snapshot | diff [previous] | save <filename> | watch | stop | quit"


def private_file(path):
    """Exclusively create a diagnostic file, even under a permissive umask."""
    return open(path, "x", encoding="utf-8",
                opener=lambda name, flags: os.open(name, flags, 0o600))


class Research:
    def __init__(self, device, log=None, clock=monotonic):
        self.device = device
        self.log = log
        self.clock = clock
        self.current = self.previous = self.baseline = None
        self.watching = False
        self.switched = False
        self.due = None
        self.last_read = float("-inf")
        self.device.on_event = self.event

    def write(self, kind, **data):
        if self.log:
            entry = dict(timestamp=datetime.now(timezone.utc).isoformat(), kind=kind,
                         preset_index=self.current.index if self.current else None, **data)
            print(json.dumps(entry), file=self.log, flush=True)

    def event(self, event):
        print(event.kind, event.name, event.value, event.raw.hex(" "), flush=True)
        self.write("event", raw=list(event.raw), message_type=event.kind,
                   name=event.name, value=event.value)
        if event.kind == "program_change":
            self.switched = True
            self.due = self.clock() + 0.25
        elif self.watching and event.kind == "control_change":
            self.due = self.clock() + 0.25

    def compare(self, source):
        changes = []
        for i, a, b, name in differences(source, self.current):
            status = READABLE[name].payload_status if name in READABLE else ("OBSERVED" if name else None)
            print(f"payload {i} (0x{i:02X}) wire {i+7}: {a} (0x{a:02X}) -> {b} (0x{b:02X})",
                  name or "unknown", status or "")
            changes.append(dict(offset=i, wire_offset=i+7, old=a, new=b, name=name, status=status))
        if not changes:
            print("No payload differences")
        return changes

    def capture(self, reset=False, previous=False):
        old = self.current
        switched = self.switched
        self.switched = False
        self.due = None
        self.last_read = self.clock()
        self.current = self.device.live()
        self.previous = old
        print(f"Preset {self.current.index+1}", *(f"{k}={v}" for k, v in self.current.parameters.items()))
        if reset or switched or self.switched or old is None or old.index != self.current.index:
            self.previous = self.baseline = self.current
            print("Baseline reset")
            changes = []
            reference = "reset"
        else:
            reference = "previous" if previous else "baseline"
            changes = self.compare(old if previous else self.baseline)
        self.write("snapshot", snapshot=record(self.current), reference=reference, differences=changes)

    def tick(self):
        if self.due is not None and self.clock() >= max(self.due, self.last_read + 0.25):
            self.capture(previous=True)

    def command(self, line):
        cmd = line.strip()
        if cmd in ("quit", "exit"):
            return False
        if cmd == "baseline":
            self.capture(reset=True)
        elif cmd in ("state", "snapshot", "diff", "diff previous"):
            self.capture(previous=cmd == "diff previous")
        elif cmd == "raw":
            print(self.current.payload.hex(" "))
        elif cmd.startswith("save "):
            try:
                with private_file(cmd[5:].strip()) as out:
                    json.dump(record(self.current), out)
            except OSError as exc:
                print(exc, file=sys.stderr)
        elif cmd in ("watch", "stop"):
            self.watching = cmd == "watch"
            if not self.watching and not self.switched:
                self.due = None
            print("Watch", "on" if self.watching else "off")
        else:
            print(HELP)
        return True


def interactive(device, path):
    if path:
        Path(path).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (private_file(path) if path else nullcontext()) as log:
        session = Research(device, log)
        try:
            session.capture(reset=True)
            print(HELP, flush=True)
            while True:
                raw = device.transport.receive(0.01)
                if raw is not None:
                    device.observe(raw)
                session.tick()
                if select.select([sys.stdin], [], [], 0)[0]:
                    line = sys.stdin.readline()
                    if not line or not session.command(line):
                        break
        finally:
            device.on_event = None
