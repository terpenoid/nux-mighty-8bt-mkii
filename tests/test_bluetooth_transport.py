"""Offline tests only. All link, port and MIDI activity is simulated."""
import json
from types import SimpleNamespace

import mido
import pytest

from nux import cli, protocol, transport
from nux.bluetooth import connection as c, endpoints as ep, transport as bt
from nux.bluetooth.reassembly import Response
from nux.device import Device

USB = "NUX NGA-8BT:NUX NGA-8BT MIDI 1 47:0"
NAME = ep.PREFIX + "173:0"
DATA = bytes(range(128))


def parts(index=0, cmd=11):
    prefix = protocol.PREFIX + bytes((cmd, 2, index))
    return [prefix + bytes([48+i]) + DATA[a:b] + b"\xf7"
            for i, (a, b) in enumerate(((0, 50), (50, 100), (100, 128)))]


@pytest.mark.parametrize("ports,expected", [
    ([USB], [USB]), ([NAME], []), ([USB, NAME], [USB]), ([], []),
    (["PipeWire:" + NAME, "PipeWire:" + USB], []),
])
def test_usb_selection(ports, expected):
    backend = SimpleNamespace(get_input_names=lambda: ports, get_output_names=lambda: ports)
    assert transport.candidates(backend) == (expected, expected)
    with pytest.raises(OSError):
        transport.select(ports, NAME)


@pytest.mark.parametrize("other", [NAME, USB.replace("47:", "48:"), None])
def test_usb_rejects_wrong_output(other):
    backend = SimpleNamespace(get_input_names=lambda: [USB], get_output_names=lambda: [other] if other else [])
    with pytest.raises(OSError), transport.connect(backend, USB, other):
        pytest.fail()


@pytest.mark.parametrize("index", range(7))
def test_snapshot(index):
    r = Response("t", 11, index, 1)
    assert [r.feed(x, "t", .5) for x in parts(index)] == [
        None, None, protocol.stored_request(index)[:-1]+DATA+b"\xf7"]
    assert not r.parts and r.done
    with pytest.raises(ValueError):
        r.feed(parts(index)[0], "t", .6)


@pytest.mark.parametrize("bad", [
    parts()[1], parts()[2], parts(1)[0], parts(0, 12)[0], parts()[0][:-1],
    parts()[0].replace(b"\x30", b"\x40", 1), parts()[0][:-2]+b"\xf7",
    b"\xf0\x44"+parts()[0][2:], parts()[0][:-2]+b"\x80\xf7",
    protocol.stored_request(0)[:-1]+DATA+b"\xf7",
])
def test_reject_envelope(bad):
    r = Response(1, 11, 0, 1)
    with pytest.raises(ValueError):
        r.feed(bad, 1, .2)
    assert r.done and r.parts == []


@pytest.mark.parametrize("tx,now,part", [(2, .3, 1), (1, 1, 1), (1, .3, 0), (1, .3, 2)])
def test_bad_followup(tx, now, part):
    r = Response(1, 11, 0, 1)
    r.feed(parts()[0], 1, .2)
    with pytest.raises((ValueError, TimeoutError)):
        r.feed(parts()[part], tx, now)
    assert r.done and not r.parts


class Fake:
    def __init__(self, monkeypatch):
        self.actions = []
        self.pair = [None, None]
        self.respond = lambda packet: parts(packet[6])
        self.link = SimpleNamespace(check=lambda: None, address="173:0", pid=123)
        monkeypatch.setattr(bt.mido, "Backend", lambda _: self)
        monkeypatch.setattr(ep, "names", lambda output=False: [USB, NAME])
        monkeypatch.setattr(ep, "clients", lambda: "")
        monkeypatch.setattr(ep, "subscriptions", lambda *args: tuple(self.pair))

    def port(self, name, side):
        assert name == NAME
        self.actions.append(side)
        self.pair[side] = f"{174+side}:0"
        def close():
            self.actions.append(f"close{side}")
            self.pair[side] = None
        obj = SimpleNamespace(name=name, closed=False, autoreset=False, send=self.send)
        class Port:
            def __enter__(self):
                return obj

            def __exit__(self, *exc):
                close()
        return Port()

    def open_input(self, name, callback):
        self.emit = lambda raw: callback(mido.Message.from_bytes(raw))
        return self.port(name, 0)

    def open_output(self, name, *, autoreset):
        assert not autoreset and self.pair[0]
        return self.port(name, 1)

    def send(self, msg):
        raw = bytes(msg.bytes())
        self.actions.append(raw)
        for part in self.respond(raw):
            self.emit(part)


