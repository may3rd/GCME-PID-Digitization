"""model_export.py - graph exporter for the Lead's merged model (model/model.json + holds.csv).

Used by pid_to_dexpi.py --source model. model.json is read fresh on every run (no cache).
Mapping rules (in addition to those in pid_to_dexpi.py):
  * every process edge -> one Plant/Piping.Pipe in the PipingNetworkSegment of its line_id; edges whose
    end is not a PipingSourceItem/PipingTargetItem (instrument, P box, X-2501 with unnamed ports, ...) are
    NOT mapped and listed in the report.
  * PipingNodes: items with model 'ports' get one node per port (port name -> PersistentIdentifier).
    An edge references a port node only when the edge names that port; otherwise only SourceItem/TargetItem.
    Items without named ports get generic nodes (valves 2, tee 3, nozzle/connector/blind 1) used in edge order.
  * port size: OK + simple -> node NominalDiameter*; HOLD -> empty + HOLD note; derived_value/derived_basis
    -> separate 'DERIVED (not applied)' note.  Never written to a size property.
  * every holds.csv row is carried by exactly one HOLD note with a PersistentIdentifier
    (Context 'pid-digitization/model/holds.csv', Value 'row N: category | ref | what') -> ledger.
"""
import csv, hashlib, json, os, re
from collections import Counter, defaultdict, OrderedDict
from lxml import etree

import model_index as MI
import pid_to_dexpi as X
from pid_to_dexpi import P, E, I, VALVES, SPECIALS, PROVENANCE, SIMPLE_SIZE, TAG_RE, ENUM_ONHOLD, sid

HOLDS_CTX = "pid-digitization/model/holds.csv"
MODEL_CTX = "pid-digitization/model/model.json"
LINE_NO_RE = re.compile(r'^(\d+(?:-\d+/\d+)?"|\d+/\d+")-([A-Z][A-Z0-9]*)-(\d+-\d+)-([A-Z0-9]+)-([A-Z]+)$')
GENERIC_NODES = {P + "BlindFlange": 1, P + "FlowInPipeOffPageConnector": 1, P + "FlowOutPipeOffPageConnector": 1,
                 E + "Nozzle": 1, P + "PipeTee": 3}


def load_model(job):
    """fresh read of model.json + holds.csv + job.json title block"""
    f = os.path.join(job, "model", "model.json")
    if not os.path.exists(f):
        raise SystemExit("model/model.json not present - merged model not ready; use --source readers")
    st = os.stat(f)
    raw = open(f, "rb").read()
    m = json.loads(raw)
    hf = os.path.join(job, "model", "holds.csv")
    holds = list(csv.DictReader(open(hf, encoding="utf-8"))) if os.path.exists(hf) else []
    jb = json.load(open(os.path.join(job, "job.json")))
    items = []
    for n in m["nodes"]:
        if n.get("kind") == "junction":
            continue
        it = dict(n); it["category"] = n["kind"]
        items.append(it)
    for n in m.get("notes", []):
        items.append({"id": n["id"], "category": "note", "type": "note", "tag": "", "attributes": {"text": n.get("text", "")},
                      "status": n.get("status"), "hold_reason": n.get("hold_reason")})
    so = os.path.join(job, "dexpi", "sensing_locations.json")
    sensing = json.load(open(so)) if os.path.exists(so) else {}
    return {"source": "model", "model": m, "holds": holds, "model_path": f, "model_mtime": st.st_mtime, "sensing": sensing,
            "model_mtime_ns": st.st_mtime_ns, "model_size": st.st_size, "model_sha256": hashlib.sha256(raw).hexdigest(), "model_md5": hashlib.md5(raw).hexdigest(),
            "ctx_items": MODEL_CTX, "ctx_lines": MODEL_CTX, "ctx_signals": MODEL_CTX,
            "drawing": jb.get("title_block", {}), "items": items, "lines": m["lines"], "offpage": m.get("off_page_connectors", []),
            "signals": [], "topology": {}}


def ep(e, which):
    """edge end -> (node id, port) accepting 'source'/'source_port' strings or {'item_id','port'} objects"""
    v = e.get(which)
    if isinstance(v, dict):
        return v.get("item_id"), v.get("port")
    return v, e.get(which + "_port")


