"""R38 PSV outlet / valve-only bypass check (clean_and_finalize._r38_candidates, _valve_only). Run: python3 tests/test_r38.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from clean_and_finalize import _r38_candidates, _valve_only

known = lambda p: p.get("flow") in ("forward", "reverse") and p.get("flow_status") in ("DRAWN", "INFERRED", "OK")
by_id = {"PSV": {"category": "valve", "type": "pressure safety valve", "tag": "PSV 0802B"}, "G1": {"category": "valve", "type": "gate valve"},
         "B1": {"category": "valve", "type": "ball valve"}, "SP": {"category": "special", "type": "spectacle blind"},
         "SB": {"category": "spec_break", "type": "spec break"}, "CV": {"category": "valve", "type": "control valve"}}
tees = {"T27", "T23", "T29"}
def pipe(lid, no, nodes, size="", flow="HOLD", st="HOLD", **kw):
    return {"line_id": lid, "line_no": no, "line_no_status": "OK" if no else "HOLD", "nodes": nodes,
            "edge_sizes": [{"size": size, "status": "INFERRED" if size else "HOLD"}] * (len(nodes) - 1), "flow": flow, "flow_status": st, **kw}
# 0008 PSV 0802B: outlet L034 (unnumbered) -> T27 <- riser 008017 (numbered, up), bypass L033 (valves only) from below
U = pipe("L034", "", ["PSV", "G1", "T27"])
N = pipe("L022", '3"-F-21-008017-B1A1-NI', ["T27", "T26"], '3"', "forward", "INFERRED")
BP = pipe("L033", "", ["T23", "G1", "T29", "SP", "B1", "SB", "T27"])
assert _valve_only(BP, by_id, tees) and not _valve_only(U, by_id, tees)
r = _r38_candidates([U, N, BP], tees, by_id, known)
assert len(r) == 1 and r[0][0] is U and r[0][1][1] and r[0][1][0] is N, r                       # outlet takes 008017
assert not _valve_only(pipe("X", "", ["T23", "CV", "T27"]), by_id, tees)                          # a CV station is not a valve-only bypass
U["flow"], U["flow_status"] = "reverse", "DRAWN"                                                   # outlet flowing out of the tee like N -> HOLD
r = _r38_candidates([U, N, BP], tees, by_id, known); assert not r[0][1][1] and "flow" in r[0][1][2], r
U.update(flow="HOLD", flow_status="HOLD"); U["edge_sizes"][-1] = {"size": '2"', "status": "INFERRED"}
r = _r38_candidates([U, N, BP], tees, by_id, known); assert not r[0][1][1] and "differs" in r[0][1][2], r   # size mismatch -> HOLD
assert _r38_candidates([U, N], tees, by_id, known) == []                                           # no bypass arm: R38 not applicable (R37's case)
print("PASS test_r38")