def test_synchronous_rx_and_drain(monkeypatch):
    fake = Fake(monkeypatch)
    p = parts()
    fake.respond = lambda _: [p[0], b"\xb0\x17\x25", *p[1:]]
    with bt.open_ports(fake.link) as midi:
        device = Device(midi)
        assert midi.receive(0) is None
        fake.emit(b"\xb0\x17\x26")
        assert device.stored(0).payload == DATA
        assert [e.value for e in device.events] == [38, 37]
    assert fake.actions == [0, 1, protocol.stored_request(0), "close1", "close0"]


def test_simulated_bank(monkeypatch):
    fake = Fake(monkeypatch)
    fake.respond = lambda raw: parts(0, 12) if raw == protocol.LIVE_REQUEST else parts(raw[6])
    with bt.open_ports(fake.link) as midi:
        dev = Device(midi)
        assert [s.index for s in dev.stored_bank()] == list(range(7))
    assert fake.actions[2:-2] == [protocol.LIVE_REQUEST, *map(protocol.stored_request, range(7)),
                                   protocol.LIVE_REQUEST]


@pytest.mark.parametrize("case", ["timeout", "change", "duplicate", "stale", "lost", "graph"])
def test_session_failure(monkeypatch, case):
    fake = Fake(monkeypatch)
    with bt.open_ports(fake.link) as midi:
        dev = Device(midi, timeout=.02)
        if case == "stale":
            fake.emit(parts()[1])
        if case == "graph":
            fake.pair[1] = None
        def respond(_):
            if case == "lost":
                fake.link.check = lambda: (_ for _ in ()).throw(OSError())
            return [parts()[0]] + {"change": [b"\xc0\x01"], "duplicate": parts()}.get(case, [])
        fake.respond = respond
        with pytest.raises((OSError, RuntimeError, ValueError)):
            dev.stored(0)
        fake.link.check = lambda: None
        with pytest.raises((OSError, RuntimeError)):
            dev.stored(0)
        if case == "change":
            assert dev.events[-1].kind == "program_change"
    assert fake.actions.count(protocol.stored_request(0)) <= 1


@pytest.mark.parametrize("packet", [b"\xc0\0", b"\xb0\x17\x21", protocol.TUNER_ON, protocol.DRUM_SET_REPLY, protocol.drum_bass(50),
                                    protocol.PREFIX+b"\x0c\x02\xf7", protocol.stored_request(0)[:-1]])
def test_block_tx(monkeypatch, packet):
    fake = Fake(monkeypatch)
    with bt.open_ports(fake.link) as midi, pytest.raises(PermissionError):
        midi.send(packet)
    assert fake.actions == [0, 1, "close1", "close0"]


@pytest.mark.parametrize("args", ["set gain 12", "preset select 2", "model select amp Jazz",
                                  "block enable amp", "drum play", "backup --output unused",
                                  "monitor", "research", "--input usb info"])
def test_cli_denies_before_open(monkeypatch, args):
    monkeypatch.setattr(c, "connect", lambda: pytest.fail())
    assert cli.main(["--transport", "bluetooth", *args.split()]) == 1


def test_cli(monkeypatch, capsys):
    fake = Fake(monkeypatch)
    monkeypatch.setattr(c, "connect", lambda: bt.open_ports(fake.link))
    assert cli.parser().parse_args(["state"]).transport == "usb"
    assert cli.main(["--transport", "bluetooth", "info"]) == 0
    assert json.loads(capsys.readouterr().out)["connected"]
    assert fake.actions == [0, 1, "close1", "close0"]
    assert cli.main(["--transport", "bluetooth", "preset", "dump", "1", "--json"]) == 0
    assert bytes(json.loads(capsys.readouterr().out)["payload"]) == DATA


