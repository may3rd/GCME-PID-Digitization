"""Combine single-sheet digitization jobs into one multi-sheet HITL-Review job (review/export only).

  python -X utf8 build_combined.py            # rerunnable; rewrites deliver/, pages/, job.json

Ids are prefixed "<sheet>-" so they stay unique across sheets; coordinates stay in each sheet's 600 dpi px.
"""
import csv, glob, json, os, shutil, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
DL = os.path.dirname(HERE)
SRC = os.path.join(DL, "pid-digitization-plugin-1.2.0", "smart eITR", "SH-20-23503-01")
RENDER = os.path.join(DL, "pid-digitization-plugin-1.2.0", "hitl-review", "server", "render_pages.py")
SHEETS = {"0001": "H23503-A1-700-0001-Z3.pdf", "0200": "H23503-A1-700-0200-Z2.pdf", "0201": "H23503-A1-700-0201-Z2.pdf",
          "0202": "H23503-A1-700-0202-Z3.pdf", "0205": "H23503-A1-700-0205-Z2.pdf"}
LISTS = ["equipment", "instrument", "valve", "line", "special_items", "offpage_connector"]
ID_KEYS = {"id", "source", "target", "from", "to", "line_id", "ref", "item_id", "at", "tee", "line", "run", "lines",
           "run_line", "branch_line", "connected_line_id", "also_line", "at_item", "line_no_item", "bubble", "body"}


def rd(p):
    with open(p, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def pre(s, v, ids):
    """Prefix a known id (also 'ID:port' / 'ID/port' forms); leave anything else alone."""
    if isinstance(v, list):
        return [pre(s, x, ids) for x in v]
    if not isinstance(v, str):
        return v
    for sep in (":", "/"):
        h, d, t = v.partition(sep)
        if d and h in ids:
            return f"{s}-{h}{d}{t}"
    return f"{s}-{v}" if v in ids else v


def walk(s, o, ids):
    if isinstance(o, dict):
        return {k: (pre(s, v, ids) if k in ID_KEYS and not isinstance(v, (dict,)) and not (isinstance(v, list) and v and isinstance(v[0], dict))
                    else walk(s, v, ids)) for k, v in o.items()}
    if isinstance(o, list):
        return [walk(s, x, ids) for x in o]
    return o


def main():
    out = os.path.join(HERE, "deliver")
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    model = {"job": "SH-20-23503-01_HITL", "sheets": list(SHEETS), "nodes": [], "edges": [], "lines": [], "off_page_connectors": []}
    lists = {k: [] for k in LISTS + ["hold"]}
    renders = []
    for s, pdf in SHEETS.items():
        job = os.path.join(DL, os.path.splitext(pdf)[0].rsplit("-", 1)[0])
        d = os.path.join(job, "deliver")
        if not os.path.exists(os.path.join(d, "connectivity_model.json")):
            sys.exit(f"missing {d}/connectivity_model.json")
        m = json.load(open(os.path.join(d, "connectivity_model.json"), encoding="utf-8"))
        ids = {n["id"] for n in m.get("nodes", [])} | {l["line_id"] for l in m.get("lines", [])} | {e["id"] for e in m.get("edges", []) if e.get("id")}
        m = walk(s, m, ids)
        for n in m["nodes"]:
            n["sheet"] = s
        for l in m.get("lines", []):
            l["sheet"] = s
        for k in ("nodes", "edges", "lines", "off_page_connectors"):
            model[k] += m.get(k, [])
        for k in LISTS + ["hold"]:
            p = os.path.join(d, f"{k}_list.csv")
            for r in rd(p) if os.path.exists(p) else []:
                r = {c: pre(s, v, ids) if c in ID_KEYS else v for c, v in r.items()}
                r["sheet"] = s
                lists[k].append(r)
        renders.append(f"{s}={os.path.join(SRC, pdf)}")
        print(f"{s}: {len(m['nodes'])} nodes, {len(m['edges'])} edges, {len(m.get('lines', []))} lines")
    json.dump(model, open(os.path.join(out, "connectivity_model.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    for k, rows in lists.items():
        cols = list(dict.fromkeys(["sheet"] + [c for r in rows for c in r]))
        with open(os.path.join(out, f"{k}_list.csv"), "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, cols)
            w.writeheader()
            w.writerows(rows)
        print(f"{k}_list.csv: {len(rows)} rows")
    json.dump({"title": "SH-20-23503-01 Hexene-1 E-202 spare: 5-sheet HITL smoke test", "revision": "", "gc_dwg_no": "H23503-A1-700 (0001, 0200, 0201, 0202, 0205)"},
              open(os.path.join(HERE, "job.json"), "w", encoding="utf-8"), indent=1)
    if not glob.glob(os.path.join(HERE, "pages", "tiles", "*.png")) or "--render" in sys.argv:
        shutil.rmtree(os.path.join(HERE, "pages"), ignore_errors=True)
        subprocess.run([sys.executable, "-X", "utf8", RENDER, HERE] + renders, check=True)


if __name__ == "__main__":
    main()
