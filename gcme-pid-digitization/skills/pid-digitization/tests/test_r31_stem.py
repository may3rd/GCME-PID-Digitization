"""R31 spectacle blind on a stem beside the flange is placed on the nearest line. Run: python3 tests/test_r31_stem.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from clean_and_finalize import _place_blind_on_stem

def run(box):
    p = {"line_id": "L1", "nodes": ["A", "B"], "path_px": [[0, 100], [400, 100]], "edge_sizes": [{"size": "4"}]}
    return _place_blind_on_stem({"id": "SB", "bbox_px": box}, [p], {"A": (0, 100), "B": (400, 100)}, 300), p

own, p = run([190, 40, 210, 80])          # box 20 px above the line: on its stem
assert own == [p] and p["nodes"] == ["A", "SB", "B"], p["nodes"]
own, p = run([190, 0, 210, 20])           # 80 px away: another symbol's business
assert own == [] and p["nodes"] == ["A", "B"]
print("ok")
