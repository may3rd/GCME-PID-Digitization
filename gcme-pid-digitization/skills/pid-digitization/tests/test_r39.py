"""R39 dead-end valve stub check (clean_and_finalize.apply_deduction_rules). Run: python3 tests/test_r39.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from clean_and_finalize import apply_deduction_rules

cleaned = [{"id": "E", "category": "equipment", "type": "vessel", "tag": "D-2120"}, {"id": "LT", "category": "instrument", "type": "instrument"},
           {"id": "G1", "category": "valve", "type": "gate valve"}, {"id": "G2", "category": "valve", "type": "gate valve"},
           {"id": "G3", "category": "valve", "type": "gate valve"}, {"id": "CV", "category": "valve", "type": "control valve"},
           {"id": "R", "category": "reducer", "type": "reducer"}, {"id": "G4", "category": "valve", "type": "gate valve"}]
def pipe(lid, no, nodes):
    return {"line_id": lid, "line_no": no, "line_no_status": "OK" if no else "UNNUMBERED", "nodes": nodes, "status": "OK",
            "edge_sizes": [{"size": '2"', "status": "OK", "basis": "t"}] * (len(nodes) - 1), "flow": "HOLD", "flow_status": "HOLD"}
P = {k: pipe(k, *v) for k, v in {
    "MAIN": ('4"-SC-1', ["E", "T1", "G3", "T2"]),   # numbered: untouched
    "DRN": ("", ["T1", "R", "G1"]),                  # drain / blankoff stub through a reducer -> R39
    "INS": ("", ["E", "G2"]),                         # LT root valve, impulse tube beyond -> R39 instrument connection
    "INL": ("", ["T2", "G3"]),                        # G3 is also on MAIN: not a dead end
    "CVS": ("", ["T2", "CV"]),                        # control valve end: not R39
    "OPN": ("", ["T9", "G4"])}.items()}               # root is not a tee or equipment: not R39
conn = {"pipes": list(P.values()), "tees": [{"tee_id": t} for t in ("T1", "T2")],
        "signals": [{"signal_type": "impulse_tube", "from_item": "LT", "to_item": "G2"}]}
log = apply_deduction_rules(None, cleaned, conn)
got = {e["line"]: e["kind"] for e in log if e["rule"] == "R39"}
assert set(got) == {"DRN", "INS"}, got
assert got["INS"].startswith("instrument") and got["DRN"].startswith("drain"), got
for k in ("DRN", "INS"):
    assert P[k]["line_no_status"] == "OK" and P[k]["flow_status"] == "N/A" and P[k]["line_no_basis"].startswith("R39"), P[k]
assert P["MAIN"]["line_no"] == '4"-SC-1' and P["INL"]["line_no_status"] == "UNNUMBERED" and P["CVS"]["flow_status"] == "HOLD"
print("PASS test_r39")