class ModelExporter(X.Exporter):
    def __init__(self, d, line_number="sequence", as_read=True):
        super().__init__(d, line_number, as_read)
        self.m = d["model"]
        self.N = {n["id"]: n for n in self.m["nodes"]}
        self.port_node = {}                  # (node id, port name) -> PipingNode id
        self.hold_carrier = {}               # holds row index -> (note id, carrier object id)
        self.hold_rows = d["holds"]
        self.hold_idx = defaultdict(list)    # (category, ref) -> [row idx]
        for k, r in enumerate(self.hold_rows):
            self.hold_idx[(r["category"], r["ref"])].append(k)
        self.extra_hold = []                 # HOLD notes for model HOLDs without a holds.csv row
        self.edge_map = Counter()            # (edge kind, outcome) -> n
        self.carrier_of = {}                 # holds row -> object id the note hangs on

    # ---------- HOLD notes tied to holds.csv rows
    def hold_note(self, el, category, ref, text, what=None, oid=None):
        rows = self.hold_idx.get((category, ref), [])
        if what is not None:
            rows = [k for k in rows if self.hold_rows[k]["what"].split(" / ", 1)[-1] == what]
        rows = [k for k in rows if k not in self.hold_carrier]
        k = rows[0] if rows else None
        nid = self.note("HOLD", "%s: %s" % (category, text or "HOLD"), oid=oid)
        n = self.b.ids[nid][0]
        if k is not None:
            r = self.hold_rows[k]
            self.b.pid(n, HOLDS_CTX, "row %d: %s | %s | %s" % (k + 2, r["category"], r["ref"], r["what"]))
            self.hold_carrier[k] = (nid, el.get("id"))
        else:
            self.extra_hold.append("%s %s%s -> %s" % (category, ref, (" / " + what) if what else "", el.get("id")))
        self.b.ref(el, "ReferencedNotes", [nid])
        return nid

    def hseg_drawn_size(self, g, members=()):
        """drawn size of a HOLD line-number segment: segment_holds.csv drawn_size column if present, else a single
        size leading the Line Reader extent text; anything else -> empty (never the candidate number's size)"""
        if not hasattr(self, "_shrows"):
            f = os.path.join(os.path.dirname(os.path.dirname(self.d["model_path"])), "lines", "segment_holds.csv")
            self._shrows = {r["segment_id"]: r for r in csv.DictReader(open(f, encoding="utf-8"))} if os.path.exists(f) else {}
        r = self._shrows.get(g) or {}
        ds = (r.get("drawn_size") or "").strip()
        red = []
        ids_ = []
        for e in self.m.get("edges", []):
            if e.get("segment_id") == g:
                ids_ += [i for i in (e.get("source"), e.get("target")) if i not in ids_]
        for x in ids_:
            n = self.N.get(x)
            a = (n or {}).get("attributes") or {}
            if n and "reducer" in (n.get("type") or "") and SIMPLE_SIZE.match(str(a.get("size") or "").split("X")[0].split("x")[0].strip()):
                red.append("%s %s" % (n["id"], a["size"]))
        rtxt = ("; drawn sizes on items in this segment: " + ", ".join(red)) if red else ""
        if "drawn_size" in r and not ds:
            return None, "no single line size drawn on this segment (Line Reader: %s)%s" % (r.get("drawn_size_basis") or "-", rtxt)
        if ds:
            return (ds, "segment_holds.csv drawn_size") if SIMPLE_SIZE.match(ds) else (None, "drawn_size not a single size: " + ds)
        ext = (r.get("extent") or self.hseg_info.get(g, {}).get("segment_extent") or "").strip()
        mm = re.match(r'^(\d+(?:-\d+/\d+)?|\d+/\d+)"(?=[\s,])', ext)
        sizes = re.findall(r'(\d+(?:-\d+/\d+)?|\d+/\d+)"', ext)
        if mm and len(set(sizes)) == 1:
            return mm.group(1) + '"', "drawn size from Line Reader extent: " + ext
        if len(set(sizes)) > 1:
            return None, "segment carries more than one drawn size (%s); needs a split at its reducer(s) with per-stretch drawn sizes" % ", ".join(sorted(set(sizes)))
        if sizes:
            return None, "size drawn on part of this segment only (%s); the rest has no drawn size (extent: %s)" % (sizes[0] + '"', ext)
        return None, "no size drawn on this segment (extent: %s)" % (ext or "-")

    def build_segments(self, lid, items, conns, fluid, ins, spec, size, hold):
        """Segments of one line = (HOLD line-number group) x (piping-class side of every PropertyBreak).
        A PropertyBreak stays in the segment of its group; Pipes on each side reference it across segments."""
        b = self.b
        gid = lambda x: self.el_hseg.get(id(x))
        els = items + conns
        eid = {x.get("id"): x for x in els if x.get("id")}
        brk = [x for x in items if b.ids.get(x.get("id"), (None, ""))[1] == P + "PropertyBreak"]
        brk_ids = {x.get("id") for x in brk}
        adj = defaultdict(set)
        def ends(pe):
            return [r.get("objects").lstrip("#") for r in pe.findall("References") if r.get("property") in ("SourceItem", "TargetItem")]
        for pe in conns:
            for o in ends(pe):
                if o in eid:
                    adj[pe.get("id")].add(o); adj[o].add(pe.get("id"))
        comp = {}
        for x in els:
            k = x.get("id")
            if k in comp or k in brk_ids:
                continue
            st, comp[k] = [k], k
            while st:
                u = st.pop()
                for v in adj[u]:
                    if v not in comp and v not in brk_ids:
                        comp[v] = k; st.append(v)
        # piping class of each side from model spec_breaks side_map (as read by Line Reader)
        side_spec, side_txt, conflict = {}, {}, set()
        sbs = {}
        for sb_ in self.m.get("spec_breaks", []):
            sbs.setdefault(self.obj_of.get(sb_.get("item_id")), []).append(sb_)
        for bx in brk:
            for sb_ in sbs.get(bx.get("id"), []):
                if (sb_.get("status") or "").upper() == "HOLD" or sb_.get("line_id") != lid:
                    continue
                for key, txt in (sb_.get("side_map") or {}).items():
                    o = self.obj_of.get(key)
                    c = comp.get(o)
                    if c is None:   # side item is on another line: take the Pipe between it and the break
                        c = next((comp.get(pe.get("id")) for pe in conns if set(ends(pe)) == {o, bx.get("id")}), None)
                    if c is None:
                        self.report["spec break side not located in segment (PipingClassCode left empty)"].append("%s %s side %s" % (lid, sb_.get("item_id"), key))
                        continue
                    code = txt.split(",")[0].strip()
                    if side_spec.get(c, code) != code:
                        conflict.add(c)
                    side_spec[c] = code; side_txt.setdefault(c, []).append("%s: %s side = %s" % (sb_.get("item_id"), key, txt))
        has_brk = bool(brk)
        groups = defaultdict(list)       # (hseg group, component) -> elements
        order = []
        for x in conns + items:
            k = x.get("id")
            c = comp.get(k) if k not in brk_ids else None
            key = (gid(x), c)
            if key not in groups:
                order.append(key)
            groups[key].append(x)
        # break items: put in a segment of their own group (first component of that group)
        for key in list(order):
            if key[1] is None:
                tgt = next((k2 for k2 in order if k2[0] == key[0] and k2[1] is not None), None)
                if tgt:
                    groups[tgt].extend(groups.pop(key)); order.remove(key)
        main = [k for k in order if k[0] is None]; hk = [k for k in order if k[0] is not None]
        if not main:
            main = [(None, "_empty")]; groups[main[0]] = []
        segs = []
        for n_, key in enumerate(main + sorted(hk, key=lambda k: (k[0], order.index(k)))):
            g, c = key
            if g is None:
                oid = sid(lid) + "_S%d" % (main.index(key) + 1)
            else:
                same = [k for k in hk if k[0] == g]
                oid = "SEGH_" + sid(g) + ("" if same.index(key) == 0 else "_%d" % (same.index(key) + 1))
            seg = b.obj(P + "PipingNetworkSegment", oid)
            if g is None:
                b.s(seg, "SegmentNumber", "S%d" % (main.index(key) + 1))
            b.s(seg, "FluidCode", fluid); b.s(seg, "InsulationType", ins)
            cs = None
            if c in side_spec and c not in conflict:
                cs = side_spec[c]
            elif not has_brk:
                cs = spec
            b.s(seg, "PipingClassCode", cs)
            if has_brk and cs is None:
                self.report["segment_PipingClassCode_left_empty (spec break, side not resolved)"].append("%s %s" % (lid, oid))
            seg_size = size
            if g is not None:
                seg_size, why = self.hseg_drawn_size(g, groups[key])
                self.report["HOLD segment NominalDiameter (as drawn only, never from the candidate)"].append("%s %s: %s (%s)" % (lid, oid, seg_size or "empty", why))
                if not seg_size:
                    self.asread(seg, "ASREADSZ_" + oid, "NominalDiameter left empty: " + why)
            if seg_size:
                mm_ = SIMPLE_SIZE.match(seg_size)
                b.s(seg, "NominalDiameterRepresentation", seg_size); b.s(seg, "NominalDiameterNumericalValueRepresentation", mm_.group(1))
            if hold or g is not None:
                b.enum(seg, "OnHold", ENUM_ONHOLD, "OnHold")
            mem = groups[key]
            if hold or g is not None:
                self.n_pipes_onhold += sum(1 for x in mem if x in conns)
            pf_ = [self.pipe_flow.get(id(x), "") for x in mem if x in conns]
            if pf_ and all(f == "OK" for f in pf_):
                # every Pipe oriented upstream->downstream by the model (flow_status OK): one-way flow segment
                b.enum(seg, "FlowDirection", "Plant/Enumerations.PipingNetworkSegmentFlowClassification", "SingleFlowPipingNetworkSegment")
                self.report["flow: segment FlowDirection = SingleFlowPipingNetworkSegment (all Pipes flow_status OK, Source->Target = flow)"].append("%s %s (%d Pipes)" % (lid, oid, len(pf_)))
            elif pf_ and all(f in ("OK", "INFERRED") for f in pf_):
                # Maetee ruling 2026-10-29: flow inferred from check valve / pump suction or discharge; DEXPI has no 'inferred' flag, so enum + note
                b.enum(seg, "FlowDirection", "Plant/Enumerations.PipingNetworkSegmentFlowClassification", "SingleFlowPipingNetworkSegment")
                bas_ = sorted(set(self.pipe_flow_basis.get(id(x), "") for x in mem if x in conns and self.pipe_flow.get(id(x)) == "INFERRED") - {""})
                self.asread(seg, "INFFLOW_" + oid, "FlowDirection INFERRED, not drawn (Maetee rulings 2026-10-29: check valve, pump suction/discharge, PSV inlet/outlet): " + "; ".join(bas_))
                self.report["flow: segment FlowDirection = SingleFlowPipingNetworkSegment, INFERRED not drawn (check valve / pump suction or discharge / PSV inlet or outlet), note INFFLOW_"].append("%s %s (%d Pipes, %d inferred)" % (lid, oid, len(pf_), sum(f == "INFERRED" for f in pf_)))
            elif any(f in ("OK", "INFERRED") for f in pf_):
                self.report["flow: segment FlowDirection left empty (some Pipes without confirmed flow)"].append("%s %s (%d/%d OK)" % (lid, oid, sum(f == "OK" for f in pf_), len(pf_)))
            b.comp(seg, "Items", [x for x in mem if x in items])
            b.comp(seg, "Connections", [x for x in mem if x in conns])
            for x in mem:
                self.seg_of[id(x)] = oid
            if c in side_txt:
                self.asread(seg, "ASREADSB_" + oid, "piping class of this segment from spec break side(s) as read: " + "; ".join(side_txt[c]) + ("; CONFLICT, PipingClassCode left empty" if c in conflict else ""))
            if has_brk:
                self.report["segments of lines that contain a PropertyBreak, one row per segment (PipingClassCode per side); split counts are in the Segments line under Notes"].append("%s %s: %s, %d Pipes" % (lid, oid, cs or "(empty)", sum(1 for x in mem if x in conns)))
            if g is not None:
                b.pid(seg, MODEL_CTX + "#edges.segment_id", g)
                _e = self.hseg_info.get(g, {})
                b.ref(seg, "ReferencedNotes", [self.note("HOLD", "line number (segment): %s HOLD; LineNumber of this segment not shown on the drawing; single candidate %s; extent: %s; reason: %s" % (
                    g, _e.get("segment_candidate"), _e.get("segment_extent"), _e.get("line_no_reason")), oid="NOTE" + oid)])
                self.report["HOLD line-number segments (own PipingNetworkSegment, OnHold, no SegmentNumber)"].append("%s: %s (%s), %d Pipes, candidate %s" % (
                    lid, g, oid, sum(1 for x in mem if x in conns), _e.get("segment_candidate")))
            segs.append(seg)
        return segs

    def asread(self, el, oid, text):
        if self.as_read and text:
            self.b.ref(el, "ReferencedNotes", [self.note("AS-READ", text, oid=oid)])

    def item_notes(self, el, it, used=(), hold_cat="node"):
        if (it.get("status") or "").upper() == "HOLD":
            self.hold_note(el, hold_cat, it["id"], it.get("hold_reason"), oid="HOLD_" + sid(it["id"]))
        a = {k: v for k, v in (it.get("attributes") or {}).items()
             if k not in PROVENANCE and k not in used and k != "ports" and v not in (None, "")}
        if it.get("type_basis"):
            a["type_basis"] = it["type_basis"]
        self.asread(el, "ASREAD_" + sid(it["id"]), "; ".join("%s: %s" % kv for kv in a.items()))

    # ---------- nodes
    def port_nodes(self, el, oid, it):
        """one PipingNode per model port; size only when printed and OK"""
        ns = []
        for k, p in enumerate(it["attributes"]["ports"]):
            node = self.b.obj(P + "PipingNode", "%s_N%d" % (oid, k + 1))
            self.b.pid(node, MODEL_CTX + "#ports", "%s / %s" % (it["id"], p["port"]))
            size = (p.get("size") or "").strip()
            mm = SIMPLE_SIZE.match(size)
            if (p.get("status") or "").upper() != "HOLD" and mm:
                self.b.s(node, "NominalDiameterRepresentation", size)
                self.b.s(node, "NominalDiameterNumericalValueRepresentation", mm.group(1))
            elif (p.get("status") or "").upper() != "HOLD" and size:
                self.asread(node, "ASREAD_%s_N%d" % (oid, k + 1), "port %s size (not parsed): %s" % (p["port"], size))
            ns.append(node)
            self.port_node[(it["id"], p["port"])] = node.get("id")
        self.b.comp(el, "Nodes", ns)
        self.nodes[oid] = [x.get("id") for x in ns]
        self.portful.add(oid)
        for k, p in enumerate(it["attributes"]["ports"]):   # notes after the node is composed
            node = ns[k]
            if (p.get("status") or "").upper() == "HOLD":
                self.hold_note(node, "port size", it["id"], p.get("hold_reason") or "size HOLD", what=p["port"],
                               oid="HOLD_%s_N%d" % (oid, k + 1))
            if p.get("derived_value"):
                self.b.ref(node, "ReferencedNotes", [self.note("DERIVED (not applied)",
                    "port %s / %s: derived_value %s; derived_basis: %s. Not written to any DEXPI size property (size stays empty, HOLD)."
                    % (it["id"], p["port"], p["derived_value"], p.get("derived_basis") or "-"), oid="DERIVED_%s_N%d" % (oid, k + 1))])
                self.mapped[("port derived_value (note only)", "Core/Note DERIVED")] += 1
            if p.get("print_basis"):
                self.asread(node, "ASREADP_%s_N%d" % (oid, k + 1), "port %s print_basis: %s" % (p["port"], p["print_basis"]))

    def node_for(self, oid, item_id, port, role):
        """port named by the edge -> that node; port-ful item with unnamed port -> None; else next generic node"""
        if oid in self.portful:
            if not port:
                self.report["edge_port_not_named (item ref only, no node)"].append("%s (%s)" % (item_id, role))
                return None
            hit = [nid for (iid, pn), nid in self.port_node.items() if iid == item_id and (pn == port or re.match(re.escape(port) + r"\b", pn))]
            if len(hit) == 1:
                return hit[0]
            self.report["edge_port_not_found"].append("%s port %r" % (item_id, port))
            return None
        ns = self.nodes.get(oid, [])
        k = self.node_used[oid]
        if k < len(ns):
            self.node_used[oid] += 1
            return ns[k]
        self.report["over_connected (more edges than nodes; item ref only)"].append("%s (%s)" % (item_id, role))
        return None

    # ---------- piping items
    def piping_item_m(self, it):
        t = it["type"]
        cls = VALVES.get(t) or SPECIALS.get(t)
        oid = sid(it["id"])
        el = self.b.obj(cls, oid)
        a = it.get("attributes") or {}
        used = set()
        tag = (it.get("tag") or "").strip()
        if cls == P + "SafetyValveOrFitting":
            self.b.s(el, "PositionNumber", tag)
            for j in self.d["items"]:
                if j["category"] == "instrument" and j.get("tag") == tag:
                    self.merged_bubbles.append(j["id"])
                    self.trace(el, j)
                    x = {k: v for k, v in j["attributes"].items() if k not in PROVENANCE}
                    self.asread(el, "ASREAD_" + sid(j["id"]), "bubble %s: %s" % (j["id"], "; ".join("%s: %s" % kv for kv in x.items())))
            # size code and set pressure stay as read (no unit conversion, no API 526 interpretation)
        elif tag and MI.prop(cls, "PipingComponentNumber"):
            self.b.s(el, "PipingComponentNumber", tag)
        if (it.get("status") or "").upper() == "HOLD" and MI.prop(cls, "OnHold"):
            self.b.enum(el, "OnHold", ENUM_ONHOLD, "OnHold")
        if cls == P + "PropertyBreak":
            self.b.enum(el, "PipingClassBreak", "Plant/Enumerations.PipingClassBreakClassification", "PipingClassBreak")
        if a.get("ports"):
            self.port_nodes(el, oid, it)
        else:
            size = a.get("size")
            self.make_nodes(el, oid, GENERIC_NODES.get(cls, 2), size if cls != P + "PipeReducer" else None)
            if size and SIMPLE_SIZE.match(size) and cls != P + "PipeReducer":
                used.add("size")
        self.trace(el, it)
        if cls == P + "PropertyBreak":
            sides = OrderedDict((k, v) for k, v in a.items() if k.startswith("spec_"))
            self.item_notes(el, it, used | set(sides) | {"text"})
            self.asread(el, "ASREADSPEC_" + oid, "spec break text: %s; %s" % (a.get("text", ""), "; ".join("%s: %s" % kv for kv in sides.items()) or "no spec_* side fields"))
            sb = next((s for s in self.m.get("spec_breaks", []) if s.get("item_id") == it["id"]), {})
            hold_ids = {r.get("ref") or r.get("item_id") or r.get("id") for r in self.d.get("holds", [])} if isinstance(self.d.get("holds"), list) else set()
            if sb and sb.get("status") == "OK" and it["id"] not in hold_ids and (sb.get("side_to_port") or sb.get("side_map")) not in (None, "", "HOLD"):
                self.asread(el, "ASREADSIDE_" + oid, "spec break side (model OK): %s; tick %s; top/left item %s; bottom/right item %s" % (
                    sb.get("side_to_port") or sb.get("side_map"), sb.get("tick_point_px") or sb.get("at_px", ""), sb.get("item_top_or_left", ""), sb.get("item_bottom_or_right", "")))
            else:
                self.hold_note(el, "spec break side", it["id"], "side_to_port %s; side_map %s; %s" % (sb.get("side_to_port", "?"), sb.get("side_map", "?"),
                           sb.get("side_map_reason") or sb.get("hold_reason") or ""), oid="HOLDSIDE_" + oid)
            has2 = {n.get("attributes", {}).get("second_break_of") for n in self.m.get("nodes", [])}
            for k_, ab in enumerate([] if it["id"] in has2 else (sb.get("also_breaks") or [])):
                # same break symbol also marks another line; no inline node there in the model -> AS-READ only, no 2nd PropertyBreak
                self.asread(el, "ASREADALSO%d_%s" % (k_ + 1, oid), "also breaks line %s at %s %s (%s); sides as read: %s; basis: %s; NOT MAPPED as a PropertyBreak on %s (no inline node in the model)" % (
                    ab.get("line_id"), ab.get("at_item"), ab.get("at_px"), ab.get("where"),
                    "; ".join("%s=%s" % (kk, ab[kk]) for kk in ab if kk.endswith("_side")), ab.get("basis"), ab.get("line_id")))
                self.report["spec_break_also_breaks (AS-READ note only, not a PropertyBreak)"].append("%s also breaks %s at %s" % (it["id"], ab.get("line_id"), ab.get("at_item")))
        else:
            self.item_notes(el, it, used)
        self.obj_of[it["id"]] = oid
        self.mapped[(it["type"], cls)] += 1
        return el

    # ---------- run
    def run(self):
        d, b, m = self.d, self.b, self.m
        self.merged_bubbles, self.portful = [], set()
        pm = b.obj("Plant/PlantModel", "PlantModel1")
        tagged, pns_list, actsys = [], [], []
        by_kind = defaultdict(list)
        for n in m["nodes"]:
            by_kind[n["kind"]].append(n)
        edges = m["edges"]
        proc = [e for e in edges if e["kind"] == "process"]

        # off-page direction: off_page_connectors (sheet_ref + line), else note 'item SR-xxxx', else label
        node_lines = defaultdict(set)
        for e in proc:
            for w in ("source", "target"):
                node_lines[ep(e, w)[0]].add(e["line_id"])
        op = {}
        for n in by_kind["offpage"]:
            cand = [o for o in d["offpage"] if o.get("sheet_ref") == n.get("tag")]
            c1 = [o for o in cand if n["id"] in (o.get("note") or "")]
            c2 = [o for o in cand if o.get("line") in node_lines[n["id"]]]
            c3 = [o for o in cand if (o.get("label") or "").lower() in (n["attributes"].get("text") or "").lower()]
            pick = c1 or c2 or c3
            if len(pick) == 1 or (pick and len({(o["dir"], o["line"]) for o in pick}) == 1):
                op[n["id"]] = pick[0]
            else:
                self.report["offpage_entry_not_resolved"].append("%s %s: %d candidates" % (n["id"], n.get("tag"), len(pick)))

        piping_el = {}
        for it in d["items"]:
            if it["category"] in ("valve", "special") and (it["type"] in VALVES or it["type"] in SPECIALS):
                piping_el[sid(it["id"])] = self.piping_item_m(it)
            elif it["category"] == "offpage" and it["id"] in op and not str(op[it["id"]].get("line", "")).startswith("S"):
                el = self.offpage_item(it, op[it["id"]]["dir"])
                piping_el[sid(it["id"])] = el
        # junctions -> PipeTee (model type 'branch tee / line junction'); nodes carry no run/branch meaning
        for j in by_kind["junction"]:
            if not j["type"].startswith("branch tee"):
                self.report["junction_not_tee_typed (not mapped)"].append(j["id"]); continue
            oid = sid(j["id"])
            el = b.obj(P + "PipeTee", oid)
            if (j.get("status") or "").upper() == "HOLD":
                b.enum(el, "OnHold", ENUM_ONHOLD, "OnHold")
            self.make_nodes(el, oid, 3)
            b.pid(el, MODEL_CTX, j["id"])
            if j.get("status", "").upper() == "HOLD":
                self.hold_note(el, "node", j["id"], j.get("hold_reason"), oid="HOLD_" + oid)
            rs = j.get("run_side")
            if isinstance(rs, dict) and rs.get("run") and str(rs.get("run")).upper() != "HOLD":
                self.asread(el, "ASREADRUN_" + oid, "run line %s; branch line(s) %s (basis: %s); node order N1..N3 follows edge order only and does not state which node is run or branch"
                            % (rs.get("run"), "+".join(rs.get("branch") or []) or "HOLD", j.get("run_side_basis") or "model"))
            else:
                self.hold_note(el, "junction run side", j["id"], (rs if isinstance(rs, str) and rs else "HOLD") +
                               "; node order N1..N3 follows edge order only and does not state run or branch", oid="HOLDRUN_" + oid)
            a = j.get("attributes") or {}
            self.asread(el, "ASREAD_" + oid, "joins: %s; %s" % ("+".join(a.get("joins", [])), a.get("position_note") or ""))
            self.obj_of[j["id"]] = oid
            piping_el[oid] = el
            self.mapped[("junction (branch tee / line junction)", P + "PipeTee")] += 1

        # ---------- equipment (+ nozzles from nozzle edges, motors from driver edges, ports -> Nozzles)
        noz_of = defaultdict(list)
        for e in edges:
            if e["kind"] == "nozzle":
                noz_of[ep(e, "target")[0]].append((ep(e, "source")[0], ep(e, "target")[1], e))
        mot_of = defaultdict(list)
        for e in edges:
            if e["kind"] == "driver":
                mot_of[ep(e, "target")[0]].append(ep(e, "source")[0])
                self.edge_map[("driver", "MotorAsComponent in pump Motors")] += 1
        for it in by_kind["equipment"]:
            t = it["type"]
            if t.startswith("electric motor"):
                continue
            cls = {"static mixer": E + "StaticMixer", "centrifugal pump": E + "CentrifugalPump"}.get(t) or (E + "ProcessColumn" if t.startswith("column") else None)
            if not cls:
                self.unmapped(it); continue
            oid = sid(it["id"])
            el = b.obj(cls, oid)
            a = it.get("attributes") or {}
            used = {"name"}
            tag = it.get("tag") or ""
            b.s(el, "TagName", tag)
            mt = TAG_RE.match(tag)
            if mt:
                b.s(el, "TagNamePrefix", mt.group(1)); b.s(el, "TagNameSequenceNumber", mt.group(2)); b.s(el, "TagNameSuffix", mt.group(3))
            b.mls(el, "EquipmentDescription", a.get("name"))
            if cls == E + "CentrifugalPump":
                mm = re.match(r"^\s*([\d.]+)\s*m3/hr?\s*$", a.get("design_capacity", ""), re.I)
                if mm:
                    b.pq(el, "DesignVolumeFlowRate", mm.group(1), "Core/PhysicalQuantities.VolumeFlowRateUnit", "MetreCubedPerHour"); used.add("design_capacity")
                mot = []
                for mid in mot_of.get(it["id"], []):
                    mi = self.N[mid]
                    me = b.obj(E + "MotorAsComponent", sid(mid))
                    mp = re.match(r"^\s*([\d.]+)\s*kw\s*$", a.get("motor_power", ""), re.I)
                    if mp:
                        b.pq(me, "NominalPower", mp.group(1), "Core/PhysicalQuantities.PowerUnit", "Kilowatt"); used.add("motor_power")
                    self.trace(me, mi); self.item_notes(me, mi, {"driver_of"}); self.handled.add(mid)
                    self.mapped[(mi["type"].split(" driver")[0], E + "MotorAsComponent")] += 1
                    mot.append(me)
                b.comp(el, "Motors", mot)
            noz = []
            for nid, port, e in noz_of.get(it["id"], []):
                n = self.N[nid]
                ne = b.obj(E + "Nozzle", sid(nid))
                b.s(ne, "SubTagName", n.get("tag") or port)
                size = (n.get("attributes") or {}).get("size")
                self.make_nodes(ne, sid(nid), 1, size if (n.get("status") or "").upper() != "HOLD" else None)
                self.trace(ne, n)
                self.item_notes(ne, n, {"equipment"} | ({"size"} if SIMPLE_SIZE.match(size or "") else set()))
                if (e.get("status") or "").upper() == "HOLD" and e.get("hold_reason") != n.get("hold_reason"):
                    self.asread(ne, "ASREADE_" + sid(nid), "nozzle edge HOLD: " + (e.get("hold_reason") or ""))
                self.obj_of[nid] = sid(nid)
                self.mapped[(n["type"], E + "Nozzle")] += 1
                self.edge_map[("nozzle", "Nozzle in %s.Nozzles" % tag)] += 1
                noz.append(ne)
            if a.get("ports"):     # equipment ports in the model (pumps, X-2501) -> Nozzle, no SubTagName invented
                for k, p in enumerate(a["ports"]):
                    ne = b.obj(E + "Nozzle", "%s_PORT%d" % (oid, k + 1))
                    sub = {"ports": [p]}
                    self.port_nodes(ne, ne.get("id"), {"id": it["id"], "attributes": sub})
                    b.pid(ne, MODEL_CTX + "#ports", "%s / %s" % (it["id"], p["port"]))
                    self.asread(ne, "ASREAD_%s_PORT%d" % (oid, k + 1), "model port: %s (no nozzle mark printed)" % p["port"])
                    self.obj_of[(it["id"], p["port"])] = ne.get("id")
                    self.mapped[("equipment port (%s)" % t, E + "Nozzle")] += 1
                    noz.append(ne)
            b.comp(el, "Nozzles", noz)
            if cls == E + "ProcessColumn":
                trays = [x for x in by_kind["special"] if x["type"] == "vessel internal: trays"]
                if trays:
                    sec = b.obj(E + "SubTaggedColumnSection", oid + "_SECTION")
                    ta = []
                    for tr in trays:
                        te = b.obj(E + "ColumnTraysArrangement", sid(tr["id"]))
                        self.trace(te, tr); self.item_notes(te, tr)
                        self.mapped[(tr["type"], E + "ColumnTraysArrangement")] += 1
                        self.done_special.add(tr["id"])
                        ta.append(te)
                    b.comp(sec, "Internals", ta)
                    b.comp(el, "ColumnSections", [sec])
            self.trace(el, it)
            self.item_notes(el, it, used)
            self.obj_of[it["id"]] = oid
            self.mapped[(t, cls)] += 1
            tagged.append(el)

        # ---------- piping network: one PNS per model line, one Pipe per process edge
        assigned = {a_["item_id"]: a_["assigned_to"] for a_ in m.get("item_assignments", [])}
        line_ids = [l["line_id"] for l in m["lines"]]
        seg_items, seg_conn = defaultdict(list), defaultdict(list)
        hseg = lambda e_: e_.get("segment_id") if (e_.get("segment_status") or "").upper() == "HOLD" and e_.get("segment_id") else None
        self.el_hseg, self.hseg_info, self.seg_of = {}, {}, {}
        self.n_line_segs, self.pns_onhold, self.n_pipes_onhold = 0, [], 0
        self.pipe_flow = {}
        self.pipe_flow_basis = {}
        composed = {}
        is_src = lambda o: o in b.ids and P + "PipingSourceItem" in MI.supers_closure(b.ids[o][1])
        is_tgt = lambda o: o in b.ids and P + "PipingTargetItem" in MI.supers_closure(b.ids[o][1])
        def resolve(nid, port):
            if nid in self.N and self.N[nid]["kind"] == "equipment":
                if port:
                    hit = [v for k, v in self.obj_of.items() if isinstance(k, tuple) and k[0] == nid and (k[1] == port or re.match(re.escape(port) + r"\b", k[1]))]
                    return (hit[0], nid, port) if len(hit) == 1 else (None, nid, port)
                return None, nid, port
            return self.obj_of.get(nid), nid, port
        self.ime_of, self.open_end_lines, self.open_end_pipes = {}, defaultdict(list), defaultdict(list)
        runs = {l["line_id"]: l.get("run") or [] for l in m["lines"]}
        for it in by_kind["instrument"] + [x for x in by_kind["special"] if x["id"] not in self.obj_of]:
            pe_ = [e for e in proc if it["id"] in (ep(e, "source")[0], ep(e, "target")[0])]
            lids = {e["line_id"] for e in pe_}
            if len(pe_) == 2 and len(lids) == 1 and it["id"] in runs.get(next(iter(lids)), []):
                cls_ = "InlineMeasuringElement" if it["kind"] == "instrument" else "PipeFitting"
                oid = ("IME_" if it["kind"] == "instrument" else "FIT_") + sid(it["id"])
                el = b.obj(P + cls_, oid)
                b.s(el, "PipingComponentName", it.get("tag") or None)
                self.make_nodes(el, oid, 2)
                b.pid(el, MODEL_CTX, it["id"])
                if it["kind"] == "instrument":
                    self.asread(el, "ASREADIME_" + oid, "instrument %s %s drawn inline on line %s (model run order); exported as InlineMeasuringElement so the line is continuous; the instrument function is the ProcessInstrumentationFunction, linked by SensingLocation" % (it["id"], it.get("tag") or "", next(iter(lids))))
                    self.ime_of[it["id"]] = oid
                else:
                    self.asread(el, "ASREADFIT_" + oid, "special item %s %s (%s) drawn inline on line %s; DEXPI 2.0.1 has no class for it, so it is exported as the generic PipeFitting (Plant.xml ConcreteClass PipeFitting, supertype Piping.PipingComponent) to keep the line continuous" % (it["id"], it.get("tag") or "", it.get("type"), next(iter(lids))))
                self.obj_of[it["id"]] = oid; piping_el[oid] = el; self.handled.add(it["id"])
                self.mapped[(it["kind"] + " drawn inline", P + cls_)] += 1
        seen_pairs = {}
        pump_edges = []
        jhome = {}
        for j in by_kind["junction"]:
            c = Counter(e["line_id"] for e in proc if j["id"] in (ep(e, "source")[0], ep(e, "target")[0]) and e["line_id"])
            jhome[j["id"]] = c.most_common(1)[0][0] if c else None
        for k, e in enumerate(proc):
            lid = e["line_id"] or ""
            s_id, s_port = ep(e, "source"); t_id, t_port = ep(e, "target")
            so, _, _ = resolve(s_id, s_port); to, _, _ = resolve(t_id, t_port)
            tag = "%s %s->%s" % (lid or e.get("line_no"), s_id + ("/" + s_port if s_port else ""), t_id + ("/" + t_port if t_port else ""))
            if bool(so) != bool(to) and lid:
                good, gid, gport = (so, s_id, s_port) if so else (to, t_id, t_port)
                bid = t_id if so else s_id
                bn = self.N.get(bid, {})
                if bn and bn.get("kind") != "equipment":
                    role = "source" if (so and is_src(good)) or (to and not is_tgt(good) and is_src(good)) else ("target" if is_tgt(good) else None)
                    if role:
                        gn = self.node_for(good, gid, gport, role)
                        pe = b.obj(P + "Pipe", "%s_P%d" % (sid(lid), len(seg_conn[lid]) + 1))
                        b.ref(pe, "SourceItem" if role == "source" else "TargetItem", [good]); b.ref(pe, "SourceNode" if role == "source" else "TargetNode", [gn])
                        b.pid(pe, MODEL_CTX + "#edges", "edge %d: %s" % (m["edges"].index(e), tag))
                        self.asread(pe, "ASREADOPEN_" + pe.get("id"), "open %s end: drawn to %s %s (%s); no DEXPI piping item for it, so this Pipe end is left open" % (
                            "target" if role == "source" else "source", bid, bn.get("tag") or "", bn.get("type")))
                        seg_conn[lid].append(pe); self.open_end_lines[bid].append(lid); self.open_end_pipes[bid].append(pe)
                        if hseg(e): self.el_hseg[id(pe)] = hseg(e); self.hseg_info.setdefault(hseg(e), e)
                        self.edge_map[("process", "Pipe, one end open (other end non-piping)")] += 1
                        self.report["pipe_one_end_open (end is not a piping item)"].append("%s: open at %s" % (tag, bid))
                        if good in piping_el and good not in composed:
                            al = jhome.get(gid) or assigned.get(gid)
                            composed[good] = al if al in line_ids else lid
                            seg_items[composed[good]].append(piping_el[good])
                            if hseg(e) and composed[good] == lid: self.el_hseg[id(piping_el[good])] = hseg(e)
                        continue
            if not so or not to:
                bad = [x for x, o in ((s_id, so), (t_id, to)) if not o]
                why = ", ".join("%s (%s%s)" % (x, self.N[x]["type"] if x in self.N else "?", "; port not named" if x in self.N and self.N[x]["kind"] == "equipment" else "") for x in bad)
                self.report["process_edges_not_mapped (end is not a piping item)"].append("%s: %s" % (tag, why))
                self.edge_map[("process", "not mapped (non-piping end)")] += 1
                continue
            key = (frozenset((so, to)), s_port, t_port)
            if key in seen_pairs:
                self.report["duplicate_process_edges (one Pipe kept)"].append("%s duplicates %s" % (tag, seen_pairs[key]))
                self.edge_map[("process", "duplicate of an emitted Pipe")] += 1
                continue
            seen_pairs[key] = tag
            if not is_src(so) or not is_tgt(to):
                if is_src(to) and is_tgt(so):
                    self.report["pipe_reversed_to_match_offpage_dir"].append(tag)
                    so, to, s_id, t_id, s_port, t_port = to, so, t_id, s_id, t_port, s_port
                    e = dict(e, _reversed=True)
                else:
                    self.report["process_edges_not_mapped (end type)"].append(tag); self.edge_map[("process", "not mapped (end type)")] += 1
                    continue
            if not lid:   # pump nozzle edge (line_id ''): put in the line of the reducer it hangs on
                other = s_id if self.N[s_id]["kind"] != "equipment" else t_id
                lid = assigned.get(other) if assigned.get(other) in line_ids else next(iter(sorted(node_lines[other] - {""})), "")
                pump_edges.append("%s -> line %s (line of %s)" % (tag, lid or "?", other))
            sn = self.node_for(so, s_id, s_port, "source"); tn = self.node_for(to, t_id, t_port, "target")
            pe = b.obj(P + "Pipe", "%s_P%d" % (sid(lid or "X"), len(seg_conn[lid]) + 1))
            b.ref(pe, "SourceItem", [so]); b.ref(pe, "SourceNode", [sn])
            b.ref(pe, "TargetItem", [to]); b.ref(pe, "TargetNode", [tn])
            b.pid(pe, MODEL_CTX + "#edges", "edge %d: %s" % (m["edges"].index(e), tag))
            if (e.get("status") or "").upper() == "HOLD" and not (e.get("hold_reason") or "").startswith("line HOLD"):
                self.asread(pe, "ASREADE_" + pe.get("id"), "edge HOLD (Pipe has no OnHold): " + (e.get("hold_reason") or ""))
            if e.get("flow_direction") or e.get("type_basis"):
                self.asread(pe, "ASREADF_" + pe.get("id"), "; ".join("%s: %s" % (k_, e[k_]) for k_ in ("flow_direction", "type_basis") if e.get(k_)))
            fs_ = (e.get("flow_status") or "").upper()
            if fs_ in ("OK", "INFERRED") and e.get("_reversed"):
                self.report["flow: edge reversed for off-page direction conflicts with flow_status OK (flow not written)"].append(tag); fs_ = "CONFLICT"
            self.pipe_flow[id(pe)] = fs_
            if fs_ == "INFERRED":
                self.pipe_flow_basis[id(pe)] = e.get("flow_basis") or ""
                self.asread(pe, "INFFLOWP_" + pe.get("id"), "flow INFERRED, not drawn: " + (e.get("flow_basis") or ""))
            seg_conn[lid].append(pe)
            if hseg(e): self.el_hseg[id(pe)] = hseg(e); self.hseg_info.setdefault(hseg(e), e)
            self.edge_map[("process", "Pipe" + (" (edge status HOLD, AS-READ note; Pipe has no OnHold)" if (e.get("status") or "").upper() == "HOLD" else ""))] += 1
            for o, nid in ((so, s_id), (to, t_id)):
                if o in piping_el and o not in composed:
                    al = jhome.get(nid) or assigned.get(nid)
                    home = al if al in line_ids else lid
                    composed[o] = home
                    seg_items[home].append(piping_el[o])
                    if hseg(e) and home == lid and self.el_hseg.get(id(piping_el[o])) is None:
                        self.el_hseg[id(piping_el[o])] = hseg(e)
        self.report["pump_nozzle_edges (line_id empty)"] = pump_edges
        # tees: compose where the model's edges put them (line with most edges); not a run-side statement
        # small-bore U-lines
        sb = [e for e in edges if e["kind"] == "small_bore"]
        sb_ids = [e["line_id"] for e in sb]
        for oid, el in piping_el.items():
            if oid in composed:
                continue
            nid = next((k for k, v in self.obj_of.items() if v == oid and not isinstance(k, tuple)), None)
            al = (assigned.get(nid) or "").split("/")[0]
            if al in line_ids or al in sb_ids:
                composed[oid] = al; seg_items[al].append(el)
            else:
                composed[oid] = "UNASSIGNED"; seg_items["UNASSIGNED"].append(el)
                self.report["piping_items_on_no_line (UNASSIGNED container)"].append("%s %s (%s)" % (nid, self.N.get(nid, {}).get("type"), assigned.get(nid) or "-"))

        islands = set(m.get("islands", []))
        _bln = {b_.get("branch_id"): b_ for b_ in m.get("branches", []) if b_.get("line_no_method")}
        _LNK = ("line_no_assigned", "line_no_basis", "line_no_confidence", "line_no_method")
        rows = [dict(l, _kind="line", **({k_: _bln[l["line_id"]].get(k_) for k_ in _LNK}
                 if not l.get("line_no_method") and l["line_id"] in _bln else {})) for l in m["lines"]] + [dict(line_id=e["line_id"], line_no=e.get("line_no"), status=e["status"],
                 line_hold_reason=e.get("hold_reason"), _kind="small_bore", _e=e) for e in sb]
        if seg_items.get("UNASSIGNED"):
            rows.append({"line_id": "UNASSIGNED", "_kind": "container", "status": ""})
        csv_lines = {}
        lf = os.path.join(os.path.dirname(os.path.dirname(d["model_path"])), "lines", "lines.csv")
        if os.path.exists(lf):
            csv_lines = {r["line_id"]: r for r in csv.DictReader(open(lf, encoding="utf-8"))}
        for l in rows:
            lid = l["line_id"]
            pns = b.obj(P + "PipingNetworkSystem", sid(lid))
            ln = (l.get("line_no") or "").strip()
            meth = (l.get("line_no_method") or "").strip()
            ln_note = None
            sh = ""
            if l["_kind"] == "line" and meth:
                asg = (l.get("line_no_assigned") or "").strip()
                if meth.upper() == "HOLD":
                    ln_note = "line number HOLD; method: HOLD; basis: %s; printed text on line: %s" % (l.get("line_no_basis"), ln or "-")
                    ln = ""
                    l = dict(l, status="HOLD", line_hold_reason=l.get("line_hold_reason") or ("line number HOLD: %s" % l.get("line_no_basis")))
                    self.report["line_no HOLD (LineNumber left empty)"].append("%s: %s" % (lid, l.get("line_no_basis")))
                elif asg:
                    if meth != "read" or asg != ln:
                        ln_note = "line number ASSIGNED, not printed on this run; method: %s; basis: %s; confidence: %s" % (meth, l.get("line_no_basis"), l.get("line_no_confidence"))
                        self.report["line_no assigned (not read)"].append("%s: %s (%s)" % (lid, asg, meth))
                    ln = asg
                sh = (l.get("segment_holds") or "").strip()
                if sh:
                    self.report["line_no segment HOLD (HOLD segment is its own PipingNetworkSegment SEGH_*)"].append("%s: %s" % (lid, sh))
            mm = LINE_NO_RE.match(ln)
            size = fluid = seq = spec = ins = None
            if mm:
                size, fluid, seq, spec, ins = mm.groups()
                if ln_note and l["_kind"] == "line":
                    # number assigned, not printed on this run: size/spec in it belong to the parent line;
                    # use the size drawn on this run (lines.csv), never the parent's
                    c0 = csv_lines.get(lid) or {}
                    dsz = (c0.get("size") or "").split(" (")[0].strip()
                    dsp = (c0.get("spec") or "").split(" (")[0].strip()
                    if dsz != size:
                        self.report["assigned line number: size from drawn run, not from the number"].append("%s: number says %s, drawn %s" % (lid, size, dsz or "(none, left empty)"))
                        ln_note += "; size in the assigned number (%s) is the parent line's; NominalDiameter = drawn size on this run: %s" % (size, dsz or "none shown, left empty")
                        size = dsz or None
                        if not size:
                            nd_ = {n["id"]: n for n in self.m.get("nodes", [])}
                            vs_ = ["%s %s" % (x, (nd_[x].get("attributes") or {}).get("size")) for x in (l.get("run") or [])
                                   if x in nd_ and SIMPLE_SIZE.match(((nd_[x].get("attributes") or {}).get("size") or "").strip())]
                            if vs_:
                                ln_note += "; size printed at the valve (%s) is written as that valve's NominalDiameter only; the line's own size is not drawn, so the segment NominalDiameter stays empty" % ", ".join(vs_)
                                self.report["assigned line number: size printed only at the inline valve (valve ND, segment ND empty)"].append("%s: %s" % (lid, ", ".join(vs_)))
                    if dsp != spec:
                        ln_note += "; piping class in the assigned number (%s) is the parent line's; drawn class on this run: %s" % (spec, dsp or "none printed (see spec breaks)")
                        self.report["assigned line number: PipingClassCode from drawn run / spec breaks, not from the number"].append("%s: number says %s, drawn %s" % (lid, spec, dsp or "-"))
                        spec = dsp or None
                c = csv_lines.get(lid)
                if c and l["_kind"] == "line":
                    for k_, v_ in (("size", size), ("fluid", fluid), ("sequence", seq), ("spec", spec), ("insulation", ins)):
                        if (c.get(k_) or "").strip() and c[k_].split(" (")[0].strip() != v_:
                            self.report["line_no_parse_vs_lines.csv"].append("%s %s: %s vs %s" % (lid, k_, v_, c[k_]))
            elif ln and not ln.startswith("("):
                self.report["line_no_not_parsed"].append("%s %s" % (lid, ln))
            b.s(pns, "LineNumber", seq if self.line_number == "sequence" else (ln if mm else None))
            b.s(pns, "FluidCode", fluid); b.s(pns, "PipingClassCode", spec); b.s(pns, "InsulationType", ins)
            sm = SIMPLE_SIZE.match(size or "")
            if sm:
                b.s(pns, "NominalDiameterRepresentation", size); b.s(pns, "NominalDiameterNumericalValueRepresentation", sm.group(1))
            hold = (l.get("status") or "").upper() == "HOLD"
            hrow = next((r for r in self.hold_rows if r.get("category") == "line" and r.get("ref") == lid), None) if l["_kind"] == "line" else None
            if hrow and not hold:
                # holds.csv lists this line (e.g. no line number shown) while model lines[].status is OK: carry holds.csv
                hold = True
                l = dict(l, line_hold_reason=l.get("line_hold_reason") or hrow.get("reason"))
                self.report["line HOLD from holds.csv while model lines[].status is OK"].append("%s: %s" % (lid, hrow.get("reason")))
            if hold:
                b.enum(pns, "OnHold", ENUM_ONHOLD, "OnHold")
            _segs = self.build_segments(lid, seg_items[lid], seg_conn[lid], fluid, ins, spec, sm and size, hold)
            if l["_kind"] == "line":
                self.n_line_segs += len(_segs)
                if hold:
                    self.pns_onhold.append(lid)
            b.comp(pns, "Segments", _segs)
            pns_list.append(pns)
            if l["_kind"] == "container":
                b.ref(pns, "ReferencedNotes", [self.note("DIGITIZATION: container, not a drawn line",
                      "Piping items in model.json that are in no process edge and not assigned to a line. Lead to assign.", oid="NOTE_UNASSIGNED")])
                self.mapped[("piping items in no edge (container)", P + "PipingNetworkSystem")] += 1
                continue
            b.pid(pns, MODEL_CTX + ("#lines" if l["_kind"] == "line" else "#edges(small_bore)"), lid)
            if hold:
                self.hold_note(pns, "line" if l["_kind"] == "line" else "small_bore", lid, l.get("line_hold_reason") or l.get("hold_reason"), oid="HOLD_" + sid(lid))
            for k_ in self.hold_idx.get(("flow direction", lid), []):
                # no flow arrow drawn: segment FlowDirection stays empty, Pipe Source->Target is trace order only
                self.hold_note(pns, "flow direction", lid, self.hold_rows[k_]["reason"] + "; FlowDirection not written, Pipe Source/Target is trace order, not flow", oid="HOLDFLOW_" + sid(lid))
            if lid in islands:
                self.hold_note(pns, "connectivity", lid, "line is not tied to the main network in the model (island)", oid="HOLDISL_" + sid(lid))
            if l["_kind"] == "line":
                txt = "; ".join("%s: %s" % (k_, l[k_]) for k_ in ("line_no", "from", "to", "flow") if l.get(k_))
                self.mapped[("line", P + "PipingNetworkSystem")] += 1
            else:
                e = l["_e"]
                txt = "line_no: %s; from: %s; to: %s; members: %s" % (e.get("line_no"), e.get("from_text"), e.get("to_text"), ", ".join(e.get("members") or []))
                self.mapped[("small_bore edge (U-line)", P + "PipingNetworkSystem")] += 1
                self.edge_map[("small_bore", "PipingNetworkSystem (OnHold), members as Items, no Pipes")] += 1
            if l.get("line_weight"):
                txt += "; line_weight: %s (NOT MAPPED: no DEXPI property)" % l["line_weight"]
                self.report["line_weight (not mapped; kept in AS-READ note)"].append("%s: %s" % (lid, l["line_weight"]))
            self.asread(pns, "ASREAD_" + sid(lid), txt)
            if ln_note:
                self.asread(pns, "ASREADLN_" + sid(lid), ln_note)
            if sh:
                self.hold_note(pns, "line number (segment)", lid, "HOLD part exported as its own OnHold PipingNetworkSegment (SEGH_*, no SegmentNumber); LineNumber %s applies to the rest of the line (%s); " % (ln or "(empty)", "read on the drawing" if not ln_note else "assigned, method " + (meth or "-")) + sh, oid="HOLDSEG_" + sid(lid))

        # ---------- instrumentation (nodes kind instrument) + signal edges keyed by node id
        pif_el, sig_obj = {}, {}
        insts = [x for x in by_kind["instrument"] if x["id"] not in self.merged_bubbles]
        fblocks = [x for x in insts if not x.get("tag")]
        loc_map = lambda s: "Field" if s.lower().startswith("field") else ("CentralLocation" if s.startswith("DCS shared") else None)
        later = []
        for it in [x for x in insts if x.get("tag")]:
            a = it.get("attributes") or {}
            fl = a.get("function_letters") or ""
            if re.fullmatch(r"[A-Z]{2,4}", fl) and fl[1:] in ("E", "V"):
                later.append(it); continue
            oid = "PIF_" + sid(it["id"])
            el = b.obj(I + "ProcessInstrumentationFunction", oid)
            used = {"loop", "location"}
            if re.fullmatch(r"[A-Z]{2,5}", fl):
                b.s(el, "ProcessInstrumentationFunctionCategory", fl[0]); b.s(el, "ProcessInstrumentationFunctions", fl[1:]); used.add("function_letters")
            else:
                self.report["instrument_letters_not_parsed (AS-READ)"].append("%s %s" % (it["id"], it["tag"]))
            b.s(el, "ProcessInstrumentationFunctionNumber", a.get("loop"))
            loc = loc_map(a.get("location") or "")
            if loc:
                b.enum(el, "Location", "Plant/Enumerations.LocationClassification", loc)
            self.trace(el, it); self.item_notes(el, it, used)
            pif_el[it["tag"]] = el; sig_obj[it["id"]] = oid; self.handled.add(it["id"])
            self.mapped[("instrument", I + "ProcessInstrumentationFunction")] += 1
        for it in later:
            a = it["attributes"]; fl = a["function_letters"]; loop = a.get("loop")
            if fl.endswith("E"):
                host = pif_el.get("%sT-%s" % (fl[0], loop))
                oid = "PSGF_" + sid(it["id"])
                el = b.obj(I + "ProcessSignalGeneratingFunction", oid)
                b.s(el, "ProcessSignalGeneratingFunctionNumber", it["tag"])
                fe = [x for x in d["items"] if (x.get("attributes") or {}).get("element_of") == it["tag"]]
                sl = (d.get("sensing") or {}).get(it["tag"])
                if fe and fe[0]["id"] in self.obj_of:
                    b.ref(el, "SensingLocation", [self.obj_of[fe[0]["id"]]])
                elif sl and not self.open_end_lines.get(it["id"]) and sid(sl["line"]) + "_S1" in b.ids:
                    b.ref(el, "SensingLocation", [sid(sl["line"]) + "_S1"])
                    if sid(sl["line"]) + "_S2" in b.ids:
                        self.report["sensing_location segment ambiguous (line has several segments; S1 used)"].append("%s -> %s" % (it["tag"], sl["line"]))
                    self.asread(el, "ASREADSENSE_" + oid, "SensingLocation = segment of line %s, as read by Line Reader: %s (dexpi/sensing_locations.json)" % (sl["line"], sl["basis"]))
                    self.report["sensing_location_from_piping"].append("%s -> %s_S1 (dexpi/sensing_locations.json)" % (it["tag"], sid(sl["line"])))
                else:
                    self.report["sensing_location_unknown"].append(it["tag"])
                self.mapped[("instrument (xE element)", I + "ProcessSignalGeneratingFunction")] += 1
            else:
                host = next((pif_el[t] for t in pif_el if re.fullmatch(r"%s[A-Z]*C-%s" % (fl[0], re.escape(loop)), t)), None)
                oid = "AF_" + sid(it["id"])
                el = b.obj(I + "ActuatingFunction", oid)
                b.s(el, "ActuatingFunctionNumber", it["tag"])
                valve = next((x for x in by_kind["valve"] if x.get("tag") == it["tag"]), None)
                if valve:
                    asy = b.obj(I + "ActuatingSystem", "AS_" + sid(it["tag"]))
                    b.s(asy, "ActuatingSystemNumber", it["tag"])
                    ca = b.obj(I + "ControlledActuator", "CA_" + sid(it["tag"]))
                    fp = (valve.get("attributes") or {}).get("fail_position", "")
                    lit = {"FC": "FailClose", "FO": "FailOpen", "FL": "FailRetainPosition"}.get(fp.strip())
                    if lit:
                        b.enum(ca, "FailAction", "Plant/Enumerations.FailActionClassification", lit)
                    b.s(ca, "FailActionRepresentation", fp)
                    ovr = b.obj(I + "OperatedValveReference")
                    b.ref(ovr, "Valve", [self.obj_of.get(valve["id"])])
                    b.comp(asy, "ControlledActuator", [ca]); b.comp(asy, "OperatedValveReference", [ovr])
                    b.ref(el, "Systems", ["AS_" + sid(it["tag"])])
                    actsys.append(asy)
                    self.mapped[("control valve actuator", I + "ActuatingSystem")] += 1
                self.mapped[("instrument (xV)", I + "ActuatingFunction")] += 1
            self.trace(el, it); self.item_notes(el, it, {"function_letters", "loop", "location"})
            sig_obj[it["id"]] = oid; self.handled.add(it["id"])
            if host is None:
                self.report["xE_xV_without_host_pif"].append(it["tag"])
                host = b.obj(I + "ProcessInstrumentationFunction", "PIF_" + sid(it["id"]))
                b.s(host, "ProcessInstrumentationFunctionCategory", fl[0]); b.s(host, "ProcessInstrumentationFunctionNumber", loop)
                pif_el[it["tag"]] = host
            b.comp(host, "ProcessSignalGeneratingFunctions" if fl.endswith("E") else "ActuatingFunctions", [el])

        # SensingLocation: inline element, else the segment of each line whose Pipe ends open at the instrument
        for it in insts:
            iid = it["id"]
            locs = [self.ime_of[iid]] if iid in self.ime_of else sorted({self.seg_of.get(id(pe_)) or (sid(l) + "_S1") for l, pe_ in zip(self.open_end_lines.get(iid, []), self.open_end_pipes.get(iid, []))})
            if not locs or not it.get("tag"):
                continue
            ex_ = "PSGF_" + sid(iid)
            if ex_ in b.ids:
                el = b.ids[ex_][0]
                if el.find("References[@property='SensingLocation']") is None:
                    b.ref(el, "SensingLocation", locs[:1])
                    if it["tag"] in self.report.get("sensing_location_unknown", []):
                        self.report["sensing_location_unknown"].remove(it["tag"])
                continue
            host = pif_el.get(it["tag"])
            if host is None:
                continue
            for k_, loc in enumerate(locs):
                g = b.obj(I + "ProcessSignalGeneratingFunction", "PSGFLINK%d_%s" % (k_ + 1, sid(iid)))
                b.ref(g, "SensingLocation", [loc])
                self.asread(g, "ASREADLINK%d_%s" % (k_ + 1, sid(iid)), "added to carry SensingLocation of %s (Plant.xml ProcessSignalGeneratingFunction.SensingLocation); no separate element tag is drawn, so no number is given" % it["tag"])
                b.comp(host, "ProcessSignalGeneratingFunctions", [g])
                self.report["sensing_location_from_piping"].append("%s -> %s" % (it["tag"], loc))
                self.mapped[("instrument sensing link", I + "ProcessSignalGeneratingFunction")] += 1

        # signal off-page connectors (off_page_connectors entry with line S..)
        sig_conn = {}
        for n in by_kind["offpage"]:
            o = op.get(n["id"])
            if not o or not str(o.get("line", "")).startswith("S"):
                continue
            cls = I + ("FlowInSignalOffPageConnector" if o["dir"] == "in" else "FlowOutSignalOffPageConnector")
            oid = sid(n["id"])
            el = b.obj(cls, oid)
            txt = n["attributes"].get("text", "")
            self.text(el, "SignalConnectorDescription", txt[len(n.get("tag") or ""):].strip())
            r = b.obj(I + "SignalOffPageConnectorReferenceByNumber")
            b.s(r, "ReferencedDrawingNumber", n.get("tag"))
            b.comp(el, "ConnectorReference", [r])
            self.trace(el, n); self.item_notes(el, n, {"text"})
            sig_conn[o["line"]] = el; sig_obj[n["id"]] = oid; self.handled.add(n["id"])
            self.mapped[("off-page connector (signal, %s)" % o["dir"], cls)] += 1

        def host_of(oid):
            el = b.ids[oid][0]
            while el is not None and el.get("type") != I + "ProcessInstrumentationFunction":
                el = el.getparent()
            return el
        sig_host = defaultdict(list); conn_host = defaultdict(list)
        for e in [e for e in edges if e["kind"] == "signal"]:
            typ = e.get("signal_type") or ""
            cls = I + ("MeasuringLineFunction" if typ.startswith("impulse") else "SignalLineFunction")
            oid = "SIG_" + sid(e["line_id"])
            el = b.obj(cls, oid)
            s_id, t_id = ep(e, "source")[0], ep(e, "target")[0]
            src, tgt = sig_obj.get(s_id), sig_obj.get(t_id)
            if typ.lower().startswith("electrical"):
                b.enum(el, "SignalConveyingType", "Plant/Enumerations.SignalConveyingTypeClassification", "ElectricalSignalConveying")
            for fb in fblocks:
                mfb = re.search(r"on (\S+) input", fb["attributes"].get("function_letters", ""))
                if mfb and (e.get("target_tag") or "") == mfb.group(1) and "sqrt" in typ.lower():
                    b.s(el, "SignalProcessControlFunctions", fb["attributes"].get("text"))
                    b.pid(el, MODEL_CTX, fb["id"]); fb["_done"] = True; self.handled.add(fb["id"])
                    self.mapped[("function block (sqrt)", "SignalConveyingFunction.SignalProcessControlFunctions")] += 1
            b.ref(el, "Source", [src]); b.ref(el, "Target", [tgt])
            b.pid(el, MODEL_CTX + "#edges(signal)", e["line_id"])
            if (s_id and not src) or (t_id and not tgt):
                self.report["signal_end_node_not_mapped"].append("%s %s->%s" % (e["line_id"], s_id, t_id))
            if (e.get("status") or "").upper() == "HOLD":
                self.hold_note(el, "signal", e["line_id"], e.get("hold_reason"), oid="HOLD_SIG_" + sid(e["line_id"]))
            self.asread(el, "ASREAD_SIG_" + sid(e["line_id"]), "%s: %s -> %s; type: %s%s" % (e["line_id"], e.get("source_tag"), e.get("target_tag"), typ,
                        ("; type_basis: " + e["type_basis"]) if e.get("type_basis") else ""))
            hel = next((h for h in (host_of(x) for x in (src, tgt) if x) if h is not None), None)
            if hel is None:
                self.report["signals_without_host (not mapped)"].append(e["line_id"]); self.edge_map[("signal", "not mapped (no host)")] += 1
                continue
            sig_host[hel].append(el)
            if e["line_id"] in sig_conn:
                conn_host[hel].append(sig_conn.pop(e["line_id"]))
            self.edge_map[("signal", cls.split(".")[-1] + (" (HOLD note)" if (e.get("status") or "").upper() == "HOLD" else ""))] += 1
        for hel, els in sig_host.items():
            b.comp(hel, "SignalConveyingFunctions", els)
        for hel, els in conn_host.items():
            b.comp(hel, "SignalConnectors", els)
        for lid_, el in sig_conn.items():
            self.report["signal_connectors_without_host"].append(lid_)
        for fb in fblocks:
            if not fb.get("_done"):
                self.unmapped(fb)

        # ---------- leftovers + notes
        for it in d["items"]:
            if it["id"] in self.obj_of or it["id"] in self.handled or it["id"] in self.merged_bubbles or it["id"] in self.done_special:
                continue
            if it["category"] == "note":
                nid = self.note("General note", it["attributes"]["text"], oid="NOTE_" + sid(it["id"]))
                n = b.ids[nid][0]; self.trace(n, it)
                if (it.get("status") or "").upper() == "HOLD":
                    self.hold_note(n, "note", it["id"], it.get("hold_reason"))
                self.mapped[("model note", "Core/Note")] += 1
                continue
            nid = self.unmapped(it)
        # ---------- metadata + assembly
        tb = d.get("drawing", {})
        md = b.obj("Plant/Diagram.PlantMetaData", "PlantMetaData1")
        b.s(md, "DrawingNumber", tb.get("drawing_no"))
        self.text(md, "DrawingName", tb.get("title"))
        b.s(md, "RevisionNumber", tb.get("revision")); b.s(md, "ProjectNumber", tb.get("project_no")); b.s(md, "EnterpriseName", tb.get("owner"))
        keep = {k: tb[k] for k in ("revision_desc", "revision_date", "prior_revs", "contractor", "licensor", "based_on") if tb.get(k)}
        self.asread(md, "ASREAD_TITLEBLOCK", "; ".join("%s: %s" % kv for kv in keep.items()))
        b.comp(pm, "ActuatingSystems", actsys)
        b.comp(pm, "MetaData", [md])
        for iso in m.get("isolated_nodes") or []:
            iid = iso["id"] if isinstance(iso, dict) else iso
            oid_ = next((o for o in (self.obj_of.get(iid), sid(iid), "UNMAPPED_" + sid(iid)) if o and o in b.ids), None) or next((o for o in b.ids if o.endswith(sid(iid))), "")
            if oid_ not in b.ids and iid in self.N:
                self.unmapped(self.N[iid]); oid_ = "UNMAPPED_" + sid(iid)   # e.g. untagged function blocks folded elsewhere
            if oid_ in b.ids:
                self.hold_note(b.ids[oid_][0], "isolated node", iid, "no edge in the model", oid="HOLDISO_" + sid(iid))
            else:
                self.report["isolated_node_without_object"].append(iid)
        b.comp(pm, "Notes", self.notes)
        b.comp(pm, "PipingNetworkSystems", pns_list)
        b.comp(pm, "ProcessInstrumentationFunctions", list(pif_el.values()))
        b.comp(pm, "TaggedPlantItems", tagged)
        b.check_refs()
        self.report["reference_type_problems"] = b.problems
        for obj in list(pm.iter("Object")):      # one References element per property per object
            seen = {}
            for r in obj.findall("References"):
                k = r.get("property")
                if k in seen:
                    seen[k].set("objects", seen[k].get("objects") + " " + r.get("objects")); obj.remove(r)
                else:
                    seen[k] = r
        import datetime
        root = etree.Element("Model", name="PID_" + sid(tb.get("drawing_no", "drawing")), uri="http://pid-digitization.local/" + tb.get("drawing_no", "drawing"))
        etree.SubElement(root, "Import", prefix="Core", source="https://data.dexpi.org/models/2.0.1/Core.xml")
        etree.SubElement(root, "Import", prefix="Plant", source="https://data.dexpi.org/models/2.0.1/Plant.xml")
        em = b.obj("Core/EngineeringModel")
        b.comp(em, "ConceptualModel", [pm])
        b.dt(em, "ExportDateTime", datetime.datetime.now().replace(microsecond=0).isoformat())
        b.s(em, "OriginatingSystemName", "pid-digitization pid_to_dexpi.py (model adapter; model.json md5 %s sha256 %s)" % (d["model_md5"][:8], d["model_sha256"][:12]))
        root.append(em)
        return root

    def unmapped(self, it):
        t = "NOT MAPPED"
        a = {k: v for k, v in (it.get("attributes") or {}).items() if k not in PROVENANCE and k != "ports"}
        txt = "%s [%s] %s%s" % (it["id"], it["type"], (it.get("tag") or "") + " ", "; ".join("%s: %s" % kv for kv in a.items()))
        n = self.b.ids[self.note(t + ": " + it["type"], txt, oid="UNMAPPED_" + sid(it["id"]))][0]
        self.trace(n, it)
        if (it.get("status") or "").upper() == "HOLD":
            self.hold_note(n, "node", it["id"], it.get("hold_reason"), oid="HOLD_" + sid(it["id"]))
        self.mapped[(it["type"], "Core/Note (not mapped)")] += 1
        self.report["not_mapped_items"].append("%s %s%s" % (it["id"], it["type"], " (HOLD)" if (it.get("status") or "").upper() == "HOLD" else ""))


