"""Step 6e check (arrow tip direction from ink, reversal, R26 bi-directional) and Step 6g (bypass exclusion, R27 SN lines). Run: python3 tests/test_flow_arrow.py"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from PIL import Image, ImageDraw

import clean_and_finalize as C


def arrow(dr, cx, cy, d, s=16):  # filled arrowhead, tip toward d in {"E","W","N","S"}
    tri = {"E": [(cx + s, cy), (cx - s, cy - s), (cx - s, cy + s)], "W": [(cx - s, cy), (cx + s, cy - s), (cx + s, cy + s)],
           "S": [(cx, cy + s), (cx - s, cy - s), (cx + s, cy - s)], "N": [(cx, cy - s), (cx - s, cy + s), (cx + s, cy + s)]}[d]
    dr.polygon(tri, fill=0)


with tempfile.TemporaryDirectory() as t:
    run = Path(t); (run / "pages").mkdir()
    im = Image.new("L", (1000, 600), 255); dr = ImageDraw.Draw(im)
    dr.line([(100, 100), (900, 100)], fill=0, width=3); arrow(dr, 300, 100, "W")                          # L1: arrow against node order
    dr.line([(100, 300), (900, 300)], fill=0, width=3); arrow(dr, 300, 300, "W"); arrow(dr, 700, 300, "E")  # L2: arrows both ways (R26)
    dr.line([(500, 400), (500, 580)], fill=0, width=3); arrow(dr, 500, 500, "S")                          # L3: arrow with node order
    im.save(run / "pages/s01.png")
    px = im.load()
    assert C.arrow_tip_sign(px, [284, 84, 316, 116], "h") == -1
    assert C.arrow_tip_sign(px, [684, 284, 716, 316], "h") == 1
    assert C.arrow_tip_sign(px, [484, 484, 516, 516], "v") == 1
    assert C.arrow_tip_sign(px, [150, 84, 182, 116], "h") == 0  # plain line, no head
    bb = lambda x, y: [x - 16, y - 16, x + 16, y + 16]
    cleaned = [{"id": f"A{i}", "type": "flow arrow", "category": "fitting", "bbox_px": bb(x, y)} for i, (x, y) in enumerate([(300, 100), (300, 300), (700, 300), (500, 500)])]
    pipes = [{"line_id": "L1", "nodes": ["a", "b"], "path_px": [[100, 100], [900, 100]], "edge_sizes": [{"size": "6\""}], "flow_status": "HOLD"},
             {"line_id": "L2", "nodes": ["c", "d"], "path_px": [[100, 300], [900, 300]], "flow_status": "HOLD"},
             {"line_id": "L3", "nodes": ["e", "f"], "path_px": [[500, 400], [500, 580]], "flow_status": "HOLD"},
             {"line_id": "L4", "nodes": ["g", "h"], "path_px": [[100, 300], [900, 300]], "flow_status": "HOLD", "direction_basis": "build: direction conflict"}]
    C.assign_line_numbers_and_flow(cleaned, pipes, {"off_page_connectors": []}, run)
    L1, L2, L3, L4 = pipes
    assert (L1["flow_status"], L1["nodes"], L1["path_px"][0]) == ("DRAWN", ["b", "a"], [900, 100]), L1
    assert (L2["flow_status"], L2["flow"]) == ("DRAWN", "bidirectional") and "R26" in L2["direction_basis"], L2  # arrows both ways
    assert (L3["flow_status"], L3["nodes"]) == ("DRAWN", ["e", "f"]), L3
    assert L4["flow_status"] == "HOLD" and L4["direction_basis"] == "build: direction conflict", L4
    nr = [dict(pipes[2], flow_status="HOLD", direction_basis="")]
    C.assign_line_numbers_and_flow(cleaned, nr, {"off_page_connectors": []}, None)
    assert nr[0]["flow_status"] == "HOLD", nr  # no raster -> direction undetermined -> never DRAWN

# Step 6g: a tee-valve-tee bypass is never sent to Jev as a "tapped valve stub" (no open end); a tee-valve stub still is
with tempfile.TemporaryDirectory() as t:
    run = Path(t)
    asked = []
    C._load_typesafe_key = lambda: "test"
    C._call_jev = lambda key, state, q: asked.append(state) or {"answers": {k: {"noul": 0.99} for k in q}}
    cleaned = [{"id": "V1", "category": "valve", "type": "gate valve", "attributes": {"size_as_drawn": '1½"'}},
               {"id": "V2", "category": "valve", "type": "gate valve", "attributes": {"size_as_drawn": '¾"'}}]
    byp = {"line_id": "B1", "nodes": ["T1", "V1", "T2"], "status": "HOLD", "flow_status": "INFERRED", "size": "", "hold_reason": "bypass size not established"}
    stub = {"line_id": "S1", "nodes": ["T3", "V2"], "status": "HOLD", "flow_status": "HOLD", "size": ""}
    cleaned.append({"id": "SN1", "category": "special", "type": "inline item box", "tag": "SN-2104"})
    sn = {"line_id": "N1", "nodes": ["T5", "SN1", "T6"], "status": "HOLD", "flow_status": "HOLD", "size": "", "line_no": "",
          "line_no_status": "HOLD", "hold_reason": "no printed line number", "edge_sizes": [{"size": "", "status": "HOLD", "basis": "not printed"}] * 2}
    sn2 = {"line_id": "N2", "nodes": ["T7", "SN1", "V9"], "status": "OK", "flow_status": "HOLD", "size": "", "line_no": "",
           "edge_sizes": [{"size": '½"', "status": "OK", "basis": "printed"}, {"size": "", "status": "HOLD", "basis": "not printed"}]}
    C.resolve_holds_with_jev(run, cleaned, {"pipes": [byp, stub, sn, sn2], "holds": []})
    assert [(e["size"], e["status"]) for e in sn2["edge_sizes"]] == [('½"', "OK"), ("", "N/A")], sn2  # printed edge size kept
    assert byp["status"] == "HOLD" and byp["size"] == "" and not any("B1" in a for a in asked), (byp, asked)
    assert stub["status"] == "OK" and stub["size"] == '¾"', stub
    # R27: line on an SN sample point needs no line number and no size; flow is not invented
    assert (sn["status"], sn["line_no_status"], [e["status"] for e in sn["edge_sizes"]], sn["flow_status"]) == ("OK", "OK", ["N/A", "N/A"], "HOLD"), sn

# R26 downstream: model edge and KG carry "bidirectional"
import kg_export as K
assert K._direction({"flow": "bidirectional", "flow_status": "DRAWN", "direction_basis": "R26"}) == "bidirectional"
assert K._weakest([{"flow": "bidirectional", "flow_status": "DRAWN", "direction_basis": "R26"}]) == "bidirectional"
assert K._weakest([{"flow": "bidirectional", "flow_status": "DRAWN", "direction_basis": "R26"}, {"flow_status": "HOLD"}]) == "hold"

# R28 inline break from a traced point, R29 function sign, R30 jump tunnel, R31 spectacle blind position
with tempfile.TemporaryDirectory() as t:
    run = Path(t); (run / "pages").mkdir()
    im = Image.new("L", (1000, 600), 255); dr = ImageDraw.Draw(im)
    dr.line([(100, 100), (900, 100)], fill=0, width=3)                       # line P1 with a blind stem going up at x=500
    dr.line([(500, 100), (500, 60)], fill=0, width=3)
    dr.ellipse([492, 26, 508, 42], fill=0); dr.ellipse([492, 42, 508, 58], outline=0, width=3)   # filled far, open near -> NO
    dr.line([(100, 300), (900, 300)], fill=0, width=3)                       # line P2 with a blind: filled near -> NC
    dr.line([(500, 300), (500, 260)], fill=0, width=3)
    dr.ellipse([492, 242, 508, 258], fill=0); dr.ellipse([492, 226, 508, 242], outline=0, width=3)
    im.save(run / "pages/s01.png")
    cleaned = [{"id": "B1", "category": "special", "type": "spectacle blind", "bbox_px": [490, 24, 510, 60]},
               {"id": "B2", "category": "special", "type": "spectacle blind", "bbox_px": [490, 224, 510, 260]},
               {"id": "SB", "category": "special", "type": "spec break", "bbox_px": [300, 140, 340, 200]},
               {"id": "J1", "category": "special", "type": "signal jump / break squiggle", "bbox_px": [200, 500, 220, 540], "status": "HOLD"},
               {"id": "J2", "category": "special", "type": "signal jump / break squiggle", "bbox_px": [800, 505, 820, 545], "status": "HOLD"},
               {"id": "A", "category": "instrument", "tag": "TIC 1", "bbox_px": [900, 500, 960, 560]},
               {"id": "Z", "category": "instrument", "tag": "FIC 1", "bbox_px": [20, 500, 80, 560]}]
    pipes = [{"line_id": "P1", "nodes": ["a", "B1", "b"], "path_px": [[100, 100], [900, 100]], "edge_sizes": [{"size": "2\"", "status": "OK"}] * 2},
             {"line_id": "P2", "nodes": ["c", "B2", "d"], "path_px": [[100, 300], [900, 300]], "edge_sizes": [{"size": "", "status": "HOLD"}] * 2}]
    conn = {"tees": [{"tee_id": n, "px": xy} for n, xy in (("a", [100, 100]), ("b", [900, 100]), ("c", [100, 300]), ("d", [900, 300]))],
            "spec_breaks": [{"id": "SB", "at_px": [320, 100]}]}
    sigs = [{"id": "S1", "from_item": "A", "to_item": "J2", "path_px": [[900, 525], [820, 525]], "status": "OK"},
            {"id": "S2", "from_item": "J1", "to_item": "Z", "path_px": [[200, 520], [80, 520]], "status": "HOLD", "hold_reason": "ends at a jump squiggle"}]
    C.apply_line_symbol_rules(run, cleaned, pipes, conn, sigs)
    by = {i["id"]: i for i in cleaned}
    assert pipes[0]["nodes"] == ["a", "SB", "B1", "b"] and len(pipes[0]["edge_sizes"]) == 3, pipes[0]       # R28 placed at the traced point
    assert by["B1"]["attributes"]["normal_position"] == "NO" and by["B2"]["attributes"]["normal_position"] == "NC", by  # R31
    jump = [s for s in sigs if s.get("jump")]
    assert len(jump) == 1 and (jump[0]["from_item"], jump[0]["to_item"]) == ("J2", "J1"), sigs          # R30 tunnel follows signal direction
    assert by["J1"]["status"] == "OK" and sigs[1]["status"] == "OK", (by["J1"], sigs[1])
    conn2 = {"tees": conn["tees"], "spec_breaks": [{"id": "SB2", "at_px": [320, 200]}]}                  # break point on no traced line -> HOLD
    c2 = [{"id": "SB2", "category": "special", "type": "spec break", "bbox_px": [300, 140, 340, 200]}]
    C.apply_line_symbol_rules(run, c2, [dict(pipes[1], nodes=["c", "d"], edge_sizes=[{}])], conn2, [])
    assert c2[0]["status"] == "HOLD", c2
    # R31 paddle blind: one plate with a handle (small open eye), no circle pair -> NC
    dr.line([(100, 450), (900, 450)], fill=0, width=3); dr.line([(500, 450), (560, 450)], fill=0, width=3)
    dr.ellipse([560, 444, 572, 456], outline=0, width=2); im.save(run / "pages/s01.png")
    c4 = [{"id": "PB", "category": "special", "type": "spectacle blind", "bbox_px": [495, 440, 575, 460]}]
    C.apply_line_symbol_rules(run, c4, [{"line_id": "P4", "nodes": ["g", "PB", "h"], "path_px": [[100, 450], [900, 450]], "edge_sizes": [{}] * 2}],
                              {"tees": [{"tee_id": "g", "px": [100, 450]}, {"tee_id": "h", "px": [900, 450]}]}, [])
    assert c4[0]["attributes"]["normal_position"] == "NC" and c4[0]["attributes"]["blind_type"] == "paddle blind", c4
    # R32: CV between two reducers takes its body size on the reducer-CV-reducer edges only; matching reader size hold dropped
    c3 = [{"id": "R1", "type": "reducer", "bbox_px": [290, 390, 310, 410]}, {"id": "CV", "type": "control valve", "tag": "FV 1",
           "attributes": {"body_size_as_drawn": '3"'}, "bbox_px": [390, 390, 410, 410]}, {"id": "R2", "type": "reducer", "bbox_px": [490, 390, 510, 410]}]
    p3 = {"line_id": "P3", "size": '6"', "nodes": ["e", "R1", "CV", "R2", "f"], "path_px": [[100, 400], [700, 400]],
          "edge_sizes": [{"size": "", "status": "HOLD"} for _ in range(4)]}
    conn3 = {"tees": [{"tee_id": "e", "px": [100, 400]}, {"tee_id": "f", "px": [700, 400]}],
             "holds": [{"id": "H1", "px": [400, 400], "reason": "pipe_size: inside station"}, {"id": "H2", "px": [200, 400], "reason": "pipe_size: outside"},
                       {"id": "H3", "px": [500, 400], "reason": "pipe_size: section leaving the station at R2"}]}
    C.apply_line_symbol_rules(run, c3, [p3], conn3, [])
    assert [z["status"] for z in p3["edge_sizes"]] == ["HOLD", "OK", "OK", "HOLD"] and p3["edge_sizes"][1]["size"] == '3"', p3
    assert [h["id"] for h in conn3["holds"]] == ["H2", "H3"], conn3["holds"]
    # R32 station exception: outer reducer - block valve 4" - inner reducer - CV 3" - inner reducer - block valve 4" - outer reducer
    c5 = [{"id": n, "type": "reducer", "bbox_px": [x - 10, 390, x + 10, 410]} for n, x in (("O1", 150), ("I1", 300), ("I2", 500), ("O2", 650))]
    c5 += [{"id": "G1", "category": "valve", "type": "gate valve", "attributes": {"size_as_drawn": '4"'}, "bbox_px": [215, 390, 235, 410]},
           {"id": "G2", "category": "valve", "type": "gate valve", "attributes": {"size_as_drawn": '4"'}, "bbox_px": [565, 390, 585, 410]},
           {"id": "CV", "category": "valve", "type": "control valve", "tag": "FV 2", "attributes": {"body_size_as_drawn": '3"'}, "bbox_px": [390, 390, 410, 410]}]
    p5 = {"line_id": "P5", "size": '6"', "nodes": ["e", "O1", "G1", "I1", "CV", "I2", "G2", "O2", "f"], "path_px": [[100, 400], [700, 400]],
          "edge_sizes": [{"size": '6"', "status": "OK"}] + [{"size": "", "status": "HOLD"} for _ in range(6)] + [{"size": '6"', "status": "OK"}]}
    conn5 = {"tees": conn3["tees"], "holds": [{"id": "H4", "px": [225, 400], "reason": "pipe_size: station"}, {"id": "H5", "px": [650, 400], "reason": "pipe_size: at outer reducer"}]}
    C.apply_line_symbol_rules(run, c5, [p5], conn5, [])
    assert [z["size"] for z in p5["edge_sizes"]] == ['6"', '4"', '4"', '3"', '3"', '4"', '4"', '6"'], p5["edge_sizes"]
    assert [h["id"] for h in conn5["holds"]] == ["H5"], conn5["holds"]
    p5b = dict(p5, edge_sizes=[{"size": "", "status": "HOLD"} for _ in range(8)]); c5[5]["attributes"] = {}     # one block valve unprinted -> no exception
    C.apply_line_symbol_rules(run, c5, [p5b], {"tees": conn3["tees"]}, [])
    assert [z["status"] for z in p5b["edge_sizes"]] == ["HOLD"] * 3 + ["OK"] * 2 + ["HOLD"] * 3, p5b["edge_sizes"]
    # R33: stacked AI 0901A..C, only A connected -> B, C linked to A as the same analyzer
    c6 = [{"id": f"A{k}", "category": "instrument", "tag": f"AI 0901{k}", "bbox_px": [800, 100 + 60 * i, 860, 160 + 60 * i],
           "status": "HOLD" if k != "A" else "OK", "hold_reason": "R23: floating" if k != "A" else ""} for i, k in enumerate("ABC")]
    c6.append({"id": "X", "category": "instrument", "tag": "AI 0902A", "bbox_px": [100, 100, 160, 160]})
    s6 = [{"id": "S", "from_item": "AA", "to_item": "Q", "path_px": [[800, 130], [700, 130]], "status": "OK"}]
    C.apply_line_symbol_rules(run, c6, [], {"tees": []}, s6)
    assert sorted((x["from_item"], x["to_item"]) for x in s6 if x.get("stack")) == [("AA", "AB"), ("AA", "AC")], s6
    assert c6[1]["status"] == "OK" and c6[2]["attributes"]["analyzer_group"] == "AI 0901", c6
assert C.is_function_sign({"type": "square-root function block", "attributes": {"text": "√"}})
# Step 6d: a line label numbers a pipe only through its traced leader end, never by distance
lab = [{"id": "LB", "category": "line_label", "tag": '4"-BZL-21-005006-B2A1-H', "bbox_px": [500, 180, 900, 210]},
       {"id": "LB2", "category": "line_label", "tag": '2"-PL-21-005007-B2A1-H', "bbox_px": [500, 380, 900, 410], "attributes": {"leader_end_px": [1000, 500]}}]
byp = {"line_id": "BYP", "nodes": ["a", "b"], "path_px": [[400, 200], [1000, 200]], "edge_sizes": [{}]}          # label sits right on the bypass
ris = {"line_id": "RIS", "nodes": ["c", "d"], "path_px": [[1000, 300], [1000, 700]], "edge_sizes": [{}]}          # leader of LB2 ends on the riser
C.assign_line_numbers_and_flow(lab, [byp, ris], {"off_page_connectors": []}, None)
assert not byp.get("line_no") and ris["line_no"] == '2"-PL-21-005007-B2A1-H' and ris["size"] == '2"', (byp, ris)
# R24: a short stub with no overlap is kept (3/4" drain to a valve edge); a true duplicate is still removed
with tempfile.TemporaryDirectory() as t2:
    r2 = Path(t2)
    cl = [{"id": "V", "category": "valve", "bbox_px": [490, 120, 510, 140]}]
    hdr = {"line_id": "H", "line_no": '6"-PL-21-000001-B2A1-H', "nodes": ["t1", "t2"], "path_px": [[100, 100], [900, 100]], "edge_sizes": [{}]}
    stub = {"line_id": "S", "nodes": ["t3", "V"], "path_px": [[500, 100], [500, 120]], "edge_sizes": [{}]}
    dup = {"line_id": "D", "nodes": ["t1", "t2"], "path_px": [[100, 100], [900, 100]], "edge_sizes": [{}]}
    cn = {"tees": [{"tee_id": "t1", "px": [100, 100]}, {"tee_id": "t2", "px": [900, 100]}, {"tee_id": "t3", "px": [500, 100]}]}
    kept, _ = C.resolve_pipe_overlaps_and_qa(r2, cl, [hdr, stub, dup], cn)
    ids = sorted(p["line_id"] for p in kept)
    assert "S" in ids and "D" not in ids, ids
# R25: bypass valve size always wins
assert C.bypass_size('6"', ['4"', '4"'])[:2] == ('4"', "OK")
assert C.bypass_size('4"', ['4"'], '3"')[:2] == ('4"', "OK")
assert C.bypass_size('6"', ['4"', '3"'])[:2] == ("", "HOLD")
assert C.bypass_size('6"', [], '2"')[:2] == ('2"', "OK") and C.bypass_size('6"', [])[:2] == ("", "HOLD")
print("test_flow_arrow: OK")
