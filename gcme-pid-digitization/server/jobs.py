"""Job discovery and the read side: turn a digitization job's results into the payload the web app needs.

A job is a folder holding *connectivity_model.json, either in deliver/ (full digitization job) or directly
(flat folder of delivered results). Coordinates stay in sheet px at 600 dpi.
"""
import csv, datetime, filecmp, glob, hashlib, json, os, re, secrets, shutil, struct, threading

HERE = os.path.dirname(os.path.abspath(__file__))
APPDIR = os.path.dirname(HERE)
RECENT = os.path.join(os.environ.get("HITL_DATA") or APPDIR, "recent.json")  # job folders opened with "Load folder…" (outside the jobs roots)
UPLOADS = os.path.join(os.environ.get("HITL_DATA") or APPDIR, "uploads")  # staging for folders uploaded from the browser
HIDDEN = os.path.join(os.environ.get("HITL_DATA") or APPDIR, "hidden.json")  # job folders under a jobs root removed from the list (files untouched)
ROOTS = []  # set by app.py from config

load = lambda p: json.load(open(p, encoding="utf-8"))
nums = lambda v: [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", v if isinstance(v, str) else json.dumps(v))]
pairs = lambda v: [[int(a), int(b)] for a, b in zip(*[iter(nums(v))] * 2)]
rd = lambda p: list(csv.DictReader(open(p, encoding="utf-8-sig")))
png_size = lambda p: struct.unpack(">II", open(p, "rb").read(24)[16:24])  # PNG IHDR
_lock = threading.Lock()


def deliver_dir(job):
    d = os.path.join(job, "deliver")
    return d if os.path.isdir(d) else job


def is_job(d):
    return os.path.isdir(d) and bool(glob.glob(os.path.join(glob.escape(deliver_dir(d)), "*connectivity_model.json")))


def recent():
    try:
        return load(RECENT)
    except (OSError, ValueError):
        return []


def hidden():
    try:
        return load(HIDDEN)
    except (OSError, ValueError):
        return []


def jobs():
    """name -> folder: every job folder under the jobs roots, plus folders loaded by path."""
    out, hide = {}, set(hidden())
    for root in ROOTS:
        for d in sorted(os.listdir(root)) if os.path.isdir(root) else []:
            p = os.path.join(root, d)
            if p not in hide and is_job(p) and p not in out.values():
                out[d if d not in out else "%s (%s)" % (d, os.path.basename(root))] = p
    for p in recent():
        if is_job(p) and p not in out.values():
            n = os.path.basename(p)
            out[n if n not in out else "%s (%s)" % (n, os.path.basename(os.path.dirname(p)))] = p
    return out


def pending():
    """name -> folder: folders made by "New digitization" (ai/ marker) that have no results yet."""
    out = {}
    for root in ROOTS:
        for d in sorted(os.listdir(root)) if os.path.isdir(root) else []:
            p = os.path.join(root, d)
            if os.path.isdir(os.path.join(p, "ai")) and os.path.isdir(os.path.join(p, "input")) and not is_job(p) and p not in hidden():
                out[d] = p
    return out


def job_dir(name):
    js = jobs()
    return js[name] if name in js else pending()[name]  # KeyError -> 404


DRAWING = (".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff")


def new_job(name):
    """Create an empty job folder for an AI digitization in the first jobs root; returns its (possibly numbered) name."""
    name = re.sub(r"[^\w .()\-]+", "_", str(name or "")).strip(" .")[:80]
    if not name or not ROOTS:
        raise ValueError("Give the job a name.")
    with _lock:
        os.makedirs(ROOTS[0], exist_ok=True)
        n, i = name, 2
        while os.path.exists(os.path.join(ROOTS[0], n)):
            n, i = f"{name} ({i})", i + 1
        for sub in ("input", "ai"):
            os.makedirs(os.path.join(ROOTS[0], n, sub))
    return n


def new_file(name, filename):
    """Where one uploaded drawing goes: input/<basename> of a job that has no results yet."""
    job = pending()[name]
    fn = re.sub(r"[^\w .()&\-]+", "_", os.path.basename(str(filename).replace("\\", "/"))).strip(" .")
    if not fn.lower().endswith(DRAWING):
        raise ValueError("Only PDF, PNG, JPG and TIFF drawings can be uploaded.")
    return os.path.join(job, "input", fn)


def open_path(path):
    """Register a job folder (or a folder of job folders) given by path; returns the job names it added."""
    path = os.path.abspath(path.strip().strip('"'))
    found = [path] if is_job(path) else [os.path.join(path, d) for d in sorted(os.listdir(path)) if is_job(os.path.join(path, d))] if os.path.isdir(path) else []
    if not found:
        raise ValueError(f"No digitization results in {path}: expected *connectivity_model.json and *_list.csv in the folder or its deliver/ subfolder")
    with _lock:
        hide = hidden()
        if any(p in hide for p in found):  # loading a removed folder by path brings it back
            json.dump([x for x in hide if x not in found], open(HIDDEN, "w", encoding="utf-8"), indent=1)
        known = recent()
        json.dump(known + [p for p in found if p not in known and p not in jobs().values()], open(RECENT, "w", encoding="utf-8"), indent=1)
    return [n for n, p in jobs().items() if p in found]


def forget(name):
    """Remove a job from the list. Never deletes files: a loaded folder leaves recent.json, a jobs-root folder goes to hidden.json."""
    p = job_dir(name)
    with _lock:
        known = recent()
        if p in known:
            json.dump([x for x in known if x != p], open(RECENT, "w", encoding="utf-8"), indent=1)
        else:
            json.dump(hidden() + [p], open(HIDDEN, "w", encoding="utf-8"), indent=1)


def upload_begin():
    """Start a browser upload of one or more job folders; files land in a staging folder until upload_done()."""
    if not ROOTS:
        raise ValueError("No jobs root in config.json: uploaded folders have nowhere to go.")
    uid = secrets.token_hex(8)
    os.makedirs(os.path.join(UPLOADS, uid))
    return uid


def _staging(uid):
    base = os.path.join(UPLOADS, uid)
    if not re.fullmatch(r"[0-9a-f]{16}", uid) or not os.path.isdir(base):
        raise KeyError(uid)
    return os.path.realpath(base)


def upload_path(uid, rel):
    """Where one uploaded file goes; rel is '<folder>/<sub>/<file>' as the browser gives it. Refuses anything outside staging."""
    base = _staging(uid)
    full = os.path.realpath(os.path.join(base, rel.replace("\\", "/").lstrip("/")))
    if not full.startswith(base + os.sep) or os.path.dirname(full) == base:
        raise ValueError(f"Bad upload path: {rel}")
    os.makedirs(os.path.dirname(full), exist_ok=True)
    return full


def upload_done(uid, cancel=False):
    """Move each uploaded job folder into the first jobs root (renamed 'name (2)' if taken); returns the new job names."""
    base, added = _staging(uid), []
    try:
        if not cancel:
            with _lock:
                os.makedirs(ROOTS[0], exist_ok=True)
                for d in sorted(os.listdir(base)):
                    if not is_job(os.path.join(base, d)):
                        continue
                    dst, i = os.path.join(ROOTS[0], d), 2
                    while os.path.exists(dst):
                        dst, i = os.path.join(ROOTS[0], f"{d} ({i})"), i + 1
                    shutil.move(os.path.join(base, d), dst)
                    added.append(dst)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    if not cancel and not added:
        raise ValueError("No digitization results in the uploaded folder: expected *connectivity_model.json and *_list.csv in the folder or its deliver/ subfolder")
    return [n for n, p in jobs().items() if p in added]


def packed_runs(job):
    """[(sheet, run folder)] of a multi-sheet job packed by pack_hitl.py (job.json "sheets" + "runs", no model/); [] otherwise."""
    p = os.path.join(job, "job.json")
    if os.path.exists(os.path.join(job, "model", "model.json")) or not os.path.exists(p):
        return []
    m = load(p)
    runs, sheets = m.get("runs") or [], m.get("sheets") or []
    return [(str(k), r) for k, r in zip(sheets, runs)] if runs and len(runs) == len(sheets) else []


def writable(job):
    """Write-back can run: a full job, or a packed job whose every source run is a full job."""
    pr = packed_runs(job)
    return os.path.exists(os.path.join(job, "model", "model.json")) or (bool(pr) and all(os.path.exists(os.path.join(r, "model", "model.json")) for _, r in pr))


def source_dir(job):
    """Pre-review results: the baseline after a write-back, else the delivered results."""
    b = os.path.join(job, "review", "baseline", "deliver")
    return b if os.path.isdir(b) else deliver_dir(job)


def _tiles(job, folder, scale):
    out = {}
    for p in sorted(glob.glob(os.path.join(job, "pages", folder, "*.png"))):
        m = re.match(r"(.+)_r\d+c\d+_(\d+)_(\d+)\.png$", os.path.basename(p))
        if m:
            w, h = png_size(p)
            out.setdefault(m[1], []).append({"src": f"pages/{folder}/" + os.path.basename(p), "x": int(m[2]), "y": int(m[3]), "w": w * scale, "h": h * scale})
    return out


_cache = {}


def job_data(job, name):
    """Everything the app needs. Cached until any source file changes."""
    src = source_dir(job)
    pages = tuple((p, os.path.getmtime(p)) for p in sorted(glob.glob(os.path.join(job, "pages", "**", "*.png"), recursive=True)))
    key = (job, src, tuple(os.path.getmtime(p) for p in sorted(glob.glob(os.path.join(glob.escape(src), "*.*")))), pages)
    if _cache.get(job, (None,))[0] != key:
        _cache[job] = (key, _build(job, name, src))
    return dict(_cache[job][1], job=dict(_cache[job][1]["job"], name=name))


def _build(job, name, src):
    J = lambda *p: os.path.join(job, *p)
    meta = load(J("job.json")) if os.path.exists(J("job.json")) else {}
    model = load(glob.glob(os.path.join(glob.escape(src), "*connectivity_model.json"))[0])
    nodes, edges = model.get("nodes", []), model.get("edges", [])
    end = lambda e, a, b: e.get(a) or e.get(b)

    # sheets: one per tile prefix in pages/tiles ("<prefix>_r<row>c<col>_<x0>_<y0>.png"); tiles300 = middle zoom level
    ids = list(dict.fromkeys(str(n["sheet"]) for n in nodes if n.get("sheet"))) or [str(model.get("sheet", "01"))]
    tiles, mid = _tiles(job, "tiles", 1), _tiles(job, "tiles300", 2)
    # ponytail: tile prefix == sheet id, else paired in sorted order; add an explicit map in job.json if a job breaks this
    prefix = {s: s for s in ids} if all(s in tiles for s in ids) else {s: s if s in tiles else p for s, p in zip(sorted(ids), sorted(tiles))}
    sheets = []
    for s in ids:
        t = tiles.get(prefix.get(s), [])
        pv = glob.glob(J("pages", glob.escape(prefix.get(s, s)) + "_*preview*.png"))
        if not t:  # no tiles (delivered-results folder): fall back to one whole-sheet image, clean page before overlay
            find = lambda pat: sorted((p for d in (J("pages"), deliver_dir(job)) for p in glob.glob(os.path.join(glob.escape(d), f"*{glob.escape(s)}*{pat}*.png"))), key=lambda p: "overlay" in p)
            for p in find("600dpi")[:1]:
                w, h = png_size(p)
                t = [{"src": os.path.relpath(p, job).replace(os.sep, "/"), "x": 0, "y": 0, "w": w, "h": h}]
            pv = find("preview")
        sheets.append({"id": s, "tiles": t, "mid": mid.get(prefix.get(s), []), "preview": os.path.relpath(pv[0], job).replace(os.sep, "/") if pv else None,
                       "w": max((x["x"] + x["w"] for x in t), default=1000), "h": max((x["y"] + x["h"] for x in t), default=1000)})
    s0 = ids[0]

    order = ["equipment", "line", "instrument", "valve", "nozzle", "special_items", "offpage"]
    lists = {}
    for p in sorted(glob.glob(os.path.join(glob.escape(src), "*_list.csv")), key=lambda p: (order + [os.path.basename(p)[:-9]]).index(os.path.basename(p)[:-9])):
        k, rows = os.path.basename(p)[:-9], rd(p)
        if k != "hold" and rows and ("id" in rows[0] or "line_id" in rows[0]):
            lists[k] = {"cols": list(rows[0].keys()), "rows": rows}
    pick = lambda d, cols: {c: ("" if d.get(c) is None else d.get(c)) for c in cols}
    listed = {r.get("id") or r.get("line_id") for l in lists.values() for r in l["rows"]}
    oc = ["id", "tag", "type", "note", "status", "hold_reason", "confidence"]
    other = [pick({**n, "note": (n.get("attributes") or {}).get("note", "")}, oc) for n in nodes if n.get("kind") != "junction" and n["id"] not in listed]
    sc = ["id", "source", "target", "signal_type", "meaning", "note", "status", "hold_reason"]
    signals = [e for e in edges if e.get("kind") == "signal" and e.get("id")]
    if other:
        lists["other"] = {"cols": oc, "rows": other}
    if signals:
        lists["signal"] = {"cols": sc, "rows": [pick({**e, "source": end(e, "source", "from"), "target": end(e, "target", "to")}, sc) for e in signals]}

    shapes, nsheet = [], {}
    for n in nodes:
        nsheet[n["id"]] = str(n.get("sheet") or s0)
        if n.get("outline_px"):
            shapes.append({"id": n["id"], "t": "poly", "pts": pairs(n["outline_px"]), "sheet": nsheet[n["id"]]})
        elif n.get("bbox_px") and n.get("kind") != "junction":
            shapes.append({"id": n["id"], "t": "box", "pts": pairs(n["bbox_px"]), "sheet": nsheet[n["id"]]})
    runs = {}
    for l in model.get("lines", []):
        lid = l["line_id"]
        run = list(dict.fromkeys((l.get("nodes") or []) + (l.get("run") or []) + [x for e in edges if e.get("line_id") == lid for x in (end(e, "source", "from"), end(e, "target", "to")) if x]))
        # unlabelled equipment ports are "EQ-id:side@y" -> the equipment; "OPEN@x,y" ends are not objects
        runs[lid] = [n.split(":")[0] if n.split(":")[0] in nsheet else n for n in run if not n.startswith("OPEN@")]
        pts = pairs(l.get("path_native_px") or l.get("path_px") or "")
        if len(pts) > 1:
            shapes.append({"id": lid, "t": "line", "pts": pts, "sheet": str(l.get("sheet") or next((nsheet[n] for n in runs[lid] if n in nsheet), s0))})
    for e in signals:
        if e.get("path_px"):
            shapes.append({"id": e["id"], "t": "sig", "pts": pairs(e["path_px"]), "sheet": nsheet.get(end(e, "source", "from"), s0)})
    # Scale lower-DPI (e.g. 300 dpi) model coordinates onto the 600 dpi review sheet when needed (never double-scale)
    dpi = int(meta.get("dpi") or 600)
    coord_scale = (600 // dpi) if dpi in (150, 200, 300) and (600 % dpi == 0) else 1
    if coord_scale > 1 and shapes and sheets:
        max_x = max((p[0] for s in shapes for p in s["pts"]), default=0)
        if max_x > (sheets[0]["w"] / coord_scale) * 1.05:
            coord_scale = 1
        else:
            for s in shapes:
                s["pts"] = [[p[0] * coord_scale, p[1] * coord_scale] for p in s["pts"]]
    kinds = {n["id"]: n.get("kind") or "" for n in nodes}   # node kind: what a reviewer's "class" edit moves between lists
    points = {}   # tees and open ends have no box: the review needs their position (split / extend targets)
    for n in nodes:
        xy = n.get("xy_px") or (n.get("attributes") or {}).get("point_px")
        if n.get("kind") in ("junction", "line_end") and isinstance(xy, list) and len(xy) == 2:
            points[n["id"]] = {"xy": [xy[0] * coord_scale, xy[1] * coord_scale], "sheet": nsheet[n["id"]], "type": n.get("type", "")}
    centre = {s["id"]: [sum(p[0] for p in s["pts"]) // len(s["pts"]), sum(p[1] for p in s["pts"]) // len(s["pts"])] for s in shapes}
    ssheet = {s["id"]: s["sheet"] for s in shapes}
    esrc = {e.get("id"): end(e, "source", "from") for e in edges}

    holds, allids = [], {r.get("id") or r.get("line_id") for l in lists.values() for r in l["rows"]}
    hp = os.path.join(src, "hold_list.csv")
    for i, r in enumerate(rd(hp) if os.path.exists(hp) else [], 1):
        ref = r.get("ref") or r.get("id", "")  # multi-sheet jobs: one row per object id, location as text
        if ref not in allids and ref.split("/")[0] in allids:  # hold on a port of an object ("<id>/<port>") -> the object
            ref, r = ref.split("/")[0], {**r, "reason": "[%s] %s" % (ref.split("/", 1)[1], r.get("reason", ""))}
        loc = pairs(r.get("location") or r.get("location_px_600dpi") or "")  # plugin hold lists write location_px_600dpi ([x0,y0,x1,y1] or [x,y])
        xy = [int(float(r["x_px"])) * coord_scale, int(float(r["y_px"])) * coord_scale] if r.get("x_px") and r.get("y_px") else centre.get(ref) or centre.get(esrc.get(ref)) \
            or ([sum(p[0] for p in loc) * coord_scale // len(loc), sum(p[1] for p in loc) * coord_scale // len(loc)] if loc else None) or next((centre[n] for n in runs.get(ref, []) if n in centre), None)
        sh = str(r.get("sheet") or "")
        cat = r.get("category") or r.get("source", "")
        holds.append({"id": f"H{i:03d}", "category": cat, "ref": ref, "xy": xy, "reason": r.get("reason", ""), "source": r.get("source", ""), "fp": fingerprint(ref, cat, r.get("reason", "")),
                      "sheet": sh if sh in ids else ssheet.get(ref) or ssheet.get(esrc.get(ref)) or s0})

    # off-page connector pairs across sheets of this job: each refers to the other's sheet, or both carry the same line
    opc = [n for n in nodes if n.get("kind") == "offpage" and n["id"] in centre]
    line_of = {}
    for l in model.get("lines", []):
        for x in runs.get(l["line_id"], []):
            line_of.setdefault(x, l.get("line_no") or "")
    for e in edges:  # runs may list only inline items; an end connector then gets its line from its own edge
        if e.get("kind") != "signal":
            for x in (end(e, "source", "from"), end(e, "target", "to")):
                line_of.setdefault(x, e.get("line_no") or "")
    # packed multi-sheet jobs carry evidence-checked pairs in job.json (pack_hitl.py); the tag/line heuristic below is the fallback
    links = [p for p in meta.get("offpage_links") or [] if all(x in centre for x in p)]
    for i, a in enumerate(opc if not meta.get("offpage_links") else []):
        for b in opc[i + 1:]:
            sa, sb = str(a.get("sheet") or s0), str(b.get("sheet") or s0)
            ta, tb_ = str(a.get("tag") or ""), str(b.get("tag") or "")
            same_line = line_of.get(a["id"]) and line_of.get(a["id"]) not in ("HOLD",) and line_of.get(a["id"]) == line_of.get(b["id"])
            if sa != sb and ((ta.endswith(sb) and tb_.endswith(sa)) or same_line):
                links.append([a["id"], b["id"]])

    tb = meta.get("title_block", {})
    return {
        "job": {"name": name, "title": meta.get("title") or tb.get("title", ""), "revision": meta.get("revision") or tb.get("revision", ""),
                "dwg": meta.get("gc_dwg_no") or tb.get("drawing_no") or model.get("job") or os.path.basename(job),
                "writable": writable(job), "coord_scale": coord_scale},
        "sheets": sheets, "lists": lists, "shapes": shapes, "holds": holds, "runs": runs, "kinds": kinds, "points": points,
        "ends": {l["line_id"]: [str(l.get("from") or ""), str(l.get("to") or "")] for l in model.get("lines", [])},
        "nz": {end(e, "source", "from"): end(e, "target", "to") for e in edges if e.get("kind") == "nozzle"},
        "bubbles": [[b.get("bubble"), b.get("body")] for b in model.get("tag_leaders", [])] + [[end(e, "source", "from"), end(e, "target", "to")] for e in edges if e.get("kind") == "tag_to_body"],
        "links": links,
    }


# ---------- carry decisions over when digitization is re-run (hold ids follow row order; fp is stable)
def fingerprint(ref, category, reason):
    """Stable id of a hold across re-runs: ref | category | reason without [HITL ..] prefix, pixel coordinates and spacing."""
    r = re.sub(r"^\[hitl\b[^\]]*\]\s*", "", str(reason).lower().strip())
    r = " ".join(re.sub(r"\(\s*-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?\s*\)", "(x,y)", r).split())
    return hashlib.sha1(f"{ref}|{category}|{r}".encode("utf-8")).hexdigest()[:12]


def match(old, new):
    """old / new: lists of {id, fp, ref, category} in row order. Returns ({old id: new id}, gone old ids, added new ids).
    Pass 1: same fp, n-th duplicate to n-th duplicate. Pass 2: leftovers with the same ref + category, exactly one on each side."""
    nth = lambda items: [(h["fp"], sum(x["fp"] == h["fp"] for x in items[:i])) for i, h in enumerate(items)]
    free = dict(zip(nth(new), (h["id"] for h in new)))
    pairs, rest = {}, []
    for k, h in zip(nth(old), old):
        if k in free:
            pairs[h["id"]] = free.pop(k)
        else:
            rest.append(h)
    left = [h for h in new if h["id"] in free.values()]
    grp = lambda items: {k: [h["id"] for h in items if (h["ref"], h["category"]) == k] for k in {(h["ref"], h["category"]) for h in items}}
    go, gn = grp(rest), grp(left)
    for k, a in go.items():
        if len(a) == 1 and len(gn.get(k, [])) == 1:
            pairs[a[0]] = gn[k][0]
    used = set(pairs.values())
    return pairs, [h["id"] for h in old if h["id"] not in pairs], [h["id"] for h in new if h["id"] not in used]


def retire_baseline(job):
    """The model was regenerated outside the app (no hitl_review block) and deliver/ no longer equals review/baseline/deliver:
    the baseline describes old results. Rename it (inside review/ only, nothing is deleted); returns the new relative path or None."""
    rv = os.path.join(job, "review")
    base, mp = os.path.join(rv, "baseline"), os.path.join(job, "model", "model.json")
    if not os.path.isdir(os.path.join(base, "deliver")):
        return None
    hitl = lambda p: os.path.exists(p) and '"hitl_review"' in open(p, encoding="utf-8", errors="replace").read()
    if hitl(mp) or (not os.path.exists(mp) and not packed_runs(job)):
        return None  # written back by this app, or a flat results folder
    if any(hitl(os.path.join(r, "model", "model.json")) for _, r in packed_runs(job)):
        return None  # packed job: its runs hold this app's write-back
    cur = deliver_dir(job)
    same = all(os.path.exists(os.path.join(cur, os.path.relpath(p, os.path.join(base, "deliver")))) and filecmp.cmp(p, os.path.join(cur, os.path.relpath(p, os.path.join(base, "deliver"))), shallow=False)
               for d, _, fs in os.walk(os.path.join(base, "deliver")) for p in (os.path.join(d, f) for f in fs))
    if same:
        return None  # rolled back: deliver/ is the baseline
    dst = os.path.join(rv, "baseline-stale-" + datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
    if os.path.exists(dst):
        return None
    os.rename(base, dst)
    wb = os.path.join(rv, "writeback.json")
    if os.path.exists(wb):
        os.rename(wb, wb + ".stale")
    return "review/" + os.path.basename(dst)


def reconcile(job, holds, evs, state):
    """Compare the current hold list with the one the log refers to. Returns the rebase event data, or None (nothing changed, or only recorded)."""
    cur = [[h["id"], h["fp"], h["ref"], h["category"], h["reason"][:160]] for h in holds]
    hp = os.path.join(job, "review", "holds.json")
    last = next((e["data"]["holds"] for e in reversed(evs) if e["type"] == "rebase"), None)
    if last is None and os.path.exists(hp):
        last = load(hp)
    if last is None or not evs:
        if last != cur:
            os.makedirs(os.path.dirname(hp), exist_ok=True)
            json.dump(cur, open(hp + ".tmp", "w", encoding="utf-8"), ensure_ascii=False)
            os.replace(hp + ".tmp", hp)
        return None
    if [x[:2] for x in last] == [x[:2] for x in cur]:
        return None
    row = lambda x: {"id": x[0], "fp": x[1], "ref": x[2], "category": x[3]}
    pairs, gone, added = match([row(x) for x in last], [row(x) for x in cur])
    old = {x[0]: x for x in last}
    dec = lambda g: state["holds"].get(g) or {}
    return {"map": {o: n for o, n in pairs.items() if o != n}, "added": added, "carried": len(pairs), "holds": cur, "baseline": "",
            "gone": [{"id": g, "ref": old[g][2], "category": old[g][3], "reason": old[g][4], "d": dec(g).get("d", ""), "note": dec(g).get("note", ""), "comments": len(state["comments"].get(g, []))} for g in gone]}


def assigned(state):
    """user -> holds assigned to them that are still undecided or deferred."""
    out, done = {}, {h for h, v in state.get("holds", {}).items() if v.get("d") in ("accept", "infer", "reject")}
    for h, u in state.get("assign", {}).items():
        if u and h not in done:
            out[u] = out.get(u, 0) + 1
    return out


def summary(name, job, state, last_at):
    """Small card for the jobs home page (no geometry)."""
    src = source_dir(job)
    hp = os.path.join(src, "hold_list.csv")
    total = len(rd(hp)) if os.path.exists(hp) else 0
    total += len(state.get("newHolds", []))
    d = [v["d"] for v in state.get("holds", {}).values()]
    meta = load(os.path.join(job, "job.json")) if os.path.exists(os.path.join(job, "job.json")) else {}
    tb = meta.get("title_block", {})
    pv = sorted(p for d in (os.path.join(job, "pages"), deliver_dir(job)) for p in glob.glob(os.path.join(glob.escape(d), "*preview*.png")) if "overlay" not in os.path.basename(p))
    sheets = len(set(re.match(r"(.+)_r\d+c\d+", os.path.basename(p))[1] for p in glob.glob(os.path.join(job, "pages", "tiles", "*.png")) if re.match(r"(.+)_r\d+c\d+", os.path.basename(p)))) or None
    return {"name": name, "path": job, "dwg": meta.get("gc_dwg_no") or tb.get("drawing_no") or name, "title": meta.get("title") or tb.get("title", ""),
            "revision": meta.get("revision") or tb.get("revision", ""), "holds": total,
            "closed": sum(x in ("accept", "infer") for x in d), "deferred": d.count("defer"), "rejected": d.count("reject"),
            "sheets": sheets, "writable": writable(job), "last_at": last_at,
            "recent": job in recent(), "assigned": assigned(state), "preview": os.path.relpath(pv[0], job).replace(os.sep, "/") if pv else None}


def diff(job):
    """Baseline vs current delivered lists, per list: added / removed / changed fields."""
    base = os.path.join(job, "review", "baseline", "deliver")
    if not os.path.isdir(base):
        return {"available": False, "lists": {}}
    out = {}
    for p in sorted(glob.glob(os.path.join(glob.escape(base), "*_list.csv"))):
        k, cur = os.path.basename(p), os.path.join(job, "deliver", os.path.basename(p))
        if not os.path.exists(cur):
            continue
        key = lambda r: r.get("id") or r.get("line_id") or "%s|%s" % (r.get("ref", ""), r.get("reason", ""))
        a, b = {key(r): r for r in rd(p)}, {key(r): r for r in rd(cur)}
        changed = []
        for i in a.keys() & b.keys():
            f = {c: [a[i].get(c, ""), b[i].get(c, "")] for c in set(a[i]) | set(b[i]) if a[i].get(c, "") != b[i].get(c, "")}
            if f:
                changed.append({"id": i, "fields": f})
        out[k[:-9]] = {"added": sorted(b.keys() - a.keys()), "removed": sorted(a.keys() - b.keys()), "changed": sorted(changed, key=lambda x: x["id"])}
    return {"available": True, "lists": out}


def qa(job):
    """DEXPI checks as data: validation lines, model-vs-DEXPI count table, round-trip summary."""
    reps = glob.glob(os.path.join(glob.escape(job), "dexpi", "export_report*.md")) or glob.glob(os.path.join(glob.escape(deliver_dir(job)), "*export_report*.md"))
    out = []
    for p in sorted(reps):
        t = open(p, encoding="utf-8", errors="replace").read()
        valid = [l.strip("- ").strip("`") for l in t.splitlines() if "valid=" in l or "semantic issues" in l]
        rows = []
        for l in t.splitlines():
            c = [x.strip() for x in l.strip().strip("|").split("|")]
            if l.startswith("|") and len(c) == 3 and not set(c[0]) <= set("-: ") and c[0] != "item":
                rows.append(c)
        out.append({"file": os.path.relpath(p, job).replace(os.sep, "/"), "validation": valid, "counts": rows,
                    "xsd_valid": any("valid=True" in v for v in valid) and not any("valid=False" in v for v in valid)})
    rt = None
    for p in [os.path.join(job, "dexpi", "graph", "dexpi_roundtrip.md"), os.path.join(deliver_dir(job), "dexpi_roundtrip.md")]:
        if os.path.exists(p):
            rt = open(p, encoding="utf-8", errors="replace").read()[:6000]
            break
    graph = next((os.path.relpath(p, job).replace(os.sep, "/") for p in glob.glob(os.path.join(glob.escape(deliver_dir(job)), "dexpi_graph.html"))), None)
    return {"reports": out, "roundtrip": rt, "graph": graph}


def pdfs(job):
    out = []
    for p in glob.glob(os.path.join(glob.escape(job), "**", "*.pdf"), recursive=True):
        rel = os.path.relpath(p, job)
        if not rel.startswith(("review", "pages")):
            out.append(rel.replace(os.sep, "/"))
    return sorted(out)
