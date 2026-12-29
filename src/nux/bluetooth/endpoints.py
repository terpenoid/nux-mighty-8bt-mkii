"""ALSA sequencer identity and reciprocal subscription checks."""
import ctypes
from pathlib import Path
import re

CLIENT = 'NUX NGA-8BT'
PORT = CLIENT + ' Bluetooth'
PREFIX = f'{CLIENT}:{PORT} '


def owner(client):
    # procfs omits the process ID. Query ALSA with a portless input handle.
    lib = ctypes.CDLL('libasound.so.2')
    seq = ctypes.c_void_p()
    info = ctypes.c_void_p()
    if lib.snd_seq_open(ctypes.byref(seq), b'default', 2, 1) < 0:
        raise OSError('ALSA input query failed')
    try:
        if lib.snd_seq_client_info_malloc(ctypes.byref(info)) < 0:
            raise MemoryError()
        try:
            if lib.snd_seq_get_any_client_info(seq, int(client), info) < 0:
                raise OSError('ALSA client disappeared')
            pid = lib.snd_seq_client_info_get_pid(info)
            if pid <= 0:
                raise OSError('Unknown ALSA client owner')
            return pid
        finally:
            lib.snd_seq_client_info_free(info)
    finally:
        lib.snd_seq_close(seq)


def clients():
    return Path('/proc/asound/seq/clients').read_text()


def blocks(text):
    for block in re.split(r'(?m)(?=^Client\s+\d+)', text):
        match = re.match(r'Client\s+(\d+)\s*:\s*"([^"]*)" (\[.*?\])', block)
        if match:
            yield (*match.groups(), block)


def source(text):
    found = []
    for client, name, kind, block in blocks(text):
        if name != CLIENT or kind != '[User Legacy]':
            continue
        ports = re.findall(r'(?m)^\s*Port\s+(\d+)\s*:\s*(.*)$', block)
        for port, label in ports:
            if label == f'"{PORT}" (RWe-) [In/Out]' and len(ports) == 1:
                found.append(f'{client}:{port}')
    if len(found) > 1:
        raise ValueError('Ambiguous Bluetooth ALSA clients')
    return found[0] if found else None


def _route_lines(block):
    return re.findall(r'(?m)^\s*(Connecting To|Connected From):[ \t]*(.*)$', block)


def _subscriber(edge):
    # snd_seq_info_dump_subscribers emits [r:queue] or [t:queue].
    match = re.fullmatch(r'(\d+:\d+)(?:[ \t]*\[(real|tick|r|t):(\d{1,3})\])?', edge)
    if not match:
        if ',' in edge:
            raise ValueError(f'MULTIPLE_SUBSCRIBERS {edge!r}')
        code = 'UNKNOWN_TIMESTAMP_FORMAT' if '[' in edge else 'INVALID_SUBSCRIPTION_FORMAT'
        raise ValueError(f'{code} {edge!r}')
    peer, mode, queue = match.groups()
    if queue is not None and int(queue) > 255:
        raise ValueError(f'UNKNOWN_TIMESTAMP_FORMAT {edge!r}')
    return peer, (mode, queue)


def routes(block):
    return [(kind, _subscriber(edge)[0]) for kind, edge in _route_lines(block)]


def subscriptions(text, address, bluez_pid, client_pid, lookup=owner):
    """Verify both ends of every edge on this one Bluetooth port."""
    if source(text) != address:
        raise OSError('UNEXPECTED_ENDPOINT Bluetooth endpoint lost')
    return verify_edges(text, address, bluez_pid, client_pid, lookup)


def verify_edges(text, address, remote_pid, client_pid, lookup=owner):
    """Check a single-port client after the caller has established its identity."""
    table = {client: block for client, _, _, block in blocks(text)}
    remote, remote_port = address.split(':')
    if remote not in table or lookup(remote) != remote_pid:
        raise OSError('OWNER_MISMATCH remote')
    if re.findall(r'(?m)^\s*Port\s+(\d+)\s*:', table[remote]) != [remote_port]:
        raise ValueError('UNEXPECTED_PORT_COUNT remote')
    pair = {}
    for direction, edge in _route_lines(table[remote]):
        if direction in pair:
            raise ValueError(f'DUPLICATE_DIRECTION {direction}')
        peer, timing = _subscriber(edge)
        client, port = peer.split(':')
        if client not in table or client == remote:
            raise ValueError(f'UNEXPECTED_ENDPOINT {peer}')
        if not client_pid or lookup(client) != client_pid:
            raise ValueError(f'OWNER_MISMATCH {peer}')
        block = table[client]
        if re.findall(r'(?m)^\s*Port\s+(\d+)\s*:', block) != [port]:
            raise ValueError(f'UNEXPECTED_PORT_COUNT {peer}')
        reverse = 'Connected From' if direction == 'Connecting To' else 'Connecting To'
        reciprocal = [(kind, _subscriber(target)) for kind, target in _route_lines(block)]
        if len(reciprocal) > 1:
            raise ValueError(f'FOREIGN_ROUTE {peer}')
        if not reciprocal or (reciprocal[0][0], reciprocal[0][1][0]) != (reverse, address):
            raise ValueError(f'RECIPROCAL_ROUTE_MISMATCH {peer}')
        if reciprocal[0][1][1] != timing:
            raise ValueError(f'QUEUE_METADATA_MISMATCH {peer}')
        pair[direction] = peer
    return pair.get('Connecting To'), pair.get('Connected From')


def names(output=False):
    # Mido's generic enumeration constructs both clients even for input.
    import rtmidi
    cls = rtmidi.MidiOut if output else rtmidi.MidiIn
    client = cls(rtapi=rtmidi.API_LINUX_ALSA)
    try:
        return client.get_ports()
    finally:
        client.delete()


def endpoint(ports, address):
    matching = [name for name in ports if re.fullmatch(PREFIX + r'\d+:\d+', name)]
    if matching != [PREFIX + address]:
        raise OSError('Missing, ambiguous or mismatched Bluetooth port')
    return matching[0]
