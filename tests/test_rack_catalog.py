"""Render the production strips for every reviewed model without a session."""
import pytest
pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtWidgets import QComboBox, QCheckBox

from nux.blocks import catalog, parameters
from nux.desktop import BlockEditorWidget, STRIPS
from nux.models import LiveState
from test_desktop import qt_app


@pytest.mark.parametrize("style", ["slider", "knob"])
def test_all_strips_passive(qt_app, style):
    events = []
    total = fields = 0
    for key, title, color in STRIPS:
        strip = BlockEditorWidget(key, title, color, style)
        strip.edit.connect(lambda *args: events.append(args))
        block = catalog()[key]
        for model in block["models"]:
            if not model["name"]:
                continue
            total += 1
            payload = bytearray(128)
            payload[block["offset"]] = model["id_candidate"]
            strip.display(LiveState(0, bytes(payload)))
            assert strip.models.currentText() == model["name"]
            assert strip.models.isEnabled() == (key != "gate")
            for control in parameters(model).values():
                fields += 1
                name = control["name"]
                binding, widget, _ = strip.controls[name]
                assert binding == control["write_key"]
                if control["type"] == "enum":
                    assert isinstance(widget, QComboBox)
                    assert {str(widget.itemData(i)): widget.itemText(i) for i in range(widget.count())} == control["choices"]
                elif control["type"] == "boolean":
                    assert isinstance(widget, QCheckBox)
                else:
                    assert strip.numeric[name].kind == style
            assert strip.minimumSizeHint().width() >= 135
        strip.deleteLater()
    assert (total, fields) == (98, 340)
    assert not events
