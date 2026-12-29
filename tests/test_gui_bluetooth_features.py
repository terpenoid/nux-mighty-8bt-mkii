"""One real Session, simulated Bluetooth endpoints, isolated Qt settings."""
from threading import Event

import pytest

pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtWidgets import QFileDialog

from nux import files, protocol as p
from nux.tempo_trainer import Phase
from test_desktop import qt_app, settings, until
from test_gui_bluetooth import radio, connected_window, enter_number, LIVE, stored, ADDRESS


@pytest.mark.parametrize("case", ["success", "missing", "damaged", "pc", "lost", "changed", "exists"])
def test_export(settings, radio, monkeypatch, tmp_path, case):
    radio.amp.payload[27] = 37
    w = connected_window(settings, radio)
    assert w.modified
    w.open_manager()
    m = w.manager
    until(lambda: m.export.isEnabled())
    path = tmp_path / "bank.json"
    if case == "exists":
        path.write_text("keep")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(path), ""))
    reply = radio.respond

    def respond(packet):
        if packet == stored(3):
            if case == "missing":
                return []
            if case == "damaged":
                return [reply(packet)[0][:-2] + b"\xf7"]
            if case == "pc":
                radio.emit(p.program_change(1))
            if case == "lost":
                raise OSError("disconnected")
            if case == "changed":
                radio.amp.payload[27] += 1
        return reply(packet)

    radio.respond = respond
    m.export.click()
    until(lambda: not m.busy)
    if case == "success":
        assert radio.actions[-9:] == [LIVE, *map(stored, range(7)), LIVE]
        bank = files.load_bank(path)
        assert bank.device is None and ADDRESS not in path.read_text()
        assert [s.index for s in bank.presets] == list(range(7))
        assert b"".join(s.payload for s in bank.presets) == b"".join(radio.amp.bank)
        assert sum(len(s.payload) for s in bank.presets) == 896
        assert [d.offset for d in files.preview_restore(w.confirmed, bank.slot(0)).differences] == [27]
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(path), ""))
        m.open_file.click()
        assert m.document == bank and not m.export.isEnabled()
    elif case == "exists":
        assert path.read_text() == "keep"
    else:
        assert not path.exists() and not m.export.isEnabled()
    m.close()


def test_shared_session(settings, radio):
    w = connected_window(settings, radio)
    gain = w.strips["amp"].numeric["Gain"]
    enter_number(gain, "39")
    until(lambda: w.confirmed.gain == 39)
    w.open_drum()
    d = w.drum
    until(lambda: d.phase == "confirmed")
    assert d.state.payload == bytes(radio.amp.drum)
    d.play.click()
    until(lambda: d.state.playing)
    enter_number(gain, "38")
    until(lambda: w.confirmed.gain == 38)
    d.plus.click()
    until(lambda: d.state.tempo_bpm == 121)
    d.play.click()
    until(lambda: d.state.playing is False)
    count = len(radio.actions)
    radio.amp.drum[2] = 7
    radio.emit(p.drum_volume(7))
    until(lambda: d.state.volume == 7)
    assert radio.actions[count:] == [p.DRUM_STATE_REQUEST]
    d.close()
    w.open_drum()
    until(lambda: w.drum.state is not None)
    assert w.drum.state.volume == 7 and w.confirmed.gain == 38
    assert len(radio.links) == 1 and w.confirmed.index == 0 and w.modified
    assert "save" in w.capabilities and not {"restore", "save_as"} & w.capabilities


def trainer(settings, radio):
    w = connected_window(settings, radio)
    w.open_drum()
    until(lambda: w.drum.phase == "confirmed")
    t = w.drum.trainer
    t.toggle.click()
    t.delay.setCurrentIndex(0)
    t.now = 0
    t.clock = lambda: t.now
    return w, t


def advance(t, now):
    t.now = now
    t.tick()


def writes(radio):
    return [raw for raw in radio.actions if isinstance(raw, bytes) and raw[4:6] == b"\x19\x01"]


@pytest.mark.parametrize("mode", ["Linear", "Step"])
@pytest.mark.parametrize("start,end", [(80, 100), (100, 80)])
def test_trainer_latency(settings, radio, mode, start, end):
    w, t = trainer(settings, radio)
    t.mode.setCurrentText(mode)
    t.start_bpm.setText(str(start))
    t.end_bpm.setText(str(end))
    t.start_button.click()
    until(lambda: t.run.phase is Phase.RUNNING)
    reply = radio.respond
    waiting, release = Event(), Event()

    def respond(raw):
        if raw[4:6] == b"\x19\x01":
            waiting.set()
            assert release.wait(3)
        return reply(raw)

    radio.respond = respond
    try:
        advance(t, 30)
        until(waiting.is_set)
        for now in range(31, 119):
            advance(t, now)
        assert len(writes(radio)) == 2
    finally:
        release.set()
    until(lambda: not t.run.pending)
    advance(t, 120)
    until(lambda: t.run.phase is Phase.COMPLETED)
    assert [raw[13] for raw in writes(radio)] == [start, (85 if start == 80 else 95), end]
    assert w.drum.state.tempo_bpm == end and w.drum.state.playing


