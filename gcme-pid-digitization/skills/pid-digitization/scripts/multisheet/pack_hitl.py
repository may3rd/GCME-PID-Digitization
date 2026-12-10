"""Pack single-sheet GARNET runs into ONE multi-sheet GCME-PID-Digitization job (read-only review job).

  python3 pack_hitl.py JOB_DIR RUN_DIR [RUN_DIR ...]     # create, or add / replace sheets (by drawing number)
  python3 pack_hitl.py JOB_DIR                            # rebuild from the runs listed in JOB_DIR/job.json

Sheet id = drawing number tail (e.g. 21-0004). Every object id becomes "<sheet>.<id>" (s01-I003 -> 21-0004.s01-I003), so ids
stay stable when sheets are added and review/ state keeps matching. Cross-sheet off-page links come from link_sheets.py
(exact printed line number / unique or evidence-backed signal pairs, JOB_DIR/pairs.json) and go to job.json "offpage_links".
deliver/ and pages/ are rebuilt each time; review/ and pairs.json are never touched; the runs are read only.
No model/ folder is written: write-back to a multi-sheet model is untested in GCME-PID-Digitization."""
import csv, json, re, shutil, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
key = lambda dno: re.search(r"(\d\d-\d{4}[A-Z]?)$", dno).group(1)


def main(argv):
    job = Path(argv[0]).expanduser().resolve()
    meta = json.loads((job / "job.json").read_text()) if (job / "job.json").is_file() else {}
    runs = {}
    for r in [Path(x) for x in meta.get("runs", [])] + [Path(x).expanduser().resolve() for x in argv[1:]]:
        runs[key(json.loads((r / "job.json").read_text())["drawing_no"])] = r      # a later run of the same drawing replaces the earlier
    if not runs:
        sys.exit("no runs: give RUN_DIR(s) or a JOB_DIR whose job.json lists runs")
    runs = dict(sorted(runs.items()))
    # the packed model keeps each run's px; the review app scales them by 600 / job.json dpi, so all runs must share one dpi
    dpis = {k: int(json.loads((r / "job.json").read_text()).get("dpi") or 600) for k, r in runs.items()}
    if len(set(dpis.values())) > 1:
        sys.exit(f"runs read at different dpi {dpis}: re-run them at one dpi before packing")
    dpi = next(iter(dpis.values()))
    job.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, str(HERE / "link_sheets.py"), str(job), *map(str, runs.values())], check=True)  # fails before anything is deleted
    links = json.loads((job / "links.json").read_text())["links"]
    for d in ("deliver", "pages"):
        shutil.rmtree(job / d, ignore_errors=True)
    (job / "deliver").mkdir(parents=True); (job / "pages/tiles").mkdir(parents=True)

    model = dict(nodes=[], edges=[], lines=[], off_page_connectors=[], notes=[], sheets=[])
    lists: dict[str, list] = {}
    for k, r in runs.items():
        m = json.loads((r / "deliver/connectivity_model.json").read_text())
        ids = {x.get(f) for sec in ("nodes", "edges", "lines", "off_page_connectors", "notes") for x in m.get(sec, []) for f in ("id", "line_id") if x.get(f)}
        ids |= {row.get("id") for row in csv.DictReader(open(r / "deliver/hold_list.csv", encoding="utf-8-sig"))}
        tok = re.compile(r"(?<![\w.-])(" + "|".join(map(re.escape, sorted(filter(None, ids), key=len, reverse=True))) + r")(?![\w-])")
        pre = lambda s: tok.sub(lambda mm: f"{k}.{mm.group(1)}", s)
        def walk(v):
            if isinstance(v, str): return pre(v)
            if isinstance(v, list): return [walk(x) for x in v]
            if isinstance(v, dict): return {a: walk(b) for a, b in v.items()}
            return v
        for sec in ("nodes", "edges", "lines", "off_page_connectors", "notes"):
            for x in walk(m.get(sec, [])):
                if sec in ("nodes", "lines", "notes"): x["sheet"] = k
                model[sec].append(x)
        model["sheets"].append(dict(sheet=k, drawing=m.get("drawing", {}), run=str(r)))
        for p in sorted((r / "deliver").glob("*_list.csv")):
            rows = list(csv.DictReader(open(p, encoding="utf-8-sig")))
            for row in rows:
                for c in row: row[c] = pre(row[c] or "")
                row["sheet"] = k
            lists.setdefault(p.name, []).extend(rows)
        for t in sorted((r / "pages/tiles").glob("*.png")):                       # 01_r0c0_0_0.png -> 21-0004_r0c0_0_0.png
            shutil.copy2(t, job / "pages/tiles" / re.sub(r"^[^_]+_", f"{k}_", t.name))
        for pv in sorted((r / "pages").glob("*preview*.png"))[:1]:
            shutil.copy2(pv, job / "pages" / f"{k}_{re.sub(r'^[^_]+_', '', pv.name)}")
    (job / "deliver/connectivity_model.json").write_text(json.dumps(model, ensure_ascii=False, indent=1) + "\n")
    for name, rows in lists.items():
        cols = list(dict.fromkeys(c for row in rows for c in row))
        with open(job / "deliver" / name, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows(rows)

    nodes = {n["id"] for n in model["nodes"]}
    ol = [[f"{l['a_sheet']}.{l['a_id']}", f"{l['b_sheet']}.{l['b_id']}"] for l in links if l["status"] == "LINKED"]
    missing = [p for p in ol for x in p if x not in nodes]
    assert not missing, f"linked connector not in the packed model: {missing}"
    meta.update(title=meta.get("title") or "Multi-sheet job " + ", ".join(runs), revision=meta.get("revision", ""), dpi=dpi,
                gc_dwg_no=meta.get("gc_dwg_no") or " / ".join(runs), runs=[str(r) for r in runs.values()], sheets=list(runs), offpage_links=ol)
    (job / "job.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1) + "\n")
    print(f"packed {len(runs)} sheets {list(runs)}: nodes={len(model['nodes'])} edges={len(model['edges'])} lines={len(model['lines'])} "
          f"holds={len(lists.get('hold_list.csv', []))} offpage_links={len(ol)} -> {job}")


if __name__ == "__main__":
    main(sys.argv[1:]) if len(sys.argv) > 1 else sys.exit(__doc__)
