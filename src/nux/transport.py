import re
from contextvars import ContextVar
from contextlib import ExitStack, contextmanager
from time import monotonic, sleep

import mido

from .models import DeviceInfo
from . import protocol
from .bluetooth import save_guard

_review = ContextVar("recovery", default=False)
_allowed = {protocol.LIVE_REQUEST, *(protocol.stored_request(i) for i in range(7))}

BACKEND = "mido.backends.rtmidi/LINUX_ALSA"


def candidate(name):
    label = name.casefold()
    return (label.startswith(("nux nga-8bt ", "nux nga-8bt:nux nga-8bt midi "))
            and "bluetooth" not in label and "pipewire" not in label)


def ports(backend):
    return backend.get_input_names(), backend.get_output_names()


def candidates(backend):
    return tuple([name for name in names if candidate(name)] for names in ports(backend))


class PortsUnavailable(OSError):
    """Discovery succeeded but an expected direction is still missing."""


def _endpoint(name):
    # ALSA assigns a new client number on hotplug. Keep the port number.
    return re.sub(r" [0-9]+:([0-9]+)$", r" :\1", name)


def identity(incoming, outgoing):
    return _endpoint(incoming), _endpoint(outgoing)


def select(names, explicit):
    matches = [n for n in names if candidate(n) and (not explicit or n == explicit)]
    if len(matches) != 1:
        raise OSError("No unique matching MIDI port. Run 'nux devices' and specify --input and --output.")
    return matches[0]


class MidiTransport:
    def __init__(self, backend, info, incoming, outgoing):
        self.backend = backend
        self.info = info
        self.incoming = incoming
        self.outgoing = outgoing
        self.next_check = monotonic() + 1

    def send(self, packet):
        if _review.get():
            check_read(packet)
            self.check_route()
        packet = bytes(packet)
        if packet.startswith(protocol.PREFIX + bytes((11, 1))):
            save_guard.consume(packet)
        if packet.startswith(protocol.PREFIX + bytes((0x75, 1, 0x30))):
            raise PermissionError("Bluetooth Save unavailable on USB")
        self.outgoing.send(mido.Message.from_bytes(packet))

    def check_route(self):
        if (self.incoming.closed or self.outgoing.closed or self.outgoing.autoreset
                or candidates(self.backend) != ([self.info.input_port], [self.info.output_port])):
            raise PortsUnavailable("USB connection changed during review")

    def receive(self, timeout):
        end = monotonic() + timeout
        while True:
            if monotonic() >= self.next_check:
                inputs, outputs = ports(self.backend)
                if self.info.input_port not in inputs or self.info.output_port not in outputs:
                    raise PortsUnavailable("Selected MIDI port disconnected")
                self.next_check = monotonic() + 1
            msg = self.incoming.poll()
            if msg is not None:
                return bytes(msg.bytes())
            remaining = end - monotonic()
            if remaining <= 0:
                return None
            sleep(min(0.005, remaining))


@contextmanager
def connect(backend, input_name=None, output_name=None, *, expected=None):
    if expected is None:
        inputs, outputs = ports(backend)
    else:
        inputs, outputs = candidates(backend)
        for names, endpoint in zip((inputs, outputs), expected):
            if len(names) > 1 or (names and _endpoint(names[0]) != endpoint):
                raise ValueError("Ambiguous or different MIDI ports. Reconnect manually.")
        if not inputs or not outputs:
            raise PortsUnavailable("NUX NGA-8BT MIDI ports unavailable")
    info = DeviceInfo(select(inputs, input_name), select(outputs, output_name), BACKEND)
    if info.input_port != info.output_port:
        raise PortsUnavailable("USB MIDI input and output must identify the same endpoint")
    with ExitStack() as stack:
        incoming = stack.enter_context(backend.open_input(info.input_port))
        outgoing = stack.enter_context(backend.open_output(info.output_port, autoreset=False))
        yield MidiTransport(backend, info, incoming, outgoing)


@contextmanager
def read_only():
    """Narrow both native output paths for the whole recovery connection lifetime."""
    token = _review.set(True)
    try:
        yield
    finally:
        _review.reset(token)


def check_read(packet):
    if type(packet) is not bytes or packet not in _allowed:
        raise PermissionError("Only LIVE and addressed preset reads are allowed during review")
