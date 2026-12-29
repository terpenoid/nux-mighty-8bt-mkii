"""Linux hardware PCM capture with alsa-utils. No MIDI connection is needed."""
import os
import re
import select
import subprocess
from dataclasses import dataclass
from time import monotonic

RATE = 48000
CHANNELS = 2
WIDTH = 4
WINDOW_BYTES = RATE // 5 * CHANNELS * WIDTH


@dataclass(frozen=True)
class CaptureDevice:
    address: str
    label: str

    @property
    def is_8bt(self):
        return bool(re.search(r"\bNGA[- ]?8BT\b", self.label, re.I))

    @property
    def is_nux(self):
        return bool(re.search(r"\bNUX\b|\bNGA[- ]?8BT\b", self.label, re.I))


def capture_devices():
    listing = subprocess.run(["arecord", "-l"], env={**os.environ, "LC_ALL": "C"},
                             capture_output=True, text=True, errors="replace", timeout=3)
    if listing.returncode:
        raise OSError(listing.stderr.strip() or "Unable to list ALSA capture devices")
    devices = []
    for line in listing.stdout.splitlines():
        match = re.fullmatch(r"card \d+: (\S+) \[(.*?)\], device (\d+): (.*)", line)
        if match:
            card, name, index, pcm = match.groups()
            address = f"hw:CARD={card},DEV={index}"
            devices.append(CaptureDevice(address, f"{name} · {pcm} · {address}"))
    return devices


def capture_windows(address, stopped):
    """Yield complete 200 ms windows. Closing the iterator releases the PCM handle."""
    args = ["arecord", "-q", "-D", address, "-t", "raw", "-f", "S32_LE",
            "-r", str(RATE), "-c", str(CHANNELS)]
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        try:
            data = bytearray()
            deadline = monotonic() + 3
            while not stopped():
                ready, _, _ = select.select([process.stdout, process.stderr], [], [], 0.1)
                if process.stderr in ready:
                    message = os.read(process.stderr.fileno(), 4096).decode(errors="replace")
                    if message.strip():
                        raise OSError(message.strip())
                if process.stdout in ready:
                    chunk = os.read(process.stdout.fileno(), WINDOW_BYTES - len(data))
                    if not chunk:
                        raise OSError("ALSA capture ended")
                    data.extend(chunk)
                    if len(data) == WINDOW_BYTES:
                        yield bytes(data)
                        data.clear()
                        deadline = monotonic() + 3
                if monotonic() >= deadline:
                    raise OSError("Timed out waiting for USB audio")
        finally:
            process.kill()
