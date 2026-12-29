from copy import deepcopy
from dataclasses import replace
from importlib.resources import files
import json

import pytest

from nux.blocks import catalog
from nux.models import LiveState
from nux.planner import Confirmed, Records, plan_switch
from nux.profile import MemoryScope, ProfileStore


@pytest.fixture
def semantics():
    return json.loads(files("nux").joinpath("semantic_catalog.json").read_text())


def snapshot(slot=0, offsets=None):
    payload = bytearray([40] * 128)
    for b in catalog().values():
        payload[b["offset"]] = 1
    for offset, value in (offsets or {}).items():
        payload[offset] = value
    return Confirmed("stage", "real", "session-a", LiveState(slot, bytes(payload)))


def options(mode="remember_last_settings", **changes):
    return dict(model_switching=mode, model_memory="per_preset", amp_ir="remember_amp_ir_pairing",
                automatic_ir_change=False, bypass_policy="keep_current") | changes


def records(state, target, **kwargs):
    return Records(state.profile_id, state.namespace, MemoryScope("per_preset", preset_index=state.live.index),
                   target, **kwargs)


def run(semantics, state, target, *, settings=None, saved=None, recommendations=()):
    return plan_switch(state, target, settings or options(), saved or records(state, target),
                       semantics=semantics, blocks=catalog(), recommendations=recommendations)


def keyed(items):
    return {(f.block, f.key): f for f in items}


def test_preserve_semantic_key_across_offsets(semantics):
    # Move the destination byte in a fixture without changing its semantic group.
    dest = next(p for p in semantics["positions"] if p["context"] == ["amp", 2, "amp.master"])
    dest["offset"] = 40
    state = snapshot(offsets={28: 75, 40: 12})
    plan = run(semantics, state, ("amp", 2), settings=options("preserve_compatible_parameters"))
    changes = keyed(plan.changes)
    master = changes["amp", "amp.master"]
    assert (master.model_id, master.before, master.value, master.origin) == (2, 12, 75, "compatible:amp/1/amp.master")
    assert plan.status == "full" and len(changes) == 2
    assert keyed(plan.unchanged)["amp", "amp.bass"].origin.startswith("compatible:")
    dest["encoding"] = "different"
    plan = run(semantics, state, ("amp", 2), settings=options("preserve_compatible_parameters"))
    assert "unconfirmed_semantics" in keyed(plan.skipped)["amp", "amp.master"].reasons


@pytest.mark.parametrize("block,old,target,key,offset", [
    ("amp", 6, 1, "amp.bright", 32), ("mod", 8, 9, "mod.mode_31", 56),
])
def test_incompatible_even_when_code_matches(semantics, block, old, target, key, offset):
    state = snapshot(offsets={catalog()[block]["offset"]: old, offset: 1})
    target = (block, target)
    plan = run(semantics, state, target, settings=options("preserve_compatible_parameters"))
    assert keyed(plan.skipped)[block, key].reasons == ("incompatible_semantics", "no_default")
    assert (block, key) not in keyed(plan.unchanged + plan.changes)
    saved = records(state, target, user_defaults={key: {"raw": 0, "origin": "user"}})
    plan = run(semantics, state, target, settings=options("preserve_compatible_parameters"), saved=saved)
    assert keyed(plan.changes)[block, key].origin == "user_default"


@pytest.mark.parametrize("mode,missing", [
    ("load_model_defaults", ("no_default",)), ("remember_last_settings", ("no_memory", "no_default")),
])
def test_partial_and_missing_records(semantics, mode, missing):
    state, target = snapshot(), ("amp", 2)
    saved = records(state, target, memory={"amp.master": 63},
                    user_defaults={"amp.master": {"raw": 61, "origin": "user"},
                                   "amp.gain": {"raw": 25, "origin": "user"}})
    plan = run(semantics, state, target, settings=options(mode), saved=saved)
    assert plan.status == "partial"
    changes = keyed(plan.changes)
    assert changes["amp", "amp.master"].value == (63 if mode == "remember_last_settings" else 61)
    assert changes["amp", "amp.gain"].origin == "user_default"
    assert keyed(plan.skipped)["amp", "amp.middle"].reasons == missing
    empty = run(semantics, state, target, settings=options(mode))
    assert [(f.key, f.value) for f in empty.changes] == [("model", 2)]
    assert empty.status == "partial"


