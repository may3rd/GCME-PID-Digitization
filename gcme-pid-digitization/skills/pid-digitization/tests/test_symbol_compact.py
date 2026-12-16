"""Symbol prompt v4 leaves empty fields out: a compact answer must give the same raw items as the verbose v3 answer,
and position_text (LO/LC) must reach the item. Exit 0/1."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from run_pipeline import detection_item  # noqa: E402

tile = {"file": "pages/tiles300/01_r0c0_704_2652.png", "origin_px": [352, 1326], "size_px": [1403, 1158]}
verbose = [
    {"local_id": "S001", "class_candidate": "gate_valve", "bbox_tile_px": [10, 20, 40, 50], "raw_text": None, "size_text": "4\"",
     "enclosure": None, "status": "CANDIDATE", "hold_reason": None, "edge_clipped": False, "visual_evidence": "bow-tie"},
    {"local_id": "S002", "class_candidate": "instrument", "bbox_tile_px": [0, 300, 60, 360], "raw_text": "PI 1101", "size_text": None,
     "enclosure": "field", "status": "HOLD", "hold_reason": "clipped", "edge_clipped": True, "visual_evidence": "circle"},
    {"local_id": "S003", "class_candidate": "flow_arrow", "bbox_tile_px": [], "raw_text": None},  # no box: dropped
]
compact = [{k: v for k, v in d.items() if v not in (None, False, "") and k not in ("local_id",) and not (k == "status" and v == "CANDIDATE")}
           for d in verbose]
a = [detection_item(d, tile) for d in verbose]
b = [detection_item(d, tile) for d in compact]
assert a == b, (a, b)
assert a[2] is None and a[0]["bbox_px"] == [362, 1346, 392, 1376] and a[0]["attributes"] == {"size_as_drawn": '4"'}
assert a[1]["status"] == "HOLD" and a[1]["clipped"] and a[1]["attributes"]["location"] == "field"
lo = detection_item({"class_candidate": "gate_valve", "bbox_tile_px": [10, 20, 40, 50], "position_text": "LO"}, tile)
assert lo["attributes"] == {"position_text": "LO"} and lo["status"] == "OK" and lo["tag"] == "", lo
print("ok")
