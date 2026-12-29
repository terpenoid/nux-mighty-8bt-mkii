"""Physical drum events have no guitar write permission."""
import json
from pathlib import Path

import pytest

from nux import protocol, usbmon
from nux.models import DIRECT_CONTROLS, PARAMETERS, READABLE, LiveState, StoredPreset

@pytest.mark.parametrize("cc,name,limits", [
    (77, "drum play/stop", (0, 1)),
    (79, "drum volume", (0, 100)),
])
def test_event_only_contract(cc, name, limits):
    # Synthetic decoder inputs do not establish hardware behavior.
    for value in limits:
        raw = bytes([0xB0, cc, value])
        event = protocol.decode(raw)
        assert (event.kind, event.name, event.value, event.raw) == (
            "control_change", name, value, raw)
    param = PARAMETERS[cc]
    assert (param.name, param.event_status, param.limits) == (name, "VERIFIED", limits)
    assert param.offset is param.payload_status is None
    assert param.input_range is param.outgoing_status is None
    assert not param.writable
    assert name not in READABLE and name not in DIRECT_CONTROLS
    for snapshot in (LiveState, StoredPreset):
        assert name not in snapshot(0, bytes(128)).parameters
