"""Deterministic MIDI endpoints, frames and time for offline tests."""
from collections import deque
from importlib.resources import files
import json

from nux.models import DeviceInfo


BANK = json.loads(files("nux").joinpath("demo_bank.json").read_bytes())


def preset(i):
    return bytes.fromhex("F0 43 58 70 0B 02") + bytes([i]) + bytes.fromhex(BANK[i]) + b"\xf7"


def live(gain=40, index=0):
    payload = bytearray(128)
    payload[27] = gain
    return bytes.fromhex("F0 43 58 70 0C 02") + bytes([index]) + payload + b"\xf7"


class Fake:
    info = DeviceInfo("test in", "test out", "fake")

    def __init__(self, respond):
        self.respond = respond
        self.sent = []
        self.queue = deque()

    def send(self, packet):
        self.sent.append(packet)
        self.queue.extend(self.respond(packet))

    def receive(self, timeout):
        return self.queue.popleft() if self.queue else None


class Clock:
    def __init__(self):
        self.t = 0

    def now(self):
        return self.t

    def advance(self, delay):
        self.t += delay
