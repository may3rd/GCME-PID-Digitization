"""run_pipeline crop gate: no model call before crop_review.json is PASS for the current window. Exit 0/1."""
import json
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from run_pipeline import crop_gate  # noqa: E402

run = Path(tempfile.mkdtemp())
(run / "pages").mkdir()
im = Image.new("RGB", (1200, 900), "white")
d = ImageDraw.Draw(im)
d.line([200, 300, 800, 300], fill=0, width=3)   # pipe inside the window
d.line([150, 820, 600, 820], fill=0, width=3)   # long run left outside the window: must be listed
im.save(run / "pages/s01.png")
cfg = {"dpi": 300, "text_layer": {"s01": {"px": [1200, 900], "crop": [100, 100, 1100, 860], "detect_window": [150, 150, 1000, 700], "whiteout_px": []}}}


def stops():
    try:
        crop_gate(run, cfg)
    except SystemExit:
        return True
    return False


assert stops(), "no crop_review.json: must stop"
cr = json.loads((run / "crop_review.json").read_text())
assert cr["status"] == "PENDING" and cr["detect_window_px"] == [150, 150, 1000, 700], cr
assert any(b[1] == 820 or b[1] in range(818, 823) for b in cr["detect_outside_long_runs"]), cr["detect_outside_long_runs"]
assert (run / "render/crop_review_overlay.png").is_file()
assert stops(), "still PENDING: must stop"
cr["status"] = "PASS"
(run / "crop_review.json").write_text(json.dumps(cr))
assert not stops(), "PASS for this window: must go on"
cfg["text_layer"]["s01"]["detect_window"] = [150, 150, 1050, 800]
assert stops(), "PASS for another window is stale: must stop"
assert json.loads((run / "crop_review.json").read_text())["previous"]["status"] == "PASS"
print("ok")
