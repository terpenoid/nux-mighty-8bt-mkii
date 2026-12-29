"""Production window sizing on isolated Qt screens and the memory endpoint."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import QPoint, QRect, QSettings, QSize, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QScrollArea, QWidget

from nux.blocks import catalog, model_named
from nux.desktop import Window
from nux.gui_session import Session
from test_desktop import Trace, editor, qt_app, settings, until


def settle():
    for _ in range(4):
        QApplication.processEvents()
    QTest.qWait(15)


def at_minimum(widget):
    settle()
    widget.resize(1, 1)
    settle()
    assert widget.size() == widget.minimumSize()
    return widget.size()


def bars(view):
    return (view.horizontalScrollBar().maximum() > 0, view.verticalScrollBar().maximum() > 0)


def check_fallback(window, view):
    regular = window.minimumSize()
    frame = QSize(12, 32)
    for width, height, expected in [(500, 980, (True, False)), (1500, 400, (False, True)),
                                    (500, 400, (True, True))]:
        window.window_fit.apply(QRect(0, 0, width, height), frame)
        settle()
        assert window.width() <= width - frame.width() and window.height() <= height - frame.height()
        assert bars(view) == expected
        view.ensureVisible(view.widget().width() - 1, view.widget().height() - 1)
        settle()
        assert view.viewport().rect().contains(view.widget().mapTo(view.viewport(), view.widget().rect().bottomRight()))
        window.window_fit.fit()
        settle()
        assert window.minimumSize() == regular and bars(view) == (False, False)


def check_trainer_cycles(d, collapsed, expanded):
    area = d.findChild(QScrollArea)
    toggle = d.trainer.toggle
    assert not d.isModal() and not d.windowFlags() & Qt.WindowMaximizeButtonHint
    assert d.windowFlags() & Qt.WindowMinimizeButtonHint and d.windowFlags() & Qt.WindowCloseButtonHint
    assert collapsed.width() == expanded.width()
    for _ in range(10):
        for expected in (expanded, collapsed):
            toggle.click()
            settle()
            assert d.minimumSize() == d.maximumSize() == d.size() == expected
            d.resize(expected + QSize(60, 50))
            assert d.size() == expected
            d.resize(1, 1)
            settle()
            assert d.size() == expected and not any(bars(area))


def check_bank_distribution(manager):
    table = manager.table
    size = manager.size()
    height = table.height()
    rows = [table.rowHeight(i) for i in range(7)]
    report = manager.details.height()
    buttons = [manager.refresh, manager.activate, manager.compare, manager.open_file,
               manager.export, manager.preview, manager.extract]
    heights = [b.height() for b in buttons]
    widths = [table.columnWidth(i) for i in range(4)]
    assert widths[0] < widths[1] < min(widths[2:])
    assert sum(rows) == table.viewport().height()
    for column, width in enumerate(widths):
        assert width >= table.horizontalHeader().sectionSizeHint(column)
    for column, key in ((2, "amp"), (3, "ir")):
        for model in catalog()[key]["models"]:
            if model["name"]:
                assert table.fontMetrics().horizontalAdvance(model["name"]) < widths[column]
    manager.resize(size + QSize(0, 200))
    settle()
    assert table.height() == height and [table.rowHeight(i) for i in range(7)] == rows
    assert [b.height() for b in buttons] == heights
    assert manager.details.height() == report + 200 and not any(bars(table))
    manager.resize(size + QSize(400, 0))
    settle()
    assert [table.columnWidth(i) for i in range(4)] == [*widths[:2], widths[2] + 200, widths[3] + 200]
    assert table.height() == height and manager.details.height() == report
    manager.resize(size)
    settle()
    assert manager.minimumSize() == size and not any(bars(table))


def test_bank_sections_survive_refresh_and_stale(editor):
    w, midi = editor
    w.open_manager()
    manager = w.manager
    until(lambda: manager.future is None and manager.refresh.isEnabled())
    at_minimum(manager)
    table = manager.table
    widths = [table.columnWidth(i) for i in range(4)]
    assert table.sizeHintForColumn(0) <= widths[0]
    manager.bank_context = None
    manager._render()
    settle()
    assert table.item(0, 1).text() == "Stale (previously read)"
    assert table.sizeHintForColumn(1) <= widths[1]
    assert widths == [table.columnWidth(i) for i in range(4)]
    manager.refresh.click()
    until(lambda: manager.future is None and manager.refresh.isEnabled())
    settle()
    assert table.item(0, 1).text() == "Read"
    assert widths == [table.columnWidth(i) for i in range(4)] and not midi.writes()


def test_fixed_drum_position_and_legacy_geometry(editor):
    w, midi = editor
    w.open_drum()
    d = w.drum
    until(lambda: d.phase == "confirmed")
    settle()
    compact = d.size()
    sent = list(midi.sent)
    d.move(35, 24)
    d.trainer.toggle.click()
    settle()
    expanded = d.size()
    assert midi.sent == sent and expanded.height() > compact.height()
    d.close()
    w.open_drum()
    until(lambda: w.drum.phase == "confirmed")
    settle()
    assert w.drum.pos() == QPoint(35, 24) and w.drum.size() == expanded
    w.drum.trainer.toggle.click()
    settle()
    assert w.drum.size() == compact
    w.drum.close()
    legacy = QWidget()
    legacy.resize(950, 850)
    w.settings.setValue("drum/geometry", legacy.saveGeometry())
    w.open_drum()
    until(lambda: w.drum.phase == "confirmed")
    settle()
    assert w.drum.size() == compact and not midi.writes()


def strip_positions(w):
    positions = set()
    for strip in w.strips.values():
        positions.add(tuple(widget.y() for widget in
                            (strip.rule, strip.toggle, strip.actions, strip.models, strip.body)))
        assert strip.rule.y() == strip.contentsRect().top() + strip.layout_box.contentsMargins().top()
        assert strip.body.height() > 0
    assert len(positions) == 1 and len(w.strips) == 7
    return positions


def check_connection_layout(store, kind):
    from unittest.mock import patch
    from test_gui_connection import MemoryBackend, PORT
    from test_gui_recovery import RECOVER, lose, retry

    backend = MemoryBackend()
    store.setValue(RECOVER, True)
    store.setValue("appearance/controls", kind)
    with patch("mido.Backend", backend.backend):
        w = Window(settings=store)
        w.show()
        try:
            settle()
            assert w.kind == kind
            reference = strip_positions(w), w.size()

            def check(modified=False):
                settle()
                assert (strip_positions(w), w.size()) == reference
                assert not backend.midi.writes()
                assert bool(w.modified) == w.saver.save.isEnabled() == modified
                if not w.confirmed_context():
                    assert not w.patch.isEnabled() and w.modified is None
                    assert all(not s.isEnabled() for s in w.strips.values())
                if w.confirmed is None:
                    assert all(not s.controls and not s.models.currentText() and not s.body.children()
                               for s in w.strips.values())

            check()
            backend.names = []
            w._start_on_launch()
            until(w.retry.isActive)
            check()
            w.cancel_retry.click()
            check()
            assert not backend.midi.sent
            backend.names = [PORT]
            w.connect_btn.click()
            assert not w.patch.isEnabled() and "Connecting" in w.status.text()
            assert strip_positions(w) == reference[0]
            until(lambda: w.port_name and w.confirmed_context())
            check()
            assert w.patch.isEnabled() and not w.modified
            snapshot = w.confirmed
            models = [s.models.currentText() for s in w.strips.values()]
            assert all(models)
            lose(w, backend)
            check()
            assert w.confirmed is snapshot and "stale" in w.status.text()
            assert [s.models.currentText() for s in w.strips.values()] == models
            retry(w, backend, index=0)
            check(modified=True)  # Recovery fixture changes the live Gain.
            assert w.patch.isEnabled()
            w.connect_btn.click()
            until(lambda: w.worker is None)
            check()
        finally:
            w.close()


def review(settings, palette):
    app = QApplication([])
    colors = app.palette()
    light = palette == "light"
    for role in (QPalette.Window, QPalette.Button, QPalette.Base):
        colors.setColor(role, QColor("white" if light else "black"))
    for role in (QPalette.WindowText, QPalette.ButtonText, QPalette.Text):
        colors.setColor(role, QColor("black" if light else "white"))
    app.setPalette(colors)
    store = QSettings(settings, QSettings.IniFormat)
    old = QWidget()
    old.resize(420, 320)
    for key in ("window/geometry", "drum/geometry"):
        store.setValue(key, old.saveGeometry())
    store.setValue("unrelated", "kept")
    midi = Trace()
    for key, name in dict(amp="Dual Rect", efx="Katana", mod="S.C.F.", delay="Mod Delay").items():
        midi.payload[catalog()[key]["offset"]] = model_named(key, name)["id_candidate"]
    midi.bank[0] = bytes(midi.payload)
    w = Window(True, lambda demo: Session(demo, lambda: midi), settings=store)
    w.show()
    try:
        until(w.patch.isEnabled)
        settle()
        assert w.size() == w.minimumSize()
        minimum = at_minimum(w)
        before = w.confirmed_context(), w.modified, list(midi.sent)
        for kind in ("slider", "knob"):
            w.set_controls(kind)
            settle()
            assert w.size() == minimum
            assert len(w.strips["amp"].numeric) == 6
            assert all(bars(area) == (False, False) for area in w.findChildren(QScrollArea))
            assert w.column.geometry().right() < w.rack_scroll.viewport().width()
        check_fallback(w, w.rack_scroll)
        large, small = sorted(app.screens(), key=lambda s: -s.availableGeometry().width())
        w.move(small.availableGeometry().topLeft())
        until(lambda: w.screen() == small and small.availableGeometry().contains(w.frameGeometry()))
        settle()
        assert bars(w.rack_scroll) == (True, True)
        w.move(large.availableGeometry().topLeft())
        until(lambda: w.screen() == large and w.minimumSize() == minimum)
        settle()
        assert not any(bars(w.rack_scroll))
        assert (w.confirmed_context(), w.modified, midi.sent) == before
        w.send("select", "amp", "Jazz Clean")
        until(lambda: not w.pending and w.patch.isEnabled())
        assert w.confirmed.blocks["amp"].model_name == "Jazz Clean"
        w.slots[1].click()
        until(lambda: w.confirmed.index == 1 and w.patch.isEnabled())
        settle()
        assert w.size() == minimum and bars(w.rack_scroll) == (False, False)
        w.resize(minimum + QSize(100, 80))
        larger = w.size()
        w.open_drum()
        d = w.drum
        until(lambda: d.phase == "confirmed")
        area = d.findChild(QScrollArea)
        sent = list(midi.sent)
        collapsed = at_minimum(d)
        assert bars(area) == (False, False)
        d.trainer.toggle.click()
        settle()
        expanded = d.size()
        assert expanded.height() > collapsed.height() and bars(area) == (False, False)
        assert all(control.isVisible() for control in (d.category, d.rhythm, d.play, d.tap, d.tempo,
                   d.status, d.refresh_button, d.trainer.start_button, *d.dials.values()))
        d.trainer.mode.setCurrentText("Step")
        settle()
        assert d.size() == expanded and not any(bars(area))
        assert d.trainer.step.isVisible() and d.trainer.interval.isVisible()
        check_fallback(d, area)
        d.move(small.availableGeometry().topLeft())
        until(lambda: d.screen() == small and small.availableGeometry().contains(d.frameGeometry()))
        settle()
        assert bars(area)[1] and d.size() == d.minimumSize() == d.maximumSize()
        d.move(large.availableGeometry().topLeft())
        until(lambda: d.screen() == large and d.size() == expanded)
        settle()
        assert not any(bars(area))
        d.trainer.toggle.click()
        settle()
        assert d.size() == collapsed and at_minimum(d) == collapsed
        check_trainer_cycles(d, collapsed, expanded)
        assert midi.sent == sent
        d.resize(expanded + QSize(50, 70))
        assert d.size() == collapsed
        d.trainer.toggle.click()
        settle()
        assert d.size() == expanded
        d.close()
        w.open_drum()
        until(lambda: w.drum.phase == "confirmed")
        settle()
        assert w.drum.size() == expanded
        w.drum.close()
        w.open_manager()
        manager = w.manager
        until(lambda: manager.future is None)
        size = at_minimum(manager)
        table = manager.table
        outer = manager.findChild(QScrollArea)
        assert bars(outer) == bars(table) == (False, False)
        assert table.horizontalHeader().isVisible()
        for row in range(7):
            for column in range(4):
                assert table.viewport().rect().contains(table.visualItemRect(table.item(row, column)))
        assert all(button.isVisible() for button in (manager.refresh, manager.compare, manager.activate,
                   manager.open_file, manager.export, manager.extract, manager.preview))
        sent = list(midi.sent)
        check_bank_distribution(manager)
        assert midi.sent == sent
        manager.details.setPlainText("Comparison line\n" * 500)
        settle()
        assert manager.size() == size and bars(manager.details)[1] and not any(bars(table))
        check_fallback(manager, outer)
        manager.close()
        w.open_tuner()
        tuner = w.tuner
        until(lambda: not tuner.discovery or not tuner.discovery.isRunning())
        at_minimum(tuner)
        assert not tuner.findChildren(QScrollArea)
        assert tuner.history.size() == tuner.history.size().expandedTo(tuner.history.minimumSize())
        tuner.close()
        until(lambda: w.tuner is None)
        assert w.size() == larger and w.minimumSize() == minimum
        w.open_drum()
        until(lambda: w.drum.phase == "confirmed")
        settle()
        assert w.drum.size() == expanded
        w.drum.move(60, 50)
    finally:
        w.close()
    again = Window(settings=store)
    again.show()
    settle()
    assert again.size() == larger and store.value("unrelated") == "kept"
    again.open_drum()
    settle()
    assert again.drum.trainer.toggle.isChecked() and again.drum.size() == expanded
    assert again.drum.pos() == QPoint(60, 50)
    again.drum.trainer.toggle.click()
    settle()
    assert again.drum.size() == collapsed
    again.close()
    for kind in ("slider", "knob"):
        check_connection_layout(store, kind)


@pytest.mark.parametrize("scale", ["1", "1.5"])
@pytest.mark.parametrize("palette", ["light", "dark"])
def test_window_geometry(tmp_path, scale, palette):
    config = tmp_path / "screens.json"
    config.write_text(json.dumps({"screens": [dict(name="large", width=2400, height=1500,
                                                   logicalDpi=96, logicalBaseDpi=96, dpr=1),
                                              dict(name="small", x=2400, y=0, width=740, height=530,
                                                   logicalDpi=96, logicalBaseDpi=96, dpr=1)]}))
    subprocess.run([sys.executable, str(Path(__file__).resolve()), str(tmp_path / "isolated.ini"), palette],
                   env=dict(os.environ, QT_QPA_PLATFORM=f"offscreen:configfile={config}", QT_SCALE_FACTOR=scale,
                            XDG_CONFIG_HOME=str(tmp_path), XDG_DATA_HOME=str(tmp_path)),
                   check=True, timeout=30)


if __name__ == "__main__":
    review(*sys.argv[1:])
