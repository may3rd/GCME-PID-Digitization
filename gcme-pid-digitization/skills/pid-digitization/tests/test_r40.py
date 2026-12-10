"""R40 bypass line number check (clean_and_finalize.apply_deduction_rules). Run: python3 tests/test_r40.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from clean_and_finalize import apply_deduction_rules

cleaned = [{"id": i, "category": "valve", "type": t} for i, t in (("G1", "gate valve"), ("GL", "globe valve"), ("PSV", "pressure safety valve"), ("CV", "control valve"))]
def pipe(lid, no, nodes, size, **kw):
    return {"line_id": lid, "line_no": no, "line_no_status": "OK", "nodes": nodes, "status": "OK", "size": size,
            "edge_sizes": [{"size": size, "status": "OK", "basis": "t"}] * (len(nodes) - 1), "flow": "forward", "flow_status": "DRAWN", **kw}
P = {
 "MAIN": pipe("MAIN", '4"-SC-1', ["T1", "CV", "T2"], '4"'),
 "CVB": pipe("CVB", "", ["T1", "GL", "T2"], '3"', bypass=True),                        # CV bypass: both ends on 4"-SC-1 -> OK
 "IN": pipe("IN", '1"-S-17', ["T3", "T4", "PSV"], '1"'), "OUT": pipe("OUT", '3"-S1-18', ["PSV", "T5", "T6"], '3"'),
 "PSB": pipe("PSB", "", ["T5", "G1", "GL", "T4"], '1½"', bypass=True),                # PSV bypass, size matches neither: inlet-side number -> INFERRED
 "T7": pipe("T7", '2"-X-1', ["T7", "T8"], '2"', flow="HOLD", flow_status="HOLD"), "T9": pipe("T9", '2"-X-2', ["T9", "T10"], '2"', flow="HOLD", flow_status="HOLD"),
 "AMB": pipe("AMB", "", ["T8", "G1", "T9"], '2"', bypass=True)}                        # no known flow between the two numbers -> HOLD
conn = {"pipes": list(P.values()), "tees": [{"tee_id": f"T{k}"} for k in range(1, 11)], "signals": []}
log = apply_deduction_rules(None, cleaned, conn)
assert P["CVB"]["line_no"] == 'BY-PASS 4"-SC-1' and P["CVB"]["line_no_status"] == "OK", P["CVB"]
assert P["PSB"]["line_no"] == 'BY-PASS 1"-S-17' and P["PSB"]["line_no_status"] == "INFERRED", P["PSB"]
assert P["AMB"]["line_no"] == "" and P["AMB"]["line_no_candidate"] == ['BY-PASS 2"-X-1', 'BY-PASS 2"-X-2'], P["AMB"]
assert P["MAIN"]["line_no"] == '4"-SC-1'
# R40 flow: PSV bypass HOLD flow -> inlet tee T4 to outlet tee T5 (IN flows T3->PSV, OUT flows PSV->T6)
P2 = {"IN": pipe("IN", '1"-S-17', ["T3", "T4", "PSV"], '1"', flow="forward", flow_status="INFERRED"),
      "OUT": pipe("OUT", '3"-S1-18', ["T6", "T5", "PSV"], '3"', flow="reverse", flow_status="DRAWN"),
      "PSB": pipe("PSB", "", ["T5", "GL", "T4"], '1"', bypass=True, flow="HOLD", flow_status="HOLD"),
      "LOOSE": pipe("LOOSE", "", ["T7", "G1", "T8"], '1"', bypass=True, flow="HOLD", flow_status="HOLD")}
apply_deduction_rules(None, cleaned, {"pipes": list(P2.values()), "tees": [{"tee_id": f"T{k}"} for k in range(1, 9)], "signals": []})
assert P2["PSB"]["nodes"] == ["T4", "GL", "T5"] and P2["PSB"]["flow"] == "forward" and P2["PSB"]["flow_status"] == "INFERRED", P2["PSB"]
assert P2["LOOSE"]["flow_status"] == "HOLD"                                                     # no bypassed path known -> unchanged
print("PASS test_r40")
