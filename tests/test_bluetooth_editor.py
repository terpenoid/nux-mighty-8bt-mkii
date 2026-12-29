"""Guitar Editor actions through the production worker and simulated MIDI routes."""
import pytest

pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtWidgets import QMessageBox

from nux import gui_connection, protocol
from nux.blocks import catalog, incompatible_parameters, model_named
from nux.bluetooth.transport import open_ports
from nux.desktop import Window
from nux.device import Device
from nux.executor import SessionExecutor
from nux.gui_policy import _semantics
from nux.planner import plan_switch, Records
from nux.profile import ProfileStore
from test_desktop import qt_app, settings, until
from test_gui_bluetooth import radio, connected_window, configure, dialog, LIVE, stored, ADDRESS
from test_gui_policy import IR, SLOT, select, click, Button, text


def writes(radio):
    return [p for p in radio.actions if isinstance(p, bytes) and p[0] in (176, 192)]


@pytest.mark.parametrize("block", catalog())
def test_toggle(settings, radio, block):
    w = connected_window(settings, radio)
    strip = w.strips[block]
    spec = catalog()[block]
    initial = w.confirmed
    for count in (1, 2):
        before = w.confirmed
        head = before.blocks[block].raw ^ 64
        strip.toggle.click()
        until(lambda: not w.pending)
        expected = bytearray(before.payload)
        expected[spec["offset"]] = head
        assert w.confirmed.payload == expected
        assert strip.toggle.isChecked() == (not head & 64)
        assert radio.actions[-3:] == [LIVE, bytes((176, spec["cc"], head)), LIVE]
        w.send("disable" if head & 64 else "enable", block, None)
        until(lambda: not w.pending)
        assert len(writes(radio)) == count
    assert w.confirmed == initial and not w.modified


@pytest.mark.parametrize("offset", [3, 28, 84])
def test_toggle_unexpected(settings, radio, offset):
    w = connected_window(settings, radio)
    respond = radio.respond

    def corrupt(packet):
        reply = respond(packet)
        if packet[0] == 176:
            radio.amp.payload[offset] ^= 1
        return reply

    radio.respond = corrupt
    w.strips["amp"].toggle.click()
    until(lambda: not w.worker)
    assert len(writes(radio)) == 1 and w.uncertain


@pytest.mark.parametrize("block,ident", [
    (b, m["id_candidate"]) for b, spec in catalog().items() for m in spec["models"] if m["name"]
])
def test_named_destinations(settings, radio, block, ident):
    spec = catalog()[block]
    old = next((m["id_candidate"] for m in spec["models"] if m["name"] and m["id_candidate"] != ident), ident)
    radio.amp.payload[spec["offset"]] = old | 64
    options = ProfileStore("offline").get_settings()
    with open_ports(radio.link) as midi:
        executor = SessionExecutor(Device(midi), "offline", "real", lambda: 0, lambda: False,
                                   plan_sender=midi.send_step)
        base = executor.baseline()
        records = Records("offline", "real", SLOT, (block, ident))
        plan = plan_switch(base, records.target, options, records, semantics=_semantics(), blocks=catalog(),
                           repair_inherited=True)
        result = executor.execute(plan)
        assert result.status == "completed"
        expected = bytearray(base.live.payload)
        expected[spec["offset"]] = ident | 64
        if block == "gate":
            assert not writes(radio)
        else:
            model = model_named(block, result.snapshot.blocks[block].model_name)
            assert writes(radio)[0] == bytes((176, spec["cc"], ident | 64))
            for _, offset, _, replacement in incompatible_parameters(model, expected):
                if replacement is not None:
                    expected[offset] = replacement
        assert result.snapshot.payload == expected


