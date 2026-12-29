"""In-memory MIDI endpoint for desktop demonstrations and integration tests."""
import json
from collections import deque
from importlib.resources import files

from . import protocol
from .blocks import catalog, definitions
from .models import DeviceInfo, READABLE
from .drum import DrumState


class DemoTransport:
    info = DeviceInfo("Demo preset bank", "Memory", "demo")

    def __init__(self):
        self.bank = [bytes.fromhex(s) for s in json.loads(files("nux").joinpath("demo_bank.json").read_text())]
        self.drum = bytearray.fromhex("00 00 08 32 32 32 00 78")
        self.index = 0
        self.payload = bytearray(self.bank[0])
        self.queue = deque()
        self.offsets = {p.cc: p.offset for p in READABLE.values()}
        self.offsets.update({p["cc"]: p["offset"] for p in definitions()["parameter_definitions"].values()
                             if p["type"] != "raw"})
        self.offsets.update({b["cc"]: b["offset"] for b in catalog().values()})

    def send(self, packet):
        drum_cc = (77, 78, 79, 104, 105, 106)
        if packet == protocol.DRUM_STATE_REQUEST:
            self.queue.append(protocol.PREFIX + b"\x19\x02" + self.drum + b"\xf7")
        elif packet[0] == 176 and packet[1] in drum_cc:
            self.drum[drum_cc.index(packet[1])] = packet[2]
        elif packet.startswith(protocol.PREFIX + b"\x19\x01"):
            if len(packet) != 15 or packet != protocol.drum_tempo(
                    DrumState(bytes(self.drum)), packet[12]*128 + packet[13]):
                raise ValueError("Unexpected drum SET")
            self.drum[6:] = packet[12:14]
            self.queue.append(protocol.DRUM_SET_REPLY)
        elif packet[0] == 192:
            self.index = packet[1]
            self.payload[:] = self.bank[self.index]
        elif packet[0] == 176:
            self.payload[self.offsets[packet[1]]] = packet[2]
        elif packet == protocol.TUNER_QUERY:
            self.queue.append(protocol.TUNER_PARAMETERS)
        elif packet in (protocol.TUNER_ON, protocol.TUNER_OFF):
            self.queue.append(protocol.TUNER_REPLY)
        elif packet == protocol.LIVE_REQUEST:
            self.queue.append(protocol.PREFIX + bytes([12,2,self.index]) + self.payload + b"\xf7")
        elif (packet == protocol.PREFIX + bytes((11, 1, self.index)) + self.payload[:127] + b"\xf7"
              and self.payload[127] == self.bank[self.index][127]):
            self.bank[self.index] = bytes(self.payload)
            self.queue.append(protocol.PREFIX + bytes((11, 3, self.index)) + bytes(7) + b"\xf7")
        elif packet == protocol.stored_request(packet[6]):
            self.queue.append(packet[:-1] + self.bank[packet[6]] + b"\xf7")
        else:
            raise ValueError("Unexpected demo message")

    def receive(self, timeout):
        return self.queue.popleft() if self.queue else None
