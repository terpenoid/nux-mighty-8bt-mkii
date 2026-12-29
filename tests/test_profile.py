import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from nux import profile
from nux.profile import MemoryScope, ProfileError, ProfileStore


GLOBAL = MemoryScope("global_per_model")
SLOT0 = MemoryScope("per_preset", preset_index=0)
SLOT6 = MemoryScope("per_preset", preset_index=6)
SESSION = MemoryScope("current_session_only", session_id="session A")
IR = {"ir.level": 32, "ir.low_cut": 25, "ir.high_cut": 96}


@pytest.fixture
def store(tmp_path):
    return ProfileStore("home", config_home=tmp_path)


def test_settings_defaults_xdg_and_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    s = ProfileStore("home")
    assert s.path == tmp_path / "nux-controller/real/home.json"
    assert s.get_settings() == {
        "model_switching": "remember_last_settings", "model_memory": "per_preset",
        "amp_ir": "remember_amp_ir_pairing", "bypass_policy": "keep_current",
        "automatic_ir_change": False, "interaction_mode": "direct",
    }
    assert not s.path.parent.exists()
    for switching, memory, pairing, bypass in [
        ("preserve_compatible_parameters", "current_session_only", "keep_current_ir", "bypass"),
        ("load_model_defaults", "global_per_model", "load_recommended_ir", "enable"),
    ]:
        updates = dict(model_switching=switching, model_memory=memory, amp_ir=pairing,
                       bypass_policy=bypass, automatic_ir_change=True)
        s.update_settings(**updates)
        assert ProfileStore("home").get_settings() == updates | {"interaction_mode": "direct"}
    data = json.loads(s.path.read_text())
    assert data["schema_version"] == data["semantic_catalog_version"] == 1
    assert data["profile_id"] == "home" and data["namespace"] == "real"
    monkeypatch.setenv("XDG_CONFIG_HOME", "relative")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert ProfileStore("other").path == tmp_path / ".config/nux-controller/real/other.json"


def test_scoped_roundtrip_and_independent_forget(store, tmp_path):
    for scope, raw in [(GLOBAL, 41), (SLOT0, 21), (SLOT6, 93)]:
        store.save_memory(scope, "amp", 1, {"amp.master": raw})
        store.save_pair(scope, 1, 20, IR | {"ir.level": raw})
    store.save_user_defaults("amp", 1, {"amp.master": 17})
    store = ProfileStore("home", config_home=tmp_path)
    for scope, raw in [(GLOBAL, 41), (SLOT0, 21), (SLOT6, 93)]:
        assert store.get_memory(scope, "amp", 1) == {"amp.master": raw}
        assert store.get_pair(scope, 1) == {"ir_id": 20, "values": IR | {"ir.level": raw}}
    store.forget_memory(SLOT0, "amp", 1)
    assert store.get_memory(SLOT0, "amp", 1) is None
    assert store.get_pair(SLOT0, 1)["values"]["ir.level"] == 21
    assert store.get_user_defaults("amp", 1) == {"amp.master": {"raw": 17, "origin": "user"}}
    store.forget_pair(GLOBAL, 1)
    assert store.get_pair(GLOBAL, 1) is None
    assert store.get_memory(GLOBAL, "amp", 1) == {"amp.master": 41}
    store.forget_user_defaults("amp", 1)
    assert store.get_user_defaults("amp", 1) is None
    assert store.get_pair(SLOT6, 1)["ir_id"] == 20
    assert store.get_memory(SLOT6, "amp", 1) == {"amp.master": 93}


def test_session_memory_isolated_and_detached(store, tmp_path):
    other = MemoryScope("current_session_only", session_id="session B")
    source = {"amp.master": 22}
    store.save_memory(SESSION, "amp", 1, source)
    store.save_pair(SESSION, 1, 20, IR)
    source["amp.master"] = 99
    store.get_pair(SESSION, 1)["values"].clear()
    assert store.get_memory(other, "amp", 1) is None
    assert store.get_pair(other, 1) is None
    store.save_memory(other, "amp", 1, source)
    assert store.get_memory(SESSION, "amp", 1) == {"amp.master": 22}
    assert store.get_pair(SESSION, 1)["values"] == IR
    store.forget_memory(SESSION, "amp", 1)
    assert store.get_memory(other, "amp", 1) == source
    assert store.get_pair(SESSION, 1)["ir_id"] == 20
    store.forget_pair(SESSION, 1)
    assert store.get_pair(SESSION, 1) is None
    assert not list(tmp_path.iterdir())
    store.update_settings(automatic_ir_change=True)
    data = json.loads(store.path.read_text())
    assert not any(data[k] for k in ("user_defaults", "model_memory", "amp_ir_pairs"))
    assert ProfileStore("home", config_home=tmp_path).get_memory(other, "amp", 1) is None


def test_namespaces_and_profile_ids(store, tmp_path):
    demo = ProfileStore("home", config_home=tmp_path, demo=True)
    other = ProfileStore("studio", config_home=tmp_path)
    for n, s in enumerate((demo, other, store)):
        assert s.get_memory(GLOBAL, "amp", 1) is None
        assert s.get_pair(GLOBAL, 1) is None
        assert s.get_user_defaults("amp", 1) is None
        s.save_memory(GLOBAL, "amp", 1, {"amp.master": n})
        s.save_user_defaults("amp", 1, {"amp.master": n})
        s.save_pair(GLOBAL, 1, 20, IR | {"ir.level": n})
    for n, s in enumerate((demo, other, store)):
        assert s.get_memory(GLOBAL, "amp", 1)["amp.master"] == n
        assert s.get_user_defaults("amp", 1)["amp.master"]["raw"] == n
        assert s.get_pair(GLOBAL, 1)["values"]["ir.level"] == n


