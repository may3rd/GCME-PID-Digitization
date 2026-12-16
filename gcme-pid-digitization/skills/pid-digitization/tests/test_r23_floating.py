"""R23 floating test and tile dedup: what must not cost a recovery call (seen on Q-MAX 21-0011). Exit 0/1."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from recover_floating import find_floating_targets  # noqa: E402
from run_pipeline import classify_symbol, deduplicate_items  # noqa: E402


def it(i, cat, typ, tag, box, loc=None):
    return {"id": i, "category": cat, "type": typ, "tag": tag, "bbox_px": box, "attributes": {"location": loc} if loc else {}}


items = [
    it("V1", "valve", "control valve", "", [1859, 2563, 1876, 2597]),           # CV body on the pipe
    it("B1", "instrument", "instrument", "FV-1101", [1723, 2470, 1817, 2558]),  # its tag bubble: folds onto V1
    it("O1", "special", "restriction orifice", "RO 1101", [3262, 1444, 3287, 1470]),
    it("B2", "instrument", "instrument", "RO 1101", [3225, 1326, 3318, 1416]),  # RO bubble: folds onto O1
    it("X1", "instrument", "instrument", "XC 2106", [2567, 2513, 2659, 2604], loc="dcs"),  # common alarm, no line
    it("TE", "instrument", "instrument", "TE 1101", [1911, 2349, 2003, 2437]),
    it("TT", "instrument", "instrument", "TT 1101", [2059, 2349, 2153, 2437]),
    it("PI", "instrument", "instrument", "PI 1101", [2418, 1979, 2511, 2069]),  # nothing joins it: still floating
    it("FT", "instrument", "instrument", "FT 1101", [1731, 2175, 1824, 2265]),  # only FT -> FIC -> CV: no tap, floating
    it("FIC", "instrument", "instrument", "FIC 1101", [1582, 2173, 1675, 2265], loc="dcs"),
]
conn = {"pipes": [{"nodes": ["V1", "O1"]}],
        "signals": [{"from_item": "T9", "to_item": "TE"}, {"from_item": "TE", "to_item": "TT"},
                    {"from_item": "FT", "to_item": "FIC"}, {"from_item": "FIC", "to_item": "V1"}]}
got = {x["id"] for x in find_floating_targets(items, conn, 300)}
assert got == {"PI", "FT"}, got
assert classify_symbol("inline_flow_element", "") == "special"

raw = [  # FV bubble read whole in one tile (a CV tag: category valve), as an untagged sliver (note) at the next tile's edge
    {"id": "", "category": "valve", "type": "control valve", "tag": "FV 1101", "bbox_px": [1723, 2470, 1817, 2558],
     "status": "OK", "source_tile": "a", "attributes": {}},
    {"id": "", "category": "note", "type": "instrument", "tag": "", "bbox_px": [1728, 2459, 1782, 2484],
     "status": "HOLD", "source_tile": "b", "clipped": True, "attributes": {}},
    {"id": "", "category": "valve", "type": "gate valve", "tag": "", "bbox_px": [1859, 2480, 1876, 2510],
     "status": "OK", "source_tile": "b", "clipped": True, "attributes": {}},  # outside the bubble: never merged
]
out = deduplicate_items(raw, center_thresh=9)
assert len(out) == 2 and out[0]["tag"] == "FV 1101" and out[0]["category"] == "valve", out
print("ok")