def test_trusted_packaged_defaults_only(semantics):
    state, target = snapshot(), ("amp", 2)
    entry = dict(context=["amp", 2, "amp.master"], raw=73, status="confirmed", source="fixture")
    semantics["application_defaults"] = [entry | {"origin": "application"}]
    semantics["editor_defaults"]["values"] = [entry | {"origin": "editor", "raw": 56}]
    def master():
        return keyed(run(semantics, state, target, settings=options("load_model_defaults")).changes)["amp", "amp.master"]
    assert (master().value, master().origin) == (73, "application_default")
    semantics["editor_defaults"]["status"] = "confirmed"
    assert (master().value, master().origin) == (56, "editor_default")
    semantics["editor_defaults"]["values"][0]["source"] = ""
    assert master().origin == "application_default"


def test_store_read_by_caller_and_scope_isolation(tmp_path, semantics):
    store = ProfileStore("stage", config_home=tmp_path)
    target = ("amp", 2)
    for i in (0, 6):
        store.save_memory(MemoryScope("per_preset", preset_index=i), *target, {"amp.master": 23 + i})
    original = store.path.read_bytes()
    for i in (0, 6):
        state = snapshot(i)
        scope = MemoryScope("per_preset", preset_index=i)
        saved = records(state, target, memory=store.get_memory(scope, *target),
                        user_defaults=store.get_user_defaults(*target), pair=store.get_pair(scope, 2))
        plan = run(semantics, state, target, saved=saved, settings=store.get_settings())
        assert keyed(plan.changes)["amp", "amp.master"].value == 23 + i
        assert store.path.read_bytes() == original
        for mismatch in (replace(saved, scope=MemoryScope("per_preset", preset_index=6-i)),
                         replace(saved, target=("amp", 6)), replace(saved, namespace="demo"),
                         replace(saved, profile_id="other")):
            with pytest.raises(ValueError):
                run(semantics, state, target, saved=mismatch)
        with pytest.raises(ValueError):
            run(semantics, state, target, saved=replace(saved, scope=MemoryScope("current_session_only", session_id="x")),
                settings=options(model_memory="current_session_only"))


IR = {"ir.level": 68, "ir.low_cut": 16, "ir.high_cut": 98}


@pytest.mark.parametrize("pair_mode,automatic,reason", [
    ("keep_current_ir", True, None), ("load_recommended_ir", False, "automatic_ir_disabled"),
    ("remember_amp_ir_pairing", False, "automatic_ir_disabled"),
    ("remember_amp_ir_pairing", True, "no_pair"), ("load_recommended_ir", True, "no_recommendation"),
])
def test_passive_or_missing_ir(semantics, pair_mode, automatic, reason):
    state, target = snapshot(), ("amp", 2)
    pair = {"ir_id": 20, "values": IR}
    saved = records(state, target, pair=None if reason == "no_pair" else pair)
    plan = run(semantics, state, target, settings=options(amp_ir=pair_mode, automatic_ir_change=automatic),
               saved=saved, recommendations=semantics["observed_amp_ir"])
    assert not any(f.block == "ir" for f in plan.changes)
    assert keyed(plan.unchanged)["ir", "ir.level"].value == 40
    if reason:
        assert keyed(plan.skipped)["ir", "pairing"].reasons == (reason,)


@pytest.mark.parametrize("mode,origin", [
    ("load_recommended_ir", "accepted_recommendation"), ("remember_amp_ir_pairing", "remembered_pair"),
])
def test_ir_steps_volume_and_order(semantics, mode, origin):
    state, target = snapshot(offsets={3: 65, 9: 65, 84: 99}), ("amp", 2)
    pair = {"ir_id": 20, "values": IR}
    saved = records(state, target, pair=pair, memory={"amp.master": 81})
    rec = pair | {"amp_id": 2, "status": "accepted", "source": "fixture"}
    plan = run(semantics, state, target, saved=saved, recommendations=[rec],
               settings=options(amp_ir=mode, automatic_ir_change=True, bypass_policy="enable"))
    assert [(f.block, f.key, f.value) for f in plan.changes] == [
        ("amp", "model", 2), ("amp", "amp.master", 81), ("ir", "model", 20),
        ("ir", "ir.level", 68), ("ir", "ir.low_cut", 16), ("ir", "ir.high_cut", 98), ("amp", "bypass", False)]
    assert {f.origin for f in plan.changes if f.block == "ir"} == {origin}
    assert keyed(plan.unchanged)["ir", "bypass"].value is True
    assert keyed(plan.unchanged)["patch", "patch.level"].value == 99
    assert plan.volume.possible_jump
    assert plan.volume.levels == (("amp", 1, 2, 40, 81), ("ir", 1, 20, 40, 68))