@pytest.mark.parametrize("mode,kwargs", [
    ("per_preset", {"preset_index": n}) for n in (-1, 7, True, 1.0, "0", None)
] + [
    ("global_per_model", {"preset_index": 0}),
    ("per_preset", {"preset_index": 0, "session_id": "s"}),
    ("current_session_only", {"session_id": ""}),
    ("unknown", {}),
])
def test_invalid_scope(mode, kwargs):
    with pytest.raises(ValueError):
        MemoryScope(mode, **kwargs)


@pytest.mark.parametrize("block,ident,values", [
    ("patch", 1, {"patch.level": 1}), ("amp", 0, {"amp.master": 1}),
    ("amp", True, {"amp.master": 1}), ("amp", 1, {"level": 10}),
    ("amp", 1, {"amp.presence": 1}), ("amp", 1, {"amp.master": -1}),
    ("amp", 1, {"amp.master": 101}), ("amp", 1, {"amp.master": False}),
    ("amp", 1, {"amp.master": 2.0}), ("mod", 8, {"mod.mode": 3}),
    ("amp", 1, {"amp.bright": 2}), ("amp", 1, {}),
])
def test_reject_invalid_values_in_all_stores(store, block, ident, values):
    for scope in (SESSION, GLOBAL):
        with pytest.raises(ValueError):
            store.save_memory(scope, block, ident, values)
    with pytest.raises(ValueError):
        store.save_user_defaults(block, ident, values)
    assert not store.path.exists()


def test_invalid_pair_settings_scope_and_id(store, tmp_path):
    for amp_id, ir_id, values in [(0, 20, IR), (1, 0, IR), (1, 20, {"ir.level": 1}),
                                  (1, 20, IR | {"ir.low_cut": False})]:
        with pytest.raises(ValueError):
            store.save_pair(GLOBAL, amp_id, ir_id, values)
    for opts in ({"automatic_ir_change": 1}, {"model_switching": "x"}, {"unknown": True}):
        with pytest.raises(ValueError):
            store.update_settings(**opts)
    for read in (store.get_pair, store.forget_pair):
        with pytest.raises(ValueError):
            read(None, 1)
    with pytest.raises(ValueError):
        ProfileStore("../outside", config_home=tmp_path)
    assert not store.path.exists()


@pytest.mark.parametrize("error", [
    "json", "schema_version", "semantic_catalog_version", "profile_id", "namespace",
    "duplicate", "scope", "bad_model", "bad_parameter", "bad_default_origin", "settings",
])
def test_invalid_existing_file_preserved(store, error):
    store.save_user_defaults("amp", 1, {"amp.master": 60})
    data = json.loads(store.path.read_text())
    if error in ("schema_version", "semantic_catalog_version"):
        data[error] = 2
    elif error in ("profile_id", "namespace"):
        data[error] = "different"
    elif error == "scope":
        data["model_memory"]["preset/7"] = {}
    elif error == "bad_model":
        data["model_memory"]["global"] = {"amp/01": {"amp.master": 60}}
    elif error == "bad_parameter":
        data["user_defaults"]["amp/1"]["amp.master"]["raw"] = -12
    elif error == "bad_default_origin":
        data["user_defaults"]["amp/1"]["amp.master"]["origin"] = "editor"
    elif error == "settings":
        data["settings"]["automatic_ir_change"] = "true"
    raw = json.dumps(data).encode()
    if error == "json":
        raw = b'{"schema_version":'
    elif error == "duplicate":
        raw = b'{"schema_version":1,' + raw[1:]
    store.path.write_bytes(raw)
    for action in (store.get_settings, lambda: store.forget_user_defaults("amp", 1),
                   lambda: store.update_settings(automatic_ir_change=True)):
        with pytest.raises(ProfileError, match="Invalid profile"):
            action()
        assert store.path.read_bytes() == raw


@pytest.mark.parametrize("failure", ["fsync", "replace"])
def test_atomic_save_failure(store, monkeypatch, failure):
    store.save_memory(GLOBAL, "amp", 1, {"amp.master": 40})
    before = store.path.read_bytes()
    names = set(store.path.parent.iterdir())

    def fail(*args):
        raise OSError("injected failure")

    monkeypatch.setattr(profile.os, failure, fail)
    with pytest.raises(ProfileError, match="injected failure"):
        store.save_memory(GLOBAL, "amp", 1, {"amp.master": 41})
    assert store.path.read_bytes() == before
    assert set(store.path.parent.iterdir()) == names


def test_concurrent_handles_merge_changes(tmp_path):
    barrier = Barrier(7)

    def save(i):
        store = ProfileStore("band", config_home=tmp_path)
        barrier.wait(timeout=5)
        store.save_memory(MemoryScope("per_preset", preset_index=i), "amp", 1, {"amp.master": i})

    with ThreadPoolExecutor(max_workers=7) as pool:
        list(pool.map(save, range(7)))
    store = ProfileStore("band", config_home=tmp_path)
    for i in range(7):
        assert store.get_memory(MemoryScope("per_preset", preset_index=i), "amp", 1) == {"amp.master": i}
