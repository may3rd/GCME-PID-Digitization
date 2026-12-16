"""R28 on the 0011 Coriolis station: one B1A1/B2A1 leader reaches the top valve flange on the main line and on the
bypass. Each line gets its own break node; above it is B1A1, the valve and below are B2A1. A break mark that no
trace record places goes HOLD. Exit 0/1."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from clean_and_finalize import apply_break_classes, apply_line_symbol_rules, apply_segment_line_numbers, segment_line_no  # noqa: E402


def box(x, y, r=12):
    return [x - r, y - r, x + r, y + r]


cleaned = [
    {"id": "V1", "category": "valve", "type": "gate valve", "tag": "", "bbox_px": box(255, 1000), "status": "OK"},
    {"id": "V2", "category": "valve", "type": "gate valve", "tag": "", "bbox_px": box(255, 1300), "status": "OK"},
    {"id": "V3", "category": "valve", "type": "gate valve", "tag": "", "bbox_px": box(543, 1000), "status": "OK"},
    {"id": "SB", "category": "special", "type": "spec break", "tag": "B1A1 B2A1", "bbox_px": [880, 830, 920, 1080], "status": "OK"},
    {"id": "IB", "category": "special", "type": "spec break", "tag": "NI PP", "bbox_px": [300, 1420, 330, 1480], "status": "OK"},
    {"id": "RB", "category": "special", "type": "spec break", "tag": "150# 300#", "bbox_px": [1500, 500, 1560, 560], "status": "OK"},
]
es = lambda n: [{"size": "1\"", "status": "OK", "basis": "label"} for _ in range(n)]
main = {"line_id": "L1", "line_no": "1\"-PL-21-011004-B1A1-NI", "line_no_status": "OK", "spec": "B1A1", "insulation": "NI",
        "nodes": ["A", "T1", "V1", "V2", "T2", "B"], "edge_sizes": es(5), "path_px": [[255, 800], [255, 1500]]}
cvb = {"line_id": "L3", "line_no": "BY-PASS 1\"-PL-21-011004-B1A1-NI", "spec": "",  # second bypass, inside the B2A1 region
       "nodes": ["V1", "V9", "V2"], "edge_sizes": es(2), "path_px": [[255, 1000], [400, 1000], [400, 1300], [255, 1300]]}
byp = {"line_id": "L2", "line_no": "BY-PASS 1\"-PL-21-011004-B1A1-NI", "line_no_status": "OK", "spec": "",
       "nodes": ["T1", "V3", "T2"], "edge_sizes": es(2), "path_px": [[255, 925], [543, 925], [543, 1400], [255, 1400]]}
conn = {"conventions": {"dpi": 300},
        "tees": [{"tee_id": "T1", "px": [255, 925]}, {"tee_id": "T2", "px": [255, 1400]}],
        "open_ends": [{"id": "A", "px": [255, 800]}, {"id": "B", "px": [255, 1500]}],
        "spec_breaks": [{"trace_id": "SB01", "text": "B2A1 B1A1", "kind": "spec", "line_no": "",
                         "at_px": [[543, 950], [255, 985]], "classes_by_side": {"above": "B1A1", "below": "B2A1"}},
                        {"trace_id": "SB02", "text": "NI/PP", "line_no": "", "at_px": [255, 1450]}]}
log = apply_line_symbol_rules(None, cleaned, [main, byp], conn, [])
main["edge_sizes"] = es(len(main["nodes"]) - 1); byp["edge_sizes"] = es(len(byp["nodes"]) - 1)  # later passes rebuild these
conn["pipes"] = [main, byp, cvb]
log += apply_break_classes(cleaned, conn)
log += apply_segment_line_numbers(conn)

assert main["nodes"] == ["A", "T1", "SB-2", "V1", "V2", "T2", "IB", "B"], (main["nodes"], log)
assert byp["nodes"] == ["T1", "SB", "V3", "T2"], (byp["nodes"], log)
spec = lambda p: [(e.get("spec"), e.get("spec_status")) for e in p["edge_sizes"]]
assert spec(main) == [("B1A1", "OK"), ("B1A1", "OK")] + [("B2A1", "INFERRED")] * 5, spec(main)  # spec runs through the NI/PP break
ins = [(e.get("insulation"), e.get("insulation_status")) for e in main["edge_sizes"]]
assert ins[-1] == ("PP", "INFERRED") and ins[-2] == ("NI", "OK"), ins  # text-order sides, kind from the line's insulation
assert spec(byp) == [("B1A1", "INFERRED"), ("B2A1", "INFERRED"), ("B2A1", "INFERRED")], spec(byp)  # bypass has no class of its own
assert spec(cvb) == [("B2A1", "INFERRED")] * 2, spec(cvb)  # both end nodes carry B2A1 on the main line
by = {it["id"]: it for it in cleaned}
assert by["RB"]["status"] == "HOLD" and "not placed" in by["RB"]["hold_reason"], by["RB"]
assert by["SB"]["status"] == "OK" and by["SB-2"]["status"] == "OK"
# the printed number follows each break: one segment per class/insulation stretch
segs = lambda p: [(g["line_no"], g["from"], g["to"], g["status"]) for g in p["segments"]]
assert segs(main) == [('1"-PL-21-011004-B1A1-NI', "A", "SB-2", "OK"), ('1"-PL-21-011004-B2A1-NI', "SB-2", "IB", "INFERRED"),
                      ('1"-PL-21-011004-B2A1-PP', "IB", "B", "INFERRED")], segs(main)
assert segs(byp) == [('BY-PASS 1"-PL-21-011004-B1A1-NI', "T1", "SB", "OK"), ('BY-PASS 1"-PL-21-011004-B2A1-NI', "SB", "T2", "INFERRED")], segs(byp)
assert main["edge_sizes"][-1]["line_no"] == '1"-PL-21-011004-B2A1-PP' and "class B2A1, insulation PP" in main["edge_sizes"][-1]["line_no_basis"]
assert segment_line_no('2"-PL-21-011005-B1A1', '¾', '', 'PP') == '¾"-PL-21-011005-B1A1'  # a part the number lacks stays absent
assert segment_line_no('2"-PL-21-011005-B1A1-NI', '', '', '') == '2"-PL-21-011005-B1A1-NI'  # size HOLD: printed size kept
# pump spool: 8" suction reduced to 4" at the nozzle keeps the line's number; the same reducer mid-line changes it
pump = {"line_id": "L9", "line_no": '8"-PL-21-011001-B1A1-NI', "line_no_status": "OK", "nodes": ["T9", "R9", "P1"],
        "edge_sizes": [{"size": '8"', "status": "OK", "basis": "x"}, {"size": '4"', "status": "INFERRED", "basis": "reducer"}]}
apply_segment_line_numbers({"pipes": [pump]}, {"P1"})
assert [g["line_no"] for g in pump["segments"]] == ['8"-PL-21-011001-B1A1-NI'], pump["segments"]
apply_segment_line_numbers({"pipes": [pump]})
assert [g["line_no"] for g in pump["segments"]] == ['8"-PL-21-011001-B1A1-NI', '4"-PL-21-011001-B1A1-NI'], pump["segments"]
# the line's own size never comes back on the pipe (0014 E-2108 outlet, 12" all the way to the tee): not a nozzle spool
outl = {"line_id": "L11", "line_no": '16"-S3-21-014001-MS11-H', "line_no_status": "INFERRED", "nodes": ["E1", "T1"],
        "edge_sizes": [{"size": '12"', "status": "INFERRED", "basis": "R35"}]}
apply_segment_line_numbers({"pipes": [outl]}, {"E1"})
assert [g["line_no"] for g in outl["segments"]] == ['12"-S3-21-014001-MS11-H'], outl["segments"]
print("ok")
