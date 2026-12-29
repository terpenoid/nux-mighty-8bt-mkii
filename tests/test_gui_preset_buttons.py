"""Preset navigation uses confirmed Session state and the shared palette."""
import pytest

pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest

from nux import gui_theme as theme, protocol
from nux.demo import DemoTransport
from nux.models import LiveState
from test_desktop import editor, qt_app, settings, until
from test_gui_presets import contrast, open_manager, system_palette

COLORS = ("#51c86c", "#ff9d35", "#ff5353", "#528cf5", "#49d9df", "#ab68e5", "#ef87bd")


def checked(w):
    return [i for i, button in enumerate(w.slots) if button.isChecked()]


def check_digit(button, fill):
    image = button.grab().toImage()
    scale = image.devicePixelRatio()
    background = image.pixelColor(round(8 * scale), round(17 * scale))
    assert background == QColor(fill)
    # Only the glyph is inside this area, away from the outline.
    pixels = [image.pixel(x, y) for x in range(round(11 * scale), round(23 * scale))
              for y in range(round(10 * scale), round(24 * scale))]
    assert sum(contrast(background.rgb(), pixel) >= 4.5 for pixel in pixels) >= 5


def test_palette_geometry_and_passive_rendering(system_palette, editor, qt_app):
    w, midi = editor
    qt_app.processEvents()
    midi.sent.clear()
    assert theme.PRESET_COLORS == COLORS and len(w.slots) == 7
    initial = [b.geometry() for b in w.slots]
    assert len({rect.y() for rect in initial}) == 1
    assert all(30 <= rect.width() == rect.height() <= 34 for rect in initial)
    for i, button in enumerate(w.slots):
        assert button.text() == str(i+1) and button.accent.name() == COLORS[i]
        state = LiveState(i, midi.bank[i])
        w.display(state, False, w.serial)
        qt_app.processEvents()
        assert checked(w) == [i]
        check_digit(button, COLORS[i])
        other = w.slots[(i+1) % 7]
        check_digit(other, theme.INSET_BG)
        assert [b.geometry() for b in w.slots] == initial
    assert not midi.sent


def test_focus_pressed_and_disabled_no_geometry_shift(editor, qt_app):
    w, midi = editor
    midi.sent.clear()
    b = w.slots[4]
    start = b.geometry()
    b.setFocus()
    qt_app.processEvents()
    assert b.hasFocus()
    image = b.grab().toImage()
    assert any(image.pixelColor(image.width() // 2, y) == QColor(theme.FOCUS)
               for y in range(3))
    QTest.mouseMove(b, b.rect().center())
    check_digit(b, theme.CONTROL)
    b.setDown(True)
    check_digit(b, theme.PRESSED)
    b.setDown(False)
    w.arm(False)
    assert not any(slot.isEnabled() for slot in w.slots)
    check_digit(b, theme.DISABLED_BG)
    check_digit(w.slots[0], theme.DISABLED)
    w.arm(True)
    assert b.geometry() == start and not midi.sent


@pytest.mark.parametrize("drop", [False, True])
def test_click_never_checks_before_readback(editor, monkeypatch, drop):
    w, midi = editor
    manager = open_manager(w)
    until(lambda: manager.future is None)
    manager.table.selectRow(6)
    original = midi.send

    def send(packet):
        if drop and packet == protocol.program_change(3):
            midi.sent.append(packet)
        else:
            original(packet)

    monkeypatch.setattr(midi, "send", send)
    midi.sent.clear()
    w.slots[3].setFocus()
    QTest.keyClick(w.slots[3], Qt.Key.Key_Space)
    assert w.pending and checked(w) == [0] and not any(b.isEnabled() for b in w.slots)
    assert manager.active.text() == "Active preset: 1"
    until(lambda: not w.pending)
    index = 0 if drop else 3
    assert checked(w) == [index] and w.confirmed.index == index
    assert manager.active.text() == f"Active preset: {index + 1}"
    assert manager.table.currentRow() == 6
    assert midi.writes() == [protocol.program_change(3)]
    if drop:
        assert "Unconfirmed" in w.statusBar().currentMessage()


def test_physical_change_stale_and_disconnect(editor):
    w, midi = editor
    m = open_manager(w)
    assert not any(b.isEnabled() for b in w.slots)
    until(lambda: m.future is None)
    midi.sent.clear()
    DemoTransport.send(midi, protocol.program_change(5))
    midi.queue.append(protocol.program_change(5))
    until(lambda: m.active.text() == "Active preset: Unknown")
    assert not checked(w) and not any(b.isEnabled() for b in w.slots)
    until(lambda: checked(w) == [5])
    assert m.active.text() == "Active preset: 6" and all(b.isEnabled() for b in w.slots)
    w.connection_click()
    assert not checked(w)
    until(lambda: w.worker is None)
    assert not checked(w) and not any(b.isEnabled() for b in w.slots)
    assert not midi.writes()
