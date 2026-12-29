"""Exercise real Qt input without a MIDI endpoint."""
import pytest

pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QVBoxLayout, QWidget

from nux.gui_parameters import Parameter, ParameterControl
from test_desktop import qt_app


@pytest.fixture(params=["slider", "knob", "fader"])
def setup_control(qt_app, request):
    host = QWidget()
    layout = QVBoxLayout(host)
    other = QPushButton("Other")
    layout.addWidget(other)
    c = ParameterControl(Parameter("Test", 0, 100), 50, request.param)
    layout.addWidget(c)
    host.resize(230, 370)
    host.show()
    qt_app.processEvents()
    other.setFocus()
    events = []
    c.requested.connect(events.append)
    yield c, other, events
    host.close()
    host.deleteLater()
    qt_app.processEvents()


def wheel(widget, angle=120, mod=Qt.NoModifier, pixel=0):
    center = widget.rect().center()
    e = QWheelEvent(QPointF(center), QPointF(widget.mapToGlobal(center)), QPoint(0, pixel),
                    QPoint(0, angle), Qt.NoButton, mod, Qt.NoScrollPhase, False)
    QApplication.sendEvent(widget, e)


def drag(c, shift=False):
    track = c.track
    center = track.rect().center()
    shift = Qt.ShiftModifier if shift else Qt.NoModifier
    initial = c.value
    QTest.mousePress(track, Qt.LeftButton, shift, center)
    assert c.value == initial
    end = center + (QPoint(26, 0) if c.kind == "slider" else QPoint(0, -26))
    event = QMouseEvent(QEvent.MouseMove, QPointF(end), QPointF(track.mapToGlobal(end)),
                        Qt.NoButton, Qt.LeftButton, shift)
    QApplication.sendEvent(track, event)
    QTest.mouseRelease(track, Qt.LeftButton, shift, end)


def test_wheel_and_confirmation(setup_control):
    c, other, events = setup_control
    wheel(c.track)
    wheel(c.track, -120, Qt.ShiftModifier)
    assert events == [53, 52] and c.confirmed == 50 and other.hasFocus()
    c.set_confirmed(99)
    wheel(c.track)
    wheel(c.track)
    c.set_confirmed(1)
    wheel(c.track, -120)
    wheel(c.track, -120)
    assert events == [53, 52, 100, 0] and c.value == 0 and c.confirmed == 1
    assert other.hasFocus()


def test_high_resolution(setup_control):
    c, other, events = setup_control
    for _ in range(4):
        wheel(c.track, 30, pixel=10)
    assert c.value == 53
    for _ in range(4):
        wheel(c.field, 0, Qt.ShiftModifier, -10)
    assert events == [51, 52, 53, 52] and other.hasFocus()


def test_drag_preview_and_fine(setup_control):
    c, other, events = setup_control
    previews = []
    c.previewed.connect(previews.append)
    drag(c)
    normal = c.value
    assert normal > 50 and events == previews == [normal] and c.confirmed == 50
    c.set_confirmed(50)
    drag(c, True)
    assert 50 < c.value < normal and events == previews == [normal, c.value]


def test_navigation_and_edit(setup_control):
    c, other, events = setup_control
    QTest.keyClick(other, Qt.Key_Tab)
    assert c.track.hasFocus()
    QTest.keyClick(c.track, Qt.Key_Up)
    QTest.keyClick(c.track, Qt.Key_Left)
    assert events == [51, 50]
    QTest.keyClick(c.track, Qt.Key_Return)
    assert c.field.hasFocus()
    QTest.keyClicks(c.field, "61")
    QTest.keyClick(c.field, Qt.Key_Return)
    assert c.value == 61 and events == [51, 50, 61] and c.track.hasFocus()
    QTest.keyClick(c.track, Qt.Key_Tab)
    assert other.hasFocus()


def test_double_click_cancel_invalid_and_blur(setup_control):
    c, other, events = setup_control
    QTest.mouseDClick(c.field, Qt.LeftButton)
    assert c.field.hasFocus() and not events
    for invalid in ("101", "-1", "1.5", "x"):
        QTest.keyClicks(c.field, invalid)
        QTest.keyClick(c.field, Qt.Key_Enter)
        assert c.value == 50 and not events and not c.field.isReadOnly()
    QTest.keyClicks(c.field, "70")
    QTest.keyClick(c.field, Qt.Key_Escape)
    assert c.field.isReadOnly() and c.value == 50
    QTest.mouseDClick(c.field, Qt.LeftButton)
    QTest.keyClicks(c.field, "35")
    other.setFocus()
    assert c.field.text() == "50" and c.field.isReadOnly() and not events


