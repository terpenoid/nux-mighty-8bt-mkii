from nux.usbmon import describe, editor_blocks


def test_catalog_and_unknown():
    assert {name:len(block["models"]) for name,block in editor_blocks().values()} == {
        "GATE":1,"EFX":19,"AMP":21,"IR":54,"MOD":11,"DLY":5,"RVB":5}
    for _, block in editor_blocks().values():
        ids = [m["id_candidate"] for m in block["models"] if m["id_candidate"] is not None]
        assert len(ids) == len(set(ids))
    assert "Jazz Clean (OBSERVED)" in describe(bytes.fromhex("B0 03 41"))
    assert "Cali Crunch (OBSERVED)" in describe(bytes.fromhex("B0 03 07"))
    assert "unknown model" in describe(bytes.fromhex("B0 03 3F"))
