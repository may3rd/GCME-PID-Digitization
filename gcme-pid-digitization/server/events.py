"""Per-job append-only review log (<job>/review/events.jsonl).

Every reviewer action is one event {seq, at, by, name, type, target, data}. The review state is the fold of the
log; review/state.json is kept as a cached fold so apply.py and the CLI read the same shape as before.
Conflicts: an event carries `base`, the last seq its author had seen for that key. If someone else wrote the key
after that, the write is refused (409) unless `force`.
"""
import datetime, json, math, os, threading

TYPES = {"decide", "clear", "edit", "flag", "unflag", "comment", "assign", "verify", "unverify",
         "package.save", "package.delete", "check", "uncheck", "markup.save", "markup.delete", "obj.add", "obj.delete", "obj.restore", "geom", "rebase", "writeback", "rollback", "gate.approve", "import"}
GEOM = ("obj.add", "obj.delete", "obj.restore", "geom")
KINDS = ("equipment", "valve", "instrument", "special", "offpage", "line", "junction")
SYMBOL_KINDS = ("equipment", "valve", "instrument", "special", "offpage")   # what `edit kind` may move an object to
_logs, _glock = {}, threading.Lock()


def _num(v):   # json.loads accepts NaN; browsers cannot parse it back
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def check_geom(e):
    """Shape of obj.add / obj.delete / obj.restore / geom data and of `edit kind`. Raises ValueError."""
    ty, d = e["type"], e.get("data") or {}
    if ty == "edit" and d.get("col") == "kind" and not d.get("reset") and d.get("value") not in SYMBOL_KINDS:
        raise ValueError("bad kind")
    if ty not in GEOM:
        return
    if ty == "obj.add" and (d.get("kind") not in KINDS or not isinstance(d.get("sheet"), str) or not d["sheet"]):
        raise ValueError("bad object")
    b, p, run = d.get("bbox"), d.get("path"), d.get("run")
    if b is not None and not (isinstance(b, list) and len(b) == 4 and all(map(_num, b))):
        raise ValueError("bad bbox")
    if p is not None and not (isinstance(p, list) and 2 <= len(p) <= 2000 and all(isinstance(q, list) and len(q) == 2 and all(map(_num, q)) for q in p)):
        raise ValueError("bad path")
    if run is not None and not (isinstance(run, list) and len(run) <= 5000 and all(isinstance(x, str) for x in run)):
        raise ValueError("bad run")
    if not all(isinstance(d.get(k, ""), str) for k in ("from", "to", "into", "sheet")):
        raise ValueError("bad geometry field")
    if ty == "geom" and not d.get("reset") and b is None and p is None:
        raise ValueError("geom needs bbox or path")


def key(e):
    """What an event competes for. None = never conflicts (comments, system events)."""
    t, ty = e["target"], e["type"]
    if ty in ("decide", "clear"):
        return "h:" + t
    if ty == "edit":
        return "e:%s#%s" % (t, (e.get("data") or {}).get("col"))
    if ty in ("assign",):
        return "a:" + t
    if ty in ("verify", "unverify"):
        return "v:" + t
    if ty in ("flag", "unflag"):
        return "f:" + t
    if ty.startswith("package."):
        return "p:" + t
    if ty in ("check", "uncheck"):
        return "k:" + t
    if ty.startswith("markup."):
        return "m:" + t
    if ty in GEOM:
        return "g:" + t
    return None


