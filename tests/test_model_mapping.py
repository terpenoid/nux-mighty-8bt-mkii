import pytest
from nux.blocks import catalog, model_named, parameters, validate_value


def test_special_parameters():
    ir = catalog()["ir"]["models"]
    assert len({m["schema"] for m in ir if m["name"]}) == 1
    assert [p["name"] for p in parameters(model_named("ir","G-J15")).values()] == ["Level","Low Cut","High Cut"]
    rate = next(p for p in parameters(model_named("mod","U-Vibe")).values() if p["name"] == "Rate")
    assert rate["minimum_marker_final"] == 28 and rate["operator_minimum"] == 0
    assert min(rate["movement_values"]) == 28
    touch = parameters(model_named("efx","Touch Wah"))["efx.type"]
    assert touch["widget_style"] == "rotary" and touch["choices"] == {"0":"CRY","1":"VX","2":"FULL","3":"TALK"}
    for code in range(4):
        validate_value(touch, code)
    with pytest.raises(ValueError):
        validate_value(touch, 4)
    for block in ("efx","mod"):
        mode = next(p for p in parameters(model_named(block,"U-Vibe")).values() if p["name"] == "Mode")
        assert mode["type"] == "enum" and mode["choices"] == {"0":"Chorus","1":"Vibrato"}
