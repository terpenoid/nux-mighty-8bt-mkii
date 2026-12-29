import json
from collections import Counter
from pathlib import Path

from nux.blocks import catalog

def test_regular_block_cli(monkeypatch,tmp_path):
    from contextlib import nullcontext
    from nux import cli
    from nux.demo import DemoTransport

    midi = DemoTransport()
    monkeypatch.setattr(cli.transport,"connect",lambda *a:nullcontext(midi))
    for i,args in enumerate((["block","disable","amp"], ["model","select","amp","Hiwire"],
                             ["block","enable","amp"])):
        log = tmp_path/f"{i}.jsonl"
        assert cli.main(args+["--log",str(log)]) == 0
        assert json.loads(log.read_text())["result"] == "confirmed"
    assert midi.payload[3] == 6
