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
import csv, datetime, glob, hashlib, json, os, re, shutil, subprocess, sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from jobs import packed_runs  # noqa: E402
SKILL = os.path.abspath(os.path.join(HERE, "..", "skills", "pid-digitization"))  # bundled skill
DERIVED = {"id", "line_id", "nozzles", "bbox_px", "outline_px", "source_crop", "status", "hold_reason", "source", "target", "from_id", "to_id", "run", "path_native_px"}
TREES = ("deliver", "model", "dexpi")


def _files(job, sub, png=False):
    """Files of one tree; PNGs only with png=True (deliver/ overlays: build_pipes.py redraws them)."""
    for p in glob.glob(os.path.join(glob.escape(job), sub, "**", "*"), recursive=True):
        rel = os.path.relpath(p, job)
        if os.path.isfile(p) and (png or not p.lower().endswith(".png")) and os.sep + "tools" + os.sep not in os.sep + rel and "__pycache__" not in rel:
            yield rel


def _copy(src, dst, subs, png=lambda sub: sub == "deliver", files=()):
    """Copy the trees `subs` (and top-level `files`) of src into dst (a new folder, built in .tmp, then renamed)."""
    tmp = dst + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    for f in files:
        if os.path.exists(os.path.join(src, f)):
            shutil.copy2(os.path.join(src, f), os.path.join(tmp, f))
    for sub in subs:
        for rel in _files(src, sub, png(sub)):
            os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
            shutil.copy2(os.path.join(src, rel), os.path.join(tmp, rel))
    os.rename(tmp, dst)


def _restore(job, src, subs):
    """Put the trees `subs` of job back to their copy in src. Non-PNG files that src lacks are removed; a PNG is only
    ever overwritten, never removed (an older baseline holds no PNGs, and the job's overlays must survive it)."""
    n = 0
    for sub in subs:
        keep = set(_files(src, sub, True))
        for rel in _files(job, sub):
            if rel not in keep:
                os.remove(os.path.join(job, rel))
        for rel in keep:
            os.makedirs(os.path.dirname(os.path.join(job, rel)), exist_ok=True)
            shutil.copy2(os.path.join(src, rel), os.path.join(job, rel))
            n += 1
    return n


def baseline(job):
    """Freeze the pre-review results once (deliver/ with its PNG overlays, model/, dexpi/ without tools)."""
    base = os.path.join(job, "review", "baseline")
    if not os.path.isdir(base):
        _copy(job, base, TREES)
    return base


def rollback(job):
    job = os.path.abspath(job)
    if packed_runs(job):
        return rollback_packed(job)
    base = os.path.join(job, "review", "baseline")
    if not os.path.isdir(base):
        raise RuntimeError("Nothing to roll back: this job has not been written back yet.")
    n = _restore(job, base, TREES)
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


def settle_sizes(m, closed):
    """Closed 'size A->B' line holds (accept / infer): the reviewer confirmed that stretch, so its edge gets
    size_status OK, and so does its edge_sizes entry on the line. The size value itself is not touched
    (an infer brings its value as an ordinary edit). Mutates m; returns the number of edges set OK."""
    n = 0
    for r in closed:
        what = str(r.get("what") or "")
        if r.get("category") != "line" or not what.startswith("size ") or "->" not in what:
            continue
        a, b = (x.strip() for x in what[5:].split("->", 1))
        mine = [e for e in m.get("edges", []) if e.get("line_id") == r["ref"]]
        line = next((l for l in m.get("lines", []) if l.get("line_id") == r["ref"]), {})
        zs = line.get("edge_sizes") if isinstance(line.get("edge_sizes"), list) and len(line["edge_sizes"]) == len(mine) else None
        for i, e in enumerate(mine):
            if {e.get("source"), e.get("target")} == {a, b} and e.get("size_status") == "HOLD":
                e["size_status"] = "OK"
                n += 1
                if zs and isinstance(zs[i], dict):
                    zs[i]["status"] = "OK"
    return n


