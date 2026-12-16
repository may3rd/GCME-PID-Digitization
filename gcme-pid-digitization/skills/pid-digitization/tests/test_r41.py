"""R41 minor-branch continuity (clean_and_finalize.apply_deduction_rules). 0014 steam outlet: E-2108 -> T1 (steam-sample
branch to a sample cooler) -> T2 (1"P vent valve stub) -> 16"-S3-21-014001 to S3. The number runs up through both tees.
Run: python3 tests/test_r41.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from clean_and_finalize import apply_deduction_rules  # noqa: E402

def it(i, cat, typ, tag="", x=0, y=0):
    return {"id": i, "category": cat, "type": typ, "tag": tag, "bbox_px": [x - 10, y - 10, x + 10, y + 10], "status": "OK"}
cleaned = [it("E", "equipment", "heat exchanger", "E-2108", 0, 0), it("SC", "equipment", "heat exchanger", "SAMPLE COOLER", 200, 50),
           it("V1", "valve", "gate valve", "", 100, 50), it("V2", "valve", "gate valve", "", 250, 300), it("S3", "offpage", "off page connector", "S3", 300, 600), it("R", "special", "reducer", "", 300, 450)]
def pipe(lid, no, nodes, path, size=""):
    return {"line_id": lid, "line_no": no, "line_no_status": "OK" if no else "HOLD", "nodes": nodes, "path_px": path, "status": "OK" if no else "HOLD",
            "hold_reason": "" if no else "Unlabeled pipe run", "flow": "forward", "flow_status": "DRAWN",
            "edge_sizes": [{"size": z, "status": "OK" if z else "HOLD", "basis": "x" if z else "size pending review"}
                           for z in (size if isinstance(size, list) else [size] * (len(nodes) - 1))]}
pipes = [pipe("L011", "", ["E", "T1"], [[0, 0], [100, 0]]), pipe("L010", "", ["T1", "T2"], [[100, 0], [300, 0], [300, 300]]),
         pipe("L004", '16"-S3-21-014001-MS11-H', ["T2", "R", "S3"], [[300, 300], [300, 600]], ['12"', '16"']),
         pipe("L019", "", ["T1", "V1", "SC"], [[100, 0], [100, 50], [200, 50]], '¾"'), pipe("L027", "", ["T2", "V2"], [[300, 300], [250, 300]], '1"')]
conn = {"pipes": pipes, "tees": [{"tee_id": "T1", "px": [100, 0]}, {"tee_id": "T2", "px": [300, 300]}], "signals": [], "conventions": {"dpi": 300}}
log = apply_deduction_rules(None, cleaned, conn)
by = {p["line_id"]: p for p in pipes}
for lid in ("L010", "L011"):
    assert by[lid]["line_no"] == '16"-S3-21-014001-MS11-H' and by[lid]["line_no_status"] == "INFERRED" and "R41" in by[lid]["line_no_basis"], (lid, by[lid], log)
assert not by["L019"]["line_no"] and by["L027"].get("dead_end"), (by["L019"], by["L027"])
# size runs on through the sample tee and the vent tee: the 12" above the 12"x16" reducer reaches the E-2108 outlet
for lid in ("L010", "L011"):
    assert [z["size"] for z in by[lid]["edge_sizes"]] == ['12"'], (lid, by[lid]["edge_sizes"])
# R35 never crosses a relief valve: 8" outlet size must not reach the 6"-labelled inlet
items2 = [it("PSV", "valve", "safety relief valve", "PSV-1401", 0, 0), it("E2", "equipment", "heat exchanger", "", 0, 300), it("O2", "offpage", "off page connector", "", 300, 0)]
inl = pipe("IN", '6"-S3-21-014005-MS11-H', ["PSV", "E2"], [[0, 0], [0, 300]], [""])
outp = pipe("OUT", '8"-S1-21-014006-MS11-NI', ["PSV", "O2"], [[0, 0], [300, 0]], ['8"'])
apply_deduction_rules(None, items2, {"pipes": [inl, outp], "tees": [], "signals": []})
assert inl["edge_sizes"][0]["size"] != '8"', inl["edge_sizes"]
print("PASS test_r41")
