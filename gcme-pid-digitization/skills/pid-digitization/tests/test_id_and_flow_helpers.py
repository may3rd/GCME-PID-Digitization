"""renumber_pipes remaps references; insert_tee splices at arc position; orient_by_offpage / psv_port_side."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
import clean_and_finalize as C  # noqa: E402
from recover_floating import insert_tee  # noqa: E402
from run_terra_pipeline import renumber_pipes  # noqa: E402

conn = {"tees": [{"run_line": "s01-L07", "branch_lines": ["s01-L02"]}], "off_page_connectors": [{"line_id": "s01-L07"}],
        "holds": [{"id": "H-s01-L07"}, {"id": "H001", "ref": "s01-L02"}]}
renumber_pipes(conn, [{"line_id": "s01-L02"}, {"line_id": "s01-L07"}])
assert conn["tees"][0] == {"run_line": "s01-L002", "branch_lines": ["s01-L001"]}
assert conn["off_page_connectors"][0]["line_id"] == "s01-L002"
assert conn["holds"] == [{"id": "H-s01-L002"}, {"id": "H001", "ref": "s01-L001"}]

px = {"V1": [100, 0], "V2": [200, 0]}
p = {"nodes": ["A", "V1", "V2", "B"], "path_px": [[0, 0], [300, 0]], "edge_sizes": [{"size": '4"'}, {"size": '3"'}, {"size": '2"'}]}
insert_tee(p, "T9", 50, px.get)
assert p["nodes"] == ["A", "T9", "V1", "V2", "B"] and [e["size"] for e in p["edge_sizes"]] == ['4"', '4"', '3"', '2"']

p = {"nodes": ["OPC1", "V1", "T1"], "path_px": [[0, 0], [1, 0], [2, 0]], "edge_sizes": [{"size": "a"}, {"size": "b"}]}
assert C.orient_by_offpage(p, {"OPC1": "out"}) == "OPC1" and p["nodes"] == ["T1", "V1", "OPC1"] and p["edge_sizes"][0]["size"] == "b"
assert C.orient_by_offpage({"nodes": ["A", "B"]}, {}) is None
assert C.psv_port_side({"ports": {"P": "PSV-1@inlet"}}, "P") == "inlet"
assert C.psv_port_side({"ports": {"P": "discharge"}}, "P") == "outlet"
assert C.psv_port_side({"ports": {"P": "drain"}}, "P") is None
print("id/flow helpers OK")

# an LO / LC valve read with its position as tag stays a valve; a bare label does not
assert C.is_valve_body("valve", "gate valve") and C.is_valve_body("valve", "gate_valve")
assert not C.is_valve_body("valve", "valve position label") and not C.is_valve_body("note", "annotation") and not C.is_valve_body("valve", "")

# a pipe that stops at a PSV's box edge ends on the PSV (its centre is outside the inline corridor)
from run_terra_pipeline import end_body_hits  # noqa: E402
psv = {"id": "PSV", "bbox_px": [2632, 602, 2696, 644]}
assert [i for _, i in end_body_hits([[2633, 621], [2464, 621]], [psv], 6)] == ["PSV"]
assert end_body_hits([[2633, 621], [2464, 621]], [psv], 6, (False, True)) == []          # start already on a node
assert end_body_hits([[2600, 621], [2464, 621]], [psv], 6) == []                         # 32 px short: not on it
red = {"id": "RED", "bbox_px": [2668, 642, 2692, 666]}  # reducer just below the PSV: the end is inside the PSV, near the reducer
assert [i for _, i in end_body_hits([[2679, 640], [2679, 1085]], [red, psv], 6)] == ["PSV"]
from run_terra_pipeline import is_tag_bubble  # noqa: E402
assert is_tag_bubble({"tag": "PSV-0701B", "bbox_px": [2650, 488, 2742, 596]}, 0.5)          # bubble at 300 dpi
assert not is_tag_bubble({"tag": "PSV 0701B", "bbox_px": [2632, 602, 2696, 644]}, 0.5)      # the body
assert not is_tag_bubble({"tag": "", "bbox_px": [0, 0, 100, 100]}, 0.5)                     # untagged
# a PSV behind its outlet reducer: the chain from the pipe end reaches the PSV, in drawing order
psv_a = {"id": "PSVA", "bbox_px": [762, 926, 796, 958]}
red_a = {"id": "REDA", "bbox_px": [800, 930, 830, 954]}
assert [i for _, i in sorted(end_body_hits([[800, 942], [1506, 942]], [psv_a, red_a], 6))] == ["PSVA", "REDA"]
gate = {"id": "G", "bbox_px": [860, 934, 878, 950]}  # an inline valve further along the path is not beyond the end
assert "G" not in [i for _, i in end_body_hits([[800, 942], [1506, 942]], [psv_a, red_a, gate], 6)]
# PSV-1001A (0010, 600 dpi): a tight body box and a 35 px outlet stub before the reducer; the chain still reaches the PSV
psv_t = {"id": "PSVT", "bbox_px": [6093, 755, 6154, 816]}
red_t = {"id": "REDT", "bbox_px": [6189, 762, 6235, 808]}
assert [i for _, i in sorted(end_body_hits([[6177, 786], [6512, 786]], [psv_t, red_t], 12))] == ["PSVT", "REDT"]  # tol 12 at 600 dpi
# a reducer beside the PSV (below it, off the outlet's axis) is not part of the outlet chain
psv_b = {"id": "PSVB", "bbox_px": [2632, 602, 2696, 644]}
red_b = {"id": "REDB", "bbox_px": [2668, 642, 2692, 666]}
assert [i for _, i in end_body_hits([[2633, 621], [2464, 621]], [psv_b, red_b], 6)] == ["PSVB"]
# PSV-0702 (0007): the inlet's top end and the outlet's start both lie on the PSV body, so no auto-tee joins them
from run_terra_pipeline import bodies_at  # noqa: E402
psv_box = [2500, 1263, 2542, 1296]
assert bodies_at([2515, 1290], [psv_box], 12) & bodies_at([2531, 1278], [psv_box], 12) == {0}
assert not bodies_at([2515, 1396], [psv_box], 12)  # the inlet's tee end on the CWR line is off the body
# a sliver of a valve cut at a tile edge (0010 at 600 dpi: IoU 0.33, centres 22 px apart) merges into the full valve
from run_terra_pipeline import deduplicate_items  # noqa: E402
v = lambda b, t, c=False: {"category": "valve", "tag": "", "type": "gate valve", "bbox_px": b, "status": "OK", "source_tile": t, "clipped": c}
assert len(deduplicate_items([v([5952, 1052, 5988, 1118], "r0c4"), v([5952, 1096, 5988, 1118], "r1c4", True)], center_thresh=18)) == 1
assert len(deduplicate_items([v([5952, 1052, 5988, 1118], "r0c4"), v([5952, 1096, 5988, 1118], "r1c4")], center_thresh=18)) == 2  # not cut (IoU 0.33, 22 px): stays
# a tube on a line broken by a valve symbol stays there; it does not jump to the unbroken dimension line 11 px below
from PIL import Image, ImageDraw  # noqa: E402
from run_terra_pipeline import snap_polyline_to_ink  # noqa: E402
g = Image.new("L", (400, 100), 255); dr = ImageDraw.Draw(g)
dr.line([(20, 40), (170, 40)], fill=0); dr.line([(230, 40), (380, 40)], fill=0)  # CN2 line, valve gap 170..230
dr.line([(10, 51), (390, 51)], fill=0)                                          # dimension guide
assert snap_polyline_to_ink([[380, 40], [20, 40]], g, 24) == [[380, 40], [20, 40]]
assert snap_polyline_to_ink([[380, 45], [20, 45]], g, 24)[0][1] in (40, 51)      # drifted read still lands on ink
assert snap_polyline_to_ink([[380, 30], [20, 30]], g, 24)[0][1] == 40           # drift from above: nearest strong line
g2 = Image.new("L", (400, 100), 255); ImageDraw.Draw(g2).rectangle([20, 40, 380, 47], fill=0)  # 8 px thick main line
assert snap_polyline_to_ink([[380, 30], [20, 30]], g2, 24)[0][1] == 40                       # onto the line (its nearest full row)
