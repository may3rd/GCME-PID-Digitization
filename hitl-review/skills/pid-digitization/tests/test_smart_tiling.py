"""Smart tiling check (prepare_tiles.axis_tiles). Run: python3 tests/test_smart_tiling.py"""
import math
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from prepare_tiles import axis_tiles

T, O = 1500, 225  # max tile, overlap floor (15% of 1500)
for L in (800, 1500, 1501, 2700, 2902, 3962, 4000, 6000, 9925):
    o, sz = axis_tiles(L, T, 0.15)
    assert o[0] == 0 and o[-1] + sz == max(L, sz) and sz <= T, (L, o, sz)  # full coverage, never above the max tile
    gaps = [b - a for a, b in zip(o, o[1:])]
    assert all(sz - g >= O for g in gaps), (L, o, sz)                     # overlap never below the floor
    assert not gaps or max(gaps) - min(gaps) <= 1, (L, o)                 # evenly spread
    assert len(o) == (1 if L <= T else math.ceil((L - T) / (T - O)) + 1), (L, o)  # fewest tiles: same count as full-size tiles
    n = len(o)
    assert n == 1 or (n * (sz - 1) - L) / (n - 1) < O, (L, sz)            # 1 px smaller would break the overlap floor: tightest fit
assert axis_tiles(3962, T, 0.15) == ([0, 1246, 2491], 1471)                # 0007 crop width: 3 columns, 1471 px wide
assert axis_tiles(2088, T, 0.15) == ([0, 931], 1157)                       # 0011 window height: 2 rows, 1157 px instead of 1500
assert axis_tiles(1500, T, 0.15) == ([0], 1500) and axis_tiles(900, T, 0.15) == ([0], 900)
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
assert len(t) == 3 and all(x["width"] == 1471 and x["height"] == 1195 and x["origin"][1] == 1150 for x in t), t  # 3 x 2 fitted 1471 x 1195; row 2 (y 2119+) is blank and dropped
assert all(W[0] <= x["bbox"][0] and x["bbox"][2] <= W[2] and W[1] <= x["bbox"][1] and x["bbox"][3] <= W[3] for x in t)
assert long_runs_outside(im, W) == []                                  # text-only data block is not flagged
d.line([(300, 600), (900, 600)], fill="black", width=1)              # a pipe left above the window
assert long_runs_outside(im, W) == [[300, 600, 901, 600]], long_runs_outside(im, W)
print("PASS test_smart_tiling")
