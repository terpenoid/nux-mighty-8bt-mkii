"""Deterministic MIDI endpoints, frames and time for offline tests."""
from collections import deque

from nux.models import DeviceInfo


def preset(i):
    """Independent stored-frame vectors with varying non-gain bytes."""
    payload = bytearray((offset + i) % 128 for offset in range(128))
    payload[27] = 7 + 13 * i
    return bytes.fromhex("F0 43 58 70 0B 02") + bytes([i]) + payload + b"\xf7"


def calibrate_editor(endpoint):
    """Give gesture, policy and Save tests fixed starting points in slot one."""
    payload = bytearray(128)
    payload[2:4] = bytes((7, 1))  # Morning Drv and Jazz Clean
    payload[5:10] = bytes((1, 65, 65, 1, 1))  # Gate, bypassed CE-1 and Analog, Room, JZ120
    payload[32] = 1  # Bright
    payload[27:29] = bytes((40, 80))  # Gain and Master for readback and memory
    payload[63] = 40  # Delay Mix for pointer and wheel steps
    payload[84] = 50  # Unity Patch Level
    endpoint.bank[0] = bytes(payload)
    endpoint.payload[:] = payload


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
