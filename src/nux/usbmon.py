"""Offline decoder for usbmon text bulk transfers on USB-MIDI endpoints."""
from .blocks import catalog
from functools import lru_cache

from .protocol import PREFIX, decode

LENGTH = (0, 0, 2, 3, 3, 1, 2, 3, 3, 3, 3, 3, 2, 2, 3, 1)
REFERENCE_GROUPS = ((17, 22, "EFX"), (23, 30, "amp"), (43, 46, "gate"),
                    (47, 52, "mod"), (53, 60, "delay"), (61, 64, "reverb"),
                    (65, 70, "cab"))
@lru_cache(maxsize=1)
def editor_blocks():
    return {block["cc"]: ({"delay":"DLY","reverb":"RVB"}.get(key,key.upper()), block) for key, block in catalog().items()}



def describe(raw):
    event = decode(raw)
    if event.kind == "control_change" and raw[1] in editor_blocks():
        name, block = editor_blocks()[raw[1]]
        ident = raw[2] & 63
        match = next((m for m in block["models"] if m["id_candidate"] == ident), None)
        label = f"{match['name']} ({match['status']})" if match else "unknown model"
        return f"{name} raw={raw[2]} id={ident} bit6={int(bool(raw[2] & 64))} {label}"
    if event.kind == "control_change" and event.name.startswith("CC "):
        cc = raw[1]
        for first, last, block in REFERENCE_GROUPS:
            if first <= cc <= last:
                return f"REFERENCE {block} parameter {cc-first+1} = {raw[2]}"
        if cc == 73:
            return f"REFERENCE master = {raw[2]}"
    if raw.startswith(PREFIX) and len(raw) >= 5:
        label = {9: "metadata candidate", 11: "stored preset", 12: "live state",
                 20: "init", 21: "init", 24: "init", 25: "init", 126: "tap observation"}
        return f"NUX SysEx {raw[4]:02X} {label.get(raw[4], 'unknown')}"
    if raw.startswith(bytes.fromhex("F0 43 58")):
        return "NUX SysEx"
    return " ".join(str(x) for x in (event.kind, event.name, event.value) if x not in (None, ""))


def analyze(lines, bus=None, device=None, endpoint=None, direction=None):
    pending = {}
    origin = None
    action = ""
    for line in lines:
        if line.startswith("# MARK "):
            action = line[7:].strip()
            continue
        fields = line.split()
        if len(fields) < 7:
            continue
        address = fields[3].split(":")
        if len(address) != 4 or (fields[2], address[0]) not in (("S","Bo"), ("C","Bi")):
            continue
        b, d, ep = map(int, address[1:])
        way = "out" if address[0] == "Bo" else "in"
        if any(want is not None and want != got for want, got in
               zip((bus, device, endpoint), (b, d, ep))):
            continue
        stamp = int(fields[1])
        if origin is None:
            origin = stamp
        if direction is not None and direction != way:
            continue
        size = int(fields[5])
        data = bytes.fromhex("".join(fields[7:])) if fields[6] == "=" else b""
        route = (b, d, ep, way)
        meta = dict(bus=b, device=d, endpoint=ep, direction=way, timestamp_us=stamp,
                    relative_us=stamp-origin, transfer_bytes=size, captured_bytes=len(data), action=action)
        for pos in range(0, len(data)-3, 4):
            header = data[pos]
            cable, cin = divmod(header, 16)
            key = (*route, cable)
            chunk = data[pos+1:pos+4]
            raw = chunk[:LENGTH[cin]] if LENGTH[cin] else chunk
            status = "complete" if LENGTH[cin] else "reserved CIN"
            if raw.startswith(b"\xf0") and key in pending:
                yield finish(pending.pop(key), "incomplete")
            if cin == 4 or (cin in (5,6,7) and (key in pending or raw[-1] == 247)):
                if key not in pending:
                    pending[key] = (dict(meta, cable=cable), bytearray())
                pending[key][1].extend(raw)
                if cin != 4:
                    item = pending.pop(key)
                    valid = item[1].startswith(b"\xf0") and raw[-1] == 247
                    yield finish(item, "complete" if valid else "incomplete")
            else:
                yield finish((dict(meta,cable=cable), raw), status)
        if size > len(data) or len(data) % 4:
            for key in list(pending):
                if key[:4] == route:
                    yield finish(pending.pop(key), "truncated")
            yield dict(meta, cable=None, raw=data[len(data)//4*4:].hex(), status="truncated",
                       label="USB transfer gap")
    for item in pending.values():
        yield finish(item, "incomplete")


def finish(item, status):
    meta, data = item
    raw = bytes(data)
    return dict(meta, raw=raw.hex(" ").upper(), label=describe(raw), status=status)