def _coord_scale(job):
    """The factor the review used to put model px on the 600 dpi sheet (jobs.py decides it once, from job.json and the geometry)."""
    try:
        import jobs
        return int(jobs.job_data(job, os.path.basename(job))["job"].get("coord_scale") or 1)
    except Exception:
        return 1


NO_DEXPI = "DEXPI export failed; the original run had no DEXPI XML either (none in the baseline), so deliverables were regenerated without it"


def _pipeline_steps(job, base, py, steps):
    """A run made by run_pipeline.py has no job-local exporter or build script: it was built by the skill's
    dexpi/tools/pipes_export.py and scripts/build_pipes.py (run_pipeline.py step 7). Never clean_and_finalize.py:
    it re-runs merge_pipes.py, which rebuilds model/model.json from symbols/ and lines/ and so drops the review."""
    J = lambda *p: os.path.join(job, *p)
    fr = json.load(open(J("model", "freeze.json"), encoding="utf-8"))
    jb = json.load(open(J("job.json"), encoding="utf-8")) if os.path.exists(J("job.json")) else {}
    xml = "dexpi/%s.xml" % ((jb.get("title_block") or {}).get("drawing_no") or jb.get("drawing_no") or fr["job"])   # the name both scripts use
    se, build = os.path.join(SKILL, "dexpi", "tools", "pipes_export.py"), os.path.join(SKILL, "scripts", "build_pipes.py")

    def xsd():
        if not os.path.exists(J(xml)):
            return "no DEXPI XML: nothing to validate"
        r = subprocess.run(py + [os.path.join(SKILL, "dexpi", "tools", "validate.py"), os.path.join(SKILL, "dexpi", "schema", "DEXPI_XML_Schema.xsd"), J(xml)],
                           cwd=job, capture_output=True, text=True, encoding="utf-8", errors="replace")
        with open(J("dexpi", "export_report.md"), "w", encoding="utf-8") as f:   # apply() and jobs.qa() read valid= here
            f.write("# DEXPI XSD validation (HITL write-back)\n\n" + "".join("- `%s`\n" % l for l in r.stdout.splitlines()))
        if r.returncode:
            raise RuntimeError(r.stdout[-1500:] + r.stderr[-1500:])
        return r.stdout

    def refreeze():   # build_pipes.py refuses changed frozen files; the reviewed model is the new frozen one
        paths = list(fr["md5"]) + ([xml] if os.path.exists(J(xml)) and xml not in fr["md5"] else [])
        fr["md5"] = {p: hashlib.md5(open(J(p), "rb").read()).hexdigest() if os.path.exists(J(p)) else fr["md5"][p] for p in paths}
        with open(J("model", "freeze.json"), "w", encoding="utf-8") as f:
            f.write(json.dumps(fr, indent=2) + "\n")
        return "model/freeze.json: %d md5s" % len(fr["md5"])

    def connmodel():   # the name pack_hitl.py and the review app read (as clean_and_finalize.py does after build_pipes.py)
        src = J("deliver", "%s_connectivity_model.json" % fr["job"])
        if os.path.exists(src):
            shutil.copy2(src, J("deliver", "connectivity_model.json"))
            os.remove(src)
        return "deliver/connectivity_model.json"

    steps += [("DEXPI export (pipes_export.py)", py + [se, "--job", job], not os.path.exists(os.path.join(base, xml))),
              ("DEXPI XSD validation", xsd), ("Re-freeze model/freeze.json", refreeze),
              ("Deliverables (build_pipes.py)", py + [build]), ("deliver/connectivity_model.json", connmodel)]
    return se, build, True


