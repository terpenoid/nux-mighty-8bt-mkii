"""Hold the worker at readback and inspect actual Qt controls."""
from contextlib import nullcontext
from threading import Event

import pytest
pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from nux.desktop import Window
from nux.gui_session import Session
from test_desktop import qt_app, settings, until
from test_gui_bluetooth import radio, connected_window, LIVE


@pytest.mark.parametrize("transport", ["usb", "demo", "bluetooth"])
@pytest.mark.parametrize("kind", ["slider", "knob", "fader"])
def test_requested_until_readback(settings, radio, monkeypatch, transport, kind):
    waiting, release = Event(), Event()
    send = radio.amp.send
    written = False

    def hold(packet):
        nonlocal written
        if packet[0] == 176:
            written = True
        elif packet == LIVE and written:
            waiting.set()
            assert release.wait(3)
        send(packet)

    monkeypatch.setattr(radio.amp, "send", hold)
    if transport == "bluetooth":
        w = connected_window(settings, radio)
    else:
        monkeypatch.setattr(Session, "connection", lambda self: nullcontext(radio.amp))
        w = Window(transport == "demo", settings=settings)
        w.show()
        if transport == "usb":
            w.connection_click()
        until(lambda: w.port_name and w.confirmed_context())
    try:
        w.set_controls(kind)
        fader = kind == "fader"
        c = w.fader if fader else w.strips["amp"].numeric["Gain"]
        before = w.confirmed
        assert c.confirmed == (50 if fader else 40)
        start = c.track.rect().center()
        if kind == "slider":
            c.track.setFixedWidth(214)
            delta = QPoint(50, 0)
        else:
            delta = QPoint(0, -25)
        QTest.mousePress(c.track, Qt.LeftButton, pos=start)
        QTest.mouseMove(c.track, start + delta)
        target = c.value
        assert target != c.confirmed and (fader or target == 65)
        history = []
        display = c._display
        monkeypatch.setattr(c, "_display", lambda n: (history.append(n), display(n)))
        QTest.mouseRelease(c.track, Qt.LeftButton, pos=start + delta)
        until(waiting.is_set)
        w.render_controls()
        w.sync_editor()
        assert w.pending and w.confirmed is before and c.confirmed != target
        assert c.value == target and c.field.text() == c.formatter(target)
        release.set()
        until(lambda: not w.pending)
        assert c.confirmed == c.value == target == w.confirmed.payload[84 if fader else 27]
        assert set(history) == {target}
    finally:
        release.set()
        w.close()
        until(lambda: not w.worker)


def test_rejected_edit_restores_actual_snapshot(settings, radio):
    w = connected_window(settings, radio)
    c = w.strips["amp"].numeric["Gain"]
    radio.amp.payload[27] = 38
    QTest.keyClick(c.track, Qt.Key_Right)
    assert c.value == 41 and c.confirmed == 40
    until(lambda: not w.pending)
    assert c.value == c.confirmed == w.confirmed.gain == 38
    assert "Unconfirmed" in w.statusBar().currentMessage()
    assert radio.actions[-2:] == [LIVE, LIVE]
