"""Write HITL review decisions back into a digitization job, then regenerate its deliverables and DEXPI.

  python -X utf8 gcme-pid-digitization/server/apply.py <job_dir> [--rollback]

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
SKILL = os.path.abspath(os.path.join(HERE, "..", "skills", "pid-digitization"))  # bundled skill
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


def _rect(bbox, scale):
    """Display px (600 dpi sheet) -> model px: bbox_px, outline_px, xy_px."""
    x0, y0, x1, y1 = [int(round(v / scale)) for v in bbox]
    return {"bbox_px": [x0, y0, x1, y1], "outline_px": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]], "xy_px": [(x0 + x1) // 2, (y0 + y1) // 2]}


def _refs(x, gone):
    """Does a model entry (an id, or a dict that names objects) point at a deleted object?"""
    if isinstance(x, str):
        return x.split(":")[0] in gone or x in gone
    if isinstance(x, dict):
        return any(isinstance(x.get(k), str) and _refs(x[k], gone) for k in ("id", "item_id", "node_id", "source", "target", "from", "to", "a", "b"))
    return False


def _rechain(m, chains, lines, absorbed, out):
    """Rebuild the edges of every changed line from its node chain [from, *run, to] (OPEN@ ends carry no edge).
    An edge whose node pair survives keeps its id and every field, whichever line it came from (a split or a combine moves edges).
    A new pair copies the edge it replaces; when the replaced edges disagree on size the new edge is HOLD (no guess)."""
    real = lambda n: n and not str(n).startswith("OPEN@")
    snap = [e for e in m["edges"] if e.get("line_id") in chains or e.get("line_id") in absorbed]
    own = {l: [e for e in snap if e.get("line_id") == l] for l in set(e.get("line_id") for e in snap)}
    used, made = set(), {}
    for lid, chain in chains.items():
        num = max([int(e["id"].rsplit("-E", 1)[-1]) for e in snap + m["edges"] if e["id"].startswith(lid + "-E") and e["id"].rsplit("-E", 1)[-1].isdigit()] + [0])
        new = []
        for a, b in [(a, b) for a, b in zip(chain, chain[1:]) if real(a) and real(b) and a != b]:
            e = next((e for e in snap if e["id"] not in used and (e.get("source"), e.get("target")) == (a, b)), None)
            if e is None:
                e0 = next((e for e in snap if e.get("source") == a), None)
                e1 = next((e for e in snap if e.get("target") == b), None)
                rep = [x for x in (e0, e1) if x]
                if e0 and e1 and e0.get("line_id") == e1.get("line_id"):
                    ln = own[e0["line_id"]]
                    i0, i1 = ln.index(e0), ln.index(e1)
                    rep = ln[i0:i1 + 1] if i0 <= i1 else [e0]
                elif e0 and e1:
                    rep = [e0]
                num += 1
                base = rep[0] if rep else {"sheet": lines[lid].get("sheet", ""), "kind": "process", "type": "pipe", "size": lines[lid].get("size", ""), "line_no": lines[lid].get("line_no", ""), "status": "OK", "hold_reason": ""}
                e = {**base, "id": "%s-E%02d" % (lid, num), "source": a, "target": b, "a": a, "b": b, "source_port": "", "target_port": ""}
                if len({x.get("size") for x in rep}) > 1:
                    why = "size unclear after the line was changed (%s)" % " / ".join(str(x.get("size")) for x in rep)
                    e.update(size="HOLD", status="HOLD", hold_reason=why, geom_hold=True)
                    out["holds"].append((e["id"], why))
            else:
                used.add(e["id"])
            e["line_id"] = e["line"] = lid
            new.append(e)
        made[lid] = new
    drop = {e["id"] for e in snap}
    first, edges = {}, []
    for e in m["edges"]:
        if e["id"] not in drop:
            edges.append(e)
        elif e.get("line_id") in made and e["line_id"] not in first:
            first[e["line_id"]] = 1
            edges.extend(made[e["line_id"]])
    for lid, new in made.items():
        if lid not in first:
            edges.extend(new)
    # an absorbed line's edges that were reused already sit in the kept line's list; the rest are gone with it
    m["edges"] = edges
    for lid, new in made.items():
        l, was = lines[lid], own.get(lid, [])
        if isinstance(l.get("edge_sizes"), list) and len(l["edge_sizes"]) == len(was):
            z = {e["id"]: v for e, v in zip(was, l["edge_sizes"])}
        else:
            z = {}
        l["edge_sizes"] = [z.get(e["id"]) or {"size": e.get("size", ""), "status": "HOLD" if e.get("size") == "HOLD" else "INFERRED", "basis": "HITL geometry"} for e in new]
        l["nodes"] = [n for n in chains[lid] if real(n)]


def _lines(m, st, scale, out):
    """Added, redrawn, split, combined and deleted lines (rules 1, 3, 5, 6)."""
    added, deleted, geom = st.get("added") or {}, st.get("deleted") or {}, st.get("geom") or {}
    lines = {l["line_id"]: l for l in m.get("lines", [])}
    for i, a in added.items():
        if a.get("kind") != "line" or i in deleted or i in lines:
            continue
        l = {"line_id": i, "sheet": a["sheet"], "kind": "pipe", "status": "OK", "hold_reason": "", "from": "", "to": "", "run": [], "nodes": [], "ports": {},
             "source": "HITL %s %s" % (a.get("by") or "?", str(a.get("at") or "")[:10])}
        m.setdefault("lines", []).append(l); lines[i] = l; out["lines_added"] = out.get("lines_added", 0) + 1
    into = {i: d["into"] for i, d in deleted.items() if i in lines and d.get("into")}
    chains = {}
    for i, l in lines.items():
        g = {**(added.get(i) or {}), **(geom.get(i) or {})}
        if i in deleted:
            continue
        if g.get("path"):
            l["path_px"] = [[int(round(x / scale)), int(round(y / scale))] for x, y in g["path"]]; l.pop("path_native_px", None)
        if g.get("run") is not None:
            l["from"], l["to"], l["run"] = g.get("from") or "", g.get("to") or "", list(g["run"])
            chains[i] = [l["from"], *l["run"], l["to"]]
    if chains:
        _rechain(m, chains, lines, set(into), out)
        out["lines_changed"] = len(chains)
    gone = {i for i in deleted if i in lines}
    if gone:
        m["edges"] = [e for e in m["edges"] if e.get("line_id") not in gone]
        m["lines"] = [l for l in m["lines"] if l["line_id"] not in gone]
        m["off_page_connectors"] = [dict(x, line_id=into[x["line_id"]]) if x.get("line_id") in into else x for x in m.get("off_page_connectors", [])
                                    if x.get("line_id") not in gone or x.get("line_id") in into]
        out["lines_deleted"] = len(gone)


def apply_geometry(m, st, scale=1):
    """Reviewer geometry events (state.json: added / deleted / geom) -> the model. Mutates m.
    Returns {"holds": [(ref, reason)], "added", "deleted", "moved"}. Event coordinates are 600 dpi sheet px; the model is `scale` times smaller.
    Edges the reviewer did not touch keep their id and every field."""
    added, deleted, geom = st.get("added") or {}, st.get("deleted") or {}, st.get("geom") or {}
    out = {"holds": [], "added": 0, "deleted": 0, "moved": 0}
    nodes = {n["id"]: n for n in m["nodes"]}
    for i, a in added.items():   # an added object that was deleted again never reaches the model
        if i in deleted or a.get("kind") == "line" or i in nodes:
            continue
        n = {"id": i, "sheet": a["sheet"], "kind": a["kind"], "tag": "", "type": "", "attributes": {}, "status": "OK", "hold_reason": "",
             "source": "HITL %s %s" % (a.get("by") or "?", str(a.get("at") or "")[:10])}
        bb = (geom.get(i) or a).get("bbox")
        if bb:
            n.update(_rect(bb, scale))
            if a["kind"] == "junction":
                n["attributes"]["point_px"] = n["xy_px"]
        m["nodes"].append(n); nodes[i] = n; out["added"] += 1
    for i, g in geom.items():
        if i in nodes and i not in added and i not in deleted and g.get("bbox"):
            nodes[i].update(_rect(g["bbox"], scale)); out["moved"] += 1
    _lines(m, st, scale, out)
    gone = {i for i in deleted if i in nodes}
    if not gone:
        return out
    at = {i: nodes[i].get("xy_px") or [0, 0] for i in gone}
    m["nodes"] = [n for n in m["nodes"] if n["id"] not in gone]
    E = m.get("edges", [])
    lines = {l["line_id"]: l for l in m.get("lines", [])}
    drop = set()
    for x in sorted(gone):   # a pipe through it is joined across the gap; a pipe that ended there just ends earlier
        for e1 in [e for e in E if e.get("target") == x and e.get("kind") != "signal" and e["id"] not in drop]:
            e2 = next((e for e in E if e.get("source") == x and e.get("line_id") == e1.get("line_id") and e["id"] not in drop), None)
            drop.add((e2 or e1)["id"])
            if e2 is None:
                continue
            e1["target"] = e2["target"]
            for k in ("target_port", "b"):
                if k in e2:
                    e1[k] = e2[k]
            if e1.get("size") != e2.get("size"):   # the deleted item may be where the size changed: HOLD, no guess
                why = "size unclear after deleting %s (%s -> %s)" % (x, e1.get("size"), e2.get("size"))
                e1.update(size="HOLD", status="HOLD", hold_reason=why, geom_hold=True)
                out["holds"].append((e1["id"], why))
    for l in lines.values():
        mine = [e for e in E if e.get("line_id") == l["line_id"]]
        if isinstance(l.get("edge_sizes"), list) and len(l["edge_sizes"]) == len(mine):
            l["edge_sizes"] = [{"size": "HOLD", "status": "HOLD"} if e.get("size") == "HOLD" and e.get("hold_reason", "").startswith("size unclear") else z
                               for e, z in zip(mine, l["edge_sizes"]) if e["id"] not in drop]
    m["edges"] = [e for e in E if e["id"] not in drop and e.get("source") not in gone and e.get("target") not in gone]
    for l in lines.values():
        for k in ("from", "to"):
            if l.get(k) in gone:
                l[k] = "OPEN@%d,%d" % tuple(at[l[k]])
        for k in ("run", "nodes"):
            if isinstance(l.get(k), list):
                l[k] = [x for x in l[k] if not _refs(x, gone)]
        if isinstance(l.get("ports"), dict):
            l["ports"] = {k: v for k, v in l["ports"].items() if not _refs(k, gone)}
    for k in ("off_page_connectors", "spec_breaks", "signal_annotations", "isolated_nodes"):
        if isinstance(m.get(k), list):
            m[k] = [x for x in m[k] if not _refs(x, gone)]
    for n in m["nodes"]:
        for k in ("nozzles", "ports"):
            if isinstance(n.get(k), list):
                n[k] = [x for x in n[k] if not _refs(x, gone)]
    out["deleted"] = len(gone)
    return out


def _coord_scale(job):
    """The factor the review used to put model px on the 600 dpi sheet (jobs.py decides it once, from job.json and the geometry)."""
    try:
        import jobs
        return int(jobs.job_data(job, os.path.basename(job))["job"].get("coord_scale") or 1)
    except Exception:
        return 1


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

    # ---- reviewer geometry (added / moved / deleted symbols), then the holds it leaves behind
    scale = _coord_scale(job)
    geo = apply_geometry(m, st, scale)
    st = {**st, "newHolds": list(st.get("newHolds", [])) + [
        {"id": "G%03d" % i, "ref": ref, "reason": why, "category": "size after delete", "source": "HITL geometry"} for i, (ref, why) in enumerate(geo["holds"], 1)]}
    deleted = set(st.get("deleted") or {})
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
    unknown = set(edits) - deleted
    for n in m.get("nodes", []):
        unknown.discard(n["id"])
        for c, v in edits.get(n["id"], {}).items():
            if c in DERIVED or c == "line_no":  # line_no of an item comes from its line
                continue
            if c in ("tag", "type", "kind"):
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
                if ec in e and lc in l and not (ec == "size" and e.get("geom_hold")):
                    e[ec] = l[lc]
    for e in m.get("edges", []):
        unknown.discard(e.get("id"))
        for c, v in edits.get(e.get("id"), {}).items():
            if c not in DERIVED and c in e:
                e[c] = v
        settle(e, e.get("id"))
    now = datetime.datetime.now().isoformat(timespec="seconds")
    m["hitl_review"] = {"applied_at": now, "reviewer": st.get("reviewer", ""), "holds_before": len(rows), "holds_after": len(out),
                        "decisions": dec, "edits": edits, "new_holds": st.get("newHolds", []),
                        "added": st.get("added") or {}, "deleted": st.get("deleted") or {}, "geom": st.get("geom") or {}, "coord_scale": scale}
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
        cols_e = list(er[0].keys()) if er else ["id", "source", "target", "line_id", "line_no", "size", "status", "hold_reason"]
        if any(geo.get(k) for k in ("deleted", "added", "lines_changed", "lines_deleted", "lines_added")):   # topology changed: the file follows the model, baseline column order
            er = [{c: ("" if e.get(c) is None else e.get(c)) for c in cols_e} for e in m["edges"]]
        else:
            for r in er:
                for c in ("line_no", "status", "hold_reason"):
                    if c in r and r.get("id") in E and c in E[r["id"]]:
                        r[c] = E[r["id"]][c]
        with open(J("model", "edges.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, cols_e)
            w.writeheader()
            w.writerows(er)

    # ---- regenerate DEXPI + deliverables with the job's own scripts
    py, steps = [sys.executable, "-X", "utf8"], []
    if multi:
        se = next((p for p in (J("dexpi", "tools", "sheet_export.py"), os.path.join(SKILL, "dexpi", "tools", "sheet_export.py")) if os.path.exists(p)), None)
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
