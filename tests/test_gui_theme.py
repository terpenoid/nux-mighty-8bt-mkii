"""Exercise the editor's inherited theme on the isolated demo endpoint."""
import pytest

pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtGui import QColor, QPalette
from test_desktop import editor, qt_app, settings, until
from test_gui_presets import contrast, system_palette

from nux import gui_theme as theme, protocol


def check_colors(widget, background, foreground, expected):
    palette = widget.palette()
    bg = palette.color(background)
    fg = palette.color(foreground)
    assert bg == QColor(expected)
    assert contrast(bg.rgb(), fg.rgb()) >= 4.5


def test_rack_theme(system_palette, editor, qt_app):
    window, midi = editor
    midi.sent.clear()
    qt_app.processEvents()  # Let the initial layout settle after the first snapshot.
    window.layout().activate()
    size = window.size()
    assert window.styleSheet() == theme.STYLE
    assert len(window.strips) == 7
    states = set()
    for strip in window.strips.values():
        enabled = strip.state.enabled
        states.add(enabled)
        button = strip.toggle
        assert button.isChecked() == enabled
        assert button.accessibleDescription() == ("Enabled" if enabled else "Bypassed")
        color = button.accent if enabled else button.muted
        assert color.name() in strip.rule.styleSheet()
        assert strip.rule.grab().toImage().pixelColor(5, 1).name() == color.name()
        assert contrast(QColor(theme.PANEL).rgb(), color.rgb()) >= 4.5
    assert states == {True, False}

    gate = window.strips["gate"].models
    assert not gate.isEnabled()
    check_colors(gate, QPalette.Button, QPalette.ButtonText, theme.DISABLED_BG)
    models = window.strips["amp"].models
    models.setFocus()
    qt_app.processEvents()
    assert models.hasFocus()
    check_colors(models, QPalette.Button, QPalette.ButtonText, theme.CONTROL)
    image = models.grab().toImage()
    assert image.pixelColor(image.width() // 2, 0) == QColor(theme.FOCUS)
    models.showPopup()
    qt_app.processEvents()
    try:
        assert models.view().isVisible()
        check_colors(models.view(), QPalette.Highlight, QPalette.HighlightedText, theme.SELECTION)
    finally:
        models.hidePopup()
    window.grab()
    assert window.size() == size and not midi.sent


def test_drum_theme(system_palette, editor, qt_app):
    window, midi = editor
    midi.sent.clear()
    window.open_drum()
    drum = window.drum
    until(lambda: drum.phase == "confirmed")
    check_colors(drum.play, QPalette.Button, QPalette.ButtonText, theme.PRIMARY)
    check_colors(drum.tempo, QPalette.Highlight, QPalette.HighlightedText, theme.SELECTION)
    assert drum.tempo.font().pixelSize() == theme.TEMPO_SIZE
    drum.trainer.toggle.click()
    qt_app.processEvents()
    field = drum.trainer.start_bpm
    assert field.isVisible() and field.font().pixelSize() == theme.ACTION_SIZE
    check_colors(field, QPalette.Base, QPalette.Text, theme.INPUT_BG)
    for name, dial in drum.dials.items():
        assert dial.color == QColor(theme.VOLUME if name == "volume" else theme.ACCENT)
        assert dial.width() == dial.height() == 84
    drum.grab()
    assert midi.sent == [protocol.DRUM_STATE_REQUEST]
