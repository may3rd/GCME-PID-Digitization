"""Smart tiling check (prepare_tiles.axis_origins). Run: python3 tests/test_smart_tiling.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from prepare_tiles import axis_origins

T = 1500
for L in (800, 1500, 1501, 2700, 2902, 3962, 4000, 6000, 9925):
    o = axis_origins(L, T, 0.15)
    assert o[0] == 0 and o[-1] + T >= L, (L, o)                       # full coverage
    gaps = [b - a for a, b in zip(o, o[1:])]
    assert all(T - g >= 0.15 * T for g in gaps), (L, o)                  # every overlap >= 15%
    assert not gaps or max(gaps) - min(gaps) <= 1, (L, o)                # evenly spread: no near-duplicate last tile
    assert len(o) == 1 or axis_origins(L, T, 0.15) == o and len(o) - 1 == -(-(L - T) // int(T * 0.85)), (L, o)
assert axis_origins(3962, T, 0.15) == [0, 1231, 2462]                      # 0007 crop width: 4 columns -> 3
assert axis_origins(2902, T, 0.15) == [0, 701, 1402]                       # 0007 crop height: 3 rows (needs >= 3 at 15%)
assert axis_origins(1500, T, 0.15) == [0] and axis_origins(900, T, 0.15) == [0]
# detection window (--detect-bbox): only the window is tiled, origins stay in crop px; long runs outside are reported
import tempfile
from PIL import Image, ImageDraw
from prepare_tiles import slice_image_grid, long_runs_outside
im = Image.new("RGB", (3962, 3314), "white"); d = ImageDraw.Draw(im)
d.text((1800, 100), "ITEM No. : P-2106A/B", fill="black")          # data block: text only
d.line([(200, 2000), (3800, 2000)], fill="black", width=3)           # pipe inside the window
W = [0, 1150, 3962, 3314]
with tempfile.TemporaryDirectory() as td:
    t = slice_image_grid(im, Path(td), window=W)
assert sorted({tuple(x["origin"]) for x in t}) == [(0, 1150), (0, 1814), (1231, 1150), (1231, 1814), (2462, 1150), (2462, 1814)], t
assert all(W[0] <= x["bbox"][0] and x["bbox"][2] <= W[2] and W[1] <= x["bbox"][1] and x["bbox"][3] <= W[3] for x in t)
assert long_runs_outside(im, W) == []                                  # text-only data block is not flagged
d.line([(300, 600), (900, 600)], fill="black", width=1)              # a pipe left above the window
assert long_runs_outside(im, W) == [[300, 600, 901, 600]], long_runs_outside(im, W)
print("PASS test_smart_tiling")
