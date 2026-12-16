"""run_package check on a run_pipeline.py run: each gate fails with its own message, a complete run passes. Exit 0/1."""
import hashlib
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from run_package import check  # noqa: E402

run = Path(tempfile.mkdtemp())


def put(rel, obj):
    p = run / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(obj if isinstance(obj, bytes) else (json.dumps(obj) + "\n").encode())


T = "01_r0c0_704_2652"
put("input/s.pdf", b"%PDF-1.4 test")
put("job.json", {"source": {"file": "input/s.pdf", "sha256": hashlib.sha256(b"%PDF-1.4 test").hexdigest()},
                 "text_layer": {"s01": {"px": [100, 80], "detect_window": [10, 10, 90, 70]}}})
put("crop_review.json", {"status": "PASS", "detect_window_px": [10, 10, 90, 70]})
put("drawing_metadata.json", {"drawing_no": "TEST"})
put("pages/tiles.json", [{"file": f"pages/tiles300/{T}.png"}])
put(f"audit/raw_tiles/{T}.json", {"detections": []})
put(f"audit/tiles/{T}_overlay.png", b"png")
put(f"audit/tiles/{T}_lines_overlay.png", b"png")
put("audit/tile_reviews.json", [{"tile_id": T, "kind": k, "status": "PASS"} for k in ("symbol", "line")])
put("model/freeze.json", {})
names = ("connectivity_model.json", "hold_list.csv", "line_list.csv", "knowledge_graph.json", "connectivity_viewer.html",
         "knowledge_graph_viewer.html", "overlay_s01.png")
for n in names:
    put(f"deliver/{n}", b"x")
put("deliver/manifest.json", {"files": {n: hashlib.sha256(b"x").hexdigest() for n in names}})

assert check(run) == [], check(run)


def fails_with(msg, rel, obj):
    p = run / rel
    old = p.read_bytes() if p.is_file() else None
    put(rel, obj)
    errs = check(run)
    p.unlink() if old is None else p.write_bytes(old)
    assert msg in errs, (msg, errs)


fails_with("crop gate is not PASS", "crop_review.json", {"status": "PENDING", "detect_window_px": [10, 10, 90, 70]})
fails_with("crop gate PASS is for another detection window", "crop_review.json", {"status": "PASS", "detect_window_px": [0, 0, 100, 80]})
fails_with(f"{T}: symbol detection HOLD (no detections read; audit/symbol_tiles_hold.json)", "audit/symbol_tiles_hold.json",
           [{"tile": f"pages/tiles300/{T}.png"}])
fails_with("trace Pass 2 failed (audit/pass2_hold.json)", "audit/pass2_hold.json", {"reason": "x"})
fails_with(f"{T}: line review not PASS", "audit/tile_reviews.json", [{"tile_id": T, "kind": "symbol", "status": "PASS"}])
fails_with("source hash mismatch", "input/s.pdf", b"changed")
(run / f"audit/raw_tiles/{T}.json").unlink()
assert f"{T}: missing raw symbol detection" in check(run)
print("ok")