def test_interactive_pair_and_direct_defaults(settings, radio):
    w = connected_window(settings, radio)
    store = w.policy.store
    store.update_settings(automatic_ir_change=True)
    store.save_pair(SLOT, 6, 20, IR)
    store.save_memory(SLOT, "amp", 6, {"amp.master": 26})
    review = select(w)
    assert "remembered pair" in text(review) and "model memory" in text(review)
    click(review, Button.Cancel)
    until(lambda: not w.pending and w.strips["amp"].models.isEnabled())
    assert not writes(radio)
    click(select(w), Button.Apply)
    until(lambda: not w.pending and w.confirmed.blocks["ir"].model_id == 20)
    assert [tuple(p[1:]) for p in writes(radio)] == [
        (3, 6), (24, 26), (9, 20), (68, 31), (69, 15), (70, 90)]
    assert store.get_memory(SLOT, "amp", 1)["amp.master"] == 80
    assert w.confirmed.blocks["ir"].model_id == 20
    store.update_settings(interaction_mode="direct", model_switching="load_model_defaults",
                          automatic_ir_change=False, bypass_policy="bypass")
    store.save_user_defaults("amp", 1, {"amp.gain": 32})
    w.send("select", "amp", "Jazz Clean")
    until(lambda: not w.pending and w.confirmed.blocks["amp"].raw == 65)
    assert w.confirmed.blocks["amp"].raw == 65 and w.confirmed.gain == 32
    assert w.confirmed.blocks["ir"].model_id == 20


@pytest.mark.parametrize("fault", ["stale", "unexpected", "disconnect", "delta", "echo"])
def test_plan_stops(settings, radio, fault):
    w = connected_window(settings, radio)
    w.policy.store.save_memory(SLOT, "amp", 6, {"amp.master": 26, "amp.bass": 27})
    review = select(w)
    if fault == "stale":
        radio.amp.payload[27] += 1
    original = radio.respond

    def response(packet):
        if fault == "disconnect" and packet == LIVE and radio.actions[-3:-1] == [bytes((176, 3, 6)), LIVE]:
            raise OSError("Disconnected between steps")
        parts = original(packet)
        if packet[0] == 176:
            if fault == "echo":
                return [packet]
            if fault == "unexpected":
                radio.amp.payload[3] = 2
            if fault == "delta" and packet[1] == 24:
                radio.amp.payload[84] += 1
        return parts

    radio.respond = response
    click(review, Button.Apply)
    until(lambda: not w.pending)
    if fault == "stale":
        assert not writes(radio)
    elif fault == "echo":
        until(lambda: w.strips["amp"].models.isEnabled())
        assert w.confirmed.payload[28:30] == bytes((26, 27))
    else:
        until(lambda: not w.worker)
        count = 2 if fault == "delta" else 1
        assert len(writes(radio)) == count and w.uncertain
        if fault != "unexpected":
            assert "Partial" in w.policy.last_report and w.confirmed.blocks["amp"].raw == 6
        if w.policy.dialog:
            w.policy.dialog.reject()
        radio.respond = original
        w.connection_click()
        until(lambda: w.port_name)
        assert len(writes(radio)) == count


@pytest.mark.parametrize("echo", ["none", "early", "during"])
def test_activate_all(settings, radio, echo):
    w = connected_window(settings, radio)
    original = radio.respond
    bank = radio.amp.bank.copy()
    for index in (1, 2, 3, 4, 5, 6, 0):
        pc = protocol.program_change(index)

        def response(packet):
            parts = original(packet)
            if packet == pc and echo == "early":
                return [pc]
            if packet == LIVE and radio.actions[-2] == pc and echo == "during":
                parts.insert(1, pc)
            return parts

        radio.respond = response
        w.slots[index].click()
        until(lambda: not w.pending)
        assert w.confirmed.index == w.worker.stored.index == index
        assert w.slots[index].isChecked() and not w.modified
        assert w.confirmed.payload == bank[index] == w.worker.stored.payload
        assert radio.actions[-4:] == [LIVE, pc, LIVE, stored(index)]
    assert radio.amp.bank == bank and len(writes(radio)) == 7