def fold(evs):
    S = {"holds": {}, "edits": {}, "newHolds": [], "packages": [], "comments": {}, "assign": {}, "verified": {}, "checked": {}, "markups": [], "added": {}, "deleted": {}, "geom": {}}
    pk, mk = {}, {}
    for e in evs:
        t, d, ty = e["target"], e.get("data") or {}, e["type"]
        who = e.get("name") or e.get("by")
        if ty == "decide":
            S["holds"][t] = {"d": d["d"], "note": d.get("note", ""), "by": who, "at": e["at"]}
        elif ty == "clear":
            S["holds"].pop(t, None)
        elif ty == "edit":
            S["checked"].pop(t, None)
            ed = S["edits"].setdefault(t, {})
            if d.get("reset"):
                ed.pop(d["col"], None)
            else:
                ed[d["col"]] = d.get("value", "")
            if not ed:
                del S["edits"][t]
        elif ty == "flag":
            S["newHolds"] = [h for h in S["newHolds"] if h["id"] != t] + [{**d, "id": t, "by": who, "at": e["at"]}]
        elif ty == "unflag":
            S["newHolds"] = [h for h in S["newHolds"] if h["id"] != t]
        elif ty == "comment":
            S["comments"].setdefault(t, []).append({"text": d.get("text", ""), "by": who, "at": e["at"], "seq": e["seq"]})
        elif ty == "assign":
            if d.get("to"):
                S["assign"][t] = d["to"]
            else:
                S["assign"].pop(t, None)
        elif ty == "verify":
            S["verified"][t] = {"by": who, "at": e["at"]}
        elif ty == "unverify":
            S["verified"].pop(t, None)
        elif ty == "check":
            S["checked"][t] = {"by": who, "at": e["at"]}
        elif ty == "uncheck":
            S["checked"].pop(t, None)
        elif ty == "package.save":
            pk[t] = {**pk.get(t, {}), **d, "id": t, "by": who, "at": e["at"]}
        elif ty == "package.delete":
            pk.pop(t, None)
        elif ty == "markup.save":
            mk[t] = {**mk.get(t, {}), **d, "id": t, "by": who, "at": e["at"]}
        elif ty == "markup.delete":
            mk.pop(t, None)
        elif ty == "obj.add":
            S["added"][t] = {**d, "id": t, "by": who, "at": e["at"]}
            S["deleted"].pop(t, None)
        elif ty == "obj.delete":   # an added object stays in `added` (so undo can restore it); consumers skip deleted ids
            S["deleted"][t] = {"into": d.get("into", ""), "by": who, "at": e["at"]}
            S["checked"].pop(t, None)
        elif ty == "obj.restore":
            S["deleted"].pop(t, None)
        elif ty == "geom":   # replaces the object's geometry as a whole
            S["checked"].pop(t, None)
            if d.get("reset"):
                S["geom"].pop(t, None)
            else:
                S["geom"][t] = d
        elif ty == "rebase":   # the hold list changed: re-map hold ids (system event)
            m, gone = d.get("map") or {}, {g["id"] for g in d.get("gone") or []}
            for k in ("holds", "assign", "verified", "comments"):
                S[k] = {m.get(i, i): v for i, v in S[k].items() if i not in gone}
            for v in mk.values():
                h = v.get("hold")
                if h in gone:
                    v["hold"] = ""
                elif h in m:
                    v["hold"] = m[h]
    S["packages"] = list(pk.values())
    S["markups"] = list(mk.values())
    return S