def apply(job, on_step=None, on_line=None, st=None):
    """on_step(index, title, status) and on_line(index, text) report progress (both optional).
    st: the review state to apply (default: <job>/review/state.json); a packed job passes each run its share."""
    on_step = on_step or (lambda *a: None)
    on_line = on_line or (lambda *a: None)
    job = os.path.abspath(job)
    J = lambda *p: os.path.join(job, *p)
    name = os.path.basename(job)
    if not os.path.exists(J("model", "model.json")) and packed_runs(job):
        return apply_packed(job, on_step, on_line)
    if not os.path.exists(J("model", "model.json")):
        raise RuntimeError("model/model.json not found: this folder holds delivered results only. Write-back needs the full job folder (model/, dexpi/tools/).")
    base = baseline(job)
    B = lambda *p: os.path.join(base, *p)
    if st is None:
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
    out, left, forced, touched, closed = [], defaultdict(list), set(), set(), []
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
            closed.append(r)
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
    sizes_ok = settle_sizes(m, closed)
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
    py, steps, pipeline = [sys.executable, "-X", "utf8"], [], False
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
        if not se and not build and os.path.exists(J("model", "freeze.json")):   # a run_pipeline.py run: the skill's own scripts
            se, build, pipeline = _pipeline_steps(job, base, py, steps)
    if build and not pipeline:
        steps.append(("Deliverables (%s)" % os.path.relpath(build, job).replace(os.sep, "/"), py + [build]))
    log, ok, dexpi_failed = [], True, False
    for i, (title, cmd, *soft) in enumerate(steps):
        if not ok:
            log.append({"step": title, "rc": None, "out": "skipped (earlier step failed)"})
            on_step(i, title, "skipped")
            continue
        on_step(i, title, "running")
        if callable(cmd):
            try:
                rc, tail = 0, cmd() or ""
            except Exception as e:
                rc, tail = 1, "%s: %s" % (type(e).__name__, e)
            on_line(i, tail)
        else:
            rc, tail = _run(cmd, job, lambda line, i=i: on_line(i, line))
        log.append({"step": title, "rc": rc, "out": tail})
        if rc and soft and soft[0]:   # the exporter failed on the original run too: deliverables still follow the review
            dexpi_failed = (tail.strip().splitlines() or ["?"])[-1][:300]
            on_step(i, title, "failed (as in the original run)")
            continue
        ok = rc == 0
        on_step(i, title, "ok" if ok else "failed")
    reps = glob.glob(J("dexpi", "export_report*.md"))
    valid = bool(reps) and all("valid=True" in open(p, encoding="utf-8", errors="replace").read() for p in reps)
    res = {
        "ok": ok and bool(se), "mode": "multi" if multi else "single", "applied_at": now, "reviewer": st.get("reviewer", ""),
        "holds_before": len(rows), "holds_closed": len(todo) - len(out), "holds_remaining": len(out), "edited_objects": len(edits),
        "edits_not_in_model": sorted(unknown), "sizes_confirmed": sizes_ok, "steps": log,
        "dexpi": "no DEXPI exporter found: DEXPI XML was NOT regenerated" if not se else "%s. Exporter error: %s" % (NO_DEXPI, dexpi_failed) if dexpi_failed else ("XSD valid" if valid else "check dexpi/export_report*.md: 'valid=True' not found"),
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


# ---------- packed multi-sheet jobs (pack_hitl.py): the review is written back to each source run, then re-packed
PACK = os.path.join(SKILL, "scripts", "multisheet", "pack_hitl.py")
PACKED_FILES = ("job.json", "links.json", "links.csv", "multisheet_viewer.html")   # what pack_hitl.py rewrites besides deliver/ and pages/
SECTIONS = ("holds", "edits", "newHolds", "added", "deleted", "geom")


def split_state(st, rows, sheets, run_sheet, links=()):
    """Packed review state -> {sheet: the state of that sheet's source run}, ids without their "<sheet>." prefix. Pure.
    rows: the packed hold list (each row has "sheet"; pack_hitl.py concatenates the runs' lists in sheet order), so packed
    hold H<i> is the n-th row of its sheet = H<n> of the run. run_sheet: packed sheet -> the run's own sheet id.
    Returns (states, problems); any problem means nothing may be written."""
    sheets, bad = list(sheets), []
    out = {k: {sec: ({} if sec not in ("newHolds",) else []) for sec in SECTIONS} for k in sheets}
    for k in sheets:
        out[k]["reviewer"] = st.get("reviewer", "")
    of = lambda i: i.split(".", 1)[0] if isinstance(i, str) and i.split(".", 1)[0] in sheets else None   # exact: 21-0003 is not 21-0003A
    added = st.get("added") or {}
    flags = {h["id"]: h for h in st.get("newHolds") or []}
    flag_sheet = lambda h: of(h.get("ref")) or (h.get("sheet") if h.get("sheet") in sheets else None)
    home = lambda i: of(i) or ((added.get(i) or {}).get("sheet") if (added.get(i) or {}).get("sheet") in sheets else None)
    linked = {x for pair in links for x in pair}

    def local(v, k, where):   # strip this sheet's prefix everywhere; an id of another sheet means the change spans sheets
        if isinstance(v, str):
            o = of(v)
            if o and o != k:
                bad.append("%s joins sheets %s and %s: changes across sheets are not written back" % (where, k, o))
            return v[len(k) + 1:] if o == k else v
        if isinstance(v, list):
            return [local(x, k, where) for x in v]
        if isinstance(v, dict):
            return {a: local(b, k, where) for a, b in v.items()}
        return v

    pos, n = {}, {}
    for i, r in enumerate(rows, 1):
        k = str(r.get("sheet"))
        n[k] = n.get(k, 0) + 1
        pos["H%03d" % i] = (k, "H%03d" % n[k])
    for h, d in (st.get("holds") or {}).items():
        if h in pos:
            out[pos[h][0]]["holds"][pos[h][1]] = d
        elif h in flags and flag_sheet(flags[h]):
            out[flag_sheet(flags[h])]["holds"][h] = d
        else:
            bad.append("decision on %s: no such hold in the packed hold list" % h)
    for h in flags.values():
        k = flag_sheet(h)
        if not k:
            bad.append("flag %s: cannot tell its sheet" % h["id"])
            continue
        out[k]["newHolds"].append({**h, "ref": local(h.get("ref", ""), k, "flag " + h["id"]), "sheet": run_sheet[k]})
    for i, a in added.items():
        k = a.get("sheet")
        if k not in sheets:
            bad.append("added %s: unknown sheet %r" % (i, k))
            continue
        out[k]["added"][i] = {**local(a, k, "added " + i), "sheet": run_sheet[k]}
    for sec in ("edits", "geom", "deleted"):
        for i, v in (st.get(sec) or {}).items():
            k = home(i)
            if not k:
                bad.append("%s %s: cannot tell its sheet" % (sec, i))
            elif i in linked:
                bad.append("%s %s: this off-page connector is linked to another sheet (job.json offpage_links) and stays read-only; reset the change" % (sec, i))
            else:
                out[k][sec][local(i, k, i)] = v if sec == "edits" else local(v, k, "%s %s" % (sec, i))
    return out, bad


def _rows(p):
    return list(csv.DictReader(open(p, encoding="utf-8-sig"))) if os.path.exists(p) else []


def apply_packed(job, on_step, on_line):
    """All or nothing: every run that has review changes (or an earlier write-back) is snapshotted, written back with
    the single-run apply(), and on any failure every run is put back from its snapshot. Then pack_hitl.py rebuilds
    deliver/ and pages/ from the runs. Hold numbers stay those of review/baseline/deliver (copied before the first run)."""
    J = lambda *p: os.path.join(job, *p)
    runs, meta = packed_runs(job), json.load(open(J("job.json"), encoding="utf-8"))
    for k, r in runs:
        if not os.path.exists(os.path.join(r, "model", "model.json")):
            raise RuntimeError("Sheet %s: %s has no model/model.json; write-back needs the full run folder." % (k, r))
        if os.path.exists(os.path.join(r, "review", "events.jsonl")):
            raise RuntimeError("Sheet %s: %s is being reviewed on its own (review/events.jsonl); write back one or the other." % (k, r))
    base = J("review", "baseline")
    rows = _rows(os.path.join(base if os.path.isdir(base) else job, "deliver", "hold_list.csv"))   # pre-review list: the hold numbers
    st = json.load(open(J("review", "state.json"), encoding="utf-8"))
    run_sheet = {k: str(json.load(open(os.path.join(r, "model", "model.json"), encoding="utf-8"))["sheets"][0]) for k, r in runs}
    subs, bad = split_state(st, rows, [k for k, _ in runs], run_sheet, meta.get("offpage_links") or [])
    ref = lambda r: r.get("ref") or r.get("id", "")
    for k, r in runs:   # packed rows of sheet k must be the run's pre-review rows, in order
        src = os.path.join(r, "review", "baseline", "deliver")
        theirs = [ref(x) for x in _rows(os.path.join(src if os.path.isdir(src) else os.path.join(r, "deliver"), "hold_list.csv"))]
        mine = [ref(x)[len(k) + 1:] if ref(x).startswith(k + ".") else ref(x) for x in rows if str(x.get("sheet")) == k]
        if mine != theirs:
            bad.append("Sheet %s: the packed hold list (%d rows) does not match %s (%d rows): the run changed after packing; re-pack (pack_hitl.py) and review again"
                       % (k, len(mine), r, len(theirs)))
    if bad:
        raise RuntimeError("Write-back refused, nothing was written:\n- " + "\n- ".join(bad))
    if not os.path.isdir(base):
        _copy(job, base, ("deliver",), files=PACKED_FILES)

    todo = [(k, r) for k, r in runs if any(subs[k][sec] for sec in SECTIONS) or os.path.isdir(os.path.join(r, "review", "baseline"))]
    snap = J("review", "attempt")
    shutil.rmtree(snap, ignore_errors=True)
    os.makedirs(snap)
    had = {}
    for k, r in todo:   # the state before this attempt (an earlier write-back included), not the baseline
        _copy(r, os.path.join(snap, k), TREES)
        wb = os.path.join(r, "review", "writeback.json")
        had[k] = (os.path.isdir(os.path.join(r, "review")), os.path.isdir(os.path.join(r, "review", "baseline")), os.path.exists(wb))
        if had[k][2]:
            shutil.copy2(wb, os.path.join(snap, k, "writeback.json"))

    def undo(done):
        for k, r in done:
            _restore(r, os.path.join(snap, k), TREES)
            wb = os.path.join(r, "review", "writeback.json")
            if had[k][2]:
                shutil.copy2(os.path.join(snap, k, "writeback.json"), wb)
            elif os.path.exists(wb):
                os.remove(wb)
            if not had[k][1]:
                shutil.rmtree(os.path.join(r, "review", "baseline"), ignore_errors=True)
            if not had[k][0] and not os.listdir(os.path.join(r, "review")):
                os.rmdir(os.path.join(r, "review"))

    results, done, failed, steps = {}, [], None, []
    for i, (k, r) in enumerate(todo):
        title = "Sheet %s: write-back (%s)" % (k, os.path.basename(r))
        on_step(i, title, "running")
        done.append((k, r))
        try:
            res = apply(r, on_line=lambda j, s, i=i: on_line(i, s), st=subs[k])
        except Exception as e:
            res = {"ok": False, "error": "%s: %s" % (type(e).__name__, e), "steps": []}
        results[k] = res
        steps += [{**x, "step": "%s: %s" % (k, x["step"])} for x in res.get("steps", [])]
        on_step(i, title, "ok" if res["ok"] else "failed")
        if not res["ok"]:
            failed = k
            break
    for i, (k, r) in enumerate(todo[len(done):], len(done)):
        on_step(i, "Sheet %s: write-back (%s)" % (k, os.path.basename(r)), "skipped")
    pk = len(todo)
    if not failed:
        on_step(pk, "Re-pack the sheets (pack_hitl.py)", "running")
        rc, tail = _run([sys.executable, "-X", "utf8", PACK, job], job, lambda s: on_line(pk, s))
        steps.append({"step": "re-pack (pack_hitl.py)", "rc": rc, "out": tail})
        on_step(pk, "Re-pack the sheets (pack_hitl.py)", "ok" if rc == 0 else "failed")
        failed = "re-pack" if rc else None
    if failed:
        undo(done)
        if failed == "re-pack":   # pack_hitl.py may have stopped half way: rebuild deliver/ and pages/ from the restored runs
            _run([sys.executable, "-X", "utf8", PACK, job], job, lambda s: on_line(pk, s))
    shutil.rmtree(snap, ignore_errors=True)

    now = datetime.datetime.now().isoformat(timespec="seconds")
    left = sum(len(_rows(os.path.join(r, "deliver", "hold_list.csv"))) for _, r in runs)
    dx = {k: v.get("dexpi", "") for k, v in results.items()}
    res = {"ok": not failed, "mode": "packed", "applied_at": now, "reviewer": st.get("reviewer", ""),
           "holds_before": len(rows), "holds_closed": sum(v.get("holds_closed", 0) for v in results.values()), "holds_remaining": left,
           "edited_objects": len(st.get("edits") or {}), "edits_not_in_model": sorted("%s.%s" % (k, x) for k, v in results.items() for x in v.get("edits_not_in_model", [])),
           "runs": {k: {x: v.get(x) for x in ("ok", "mode", "holds_before", "holds_closed", "holds_remaining", "dexpi", "error", "warning")} for k, v in results.items()},
           "untouched": [k for k, _ in runs if k not in dict(todo)], "steps": steps, "baseline": os.path.relpath(base, job),
           "dexpi": "XSD valid" if dx and all(v == "XSD valid" for v in dx.values()) else "; ".join("%s: %s" % kv for kv in dx.items()) or "no sheet written"}
    if failed:
        why = "the re-pack failed" if failed == "re-pack" else "sheet %s failed: %s" % (failed, results[failed].get("error") or next(
            (x["step"] for x in reversed(results[failed].get("steps", [])) if x["rc"] not in (0, None)), "see its steps"))
        res["error"] = "%s. Every sheet written in this attempt (%s) was put back as it was before." % (why, ", ".join(k for k, _ in done))
        res["failed"] = failed
    else:
        n = len(_rows(J("deliver", "hold_list.csv")))
        if n != left:
            res["ok"], res["error"] = False, "re-packed deliver/hold_list.csv has %d rows, the runs have %d" % (n, left)
    json.dump(res, open(J("review", "writeback.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return res


def rollback_packed(job):
    """Every run back to its baseline (its review/ folder, made by the packed write-back, goes), then the packed
    deliver/ and top-level files back to review/baseline. pages/ is rebuilt by pack_hitl.py from run pages, which
    write-back never changes."""
    J = lambda *p: os.path.join(job, *p)
    base = J("review", "baseline")
    if not os.path.isdir(base):
        raise RuntimeError("Nothing to roll back: this job has not been written back yet.")
    out = {}
    for k, r in packed_runs(job):
        rv = os.path.join(r, "review")
        if os.path.isdir(os.path.join(rv, "baseline")):
            out[k] = rollback(r)["restored"]
            if set(os.listdir(rv)) <= {"baseline", "writeback.json", "writeback.json.rolledback"}:
                shutil.rmtree(rv)
    n = _restore(job, base, ("deliver",))
    for f in PACKED_FILES:
        if os.path.exists(os.path.join(base, f)):
            shutil.copy2(os.path.join(base, f), J(f))
    wb = J("review", "writeback.json")
    if os.path.exists(wb):
        os.replace(wb, wb + ".rolledback")
    return {"ok": True, "restored": n + sum(out.values()), "runs": out, "at": datetime.datetime.now().isoformat(timespec="seconds")}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    if "--rollback" in sys.argv:
        print(json.dumps(rollback(sys.argv[1]), indent=1))
        sys.exit(0)
    r = apply(sys.argv[1], on_line=lambda i, s: print(f"  [{i}] {s}"))
    print(json.dumps({k: v for k, v in r.items() if k != "steps"}, ensure_ascii=False, indent=1))
    sys.exit(0 if r["ok"] else 1)