class Bus:
    pid = 222
    lost = False
    seen = {"peer"}

    def __init__(self):
        self.calls = []
        self.peer = dict(Adapter="a", Address="local", AddressType="random",
                         UUIDs=[c.MIDI], Name=ep.CLIENT, Connected=False, ServicesResolved=False)
        self.data = {"a": {c.ADAPTER: {"Powered": True}}, "peer": {c.DEVICE: self.peer},
                     "s": {c.BLUE+".GattService1": dict(Device="peer", UUID=c.MIDI)},
                     "v": {c.BLUE+".GattCharacteristic1": dict(Service="s", UUID=c.DATA,
                                                             Flags=["notify", "write-without-response"])}}

    def objects(self):
        return self.data

    def start(self, path):
        self.calls.append("scan")

    def stop(self, path):
        self.calls.append("stop")

    def connect(self, path):
        self.calls.append("connect")
        self.peer.update(Connected=True, ServicesResolved=True)

    def disconnect(self, path):
        self.calls.append("disconnect")
        self.peer.update(Connected=False)


@pytest.mark.parametrize("case", ["ok", "foreign", "scan", "missing", "duplicate", "timeout",
                                  "no-service", "owner", "lost", "error", "reused"])
def test_manager(monkeypatch, case):
    bus = Bus()
    m = c.Manager(bus)
    monkeypatch.setattr(m, "discover", lambda: c.Manager.discover(m, 0))
    monkeypatch.setattr(ep, "clients", lambda: "")
    monkeypatch.setattr(ep, "source", lambda _: "173:0" if m.owned and case != "timeout" else None)
    monkeypatch.setattr(ep, "owner", lambda _: 222)
    if case == "scan":
        bus.data["a"][c.ADAPTER]["Discovering"] = True
    if case == "foreign":
        bus.peer["Connected"] = True
    if case == "missing":
        del bus.data["peer"]
    if case == "duplicate":
        bus.data["other"] = bus.data["peer"]
    if case == "error":
        bus.connect = lambda _: (_ for _ in ()).throw(OSError())
    if case == "no-service":
        del bus.data["v"]
    try:
        if case in ("ok", "lost", "owner", "reused"):
            m.open()
            assert m.state == "MIDI_READY"
            if case == "ok":
                assert m.ready()
            else:
                if case == "reused":
                    monkeypatch.setattr(ep, "owner", lambda _: 333)
                else:
                    bus.lost = True
                with pytest.raises(OSError):
                    m.ready()
        else:
            with pytest.raises(OSError):
                m.open(.001)
    finally:
        m.close()
    assert ("disconnect" in bus.calls) == (case in ("ok", "no-service", "timeout", "reused"))
    if case == "scan":
        assert not bus.calls


def test_pending_duplicate(monkeypatch):
    fake = Fake(monkeypatch)
    fake.respond = lambda _: parts()+parts()
    with bt.open_ports(fake.link) as midi, pytest.raises(ValueError, match="Extra"):
        Device(midi).stored(0)


def test_connection_failure_never_falls_back(monkeypatch):
    def unavailable():
        raise ImportError("No Bluetooth support")
    monkeypatch.setattr(c, "connect", unavailable)
    monkeypatch.setattr(transport, "connect", lambda *args: pytest.fail())
    assert cli.main(["--transport", "bluetooth", "info"]) == 1


@pytest.mark.parametrize("command,count", [
    ("preset list", 7), ("preset dump 7 --raw", 1), ("state --json", 1), ("get gain", 1),
])
def test_verified_commands(monkeypatch, capsys, command, count):
    fake = Fake(monkeypatch)
    fake.respond = lambda raw: parts(0, 12) if raw == protocol.LIVE_REQUEST else parts(raw[6])
    monkeypatch.setattr(c, "connect", lambda: bt.open_ports(fake.link))
    assert cli.main(["--transport", "bluetooth", *command.split()]) == 0
    output = capsys.readouterr().out
    assert len(fake.actions[2:-2]) == count
    if command == "preset list":
        assert fake.actions[2:-2] == list(map(protocol.stored_request, range(7)))
        assert len(output.splitlines()) == 7
    elif command == "state --json":
        assert bytes(json.loads(output)["payload"]) == DATA
    elif command == "get gain":
        assert int(output) == DATA[27]
    else:
        assert bytes.fromhex(output) == DATA


