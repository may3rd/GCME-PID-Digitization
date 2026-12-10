"""A pipe ending on equipment ends at the nozzle mark (-|) nearest the box, not at the box edge or a flange beyond."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from clean_and_finalize import nozzle_tick

ink = {(x, 50) for x in range(0, 200)}                       # pipe along y=50 from the shell outward
ink |= {(130, y) for y in range(42, 59)}                     # nozzle tick at x=130
ink |= {(142, y) for y in range(42, 59)} | {(149, y) for y in range(42, 59)}  # flange pair further out
dark = lambda x, y: (x, y) in ink
box = [0, 0, 100, 100]
assert nozzle_tick([[100, 50], [300, 50]], 0, box, dark, 1.0) == [130, 50]    # end on the box edge -> tick
assert nozzle_tick([[135, 50], [300, 50]], 0, box, dark, 1.0) == [130, 50]    # end past the tick -> back to it
assert nozzle_tick([[300, 50], [100, 50]], -1, box, dark, 1.0) == [130, 50]   # either end of the path
assert nozzle_tick([[100, 50], [300, 50]], 0, box, lambda x, y: y == 50, 1.0) is None  # no tick drawn -> unchanged
print("test_nozzle_tick OK")
