#!/usr/bin/env python3
"""Self-check for clean_and_finalize.edge_sizes_for: upstream per-edge sizes survive, unprinted sizes are never filled."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from clean_and_finalize import edge_sizes_for

traced = [{"size": '16"', "status": "OK", "basis": "printed"}, {"size": '12"', "status": "OK", "basis": "printed"}]
assert edge_sizes_for({"edge_sizes": traced}, '12"', 2) is traced                      # reducer change kept
hold = [{"size": "", "status": "HOLD", "basis": "not printed"}] * 2
assert edge_sizes_for({"edge_sizes": hold}, '6"', 2) is hold                           # HOLD beyond reducers kept
assert [e["size"] for e in edge_sizes_for({"edge_sizes": traced}, '12"', 3)] == ['12"'] * 3   # node count changed: rebuilt
generic = [{"size": '8"', "status": "OK", "basis": "parsed_from_line_no"}]
assert edge_sizes_for({"edge_sizes": generic}, '6"', 1)[0]["size"] == '6"'              # own generic entries refreshed
assert edge_sizes_for({}, "", 1)[0]["status"] == "HOLD"                                 # no size -> HOLD, nothing invented
if "--quiet" not in sys.argv: print("edge_sizes_for: OK")