@pytest.mark.parametrize("case", ["loss", "conflict", "cancel", "close"])
def test_training_interrupted(settings, radio, case):
    settings.setValue("connection/auto_reconnect", True)
    w, t = trainer(settings, radio)
    t.delay.setCurrentIndex(2)
    t.start_button.click()
    advance(t, 3)
    assert t.run.phase is Phase.COUNTDOWN and not writes(radio)
    if case == "cancel":
        t.end_button.click()
    else:
        advance(t, 5)
        until(lambda: t.run.phase is Phase.RUNNING)
        if case == "close":
            w.drum.close()
        elif case == "conflict":
            radio.amp.drum[0] = 0
            radio.emit(p.drum_playback(False))
        else:
            reply = radio.respond

            def respond(packet):
                if packet == p.DRUM_STATE_REQUEST and len(writes(radio)) == 2:
                    raise OSError("lost after SET")
                return reply(packet)

            radio.respond = respond
            advance(t, 65)
            until(lambda: w.worker is None)
            assert "playback may still be active" in w.drum.status.text()
            assert not w.retry.isActive() and "unconfirmed" in w.status.text()
            radio.respond = reply
            w.connection_click()
            until(lambda: w.drum.phase == "confirmed")
    until(lambda: not t.run.active)
    advance(t, 200)
    assert len(writes(radio)) == {"cancel": 0, "loss": 2}.get(case, 1)


def test_unsolicited_state_refresh_only(settings, radio):
    w = connected_window(settings, radio)
    with pytest.raises(ValueError):
        w.worker.request_drum("playback", True)
    w.open_drum()
    until(lambda: w.drum.phase == "confirmed")
    count = len(radio.actions)
    radio.amp.drum[2] = 5
    radio.emit(p.DRUM_STATE_PREFIX + bytes(8) + b"\xf7")
    until(lambda: w.drum.state.volume == 5)
    assert radio.actions[count:] == [p.DRUM_STATE_REQUEST]


def test_manual_end_and_bpm(settings, radio):
    w, t = trainer(settings, radio)
    t.start_button.click()
    until(lambda: t.run.phase is Phase.RUNNING)
    t.end_button.click()
    advance(t, 70)
    assert not t.run.active and w.drum.state.playing and len(writes(radio)) == 1
    t.start_button.click()
    until(lambda: t.run.phase is Phase.RUNNING)
    w.drum.plus.click()
    until(lambda: w.drum.state.tempo_bpm == 61)
    assert not t.run.active
    w.drum.play.click()
    until(lambda: not w.drum.state.playing)


def test_export_detects_different_document(settings, radio, monkeypatch, tmp_path):
    w = connected_window(settings, radio)
    w.open_manager()
    m = w.manager
    until(lambda: m.export.isEnabled())
    path = tmp_path / "backup.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(path), ""))
    load = files.load_bank

    def changed(filename):
        document = load(filename)
        return files.BankDocument(document.presets, "different timestamp")

    monkeypatch.setattr(files, "load_bank", changed)
    m.export.click()
    until(lambda: not m.busy)
    assert "verification failed" in m.details.toPlainText()


def test_combined_readback_plus_and_trainer(settings, radio):
    radio.amp.drum[:] = bytes.fromhex("00 1a 23 2d 37 2d 00 6e")
    w, t = trainer(settings, radio)
    reply = radio.respond
    combined = []
    fragments = iter((8, 8, 11, 11))

    def respond(packet):
        frames = reply(packet)
        if frames == [p.DRUM_SET_REPLY]:
            combined.append(frames[0][:next(fragments)])
            return []
        if combined and packet == p.DRUM_STATE_REQUEST:
            return [combined.pop() + frames[0][1:]]
        return frames

    radio.respond = respond
    w.drum.plus.click()
    until(lambda: w.drum.state.tempo_bpm == 111)
    assert w.drum.state.payload == bytes.fromhex("00 1a 23 2d 37 2d 00 6f")
    t.start_bpm.setText("111")
    t.end_bpm.setText("130")
    t.start_button.click()
    until(lambda: t.run.phase is Phase.RUNNING)
    advance(t, 120)
    until(lambda: t.run.phase is Phase.COMPLETED)
    assert w.drum.state.tempo_bpm == 130 and w.drum.state.playing
    w.drum.play.click()
    until(lambda: w.drum.state.playing is False)
    assert len(radio.links) == 1 and len(writes(radio)) == 2 and not combined
    t.start_bpm.setText("60")
    t.end_bpm.setText("80")
    t.policy.setCurrentText("Stop playback")
    t.start_button.click()
    advance(t, 122)
    until(lambda: t.run.phase is Phase.RUNNING)
    assert w.drum.state.tempo_bpm == 60 and w.drum.state.playing
    advance(t, 242)
    until(lambda: t.run.phase is Phase.COMPLETED)
    assert w.drum.state.tempo_bpm == 80 and w.drum.state.playing is False
    assert len(radio.links) == 1 and len(writes(radio)) == 4 and not combined