class JobLog:
    def __init__(self, job):
        self.dir = os.path.join(job, "review")
        self.path = os.path.join(self.dir, "events.jsonl")
        self.lock = threading.RLock()
        self.events, self.last, self.rebase_seq = None, {}, 0

    def _load(self):
        if self.events is not None:
            return
        self.events = []
        if os.path.exists(self.path):
            for line in open(self.path, encoding="utf-8"):
                if line.strip():
                    try:
                        self.events.append(json.loads(line))
                    except ValueError:
                        pass  # a torn last line after a crash: skip it, the rest is intact
        elif os.path.exists(os.path.join(self.dir, "state.json")):
            self._migrate()
        for e in self.events:
            k = key(e)
            if k:
                self.last[k] = e
            if e["type"] == "rebase":
                self.rebase_seq = e["seq"]

    def _migrate(self):
        """Import a pre-event-log state.json once (decisions, edits, flags, packages)."""
        st = json.load(open(os.path.join(self.dir, "state.json"), encoding="utf-8"))
        evs = []
        for hid, d in st.get("holds", {}).items():
            evs.append({"type": "decide", "target": hid, "data": {"d": d["d"], "note": d.get("note", "")}, "by": "import", "name": d.get("by") or "import", "at": d.get("at")})
        for oid, ed in st.get("edits", {}).items():
            for c, v in ed.items():
                evs.append({"type": "edit", "target": oid, "data": {"col": c, "value": v}})
        for h in st.get("newHolds", []):
            evs.append({"type": "flag", "target": h["id"], "data": {k: h.get(k) for k in ("category", "ref", "xy", "sheet", "reason", "source")}})
        for i, p in enumerate(st.get("packages", []), 1):
            evs.append({"type": "package.save", "target": p.get("id") or "P%03d" % i, "data": {"name": p.get("name", "TP-%03d" % i), "lines": p.get("lines", []), "status": "draft"}})
        if evs:
            self._write(evs, {"user": "import", "name": "import"})

    def _write(self, evs, me):
        os.makedirs(self.dir, exist_ok=True)
        now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        out = []
        for e in evs:
            s = {"seq": (self.events[-1]["seq"] if self.events else 0) + 1, "at": e.get("at") or now, "by": e.get("by") or me["user"],
                 "name": e.get("name") or me["name"], "type": e["type"], "target": e["target"], "data": e.get("data") or {}}
            self.events.append(s)
            k = key(s)
            if k:
                self.last[k] = s
            if s["type"] == "rebase":
                self.rebase_seq = s["seq"]
            out.append(s)
        with open(self.path, "a", encoding="utf-8") as f:
            for s in out:
                f.write(json.dumps(s, ensure_ascii=False, separators=(",", ":")) + "\n")
            f.flush()
            os.fsync(f.fileno())
        tmp = os.path.join(self.dir, "state.json.tmp")
        json.dump({**fold(self.events), "reviewer": me["name"]}, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        os.replace(tmp, os.path.join(self.dir, "state.json"))
        return out

    def all(self):
        with self.lock:
            self._load()
            return list(self.events)

    def state(self):
        with self.lock:
            self._load()
            return fold(self.events), (self.events[-1]["seq"] if self.events else 0)

    def append(self, evs, me, force=False):
        """Validate, check conflicts, write. Returns (stored, conflicts)."""
        for e in evs:
            if not isinstance(e, dict):
                raise ValueError("event must be an object")
            if e.get("data") is not None and not isinstance(e["data"], dict):
                raise ValueError("event data must be an object")
            if e.get("type") not in TYPES or not isinstance(e.get("target"), str) or not e["target"]:
                raise ValueError("bad event: %r" % ({k: e.get(k) for k in ("type", "target")},))
            if e["type"] == "decide" and (e.get("data") or {}).get("d") not in ("accept", "infer", "reject", "defer"):
                raise ValueError("bad decision")
            if e["type"] == "edit" and not isinstance((e.get("data") or {}).get("col"), str):
                raise ValueError("edit needs a column")
            if e["type"] == "markup.save":
                d = e.get("data") or {}; p = d.get("pts"); txt = d.get("text") or ""
                num = _num
                if d.get("kind") not in ("cloud", "arrow", "text") or not d.get("sheet") or not all(isinstance(d.get(k) or "", str) for k in ("sheet", "text", "ref", "hold")) \
                   or len(txt) > 500 or not (isinstance(p, list) and len(p) == 2 and all(isinstance(q, list) and len(q) == 2 and all(map(num, q)) for q in p)) \
                   or (d["kind"] == "text" and not txt.strip()):
                    raise ValueError("bad markup")
            check_geom(e)
        with self.lock:
            self._load()
            conflicts = []
            if not force:
                for e in evs:
                    k = key(e)
                    cur = self.last.get(k) if k else None
                    if cur and cur["seq"] > int(e.get("base") or 0) and cur["by"] != me["user"]:
                        conflicts.append({"target": e["target"], "type": e["type"], "current": cur})
            if conflicts:
                return [], conflicts
            clean = [{k: e[k] for k in ("type", "target", "data") if k in e} for e in evs]
            return self._write(clean, me), []

    def since(self, seq):
        with self.lock:
            self._load()
            return [e for e in self.events if e["seq"] > seq]

    def last_rebase(self):
        with self.lock:
            self._load()
            return self.rebase_seq

    def last_at(self):
        with self.lock:
            self._load()
            return self.events[-1]["at"] if self.events else None


def log(job):
    with _glock:
        if job not in _logs:
            _logs[job] = JobLog(job)
        return _logs[job]