def test_short_live_is_not_a_snapshot(monkeypatch):
    fake = Fake(monkeypatch)
    fake.respond = lambda _: [protocol.PREFIX + bytes.fromhex("0C 02 00 F7")]
    with bt.open_ports(fake.link) as midi:
        device = Device(midi)
        with pytest.raises(ValueError):
            device.live()
        assert device.last_live is None
    assert fake.actions[2:-2] == [bytes.fromhex("F0 43 58 70 0C 00 F7")]


def test_invalid_protocol_generation(monkeypatch):
    fake = Fake(monkeypatch)
    monkeypatch.setattr(protocol, "LIVE_REQUEST", bytes.fromhex("F0 43 58 70 0C 02 F7"))
    with bt.open_ports(fake.link) as midi, pytest.raises(PermissionError):
        Device(midi).live()
    assert fake.actions == [0, 1, "close1", "close0"]


def test_bridge_owner_change():
    bus = c.BlueZ.__new__(c.BlueZ)
    bus.context = SimpleNamespace(pending=lambda: False)
    bus.bus = SimpleNamespace(get_is_connected=lambda: True, get_name_owner=lambda _: "replacement")
    bus.owner = "original"
    with pytest.raises(OSError, match="owner"):
        bus.pump()
    assert bus.lost


def test_reconnected_peer_not_owned():
    bus = c.BlueZ.__new__(c.BlueZ)
    bus.target = "peer"
    bus.lost = False
    bus.changed(c.DEVICE, {"Connected": False}, [], "peer")
    bus.changed(c.DEVICE, {"Connected": True}, [], "peer")
    assert bus.lost


def test_connected_helper(monkeypatch):
    import io
    bus = Bus()
    monkeypatch.setattr(c, "BlueZ", lambda: bus)
    discover = c.Manager.discover
    monkeypatch.setattr(c.Manager, "discover", lambda self: discover(self, 0))
    monkeypatch.setattr(ep, "clients", lambda: "")
    monkeypatch.setattr(ep, "source", lambda _: "173:0" if bus.peer["Connected"] else None)
    monkeypatch.setattr(ep, "owner", lambda _: bus.pid)
    monkeypatch.setattr(c.sys, "stdin", io.StringIO("check\ncheck\n"))
    c.serve(False)
    assert bus.calls == ["scan", "stop", "connect", "disconnect"]


def test_usb_recovery_with_bluetooth_present(monkeypatch):
    fake = Fake(monkeypatch)
    fake.get_input_names = fake.get_output_names = lambda: [USB, NAME]
    opened = []
    def port(name, **kwargs):
        from contextlib import nullcontext
        opened.append(name)
        return nullcontext()
    fake.open_input = fake.open_output = port
    old = USB.replace("47:0", "19:0")
    with transport.connect(fake, expected=transport.identity(old, old)):
        assert opened == [USB, USB]
    fake.get_input_names = fake.get_output_names = lambda: [NAME]
    with pytest.raises(transport.PortsUnavailable), transport.connect(fake, expected=transport.identity(old, old)):
        pytest.fail()


@pytest.mark.parametrize("phase", ["DISCOVERING", "CONNECT_INTENT", "CONNECT_PENDING", "RESOLVING",
                                   "WAIT_MIDI", "MIDI_READY"])
def test_cancel_lifecycle(monkeypatch, phase):
    bus = Bus()
    states = []
    m = c.Manager(bus, cancelled=lambda: phase in states, progress=states.append)
    monkeypatch.setattr(m, "discover", lambda: c.Manager.discover(m, 0))
    monkeypatch.setattr(ep, "clients", lambda: "")
    monkeypatch.setattr(ep, "source", lambda _: "176:0" if m.owned else None)
    monkeypatch.setattr(ep, "owner", lambda _: bus.pid)
    try:
        with pytest.raises(InterruptedError):
            m.open()
    finally:
        m.close()
        m.close()
    assert phase in states
    assert bus.calls.count("disconnect") == bus.calls.count("connect") <= 1
    assert bus.calls.count("scan") == bus.calls.count("stop")