def test_invalid_pair_has_no_partial_ir_steps(semantics):
    state, target = snapshot(), ("amp", 2)
    for pair in ({"ir_id": 20, "values": {"ir.level": 1}},
                 {"ir_id": True, "values": IR}, {"ir_id": 20, "values": IR | {"ir.level": 128}}):
        plan = run(semantics, state, target, saved=records(state, target, pair=pair),
                   settings=options(automatic_ir_change=True))
        assert not any(f.block == "ir" for f in plan.changes)
        assert keyed(plan.skipped)["ir", "pairing"].reasons == ("invalid_pair",)


def test_unknown_code_bypass_and_same_model(semantics):
    state = snapshot(offsets={56: 99})
    target = ("mod", 8)
    saved = records(state, target, memory={"mod.mode": 9})
    plan = run(semantics, state, target, saved=saved, settings=options(bypass_policy="bypass"))
    assert plan.changes[0].key == "bypass" and plan.changes[0].model_id == 1
    assert "unknown_code" in keyed(plan.skipped)["mod", "mod.mode"].reasons
    assert not any(f.key == "mod.mode" for f in plan.changes)
    same = run(semantics, snapshot(offsets={6: 8, 56: 99}), target, saved=saved, settings=options(bypass_policy="bypass"))
    assert same.status == "no_changes" and not same.changes and not same.volume.possible_jump
    assert keyed(same.unchanged)["mod", "mod.mode"].reasons == ("unknown_code",)


def test_gate_and_purity(semantics, monkeypatch):
    state = snapshot(offsets={5: 2})
    with pytest.raises(ValueError):
        run(semantics, state, ("gate", 1))
    target = ("amp", 2)
    saved = records(state, target, memory={"amp.master": 60})
    inputs = (state, target, options(), saved, semantics, catalog())
    original = deepcopy(inputs)
    def forbidden(*args, **kwargs):
        pytest.fail("planner attempted file access")
    monkeypatch.setattr("builtins.open", forbidden)
    monkeypatch.setattr("io.open", forbidden)
    def plan():
        return plan_switch(*inputs[:4], semantics=inputs[4], blocks=inputs[5])
    assert plan() == plan()
    assert inputs == original


@pytest.mark.parametrize("scope", [
    MemoryScope("global_per_model"), MemoryScope("current_session_only", session_id="session-a"),
])
def test_alternate_memory_scope_and_preserved_bypass(semantics, scope):
    state, target = snapshot(offsets={3: 65}), ("amp", 2)
    saved = replace(records(state, target, memory={"amp.master": 25}), scope=scope)
    plan = run(semantics, state, target, saved=saved, settings=options(model_memory=scope.mode))
    assert plan.scope == scope
    assert keyed(plan.changes)["amp", "amp.master"].origin == "model_memory"
    assert keyed(plan.unchanged)["amp", "bypass"].value is True
    assert not any(f.key == "bypass" for f in plan.changes)


def test_unknown_source_code_and_absent_ir_scalar_recommendations(semantics):
    state = snapshot(offsets={32: 99})
    bright = next(p for p in semantics["positions"] if p["context"][2] == "amp.bright"
                  and p["context"][1] != 1)
    target = ("amp", bright["context"][1])
    recommendation = {"status": "accepted", "source": "fixture-reviewed", "amp_id": target[1], "ir_id": 20}
    plan = run(semantics, state, target, recommendations=[recommendation],
               settings=options("preserve_compatible_parameters", automatic_ir_change=True, amp_ir="load_recommended_ir"))
    assert "unknown_code" in keyed(plan.skipped)["amp", "amp.bright"].reasons
    assert keyed(plan.changes)["ir", "model"].source == "fixture-reviewed"
    assert [f.key for f in plan.changes if f.block == "ir"] == ["model"]
    assert all(keyed(plan.unchanged)["ir", k].value == 40 for k in IR)


def test_unknown_outgoing_model_has_no_transferable_scalars(semantics):
    state = snapshot(offsets={3: 63})
    plan = run(semantics, state, ("amp", 1),
               settings=options("preserve_compatible_parameters", bypass_policy="bypass"))
    assert [(f.key, f.model_id) for f in plan.changes] == [("bypass", 63), ("model", 1)]
    assert all("unconfirmed_semantics" in f.reasons for f in plan.skipped if f.block == "amp")
    assert plan.volume.levels[0][3] is None
