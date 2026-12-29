"""Keep one BlueZ D-Bus identity alive in the system Python interpreter."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
from select import select
import subprocess
import sys
from time import monotonic, sleep

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from nux.bluetooth import endpoints

BLUE = "org.bluez"
ADAPTER = BLUE + ".Adapter1"
DEVICE = BLUE + ".Device1"
MIDI = "03b80e5a-ede8-4b33-a751-6ce34ec4c700"
DATA = "7772e5db-3868-4112-a1a9-f2669d106bf3"


class BlueZ:
    def __init__(self):
        import dbus
        from dbus.mainloop.glib import DBusGMainLoop
        from gi.repository import GLib
        self.dbus = dbus
        self.context = GLib.MainContext.default()
        self.bus = dbus.SystemBus(private=True, mainloop=DBusGMainLoop())
        # Report bus loss via IPC instead of exiting inside GLib dispatch.
        self.bus.set_exit_on_disconnect(False)
        self.owner = self.bus.get_name_owner(BLUE)
        self.pid = int(self.bus.call_blocking(
            "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
            "GetConnectionUnixProcessID", "s", (self.owner,), timeout=1))
        self.target = None
        self.lost = False
        self.seen = set()
        self.unresolved = False
        self.bus.add_signal_receiver(self.changed, "PropertiesChanged",
                                     "org.freedesktop.DBus.Properties",
                                     bus_name=self.owner, path_keyword="path")
        self.bus.add_signal_receiver(self.added, "InterfacesAdded",
                                     "org.freedesktop.DBus.ObjectManager", bus_name=self.owner)
        self.bus.add_signal_receiver(self.removed, "InterfacesRemoved",
                                     "org.freedesktop.DBus.ObjectManager", bus_name=self.owner)

    def added(self, path, interfaces):
        if "RSSI" in interfaces.get(DEVICE, {}):
            self.seen.add(path)

    def changed(self, interface, changes, invalid, path):
        if interface == DEVICE:
            if "RSSI" in changes:
                self.seen.add(path)
            if path == self.target:
                if not changes.get("Connected", True) or set(invalid) & {"Connected", "Address", "Name"}:
                    self.lost = True
                if not changes.get("ServicesResolved", True) or "ServicesResolved" in invalid:
                    self.unresolved = True

    def removed(self, path, interfaces):
        if path == self.target and DEVICE in interfaces:
            self.lost = True

    def pump(self):
        for _ in range(128):
            if not self.context.pending():
                break
            self.context.iteration(False)
        if not self.bus.get_is_connected():
            self.lost = True
            raise OwnershipError("System bus disconnected. Check link ownership.")
        if self.bus.get_name_owner(BLUE) != self.owner:
            self.lost = True
            raise OwnershipError("BlueZ owner changed. Check link ownership.")

    def interface(self, path, interface):
        self.pump()
        return self.dbus.Interface(self.bus.get_object(self.owner, path, introspect=False), interface)

    def objects(self):
        return self.interface("/", "org.freedesktop.DBus.ObjectManager").GetManagedObjects(timeout=1)

    def start(self, path):
        adapter = self.interface(path, ADAPTER)
        adapter.SetDiscoveryFilter(self.dbus.Dictionary({"Transport": self.dbus.String(
            "le", variant_level=1)}, signature="sv"), timeout=2)
        adapter.StartDiscovery(timeout=2)

    def stop(self, path):
        self.interface(path, ADAPTER).StopDiscovery(timeout=2)

    def connect(self, path):
        # The CLI may have been interrupted during discovery.
        if select([sys.stdin], [], [], 0)[0]:
            raise OSError("Bluetooth session cancelled before Connect")
        device = self.interface(path, DEVICE)
        self.target = path
        device.Connect(timeout=15)

    def disconnect(self, path):
        device = self.interface(path, DEVICE)
        if self.lost or path != self.target:
            raise OSError("Bluetooth connection ownership lost")
        device.Disconnect(timeout=8)


def candidates(objects, adapter):
    return {path: props[DEVICE] for path, props in objects.items()
            if DEVICE in props and props[DEVICE].get("Adapter") == adapter
            and props[DEVICE].get("Name") == endpoints.CLIENT
            and MIDI in props[DEVICE].get("UUIDs", ())}


def resolved(objects, target):
    services = {path for path, obj in objects.items()
                if (svc := obj.get(BLUE + ".GattService1", {})).get("Device") == target
                and svc.get("UUID") == MIDI}
    return len(services) == 1 and any(
        (char := obj.get(BLUE + ".GattCharacteristic1", {})).get("Service") in services
        and char.get("UUID") == DATA and {"notify", "write-without-response"} <= set(char.get("Flags", ()))
        for obj in objects.values())


class OwnershipError(OSError):
    """A new attempt would risk adopting or disconnecting another link."""


class Manager:
    def __init__(self, bus, expected=None, cancelled=lambda: False, progress=lambda state: None):
        self.fast = True
        self.expected = expected
        self.cancelled = cancelled
        self.progress = progress
        self.bus = bus
        self.state = "DISCONNECTED"
        self.address = self.target = None
        self.owned = False

    def check_cancel(self):
        if self.cancelled():
            raise InterruptedError("Bluetooth connection cancelled")

    @property
    def state(self):
        return self._state

    @state.setter
    def state(self, value):
        self._state = value
        self.progress(value)

    def discover(self, seconds=18):
        self.check_cancel()
        self.state = "DISCOVERING"
        objects = self.bus.objects()
        adapters = [path for path, obj in objects.items() if obj.get(ADAPTER, {}).get("Powered")]
        if len(adapters) != 1 or objects[adapters[0]][ADAPTER].get("Discovering"):
            raise OSError("Expected one powered idle Bluetooth adapter")
        self.adapter = adapters[0]
        known = set(objects)
        self.devices = {}
        self.check_cancel()
        self.bus.start(self.adapter)
        try:
            end = monotonic() + seconds
            while monotonic() < end:
                self.check_cancel()
                self.bus.pump()
                if self.fast and self.expected and self.bus.seen:
                    found = candidates(self.bus.objects(), self.adapter)
                    if any(path in self.bus.seen and p.get("Address") == self.expected
                           for path, p in found.items()):
                        break
                sleep(.05)
            found = candidates(self.bus.objects(), self.adapter)
            self.devices = {path: str(p["Address"]) for path, p in found.items()
                            if (path not in known or path in self.bus.seen)
                            and p.get("AddressType") == "random" and p.get("Address")}
            return [path for path, address in self.devices.items()
                    if not self.expected or address == self.expected]
        finally:
            self.bus.stop(self.adapter)
            self.state = "DISCOVERY_COMPLETE"

    def peer(self, objects):
        matches = candidates(objects, self.adapter)
        if self.target not in matches or (not self.expected and len(matches) != 1):
            raise OSError("Missing or ambiguous Bluetooth peer")
        p = matches[self.target]
        if (p.get("AddressType") != "random" or not p.get("Address") or "Class" in p
                or any(p.get(k) for k in ("Paired", "Trusted", "Bonded", "Blocked"))
                or any(str(u).startswith(("0000110", "0000111", "0000184", "00001850",
                                          "00001855")) for u in p["UUIDs"])):
            raise OSError("Unsupported Bluetooth identity or profile")
        return p

    def open(self, timeout=10):
        if self.owned or self.target is not None:
            raise OSError("Bluetooth manager cannot be reused")
        self.check_cancel()
        # An already connected peer may never advertise. Avoid an endless
        # startup wait and retain the second check for races during discovery.
        if endpoints.source(endpoints.clients()):
            raise OSError("NUX Bluetooth MIDI already connected outside this session. "
                          "Check the existing connection before reconnecting.")
        found = self.discover()
        self.check_cancel()
        if not found:
            raise TimeoutError("No fresh advertisement for selected device. Scan again.")
        if len(found) != 1 or endpoints.source(endpoints.clients()):
            raise OSError("Expected one new NUX Bluetooth MIDI device")
        self.target = found[0]
        p = self.peer(self.bus.objects())
        if p.get("Connected", True) or p.get("ServicesResolved", True):
            raise OSError("Bluetooth device already connected")
        self.identity = p["Address"]
        if self.identity != self.devices[self.target]:
            raise OSError("Bluetooth identity changed after discovery")
        self.state = "CONNECT_INTENT"
        self.check_cancel()
        self.state = "CONNECT_PENDING"
        self.check_cancel()
        try:
            self.bus.connect(self.target)
        except Exception as exc:
            timeout = isinstance(exc, TimeoutError) or "NoReply" in str(exc)
            self.state = "CONNECT_TIMEOUT" if timeout else "CONNECT_FAILED"
            # Connected alone cannot attribute a late link to our method call.
            end = monotonic() + 2
            try:
                while monotonic() < end:
                    if self.bus.objects().get(self.target, {}).get(DEVICE, {}).get("Connected"):
                        self.state = "LATE_CONNECTION"
                        break
                    sleep(.05)
            finally:
                reason = self.state
                self.state = "OWNERSHIP_UNCERTAIN"
                raise OwnershipError(f"{reason}: ownership uncertain, inspect BlueZ ({exc})") from exc
        self.owned = True
        self.state = "CONNECT_CONFIRMED"
        self.state = "OWNERSHIP_CONFIRMED"
        self.check_cancel()
        self.state = "RESOLVING"
        end = monotonic() + timeout
        while monotonic() < end:
            self.check_cancel()
            if self.ready():
                self.check_cancel()
                self.state = "MIDI_READY"
                self.check_cancel()
                return
            sleep(.1)
        raise TimeoutError("Bluetooth services or MIDI endpoint unavailable")

    def ready(self):
        objects = self.bus.objects()
        p = self.peer(objects)
        if (self.bus.lost or not p.get("Connected") or p["Address"] != self.identity
                or (self.address and getattr(self.bus, "unresolved", False))):
            self.state = "LOST"
            raise OSError("Bluetooth link lost or replaced")
        if not p.get("ServicesResolved") or not resolved(objects, self.target):
            return False
        if not self.address and self.state != "WAIT_MIDI":
            self.state = "WAIT_MIDI"
        address = endpoints.source(endpoints.clients())
        if not address or (self.address and address != self.address):
            return False
        if endpoints.owner(address.split(":")[0]) != self.bus.pid:
            raise OSError("Bluetooth endpoint owner mismatch")
        self.address = address
        return True

    def close(self):
        if not self.owned:
            return
        self.owned = False
        self.state = "DISCONNECT_PENDING"
        p = self.bus.objects().get(self.target, {}).get(DEVICE, {})
        if self.bus.lost or p.get("Address") != self.identity:
            self.state = "LOST"
            if p and (p.get("Connected", True) or p.get("Address") != self.identity):
                self.state = "OWNERSHIP_UNCERTAIN"
            return
        if p.get("Connected"):
            self.bus.disconnect(self.target)
            end = monotonic() + 5
            while self.bus.objects().get(self.target, {}).get(DEVICE, {}).get("Connected"):
                if monotonic() >= end:
                    raise TimeoutError("Bluetooth disconnect unconfirmed")
                sleep(.1)
        self.state = "DISCONNECT_CONFIRMED"


def serve(list_only, expected=None, *, interactive=False, fast=True):
    def report(state):
        if interactive:
            try:
                print(json.dumps({"state": state}), flush=True)
            except BrokenPipeError:
                pass  # Never interrupt cleanup if the parent has exited.

    def cancelled():
        return interactive and bool(select([sys.stdin], [], [], 0)[0])

    session = Manager(BlueZ(), expected, cancelled, report)
    session.fast = fast
    try:
        if list_only:
            found = session.discover()
            print(json.dumps({"count": len(found), "devices": list(session.devices.values())}), flush=True)
            return
        session.open()
        print(json.dumps({"address": session.address, "pid": session.bus.pid}), flush=True)
        for line in sys.stdin:
            if line.strip() != "check":
                break
            try:
                if not session.ready():
                    raise OSError("Bluetooth MIDI endpoint disappeared")
            except Exception as exc:
                # Keep this D-Bus owner until the parent has closed both ports.
                print(json.dumps({"error": str(exc)}), flush=True)
            else:
                print("{}", flush=True)
    finally:
        try:
            session.close()
        except Exception as exc:
            raise OwnershipError(f"Bluetooth cleanup unconfirmed: {exc}") from exc
        if session.state == "OWNERSHIP_UNCERTAIN" and not isinstance(sys.exc_info()[1], OwnershipError):
            raise OwnershipError("Bluetooth ownership uncertain. Inspect BlueZ before reconnecting.")


class Link:
    def __init__(self, process, stop=None, progress=lambda state: None):
        self.process = process
        self.stop = stop
        self.progress = progress
        self.buffer = b""

    def read(self, timeout, *, opening=False):
        deadline = monotonic() + timeout
        while True:
            if opening and self.stop and self.stop.is_set():
                raise InterruptedError("Bluetooth connection cancelled")
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError("Bluetooth manager timed out")
            if b"\n" not in self.buffer:
                if not select([self.process.stdout], [], [], min(.1, remaining))[0]:
                    continue
                chunk = os.read(self.process.stdout.fileno(), 4096)
                if not chunk:
                    raise OwnershipError("Bluetooth helper exited unexpectedly. Check link ownership.")
                self.buffer += chunk
                continue
            line, self.buffer = self.buffer.split(b"\n", 1)
            data = json.loads(line)
            if "state" in data:
                self.progress(data["state"])
                continue
            if "error" in data:
                kind = {"TimeoutError": TimeoutError, "OwnershipError": OwnershipError}
                raise kind.get(data.get("kind"), OSError)(data["error"])
            return data

    def check(self):
        self.process.stdin.write(b"check\n")
        self.process.stdin.flush()
        self.read(2)


@contextmanager
def manager(list_only=False, *, expected=None, stop=None, progress=lambda state: None, devices=False,
            fast=True):
    mode = "list" if list_only else ("connect" if fast else "full")
    args = ["/usr/bin/python3", "-I", "-B", "-u", __file__, mode]
    if expected:
        args.append(expected)
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          start_new_session=True) as child:
        link = Link(child, stop, progress)
        try:
            result = link.read(55, opening=True)
            if list_only:
                yield result["devices"] if devices else result["count"]
            else:
                link.address, link.pid = result["address"], result["pid"]
                yield link
        finally:
            # EOF cancels discovery/resolution. A pending Connect must finish
            # before its successful reply can authorize a single Disconnect.
            failure = sys.exc_info()[1]
            try:
                tail, _ = child.communicate(timeout=34)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=2)
                raise OwnershipError("Bluetooth cleanup timed out. Check link ownership.")
            for line in (link.buffer + tail).splitlines():
                try:
                    item = json.loads(line)
                except ValueError as exc:
                    raise OwnershipError("Incomplete cleanup report. Check link ownership.") from exc
                if "state" in item:
                    progress(item["state"])
                elif "error" in item and item.get("kind") != "InterruptedError":
                    raise OwnershipError(item["error"])
            if child.returncode and (failure is None or child.returncode < 0 or isinstance(failure, BrokenPipeError)):
                raise OwnershipError("Bluetooth helper cleanup unconfirmed")


@contextmanager
def connect(**options):
    from .transport import open_ports
    with manager(**options) as link, open_ports(link) as midi:
        midi.stop = options.get("stop")
        yield midi


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3) or sys.argv[1] not in ("list", "connect", "full"):
        raise SystemExit("Expected list or connect")
    try:
        serve(sys.argv[1] == "list", sys.argv[2] if len(sys.argv) == 3 else None,
              interactive=True, fast=sys.argv[1] != "full")
    except ImportError:
        print(json.dumps({"error": "System Python requires dbus and gi for BlueZ"}))
        sys.exit(1)
    except Exception as exc:
        print(json.dumps({"error": f"Bluetooth failure: {exc}", "kind": type(exc).__name__}))
        sys.exit(1)