@pytest.mark.parametrize("mode", ["disabled", "read_only"])
def test_locked(setup_control, mode):
    c, other, events = setup_control
    c.read_only = mode == "read_only"
    c.setEnabled(mode != "disabled")
    wheel(c.track)
    QTest.keyClick(c.track, Qt.Key_Right)
    QTest.mouseDClick(c.field, Qt.LeftButton)
    drag(c)
    assert not events and c.value == 50 and c.field.isReadOnly()


@pytest.mark.parametrize("kind", ["slider", "knob", "fader"])
def test_integer_grid(qt_app, kind):
    c = ParameterControl(Parameter("Fixture", -10, 30, 5, "units"), 0, kind)
    events = []
    c.requested.connect(events.append)
    wheel(c.track)
    wheel(c.track, -120, Qt.ShiftModifier)
    QTest.keyClick(c.track, Qt.Key_Left)
    assert events == [15, 10, 5] and c.field.text() == "5 units"
    with pytest.raises(ValueError):
        c.set_confirmed(6)
    QTest.mouseDClick(c.field, Qt.LeftButton)
    QTest.keyClicks(c.field, "7")
    QTest.keyClick(c.field, Qt.Key_Return)
    assert c.value == 5 and not c.field.isReadOnly()
    c.set_confirmed(25)
    assert c.field.isReadOnly() and c.value == 25 and len(events) == 3
    c.deleteLater()


def test_local_focus_modes(setup_control):
    from nux.gui_parameters import keyboard_focus

    c, other, events = setup_control
    QTest.keyClick(other, Qt.Key_Tab)
    assert keyboard_focus(c.track)
    QTest.mouseClick(c.track, Qt.LeftButton)
    assert c.track.hasFocus() and not keyboard_focus(c.track)
    QTest.keyClick(c.track, Qt.Key_Shift)
    assert not keyboard_focus(c.track)
    drag(c)
    assert not keyboard_focus(c.track)
    QTest.keyClick(c.track, Qt.Key_Right)
    assert keyboard_focus(c.track)
    QTest.mouseDClick(c.field, Qt.LeftButton)
    assert c.field.hasFocus() and not c.field.isReadOnly()
    QTest.keyClick(c.field, Qt.Key_Escape)
    assert keyboard_focus(c.track)
    other.setFocus()
    wheel(c.track)
    assert other.hasFocus() and not keyboard_focus(c.track)
    c.read_only = True
    QTest.keyClick(other, Qt.Key_Tab)
    assert keyboard_focus(c.track)
    old = c.value
    QTest.keyClick(c.track, Qt.Key_Up)
    assert c.value == old
    c.setEnabled(False)
    assert not keyboard_focus(c.track)


@pytest.mark.parametrize("height", [230, 355, 510])
def test_fader_geometry_and_raw_values(qt_app, height):
    c = ParameterControl(Parameter("Level", 0, 100), 50, "fader",
                         scale=("+12 dB", "0", "−12 dB"), formatter=lambda n: f"{n} raw")
    t = c.track
    t.resize(t.sizeHint().width(), height)
    marks = list(t.marks())
    assert [text for _, text, _ in marks if text] == ["+12 dB", "0", "−12 dB"]
    lengths = [length for _, _, length in marks]
    assert len(marks) == 9 and lengths == lengths[::-1]
    assert lengths[0] == lengths[4] == 0 and lengths[1] > lengths[2] > lengths[3] > 0
    for i, (y, label, length) in enumerate(marks):
        assert y + marks[-1-i][0] == height
        assert bool(label) != bool(length)
        if label:
            c.set_confirmed(100 - (i // 4) * 50)
            assert t.handle_y() == y
    c.set_confirmed(37)
    assert c.field.text() == "37 raw"
    assert marks[5][0] < t.handle_y() < marks[6][0]
    c.deleteLater()
