"""Write HITL review decisions back into a digitization job, then regenerate its deliverables and DEXPI.

  python -X utf8 hitl-review/server/apply.py <job_dir> [--rollback]

Reads  <job>/review/state.json (the cached fold of review/events.jsonl).
First run copies the pre-review results (deliver/, model/, dexpi/ without tools, PNGs skipped) to
<job>/review/baseline/. Every run starts again from that baseline, so write-back is repeatable, and
rollback() copies the baseline back.

Two job layouts:
  single  model/holds.csv + dexpi/tools/export_*.py + model/build.py            (proven)
  multi   holds inside model.json "holds" + plugin dexpi/tools/sheet_export.py   (untested on a full job)

What a decision does to the model:
  accept / infer  hold row removed; object goes HOLD -> OK once none of its holds is left
  reject / defer  hold row stays (reason prefixed with the decision), object is HOLD -> still OnHold in DEXPI
  field edits     written to the node / line / edge; an inferred line number gets line_no_basis "INFERRED (HITL ...)"
  reviewer flags  added as new hold rows, object set to HOLD
Reader outputs (symbols/, lines/) are not touched.
"""
import csv, datetime, glob, json, os, shutil, subprocess, sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.abspath(os.path.join(HERE, "..", ".."))  # folder holding pid-digitization/
DERIVED = {"id", "line_id", "nozzles", "bbox_px", "outline_px", "source_crop", "status", "hold_reason", "source", "target", "from_id", "to_id", "run", "path_native_px"}
TREES = ("deliver", "model", "dexpi")


def _files(job, sub):
    for p in glob.glob(os.path.join(glob.escape(job), sub, "**", "*"), recursive=True):
        rel = os.path.relpath(p, job)
        if os.path.isfile(p) and not p.lower().endswith(".png") and os.sep + "tools" + os.sep not in os.sep + rel and "__pycache__" not in rel:
            yield rel


def baseline(job):
    """Freeze the pre-review results once (atomic: built in .tmp, then renamed)."""
    base = os.path.join(job, "review", "baseline")
    if os.path.isdir(base):
        return base
    tmp = base + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    for sub in TREES:
        for rel in _files(job, sub):
            os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
            shutil.copy2(os.path.join(job, rel), os.path.join(tmp, rel))
    os.rename(tmp, base)
    return base


def rollback(job):
    job = os.path.abspath(job)
    base = os.path.join(job, "review", "baseline")
    if not os.path.isdir(base):
        raise RuntimeError("Nothing to roll back: this job has not been written back yet.")
    n = 0
    for sub in TREES:
        baseline_files = set(_files(base, sub))
        for rel in _files(job, sub):
            if rel not in baseline_files:
                os.remove(os.path.join(job, rel))
        for rel in baseline_files:
            os.makedirs(os.path.dirname(os.path.join(job, rel)), exist_ok=True)
            shutil.copy2(os.path.join(base, rel), os.path.join(job, rel))
            n += 1
    wb = os.path.join(job, "review", "writeback.json")
    if os.path.exists(wb):
        os.replace(wb, wb + ".rolledback")
    return {"ok": True, "restored": n, "at": datetime.datetime.now().isoformat(timespec="seconds")}


def _run(cmd, cwd, on_line):
    p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    tail = []
    for line in p.stdout:
        line = line.rstrip()
        tail = (tail + [line])[-60:]
        on_line(line)
    return p.wait(timeout=900), "\n".join(tail)[-3000:]


