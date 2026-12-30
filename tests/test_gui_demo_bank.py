"""Use the packaged Demo bank without the editor gesture calibration fixture."""
import pytest

pytest.importorskip("PySide6.QtWidgets")
from nux import files
from nux.demo import DemoTransport
from nux.desktop import Window
from nux.gui_session import Session
from test_desktop import qt_app, settings, until
from test_gui_presets import open_manager, read_bank


def test_demo_lifecycle(settings, tmp_path, monkeypatch):
    midi = DemoTransport()
    original = tuple(midi.bank)
    settings.setValue("save/directory", str(tmp_path))
    w = Window(True, lambda demo: Session(demo, lambda: midi), settings=settings)
    w.show()
    try:
        until(lambda: w.confirmed_context() and w.slots[0].isEnabled())
        assert w.confirmed.payload == original[0]
        for i, payload in enumerate(original):
            if i:
                w.slots[i].click()
            until(lambda: w.confirmed.index == i and not w.pending and w.slots[0].isEnabled())
            assert w.confirmed.payload == payload and w.slots[i].isChecked()
            for kind in ("slider", "knob"):
                w.set_controls(kind)
                assert w.fader.confirmed == payload[84]
                for key, strip in w.strips.items():
                    state = w.confirmed.blocks[key]
                    assert strip.models.currentText() == state.model_name
                    assert strip.toggle.isChecked() == state.enabled
                    assert strip.controls.keys() == state.parameters.keys()
                    for name, control in strip.numeric.items():
                        assert control.kind == kind and control.confirmed == state.parameters[name]["raw"]
                        assert control.track.isEnabled()
        w.send("scalar", "gain", 41)
        until(lambda: not w.pending and w.saver.save.isEnabled())
        manager = open_manager(w)
        until(lambda: not manager.busy and manager.refresh.isEnabled())
        read_bank(manager)
        assert manager._full()
        manager.compare.click()
        until(lambda: manager.comparison and not manager.busy)
        report = manager.details.toPlainText()
        assert "1 different bytes" in report and "Offset 27: AMP · AGL · Gain 41 → AMP · AGL · Gain 38" in report
        manager.close()
        monkeypatch.setattr(w.saver, "_confirm_save", lambda plan: True)
        w.saver.save.click()
        until(lambda: not w.saver.busy and not w.modified)
        assert tuple(s.payload for s in files.load_bank(w.saver.save_path).presets) == original
        changed = original[6][:27] + bytes([41]) + original[6][28:]
        assert tuple(midi.bank) == (*original[:6], changed)
        assert w.worker.stored.payload == w.confirmed.payload == changed
        assert tuple(s.snapshot.payload for s in w.saver.bank.slots) == tuple(midi.bank)
    finally:
        w.close()
        until(lambda: not w.worker)
    fresh = Window(True, settings=settings)
    fresh.show()
    try:
        until(lambda: fresh.confirmed_context())
        assert fresh.confirmed.payload == original[0]
        bank = fresh.worker.request_stored_bank().result(3)
        assert tuple(slot.snapshot.payload for slot in bank.slots) == original
    finally:
        fresh.close()
        until(lambda: not fresh.worker)
