"""Cross-sheet off-page connector linking for GARNET single-sheet runs.
Usage: python3 link_sheets.py OUT_DIR RUN_DIR [RUN_DIR ...]
Pairs connector o (sheet S, printed target T) with connector p (sheet T, printed target S):
  pipe:   exact printed line number of both attached lines equal (never by proximity/order) -> LINKED;
          direction must be opposite (in/out), or both two-way ('TO AND FROM' / bidirectional); a same-way pair is HOLD.
          A direction not established on one side is linked on the line number, with the gap noted.
  signal: the ONLY signal connector pair between S and T with opposite directions -> LINKED (basis: unique pair);
          more than one candidate -> HOLD with candidates.
Targets outside the run set are EXTERNAL. Optional OUT_DIR/pairs.json: evidence-backed pairs applied first.\nWrites links.json, links.csv, multisheet_viewer.html. Inputs are never edited."""
import csv, json, re, sys, collections, pathlib

out = pathlib.Path(sys.argv[1]); runs = [pathlib.Path(p) for p in sys.argv[2:]]
key = lambda dno: re.search(r"(\d\d-\d{4}[A-Z]?)$", dno).group(1)
S = {}
for r in runs:
    job = json.load(open(r / "job.json")); k = key(job["drawing_no"])
    lines = {L["line_id"]: L for L in json.load(open(r / "model/model.json"))["lines"]}
    opcs = []
    for row in csv.DictReader(open(r / "deliver/offpage_list.csv", encoding="utf-8-sig")):
        lid = (row.get("line_id") or "").strip()
        pipe = lid in lines
        d = row["direction"].strip().lower()
        two = "to and from" in row["text"].lower() or d.startswith("bidirectional")
        opcs.append(dict(sheet=k, id=row["item_id"], ref=row["opc_ref"], tag=row["tag"].strip(), text=row["text"], kind="pipe" if pipe else "signal",
                         dir="two-way" if two else (d if d in ("in", "out") else "unknown"), line_id=lid if pipe else "",
                         line_no=(lines[lid].get("line_no") or "").strip() if pipe else ""))
    S[k] = dict(run=r, job=job, opcs=opcs)

links, used = [], set()
pf = out / "pairs.json"
PAIRS = json.load(open(pf))["pairs"] if pf.is_file() else []
def add(a, b, status, basis):
    links.append(dict(a_sheet=a["sheet"], a_opc=a["ref"], a_id=a["id"], a_dir=a["dir"], a_line=a["line_no"] or a["kind"],
                      b_sheet=b["sheet"] if b else "", b_opc=b["ref"] if b else "", b_id=b["id"] if b else "", b_dir=b["dir"] if b else "",
                      b_line=(b["line_no"] or b["kind"]) if b else "", kind=a["kind"], status=status, basis=basis))
    used.add((a["sheet"], a["id"])); b and used.add((b["sheet"], b["id"]))
OPP = {("in", "out"), ("out", "in"), ("two-way", "two-way")}
ref = lambda r: next(o for o in S[r.split(":")[0]]["opcs"] if o["ref"] == r.split(":")[1])
for pr in PAIRS:  # explicit, evidence-backed pairs (run input pairs.json) go first; a pair waits until both sheets are in the set
    if not all(r.split(":")[0] in S for r in (pr["a"], pr["b"])): continue
    a, b = ref(pr["a"]), ref(pr["b"])
    assert a["tag"] == b["sheet"] and b["tag"] == a["sheet"] and (a["dir"], b["dir"]) in OPP, pr
    add(a, b, "LINKED", "pairs.json: " + pr["basis"])
