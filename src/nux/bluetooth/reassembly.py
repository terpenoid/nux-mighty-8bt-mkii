"""One ordered NUX response per request. No BLE or backend framing here."""
from .. import protocol


class Response:
    def __init__(self, transaction, command, index, deadline):
        if command not in (11, 12) or (command == 11 and index not in range(7)):
            raise ValueError("Unsupported Bluetooth snapshot")
        self.transaction = transaction
        self.command = command
        self.index = index
        self.deadline = deadline
        self.parts = []
        self.done = False

    def cancel(self):
        self.parts.clear()
        self.done = True

    def feed(self, raw, transaction, now):
        try:
            if self.done or transaction != self.transaction:
                raise ValueError("Stale Bluetooth transaction")
            if now >= self.deadline:
                raise TimeoutError("Late Bluetooth response")
            part = len(self.parts)
            if (len(raw) != (59, 59, 37)[part] or raw[:4] != protocol.PREFIX
                    or raw[4:6] != bytes((self.command, 2)) or raw[6] > 6
                    or raw[7] != 0x30 + part or raw[-1] != 247 or max(raw[1:-1]) > 127):
                raise ValueError("Unexpected Bluetooth SysEx envelope, length or part order")
            if self.index is None:
                self.index = raw[6]
            if raw[6] != self.index:
                raise ValueError("Bluetooth response changed preset index")
            self.parts.append(raw[8:-1])
            if part < 2:
                return None
            packet = raw[:7] + b"".join(self.parts) + raw[-1:]
            protocol.snapshot(packet, self.command, self.index)
            self.cancel()
            return packet
        except Exception:
            self.cancel()
            raise