@pytest.mark.parametrize("error", [TimeoutError(), OSError("busy")])
def test_late_link_is_not_owned(monkeypatch, error):
    bus = Bus()
    states = []
    m = c.Manager(bus, progress=states.append)
    monkeypatch.setattr(m, "discover", lambda: c.Manager.discover(m, 0))
    monkeypatch.setattr(ep, "clients", lambda: "")

    def late(path):
        original = bus.objects
        poll = iter([False, True])

        def observe():
            bus.peer["Connected"] = next(poll)
            return original()
        bus.objects = observe
        raise error

    bus.connect = late
    with pytest.raises(c.OwnershipError, match="ownership uncertain"):
        m.open()
    m.close()
    assert states[-2:] == ["LATE_CONNECTION", "OWNERSHIP_UNCERTAIN"]
    assert "disconnect" not in bus.calls and not m.owned


def test_advertisement_and_identity():
    bus = Bus()
    bus.pump = lambda: None
    bus.seen = set()
    assert not c.Manager(bus, "local").discover(0)
    bus.seen.add("peer")
    assert not c.Manager(bus, "changed").discover(0)
    assert c.Manager(bus, "local").discover(1) == ["peer"]
    bus.peer["UUIDs"] = []
    assert not c.Manager(bus, "local").discover(0)


def test_idle_program_change(monkeypatch):
    fake = Fake(monkeypatch)
    fake.respond = lambda raw: parts(3, 12)
    with bt.open_ports(fake.link) as midi:
        dev = Device(midi)
        midi.allow_idle_pc = True
        fake.emit(protocol.program_change(3))
        dev.drain_pending()
        assert dev.live().index == 3
        assert fake.actions == [0, 1, protocol.LIVE_REQUEST]


@pytest.mark.parametrize("mode", ["eof", "partial", "cancel", "ok"])
def test_helper_pipe(tmp_path, monkeypatch, mode):
    from threading import Event
    script = tmp_path / "child.py"
    script.write_text("""
import sys
mode = sys.argv[2]
if mode == "ok":
    print('{"state":"MIDI_READY"}')
    print('{"address":"152:0","pid":33}')
    for line in sys.stdin:
        print('{}')
elif mode != "eof":
    print('{"pid":', end='')
    sys.stdin.read()
""")
    monkeypatch.setattr(c, "__file__", str(script))
    stop = Event()
    states = []
    processes = []
    original = c.subprocess.Popen

    def start(*args, **kwargs):
        processes.append(original(*args, **kwargs))
        return processes[-1]
    monkeypatch.setattr(c.subprocess, "Popen", start)
    read = c.Link.read
    monkeypatch.setattr(c.Link, "read", lambda self, timeout, **kw: read(self, .5, **kw))
    if mode == "cancel":
        stop.set()
    scope = c.manager(expected=mode, stop=stop, progress=states.append)
    if mode == "ok":
        with scope as link:
            link.check()
            assert states == ["MIDI_READY"]
    else:
        with pytest.raises(OSError), scope:
            pytest.fail()
    assert processes[0].poll() is not None


def test_idle_pc_still_invalidates_cli(monkeypatch):
    fake = Fake(monkeypatch)
    with bt.open_ports(fake.link) as midi:
        fake.emit(protocol.program_change(1))
        with pytest.raises(OSError):
            Device(midi).live()
    assert fake.actions == [0, 1, "close1", "close0"]


def test_private_bus_loss_reports_ownership(monkeypatch):
    import sys
    calls = []
    bus = SimpleNamespace(set_exit_on_disconnect=calls.append, get_name_owner=lambda _: "owner",
                          call_blocking=lambda *a, **kw: 123, add_signal_receiver=lambda *a, **kw: None,
                          get_is_connected=lambda: False)
    context = SimpleNamespace(pending=lambda: False)
    monkeypatch.setitem(sys.modules, "dbus", SimpleNamespace(SystemBus=lambda **kw: bus))
    monkeypatch.setitem(sys.modules, "dbus.mainloop.glib", SimpleNamespace(DBusGMainLoop=object))
    monkeypatch.setitem(sys.modules, "gi.repository", SimpleNamespace(
        GLib=SimpleNamespace(MainContext=SimpleNamespace(default=lambda: context))))
    bridge = c.BlueZ()
    assert calls == [False]
    with pytest.raises(c.OwnershipError, match="bus disconnected"):
        bridge.pump()
    assert bridge.lost


