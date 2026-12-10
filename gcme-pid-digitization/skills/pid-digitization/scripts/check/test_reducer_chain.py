"""R34 reducer chains: run sizes from reducer callouts, valve sizes and the line-number size."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from clean_and_finalize import reducer_chain_sizes

G = {"size": '8"', "status": "OK", "basis": "parsed_from_line_no"}


def it(i, c, t, sz=None, x=0):
    return {"id": i, "category": c, "type": t, "attributes": {"size_as_drawn": sz} if sz else {}, "bbox_px": [x - 2, 0, x + 2, 4]}


def sizes(p):
    return [e["size"] or "HOLD" for e in p["edge_sizes"]]


# FE runs: 8x10 / 10x8 / 8x6 callouts fix every run
items = [it("R1", "special", "reducer", '8"x10"', 10), it("FE", "special", "orifice plate", None, 20), it("R2", "special", "reducer", '10"x8"', 30),
         it("CV", "valve", "check valve", None, 40), it("R3", "special", "reducer", '8"x6"', 50), it("G", "valve", "gate valve", None, 60)]
p = {"line_id": "L1", "size": '8"', "nodes": ["T1", "R1", "FE", "R2", "CV", "R3", "G", "OPC"], "edge_sizes": [dict(G) for _ in range(7)]}
reducer_chain_sizes(items, [p], {"T1": [0, 2], "OPC": [70, 2]})
assert sizes(p) == ['8"', '10"', '10"', '8"', '8"', '6"', '6"'], sizes(p)

# PSV inlet: 6x3 callout, then a reducer with no callout before the PSV -> last run unknown
items = [it("Ra", "special", "reducer", '6"x3"', 10), it("V", "valve", "gate valve", None, 300), it("Rb", "special", "reducer", None, 600),
         it("PSV", "valve", "safety relief valve", None, 610)]
q = {"line_id": "L2", "size": '3"', "nodes": ["T1", "Ra", "V", "Rb", "PSV"], "edge_sizes": [dict(G, size='3"') for _ in range(4)]}
reducer_chain_sizes(items, [q], {"T1": [0, 2]})
assert sizes(q) == ['6"', '3"', '3"', 'HOLD'], sizes(q)

# CV station: valve body sizes fix the middle runs; line size goes to the longest outer run
items = [it("Ra", "special", "reducer", None, 400), it("V1", "valve", "gate valve", '6"', 410), it("Rb", "special", "reducer", None, 420),
         it("CV", "valve", "control valve", '4"', 430), it("Rc", "special", "reducer", None, 440), it("V2", "valve", "gate valve", '6"', 450),
         it("Rd", "special", "reducer", None, 460)]
w = {"line_id": "L3", "size": '8"', "nodes": ["T1", "Ra", "V1", "Rb", "CV", "Rc", "V2", "Rd", "T2"], "edge_sizes": [dict(G) for _ in range(8)]}
reducer_chain_sizes(items, [w], {"T1": [0, 2], "T2": [480, 2]})
assert sizes(w) == ['8"', '6"', '6"', '4"', '4"', '6"', '6"', 'HOLD'], sizes(w)

# conflicting printed sizes -> HOLD, never a guess
items = [it("Ra", "special", "reducer", '6"x3"', 10), it("V", "valve", "gate valve", '3/4"', 30)]
z = {"line_id": "L4", "size": '3"', "nodes": ["T1", "Ra", "V", "T2"], "edge_sizes": [dict(G, size='3"') for _ in range(3)]}
reducer_chain_sizes(items, [z], {"T1": [0, 2], "T2": [40, 2]})
assert sizes(z) == ["HOLD"] * 3, sizes(z)
print("test_reducer_chain OK")
