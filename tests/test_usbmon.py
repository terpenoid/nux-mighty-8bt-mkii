import json
from nux import cli
from nux.usbmon import analyze


def test_capture_cli(capsys, tmp_path):
    path = tmp_path / "bulk.txt"
    path.write_text("a 100 C Bi:3:012:1 0 32 = 04f04358 04700b02\n"
                    "b 150 S Bo:3:012:2 -115 4 = 0bb00064\n")
    assert cli.main(["analyze", "usbmon", str(path), "--device", "12", "--direction", "out", "--json"]) == 0
    row, = json.loads(capsys.readouterr().out)
    assert row["raw"] == "B0 00 64" and row["relative_us"] == 50
    assert not list(analyze(path.read_text().splitlines(), device=13))
    reply, gap = analyze(path.read_text().splitlines(), direction="in")
    assert gap["label"] == "USB transfer gap" and gap["status"] == "truncated"
    assert reply["status"] == "truncated" and reply["label"] == "NUX SysEx 0B stored preset"


def test_multi_transfer_and_unknown():
    lines = ["# MARK gate", "a 100 S Bo:3:012:2 -115 4 = 14f04358",
             "b 150 S Bo:3:012:2 -115 12 = 1600f700 0cc00400 0990407f",
             "c 200 S Bo:3:012:2 -115 4 = 04f04358"]
    rows = list(analyze(lines))
    assert [(r["raw"],r["status"]) for r in rows] == [
        ("F0 43 58 00 F7","complete"),("C0 04","complete"),("90 40 7F","complete"),
        ("F0 43 58","incomplete")]
    assert rows[1]["label"]=="program_change preset 5"
    assert rows[0]["action"]=="gate" and rows[0]["cable"]==1
