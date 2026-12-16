"""R37 common-line number check (clean_and_finalize._r37_candidates). Run: python3 tests/test_r37.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from clean_and_finalize import _r37_candidates

known = lambda p: p.get("flow") in ("forward", "reverse") and p.get("flow_status") in ("DRAWN", "INFERRED", "OK")
def pipe(lid, no, nodes, path, size, flow="HOLD", st="HOLD"):
    return {"line_id": lid, "line_no": no, "line_no_status": "OK" if no else "HOLD", "nodes": nodes, "path_px": path,
            "edge_sizes": [{"size": size, "status": "INFERRED" if size else "HOLD"}], "flow": flow, "flow_status": st}
def case(u_size="6\"", c_dir=(0, -1), c_flow=("forward", "DRAWN")):
    # 0011: P-2106A discharge (U, west arm), P-2106B discharge 011002 (B, east arm), common riser 011003 (C, up)
    T = [100, 100]
    U = pipe("U", "", ["PA", "T1"], [[0, 100], T], u_size)
    B = pipe("B", '6"-PL-21-011002-B1A1-NI', ["PB", "T1"], [[200, 100], T], '6"')
    C = pipe("C", '6"-PL-21-011003-B1A1-NI', ["T1", "OPC"], [T, [100 + 100 * c_dir[0], 100 + 100 * c_dir[1]]], '6"', *c_flow)
    return U, _r37_candidates([U, B, C], {"T1"}, {"T1": T}, known)

U, r = case()
assert len(r) == 1 and r[0][0] is U and r[0][1][1] and r[0][1][0]["line_no"].endswith("011003-B1A1-NI"), r          # geometry (flow has 1 known arm)
_, r = case(c_flow=("HOLD", "HOLD")); assert r[0][1][1] and "geometry" in r[0][1][2], r                              # geometry alone
_, r = case(u_size='3"'); assert not r[0][1][1] and "differs" in r[0][1][2], r                                       # size at tee disagrees -> HOLD
_, r = case(c_dir=(1, 0)); assert r == [] or not r[0][1][1], r                                                       # C collinear: no common line -> HOLD/skip
# 0003A T48: PSV outlet U joins flare header straight through (U west, C east, flow out), riser B from below at right angles.
T = [100, 100]
U2 = pipe("U", "", ["PSV", "T1"], [[0, 100], T], '4"', "forward", "INFERRED")
B2 = pipe("B", '4"-F-21-003024-T1A1-NI', ["R", "T1"], [[100, 200], T], '4"')
C2 = pipe("C", '4"-F-92-054301-T1A1-NI', ["T1", "F"], [T, [200, 100]], '4"', "forward", "DRAWN")
r = _r37_candidates([U2, B2, C2], {"T1"}, {"T1": T}, known)
assert r[0][1][1] and r[0][1][0] is C2 and "overrides" in r[0][1][2], r   # geometry names the riser B; flow (C out, U in) wins
U2["flow_status"] = "HOLD"; r = _r37_candidates([U2, B2, C2], {"T1"}, {"T1": T}, known)
assert r[0][1][0] is B2, r                                                    # no flow evidence: geometry alone (listed for confirmation)
# 0009 T:MIX: 009002 (B, from below) and 009003 (C, from east) both flow into the unnumbered R-2102 inlet line U (up):
# U is the common line itself; geometry (U opposite B, C at right angles) must not hand U the number 009003.
U3 = pipe("U", "", ["T1", "R"], [T, [100, 0]], "", "forward", "DRAWN")
B3 = pipe("B", '4"-PL-21-009002-B2A1-H', ["E", "T1"], [[100, 200], T], '4"', "forward", "DRAWN")
C3 = pipe("C", '4"-PL-21-009003-B2A1-H', ["E2", "T1"], [[200, 100], T], '4"', "forward", "DRAWN")
r = _r37_candidates([U3, B3, C3], {"T1"}, {"T1": T}, known)
assert r[0][1][0] is None and not r[0][1][1] and "unnumbered arm is the common line" in r[0][1][2], r
# 0011 T12: header 013005 (C, from east, flows in) runs straight on to the unnumbered P-2106A suction (U, west, flows out);
# 011001 (B) leaves up to P-2106B. Flow names C; U's inferred size "8" (no inch mark) agrees with C's 8".
U4 = pipe("U", "", ["T1", "PA"], [T, [0, 100]], "8", "forward", "INFERRED")
B4 = pipe("B", '8"-PL-21-011001-B1A1-NI', ["T1", "PB"], [T, [100, 0]], '8"', "forward", "INFERRED")
C4 = pipe("C", '8"-PL-21-013005-B1A1-NI', ["OPC", "T1"], [[200, 100], T], '8"', "forward", "DRAWN")
r = _r37_candidates([U4, B4, C4], {"T1"}, {"T1": T}, known)
assert r[0][1][1] and r[0][1][0] is C4, r
# 0011 T01: unnumbered riser U arrives from the east and splits: 011003 (C) runs straight on west, 011004 (B) leaves down.
# U is the common line by flow (it feeds both); on a split it takes the straight-through arm's number.
U5 = pipe("U", "", ["T4", "T1"], [[200, 100], T], "6", "forward", "DRAWN")
C5 = pipe("C", '6"-PL-21-011003-B1A1-NI', ["T1", "OPC"], [T, [0, 100]], '6"', "forward", "DRAWN")
B5 = pipe("B", '1"-PL-21-011004-B1A1-NI', ["T1", "X"], [T, [100, 200]], '1"', "forward", "DRAWN")
r = _r37_candidates([U5, C5, B5], {"T1"}, {"T1": T}, known)
assert r[0][1][1] and r[0][1][0] is C5 and "straight" in r[0][1][2], r
# the same tee as a merge (both numbered arms flow into U) stays HOLD: the 0009 rule
U5["nodes"], U5["path_px"] = ["T1", "T4"], [T, [200, 100]]; C5["nodes"], B5["nodes"] = ["OPC", "T1"], ["X", "T1"]
C5["path_px"], B5["path_px"] = [[0, 100], T], [[100, 200], T]
r = _r37_candidates([U5, C5, B5], {"T1"}, {"T1": T}, known)
assert r[0][1][0] is None and not r[0][1][1], r
print("PASS test_r37")