def test_preset_manager_and_cancel(settings, radio, monkeypatch):
    w = connected_window(settings, radio)
    w.send("scalar", "gain", 42)
    until(lambda: not w.pending)
    prompts = []

    def question(parent, title, body, *args):
        prompts.append(body)
        return QMessageBox.Cancel if len(prompts) <= 2 else QMessageBox.Yes

    monkeypatch.setattr(QMessageBox, "question", question)
    w.slots[0].click()
    w.slots[1].click()
    assert len(prompts) == 2 and all("discard" in p for p in prompts)
    assert writes(radio) == [protocol.gain_change(42)]
    w.slots[0].click()
    until(lambda: not w.pending)
    assert not w.modified and w.confirmed.gain == 40
    w.open_manager()
    m = w.manager
    until(lambda: m._full() and not m.busy)
    m.table.selectRow(4)
    m.activate.click()
    until(lambda: not m.busy and not w.pending)
    assert w.confirmed.index == 4 and "5" in m.active.text()
    assert writes(radio)[1:] == [protocol.program_change(0), protocol.program_change(4)]
    m.compare.click()
    until(lambda: m.comparison and not m.busy)
    assert "0 different bytes" in m.details.toPlainText()
    m.close()


def test_profile_scope(settings, radio):
    configure(settings)
    w = Window(settings=settings)
    w.show()
    private = w.policy.store.path
    assert private != ProfileStore("default").path
    d = dialog(w)
    d.share.setChecked(True)
    d.accept()
    assert w.policy.store.path == ProfileStore("default").path
    settings.setValue(gui_connection.DEVICE_KEY, ADDRESS[:-1] + "2")
    w.select_transport()
    assert w.policy.store.path not in (private, ProfileStore("default").path)


@pytest.mark.parametrize("fault", ["wrong", "conflict", "stale"])
def test_failed_activation(settings, radio, fault):
    w = connected_window(settings, radio)
    original = radio.respond

    def response(packet):
        parts = original(packet)
        if packet[0] == 192:
            if fault == "conflict":
                return [protocol.program_change(3)]
            radio.amp.index = 3
        return parts

    radio.respond = response
    if fault == "stale":
        radio.amp.payload[27] += 1
    w.slots[2].click()
    until(lambda: not w.pending)
    if fault == "stale":
        assert not writes(radio) and w.modified
    else:
        assert writes(radio) == [protocol.program_change(2)] and w.uncertain


def test_invalid_inherited_byte_repaired_only_after_selection(settings, radio):
    radio.amp.payload[3] = 6
    radio.amp.payload[32] = 38
    w = connected_window(settings, radio)
    review = select(w, name="Jazz Clean")
    assert "compatibility fallback" in text(review) and not writes(radio)
    click(review, Button.Apply)
    until(lambda: not w.pending and w.strips["amp"].models.isEnabled())
    assert [tuple(p[1:]) for p in writes(radio)] == [(3, 1), (28, 1)]
    assert w.confirmed.payload[32] == 1


def test_initial_timeout_cleanup_manual_retry(settings, radio):
    configure(settings)
    w = Window(settings=settings)
    w.show()
    original = radio.respond
    radio.respond = lambda packet: []
    w.connection_click()
    until(lambda: not w.worker)
    assert radio.actions == [0, 1, LIVE, "close1", "close0"]
    assert w.connect_btn.isEnabled() and not w.confirmed_context()
    radio.respond = original
    w.connect_btn.click()
    until(lambda: w.port_name)
    assert radio.actions[-4:] == [0, 1, LIVE, stored(0)] and not writes(radio)


def test_invalid_control_packets(settings, radio):
    with open_ports(radio.link) as midi:
        base = Device(midi).live()
        for index in (-1, 7, True, 1.0):
            with pytest.raises(ValueError), midi.activation(index):
                pytest.fail()
        with midi.activation(1) as send:
            with pytest.raises(PermissionError):
                send(protocol.program_change(2), "index", base)
        for packet in (protocol.gain_change(3), protocol.TUNER_ON, protocol.program_change(1),
                       bytes((176, 3, 66)), bytes((177, 3, 65))):
            with pytest.raises(PermissionError):
                midi.send_block(packet, "amp", base, "disable")
        with pytest.raises(PermissionError):
            midi.send_block(bytes((176, 3, 6)), "amp", base, "select")
        with pytest.raises(PermissionError):
            midi.send_step(protocol.gain_change(25), "amp.master", base, "scalar", 25)
        assert radio.actions == [0, 1, LIVE]