def apply(job, on_step=None, on_line=None):
    """on_step(index, title, status) and on_line(index, text) report progress (both optional)."""
    on_step = on_step or (lambda *a: None)
    on_line = on_line or (lambda *a: None)
    job = os.path.abspath(job)
    J = lambda *p: os.path.join(job, *p)
    name = os.path.basename(job)
    if not os.path.exists(J("model", "model.json")):
        raise RuntimeError("model/model.json not found: this folder holds delivered results only. Write-back needs the full job folder (model/, dexpi/tools/).")
    base = baseline(job)
    B = lambda *p: os.path.join(base, *p)
    st = json.load(open(J("review", "state.json"), encoding="utf-8"))
    dec, edits = st.get("holds", {}), st.get("edits", {})
    m = json.load(open(B("model", "model.json"), encoding="utf-8"))
    exporters = [p for p in sorted(glob.glob(J("dexpi", "tools", "export_*.py"))) if "backup" not in os.path.basename(p)]
    multi = not exporters and isinstance(m.get("holds"), list)
    ref_of = lambda r: r.get("ref") or r.get("id", "")
    shown_p = B("deliver", "hold_list.csv")
    shown = list(csv.DictReader(open(shown_p, encoding="utf-8-sig"))) if os.path.exists(shown_p) else []
    if multi:
        rows = [dict(r) for r in m["holds"]]
        cols = list(dict.fromkeys(k for r in rows for k in r)) or ["id", "sheet", "location", "reason", "source"]
    else:
        rows = list(csv.DictReader(open(B("model", "holds.csv"), encoding="utf-8-sig")))
        cols = list(rows[0].keys()) if rows else ["sheet", "category", "ref", "x_px", "y_px", "reason", "source"]
    if [ref_of(r) for r in rows] != [ref_of(r) for r in shown]:  # the app numbers holds by hold_list.csv row
        raise RuntimeError("The model holds and deliver/hold_list.csv do not list the same holds; re-run the deliverables build first.")

    # ---- hold rows
    out, left, forced, touched = [], defaultdict(list), set(), set()
    todo = [(f"H{i:03d}", r, False) for i, r in enumerate(rows, 1)]
    for h in st.get("newHolds", []):
        xy = h.get("xy") or ["", ""]
        todo.append((h["id"], {"sheet": h.get("sheet", ""), "category": h.get("category", "reviewer flag"), "ref": h["ref"], "id": h["ref"],
                               "x_px": xy[0], "y_px": xy[1], "location": "(%s,%s)" % tuple(xy), "reason": h["reason"], "source": h.get("source", "HITL")}, True))
    for hid, r, new in todo:
        d = dec.get(hid)
        r = {**r, "ref": ref_of(r)}
        obj = r["ref"].split("/")[0]  # port holds ("<id>/<port>") belong to the object
        if d or new:
            touched.add(obj)
        if d and d["d"] in ("accept", "infer"):
            continue
        if d:  # reject / defer
            r["reason"] = "[HITL %s, %s %s%s] %s" % ({"reject": "REJECTED", "defer": "DEFERRED"}.get(d["d"], d["d"]), d.get("by") or "?", d["at"][:10],
                                                     ": " + d["note"] if d.get("note") else "", r["reason"])
        if new or (d and d["d"] == "reject"):
            forced.add(obj)
        out.append({c: r.get(c, "") for c in cols} if not multi else {k: r[k] for k in r if k in cols or k in ("id", "sheet", "location", "reason", "source")})
        left[obj].append(r["reason"])

    def settle(o, ref):
        if ref not in touched:
            return
        if not left[ref]:
            o["status"], o["hold_reason"] = "OK", ""
        elif o.get("status") == "HOLD" or ref in forced:
            o["status"], o["hold_reason"] = "HOLD", " | ".join(left[ref])

    # ---- objects
    stamp = lambda ref: next(("%s %s: %s" % (d.get("by") or "?", d["at"][:10], d.get("note", "")) for hid, r, _ in todo
                              if ref_of(r) == ref and (d := dec.get(hid)) and d["d"] == "infer"), "corrected in review")
    edges_of = defaultdict(list)
    for e in m.get("edges", []):
        edges_of[e.get("line_id")].append(e)
    unknown = set(edits)
    for n in m.get("nodes", []):
        unknown.discard(n["id"])
        for c, v in edits.get(n["id"], {}).items():
            if c in DERIVED or c == "line_no":  # line_no of an item comes from its line
                continue
            if c in ("tag", "type"):
                n[c] = v
            elif c == "data":
                try:
                    n.setdefault("attributes", {}).update(json.loads(v))
                except ValueError:
                    raise RuntimeError(f"{n['id']}: edited 'data' is not valid JSON")
            else:
                n.setdefault("attributes", {})[c] = v
        settle(n, n["id"])
    for l in m.get("lines", []):
        lid, ed = l["line_id"], edits.get(l["line_id"], {})
        unknown.discard(lid)
        for c, v in ed.items():
            if c not in DERIVED:
                l[c] = v
        if "line_no" in ed and "line_no_basis" not in ed:
            l["line_no_basis"] = "INFERRED (HITL %s)" % stamp(lid)
        settle(l, lid)
        if l.get("status") == "OK" and l.get("line_no") == "HOLD":  # accepted as drawn: there is no number
            l["line_no"], l["line_no_basis"] = "", "not drawn (confirmed in HITL review)"
        for e in edges_of[lid]:
            for ec, lc in (("line_no", "line_no"), ("size", "size"), ("line_kind", "kind")):
                if ec in e and lc in l:
                    e[ec] = l[lc]
    for e in m.get("edges", []):
        unknown.discard(e.get("id"))
        for c, v in edits.get(e.get("id"), {}).items():
            if c not in DERIVED and c in e:
                e[c] = v
        settle(e, e.get("id"))
    now = datetime.datetime.now().isoformat(timespec="seconds")
    m["hitl_review"] = {"applied_at": now, "reviewer": st.get("reviewer", ""), "holds_before": len(rows), "holds_after": len(out),
                        "decisions": dec, "edits": edits, "new_holds": st.get("newHolds", [])}
    if multi:
        m["holds"] = out

    # ---- write model files
    tmp = J("model", "model.json.tmp")
    json.dump(m, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, J("model", "model.json"))
    if not multi:
        with open(J("model", "holds.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, cols)
            w.writeheader()
            w.writerows(out)
        assert len(list(csv.DictReader(open(J("model", "holds.csv"), encoding="utf-8")))) == len(out)
    if os.path.exists(B("model", "edges.csv")):
        E = {e.get("id"): e for e in m["edges"]}
        er = list(csv.DictReader(open(B("model", "edges.csv"), encoding="utf-8-sig")))
        for r in er:
            for c in ("line_no", "status", "hold_reason"):
                if c in r and r.get("id") in E and c in E[r["id"]]:
                    r[c] = E[r["id"]][c]
        with open(J("model", "edges.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, list(er[0].keys()))
            w.writeheader()
            w.writerows(er)

    # ---- regenerate DEXPI + deliverables with the job's own scripts
    py, steps = [sys.executable, "-X", "utf8"], []
    if multi:
        se = next((p for p in (J("dexpi", "tools", "sheet_export.py"), os.path.join(PLUGIN, "pid-digitization", "skills", "dexpi", "tools", "sheet_export.py")) if os.path.exists(p)), None)
        if se:
            steps.append(("DEXPI export per sheet (sheet_export.py)", py + [se, job]))
        build = next((p for p in (J("model", "build.py"), J("build.py")) if os.path.exists(p)), None)
    else:
        se = exporters[0] if exporters else None
        if se:
            steps.append(("DEXPI export (%s)" % os.path.basename(se), py + [se, job]))
            if os.path.exists(J("dexpi", "tools", "dexpi_graph.py")):
                steps.append(("DEXPI graph + round-trip check", py + [J("dexpi", "tools", "dexpi_graph.py"), J("dexpi", name + ".xml"), J("dexpi", "graph"), "--compare", J("model", "model.json")]))
        build = J("model", "build.py") if os.path.exists(J("model", "build.py")) else None
    if build:
        steps.append(("Deliverables (%s)" % os.path.relpath(build, job).replace(os.sep, "/"), py + [build]))
    log, ok = [], True
    for i, (title, cmd) in enumerate(steps):
        if not ok:
            log.append({"step": title, "rc": None, "out": "skipped (earlier step failed)"})
            on_step(i, title, "skipped")
            continue
        on_step(i, title, "running")
        rc, tail = _run(cmd, job, lambda line, i=i: on_line(i, line))
        log.append({"step": title, "rc": rc, "out": tail})
        ok = rc == 0
        on_step(i, title, "ok" if ok else "failed")
    reps = glob.glob(J("dexpi", "export_report*.md"))
    valid = bool(reps) and all("valid=True" in open(p, encoding="utf-8", errors="replace").read() for p in reps)
    res = {
        "ok": ok and bool(se), "mode": "multi" if multi else "single", "applied_at": now, "reviewer": st.get("reviewer", ""),
        "holds_before": len(rows), "holds_closed": len(todo) - len(out), "holds_remaining": len(out), "edited_objects": len(edits),
        "edits_not_in_model": sorted(unknown), "steps": log,
        "dexpi": "no DEXPI exporter found: DEXPI XML was NOT regenerated" if not se else ("XSD valid" if valid else "check dexpi/export_report*.md: 'valid=True' not found"),
        "baseline": os.path.relpath(base, job),
    }
    if not build:
        res["warning"] = "No deliverables build script found: deliver/ lists were not regenerated."
    hl = J("deliver", "hold_list.csv")
    if ok and build and os.path.exists(hl):  # the deliverable must show exactly the holds that are left
        n = len(list(csv.DictReader(open(hl, encoding="utf-8-sig"))))
        if n != len(out):
            res["ok"], res["error"] = False, f"deliver/hold_list.csv has {n} rows, expected {len(out)}"
    json.dump(res, open(J("review", "writeback.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return res


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    if "--rollback" in sys.argv:
        print(json.dumps(rollback(sys.argv[1]), indent=1))
        sys.exit(0)
    r = apply(sys.argv[1], on_line=lambda i, s: print(f"  [{i}] {s}"))
    print(json.dumps({k: v for k, v in r.items() if k != "steps"}, ensure_ascii=False, indent=1))
    sys.exit(0 if r["ok"] else 1)