@pytest.mark.parametrize("packet", [b"\xb1\x17\x27", b"\xb0\x18\x27", b"\xb0\x17\x65",
                                    b"\xc0\x01", b"\xb0\x17\x28", b"\xb0\x17\x27\x00"])
def test_scalar_wire_guard(monkeypatch, packet):
    from nux.demo import DemoTransport
    fake = Fake(monkeypatch)
    state = Device(DemoTransport()).live()
    fake.respond = lambda _: [part[:8] + state.payload[50*i:50*i+50] + b"\xf7"
                              for i, part in enumerate(parts(0, 12))]
    with bt.open_ports(fake.link) as midi:
        with pytest.raises(PermissionError):
            midi.send_scalar(protocol.gain_change(39), "gain", state)
        assert Device(midi).live() == state
        with pytest.raises((ValueError, PermissionError)):
            midi.send_scalar(packet, "gain", state)
        with pytest.raises(PermissionError):
            midi.send_scalar(protocol.gain_change(39), "level", state)
    assert fake.actions[2:-2] == [protocol.LIVE_REQUEST]


def test_known_peer_fast_discovery(monkeypatch):
    bus = Bus()
    bus.seen = set()
    bus.pump = lambda: bus.seen.add("peer")
    monkeypatch.setattr(c, "sleep", lambda _: pytest.fail("unnecessary discovery delay"))
    assert c.Manager(bus, "local").discover() == ["peer"]
    assert bus.calls == ["scan", "stop"]


@pytest.mark.parametrize("reason", ["br-connection-canceled", "le-connection-abort-by-local"])
def test_abort_without_confirmed_ownership(monkeypatch, reason):
    bus = Bus()
    m = c.Manager(bus, "local")
    monkeypatch.setattr(m, "discover", lambda: c.Manager.discover(m, 0))
    monkeypatch.setattr(ep, "clients", lambda: "")
    monkeypatch.setattr(c, "monotonic", iter(range(20)).__next__)

    def abort(path):
        bus.calls.append("connect")
        raise OSError(reason)

    bus.connect = abort
    with pytest.raises(c.OwnershipError, match=reason):
        m.open()
    m.close()
    assert m.state == "OWNERSHIP_UNCERTAIN"
    assert bus.calls == ["scan", "stop", "connect"]


@pytest.mark.parametrize("cancel", [True, False])
def test_delayed_midi_resolution(monkeypatch, cancel):
    bus = Bus()
    m = c.Manager(bus, "local", cancelled=lambda: cancel and m.state == "WAIT_MIDI")
    monkeypatch.setattr(m, "discover", lambda: c.Manager.discover(m, 0))
    monkeypatch.setattr(ep, "clients", lambda: "")
    readiness = iter([None, None, None, "173:0"])
    monkeypatch.setattr(ep, "source", lambda _: next(readiness))
    monkeypatch.setattr(ep, "owner", lambda _: bus.pid)
    if cancel:
        with pytest.raises(InterruptedError):
            m.open()
    else:
        m.open()
        assert m.address == "173:0"
    m.close()
    assert m.state == "DISCONNECT_CONFIRMED"
    assert bus.calls == ["scan", "stop", "connect", "disconnect"]


def test_preexisting_bluetooth_endpoint_never_starts_discovery(monkeypatch):
    bus = Bus()
    bus.peer.update(Connected=True, ServicesResolved=True)
    monkeypatch.setattr(ep, "clients", lambda: "")
    monkeypatch.setattr(ep, "source", lambda _: "128:0")
    manager = c.Manager(bus, "local")
    with pytest.raises(OSError, match="outside this session"):
        manager.open()
    manager.close()
    assert not bus.calls and not manager.owned