def finish(ex, d, root, out, args, VALIDATE, XSD, SEMANTICS):
    import datetime, subprocess, sys
    m = d["model"]
    tz = datetime.timezone(datetime.timedelta(hours=7))
    mt = datetime.datetime.fromtimestamp(d["model_mtime"], tz).strftime("%Y-%m-%d %H:%M:%S.%f")[:-4] + " UTC+7 (Asia/Bangkok)"
    st_now = os.stat(d["model_path"]).st_mtime_ns
    val = sem = ("skipped", 0)
    if not args.no_validate:
        r = subprocess.run([sys.executable, VALIDATE, XSD, out], capture_output=True, text=True)
        val = ((r.stdout + r.stderr).strip(), r.returncode)
        r2 = subprocess.run([sys.executable, SEMANTICS, out], capture_output=True, text=True)
        sem = ((r2.stdout + r2.stderr).strip(), r2.returncode)
    # node id -> DEXPI class via PersistentIdentifier(Context = model.json, Value = node id)
    carrier = defaultdict(list)
    for p in root.iter("Object"):
        if p.get("type") != "Core/PersistentIdentifier":
            continue
        ctx = p.find("Data[@property='Context']/String"); v = p.find("Data[@property='Value']/String")
        if ctx is not None and ctx.text == MODEL_CTX and v is not None:
            owner = p.getparent().getparent()
            carrier[v.text].append(owner.get("type"))
    rows = []
    tbl = defaultdict(Counter)
    for n in m["nodes"]:
        cl = carrier.get(n["id"]) or ["(none)"]
        tbl[(n["kind"], n["type"])][" + ".join(sorted(set(cl)))] += 1
    oc = Counter(e.get("type") for e in root.iter("Object"))
    L = []
    w = L.append
    w("# DEXPI export report - %s rev %s" % (m.get("job", ""), m.get("revision", "")))
    w("")
    w("- Output: `%s`" % out)
    w("- Exporter: `/workspace/dexpi/tools/pid_to_dexpi.py --source model` (+ `model_export.py`), DEXPI 2.0.1")
    w("- Source: `model/model.json` read fresh at run time; **mtime used: %s**, %d bytes, md5 `%s`, sha256 `%s`" % (mt, d["model_size"], d["model_md5"], d["model_sha256"]))
    w("- model.json mtime re-checked after write: %s" % ("unchanged" if st_now == d["model_mtime_ns"] else "**CHANGED - re-run the export**"))
    w("- Also read: `model/holds.csv` (%d rows), `job.json` (title block only), `lines/lines.csv` (cross-check of line_no parse only)" % len(d["holds"]))
    w("- Written: %s" % datetime.datetime.now(tz).strftime("%Y-%m-%d %H:%M UTC+7"))
    w("")
    w("## Validation")
    w("")
    w("| check | result |"); w("|---|---|")
    w("| XSD (`DEXPI_XML_Schema.xsd`, 2.0.1) | exit %s: %s |" % (val[1], val[0].splitlines()[-1] if val[0] else ""))
    w("| check_semantics.py | exit %s: %s |" % (sem[1], " / ".join(sem[0].splitlines()[-3:]) if sem[0] else ""))
    w("| reference type problems (exporter) | %d |" % len(ex.report.get("reference_type_problems", [])))
    w("")
    w("Total objects: %d." % sum(oc.values()))
    w("")
    w("## Nodes: model type -> DEXPI (%d nodes)" % len(m["nodes"]))
    w("")
    w("| kind | model type | n | DEXPI class (n) |"); w("|---|---|---|---|")
    for (k, t), c in sorted(tbl.items()):
        w("| %s | %s | %d | %s |" % (k, t.replace("|", "/"), sum(c.values()), "; ".join("%s (%d)" % (x, y) for x, y in c.items())))
    w("")
    w("Equipment ports in the model (pump suction/discharge, X-2501 inlet/outlet) -> %d extra `Plant/ProcessEquipment.Nozzle` (no SubTagName, port name in PersistentIdentifier + AS-READ note). Model notes: %d -> `Core/Note`." %
      (ex.mapped.get(("equipment port (centrifugal pump)", E + "Nozzle"), 0) + ex.mapped.get(("equipment port (static mixer)", E + "Nozzle"), 0), len(m.get("notes", []))))
    w("")
    w("## Edges: model kind -> DEXPI (%d edges)" % len(m["edges"]))
    w("")
    ek = Counter(e["kind"] for e in m["edges"])
    w("| kind | model n | DEXPI outcome (n) |"); w("|---|---|---|")
    for k in ek:
        w("| %s | %d | %s |" % (k, ek[k], "; ".join("%s (%d)" % (o, n) for (kk, o), n in sorted(ex.edge_map.items()) if kk == k)))
    w("")
    w("Pipe objects in output: %d. Pipes have no OnHold property (Plant.xml PipingConnection); HOLD process edges are carried by OnHold on their line's PipingNetworkSystem + segment." % oc.get(P + "Pipe", 0))
    w("")
    w("## Lines")
    w("")
    hl = ex.pns_onhold
    sb = [e for e in m["edges"] if e["kind"] == "small_bore"]
    w("| model | n | DEXPI |"); w("|---|---|---|")
    w("| lines | %d | %d PipingNetworkSystem (%d segments in all, split at HOLD line-number parts and spec breaks); %d with OnHold: %s |" % (len(m["lines"]), ex.mapped[("line", P + "PipingNetworkSystem")], ex.n_line_segs, len(hl), ", ".join(hl)))
    w("| small_bore U-lines | %d | %d PipingNetworkSystem, all OnHold, members as segment Items, no Pipes (ends are text only) |" % (len(sb), ex.mapped[("small_bore edge (U-line)", P + "PipingNetworkSystem")]))
    w("| (container) | - | UNASSIGNED system for %d piping items in no edge/line (not a drawn line) |" % len(ex.report.get("piping_items_on_no_line (UNASSIGNED container)", [])))
    w("")
    # HOLD ledger
    w("## HOLD reconciliation (holds.csv = %d rows)" % len(d["holds"]))
    w("")
    cats = Counter(r["category"] for r in d["holds"])
    car = Counter(d["holds"][k]["category"] for k in ex.hold_carrier)
    cls_by = defaultdict(Counter)
    for k, (nid, oid) in ex.hold_carrier.items():
        cls_by[d["holds"][k]["category"]][ex.b.ids[oid][1] if oid in ex.b.ids else "?"] += 1
    xml_rows = sum(1 for p in root.iter("Object") if p.get("type") == "Core/PersistentIdentifier"
                   and (p.find("Data[@property='Context']/String") is not None and p.find("Data[@property='Context']/String").text == HOLDS_CTX))
    w("| category | holds.csv | carried | carried by (HOLD Core/Note on ...) |"); w("|---|---|---|---|")
    for c, n in cats.items():
        w("| %s | %d | %d | %s |" % (c, n, car[c], "; ".join("%s (%d)" % kv for kv in cls_by[c].items())))
    w("| **total** | **%d** | **%d** | HOLD notes with holds.csv PersistentIdentifier in XML: %d |" % (len(d["holds"]), len(ex.hold_carrier), xml_rows))
    miss = [d["holds"][k] for k in range(len(d["holds"])) if k not in ex.hold_carrier]
    w("")
    w("Missing rows: %s" % ("none" if not miss else "; ".join("%s %s %s" % (r["category"], r["ref"], r["what"]) for r in miss)))
    w("")
    w("HOLD notes without a holds.csv row: %s" % ("none" if not ex.extra_hold else "; ".join(ex.extra_hold)))
    w("")
    onh = sum(1 for x in root.iter("DataReference") if x.get("data", "").endswith("OnHoldClassification.OnHold"))
    w("OnHold flags set: %d (one per PipingNetworkSystem and Segment on HOLD, plus any HOLD PipingComponent)." % onh)
    w("")
    w("Model HOLD status cross-check: nodes HOLD %d, edges HOLD %d (process %d - all inherit a line HOLD except the SR-0194 end on L21, which is the node row; small_bore %d; signal %d; nozzle %d = SR-0194 node row)." % (
        sum(1 for n in m["nodes"] if n.get("status") == "HOLD"), sum(1 for e in m["edges"] if e.get("status") == "HOLD"),
        sum(1 for e in m["edges"] if e.get("status") == "HOLD" and e["kind"] == "process"), sum(1 for e in sb if e.get("status") == "HOLD"),
        sum(1 for e in m["edges"] if e.get("status") == "HOLD" and e["kind"] == "signal"), sum(1 for e in m["edges"] if e.get("status") == "HOLD" and e["kind"] == "nozzle")))
    w("")
    w("Derived values (port derived_value): %d `DERIVED (not applied)` notes; none written to a size property." % ex.mapped[("port derived_value (note only)", "Core/Note DERIVED")])
    w("")
    w("## Not mapped")
    w("")
    w("**Model fields with no DEXPI property**: `line_weight` (main/aux by drawn thickness). DEXPI 2.0.1 `Plant.xml` has no line weight or thickness property for PipingNetworkSystem/Segment (only InsulationThickness). Kept as text in each line's AS-READ note.")
    w("")
    for k in ("not_mapped_items", "process_edges_not_mapped (end is not a piping item)", "process_edges_not_mapped (end type)",
              "signals_without_host (not mapped)", "signal_end_node_not_mapped", "signal_connectors_without_host", "offpage_entry_not_resolved", "junction_not_tee_typed (not mapped)"):
        v = ex.report.get(k)
        if v:
            w("**%s** (%d)" % (k, len(v)))
            w("")
            for x in v:
                w("- %s" % x)
            w("")
    w("## Untied lines (model islands)")
    w("")
    for lid in m.get("islands", []):
        l = next((x for x in m["lines"] if x["line_id"] == lid), {})
        w("- **%s** `%s` (%s): from %s; to %s. Exported as PipingNetworkSystem `%s` with a `connectivity` HOLD note%s; not joined to any other system." % (
            lid, l.get("line_no"), l.get("status"), l.get("from"), l.get("to"), sid(lid), " + OnHold (line HOLD)" if l.get("status") == "HOLD" else ""))
    w("")
    w("## Other exporter findings")
    w("")
    for k, v in ex.report.items():
        if v and k not in ("not_mapped_items", "process_edges_not_mapped (end is not a piping item)", "reference_type_problems"):
            w("**%s** (%d)" % (k, len(v)))
            w("")
            for x in v:
                w("- %s" % x)
            w("")
    w("## Model observations (not changed; for the Lead)")
    w("")
    w("- Edge ports are plain `source_port`/`target_port` strings (or null), not `{item_id, port}` objects; the adapter accepts both.")
    w("- `type_basis` present on %d of %d edges and %d of %d nodes." % (sum(1 for e in m["edges"] if e.get("type_basis")), len(m["edges"]),
      sum(1 for n in m["nodes"] if n.get("type_basis")), len(m["nodes"])))
    ec = os.path.join(os.path.dirname(d["model_path"]), "edges.csv")
    if os.path.exists(ec):
        w("- `edges.csv` has %d rows vs %d edges in model.json." % (sum(1 for _ in csv.DictReader(open(ec, encoding="utf-8"))), len(m["edges"])))
    w("- Spec-break side fields carried as read (AS-READ note); side_to_port is HOLD only where the model/holds.csv says so (%d breaks in model); each line is split into one PipingNetworkSegment per side of every PropertyBreak, with that side's PipingClassCode from spec_breaks side_map (AS-READ note ASREADSB_* on the segment)." % len(m.get("spec_breaks", [])))
    w("- Segments: %d for %d lines (%d extra: split at PropertyBreaks and at HOLD line-number extents); Pipes in OnHold segments: %d (line-number HOLD carried by segment OnHold, since Pipe has no OnHold)." % (ex.n_line_segs, ex.mapped[("line", P + "PipingNetworkSystem")], ex.n_line_segs - ex.mapped[("line", P + "PipingNetworkSystem")], ex.n_pipes_onhold))
    w("- Pressures (kg/cm2g) and PSV size code 3L4 are only in AS-READ notes, verbatim.")
    rep = os.path.join(os.path.dirname(os.path.abspath(out)), "export_report.md")
    open(rep, "w").write("\n".join(L) + "\n")
    print("report ->", rep)
    print("XSD:", val[0][-400:]); print("semantics:", sem[0][-600:])
    print("HOLD rows carried %d / %d; extra %d" % (len(ex.hold_carrier), len(d["holds"]), len(ex.extra_hold)))
    return val[1] or sem[1]
