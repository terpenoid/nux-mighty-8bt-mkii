from collections import deque
from contextlib import nullcontext
import json
from pathlib import Path

import mido
import pytest

from nux import cli, files, protocol as p, transport
from nux.device import Device
from nux.models import DeviceInfo, LiveState, StoredPreset

from support import Fake, live, preset


@pytest.mark.parametrize("i,gain", list(enumerate([40, 50, 45, 60, 30, 26, 25])))
def test_presets(i, gain):
    raw = preset(i)
    state = p.snapshot(raw, 11, i)
    assert isinstance(state, StoredPreset)
    assert state.index == i and state.gain == gain
    assert len(state.payload) == 128 and state.payload == raw[7:135]
    assert p.program_change(i) == bytes((192, i))
    assert p.decode(p.program_change(i)).value == i+1
    assert p.stored_request(i) == bytes.fromhex(f"F0 43 58 70 0B 02 {i:02X} F7")


def test_gain_vectors():
    start, low, high = [p.snapshot(live(v), 12) for v in (40, 0, 100)]
    assert isinstance(start, LiveState)
    assert list(files.differences(start, low)) == [(27, 40, 0, "gain")]
    assert list(files.differences(start, high)) == [(27, 40, 100, "gain")]
    assert p.LIVE_REQUEST.hex() == "f04358700c00f7"
    assert p.gain_change(25).hex() == "b01719"
    event = p.decode(p.gain_change(25))
    assert (event.kind, event.name, event.value) == ("control_change", "gain", 25)


@pytest.mark.parametrize("value", [-1, 7, True, 0.5])
def test_invalid_index(value):
    for fn in (p.program_change, p.stored_request):
        with pytest.raises(ValueError):
            fn(value)


@pytest.mark.parametrize("value", [-1, 101, True, 2.4])
def test_invalid_gain(value):
    with pytest.raises(ValueError):
        p.gain_change(value)


@pytest.mark.parametrize("offset,value", [(0, 0), (2, 1), (4, 12), (5, 0), (6, 7), (6, 1),
                                          (70, 128), (135, 0)])
def test_invalid_field(offset, value):
    raw = bytearray(preset(0))
    raw[offset] = value
    with pytest.raises(ValueError):
        p.snapshot(bytes(raw), 11, 0)


@pytest.mark.parametrize("raw", [preset(0)[:-1], preset(0) + b"\x00", preset(0)[1:-1]])
def test_invalid_length(raw):
    with pytest.raises(ValueError):
        p.snapshot(raw, 11)


def test_match():
    cc = p.gain_change(68)
    pc = p.program_change(3)
    midi = Fake(lambda _: [pc, cc, live(), preset(1), preset(0), cc])
    midi.queue.append(preset(0))
    dev = Device(midi)
    assert dev.stored(0).payload == preset(0)[7:-1]
    assert [e.raw for e in dev.events] == [preset(0), pc, cc, live(), preset(1)]
    assert midi.receive(0) == cc


@pytest.mark.parametrize("method,value,packet", [("set_gain", 25, "b01719"), ("select", 2, "c002")])
def test_readback(method, value, packet):
    midi = Fake(lambda pkt: [live(25, 2)] if pkt == p.LIVE_REQUEST else [])
    state = getattr(Device(midi), method)(value)
    assert (state.index, state.gain) == (2, 25)
    assert midi.sent == [bytes.fromhex(packet), p.LIVE_REQUEST]


def test_failed_confirmation():
    with pytest.raises(RuntimeError, match="mismatch"):
        Device(Fake(lambda _: [live()])).set_gain(25)


def test_timeout():
    midi = Fake(lambda _: [p.program_change(2)])
    dev = Device(midi)
    with pytest.raises(TimeoutError):
        dev.live()
    with pytest.raises(RuntimeError):
        dev.set_gain(1)
    assert midi.sent == [p.LIVE_REQUEST]


def test_io_error():
    def disconnected(packet):
        raise OSError("device disconnected")
    with pytest.raises(OSError, match="disconnected"):
        Device(Fake(disconnected)).live()


def test_backup(tmp_path):
    dev = Device(Fake(lambda pkt: [live() if pkt == p.LIVE_REQUEST else preset(pkt[6])]))
    path = tmp_path / "backup.json"
    files.backup(dev, path)
    obj = json.loads(path.read_text())
    assert obj["schema_version"] == 1 and obj["timestamp"]
    assert obj["device"]["backend"] == "fake"
    for i, rec in enumerate(obj["presets"]):
        assert rec == files.record(p.snapshot(preset(i), 11, i))
    assert len(obj["presets"]) == 7
    with pytest.raises(FileExistsError):
        files.backup(dev, path)
    assert json.loads(path.read_text()) == obj


def test_cli_snapshot_diff(tmp_path, monkeypatch, capsys):
    midi = Fake(lambda _: [live(25)])
    monkeypatch.setattr(transport, "connect", lambda *args: nullcontext(midi))
    assert cli.main(["state", "--json"]) == 0
    path = tmp_path / "snap.json"
    path.write_text(capsys.readouterr().out)
    baseline = tmp_path / "baseline.txt"
    baseline.write_text(live().hex(" "))
    assert cli.main(["diff", str(path), str(baseline)]) == 0
    assert capsys.readouterr().out.strip() == "27 (0x1B)  25 (0x19) -> 40 (0x28)  gain"


def test_port_selection():
    names = ["NUX NGA-8BT A", "NUX NGA-8BT B", "other"]
    assert transport.select(names, names[0]) == names[0]
    for options in (names, ["other"], []):
        with pytest.raises(OSError):
            transport.select(options, None)


def test_mido_boundary():
    msg = mido.Message.from_bytes(live())
    assert bytes(msg.data) == live()[1:-1]
    assert bytes(msg.bytes()) == live()


@pytest.mark.parametrize("busy", [False, True])
def test_session_cleanup(busy):
    from contextlib import contextmanager

    history = []
    name = "NUX NGA-8BT MIDI 1 24:0"

    class Backend:
        def get_input_names(self):
            return [name]

        get_output_names = get_input_names

        @contextmanager
        def open_input(self, selected):
            assert selected == name
            try:
                yield object()
            finally:
                history.append("input closed")

        @contextmanager
        def open_output(self, selected, autoreset):
            assert selected == name and not autoreset
            if busy:
                raise OSError("Device or resource busy")
            try:
                yield object()
            finally:
                history.append("output closed")

    if busy:
        with pytest.raises(OSError, match="busy"), transport.connect(Backend()):
            pytest.fail("busy port opened")
        assert history == ["input closed"]
    else:
        with transport.connect(Backend()) as midi:
            assert midi.info.input_port == name
        assert history == ["output closed", "input closed"]