for k, s in S.items():
    for o in s["opcs"]:
        if (k, o["id"]) in used: continue
        T = S.get(o["tag"])
        if not T:
            add(o, None, "EXTERNAL", f"target drawing {o['tag']} not in this run set"); continue
        back = [p for p in T["opcs"] if p["tag"] == k and p["kind"] == o["kind"] and (o["tag"], p["id"]) not in used]
        if o["kind"] == "pipe":
            m = [p for p in back if o["line_no"] and p["line_no"] == o["line_no"]]
            if len(m) != 1:
                add(o, None, "HOLD", f"{len(m)} connectors on {o['tag']} pointing back with line number '{o['line_no'] or 'not printed'}'"); continue
            p = m[0]; dd = (o["dir"], p["dir"])
            if dd in OPP: add(o, p, "LINKED", f"line number {o['line_no']} on both sheets; directions {dd[0]}/{dd[1]}")
            elif "unknown" in dd: add(o, p, "LINKED", f"line number {o['line_no']} on both sheets; direction not established on one side ({dd[0]}/{dd[1]})")
            else: add(o, p, "HOLD", f"line number {o['line_no']} matches but directions conflict ({dd[0]}/{dd[1]})")
        else:
            m = [p for p in back if (o["dir"], p["dir"]) in OPP]
            if len(m) == 1 and sum(1 for q in s["opcs"] if q["kind"] == "signal" and q["tag"] == o["tag"] and q["dir"] == o["dir"]) == 1:
                add(o, m[0], "LINKED", f"only signal connector pair between {k} and {o['tag']} with opposite directions ({o['dir']}/{m[0]['dir']}); '{o['text']}' / '{m[0]['text']}'")
            else:
                add(o, None, "HOLD", f"signal connector: {len(m)} opposite-direction candidates on {o['tag']} ({', '.join(p['ref'] for p in m) or 'none'}); not paired")

out.mkdir(parents=True, exist_ok=True)
(out / "links.json").write_text(json.dumps(dict(runs=[str(r) for r in runs], links=links), indent=1, ensure_ascii=False) + "\n")
with open(out / "links.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.DictWriter(f, fieldnames=list(links[0])); w.writeheader(); w.writerows(links)

# merged viewer: each sheet's own viewer data (G) side by side, node ids prefixed by sheet, links between connector nodes
G = None
for k, s in S.items():
    html = (s["run"] / "deliver/connectivity_viewer.html").read_text(encoding="utf-8")
    g = json.loads(re.search(r"const G=(\{.*?\});\n", html, re.S).group(1))
    P = lambda x: f"{k}:{x}"
    for n in g["nodes"]: n["id"], n["sheet"] = P(n["id"]), k
    for e in g["edges"]: e["s"], e["t"] = P(e["s"]), P(e["t"])
    g["sheets"][0]["short"] = k
    g["general_notes"] = {k: next(iter(g["general_notes"].values()), [])}
    if G is None: G, TPL = g, html
    else:
        for f_ in ("sheets", "nodes", "edges"): G[f_] += g[f_]
        G["general_notes"].update(g["general_notes"]); G["fluid_colors"].update(g["fluid_colors"])
ids = {n["id"] for n in G["nodes"]}
G["links"] = [dict(a=f"{l['a_sheet']}:{l['a_id']}", b=f"{l['b_sheet']}:{l['b_id']}", line=l["a_line"], basis=l["basis"])
              for l in links if l["status"] == "LINKED" and f"{l['a_sheet']}:{l['a_id']}" in ids and f"{l['b_sheet']}:{l['b_id']}" in ids]
G["edges"] += [dict(s=x["a"], t=x["b"], kind="signal", line=f"off-page link {x['line']}", sig="cross-sheet off-page link", note=x["basis"], hold=False, flow=False) for x in G["links"]]
G["source"] = "per-sheet connectivity_viewer.html data merged by link_sheets.py; cross-sheet links from links.json"
pre, post = TPL.split("const G=", 1); post = post[post.index(";\n"):]
(out / "multisheet_viewer.html").write_text(pre + "const G=" + json.dumps(G, ensure_ascii=False, separators=(",", ":")) + post, encoding="utf-8")
c = collections.Counter(l["status"] for l in links)
print(dict(c), "links drawn:", len(G["links"]), "sheets:", list(S))
