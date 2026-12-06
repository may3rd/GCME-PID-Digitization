#!/usr/bin/env python3
"""sheet_export.py - per-sheet DEXPI 2.0.1 export for multi-sheet pid-digitization models
(model/model.json with nodes[].sheet, edges kind pipe/signal/nozzle/mechanical, holds[] inside the model).

Usage:  python3 sheet_export.py <job_dir> [--no-validate]
Writes  <job>/dexpi/<drawing_no>.xml + export_report_<sheet>.md for every entry of model.sheets,
copies them to <job>/deliver/. Reuses B / Exporter helpers and mapping tables of pid_to_dexpi.py and the
0002A conventions of model_export.py; neither file is modified.
Rules: every class/property/enum is checked against the 2.0.1 model files (B raises on unknown names);
tags/sizes/specs/flow written only when printed and OK; every model holds[] entry is carried by exactly
one HOLD Core/Note with PersistentIdentifier Context 'pid-digitization/model/model.json#holds'."""
import argparse, hashlib, json, os, re, shutil, subprocess, sys, datetime
from collections import Counter, defaultdict
from lxml import etree
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import pid_to_dexpi as X
import model_index as MI
from pid_to_dexpi import B, P, E, I, VALVES, SPECIALS, SIMPLE_SIZE, TAG_RE, ENUM_ONHOLD, PROVENANCE, XSD, VALIDATE, SEMANTICS
_sid0 = X.sid
def sid(x):
    """model ids start with a digit (e.g. 0003-SR-0025): prefix 'M' to make a valid xs:ID"""
    r = _sid0(x)
    return "M" + r if r[:1].isdigit() else r
X.sid = sid

CTX = "pid-digitization/model/model.json"
HCTX = CTX + "#holds"
LINE_NO_RE = re.compile(r'^(\d+(?:-\d+/\d+)?"|\d+/\d+"|\d*½")-([A-Z][A-Z0-9]*)-(\d+-\d+)-([A-Z0-9]+)-([A-Z]+)$')
TYPES = dict(VALVES); TYPES.update(SPECIALS)
TYPES.update({"control valve body": P + "OperatedValve", "pressure safety valve body (angle)": P + "SafetyValveOrFitting",
              "T-type strainer": P + "Strainer", "orifice plate (FE)": P + "FlowMeasuringElement",
              "restriction orifice / orifice plate (FE)": P + "FlowMeasuringElement"})
GENERIC = {"sample connection": P + "PipeFitting"}          # inline specials with no DEXPI 2.0.1 class
NNODES = {P + "BlindFlange": 1, P + "FlowInPipeOffPageConnector": 1, P + "FlowOutPipeOffPageConnector": 1, P + "PipeTee": 3}
FLOW_OK = ("OK", "INFERRED")
up = lambda s: (s or "").upper()


def pipe_flow(e):
    """drawn / inferred / hold. Anything other than flow 'from->to' with status OK|INFERRED is flow HOLD."""
    if (e.get("flow") or "") == "from->to" and up(e.get("flow_status")) in FLOW_OK:
        return up(e["flow_status"])
    return "HOLD"


class SheetExporter(X.Exporter):
    def __init__(self, m, sheet, job, as_read=True):
        self.m, self.sheet, self.job = m, sheet, job
        on = lambda x: str(x.get("sheet", "")).split("/")[0] == sheet
        self.nodes_s = [n for n in m["nodes"] if on(n)]
        self.edges_s = [e for e in m["edges"] if on(e)]
        self.lines_s = [l for l in m["lines"] if on(l)]
        self.N = {n["id"]: n for n in m["nodes"]}
        d = {"items": self.nodes_s, "ctx_items": CTX}
        super().__init__(d, "sequence", as_read)
        self.carrier = {}            # model id / (node,port) / edge id -> DEXPI object id that carries its notes
        self.port_node = {}
        self.portful = set()
        self.stats = Counter()
        self.hold_log = []           # (holds index, hold id, carrier oid)

    # ---------- helpers
    def asread(self, el, oid, text):
        if self.as_read and text:
            self.b.ref(el, "ReferencedNotes", [self.note("AS-READ", text, oid=oid)])

    def attrs_text(self, it, used=()):
        a = {k: v for k, v in (it.get("attributes") or {}).items() if k not in PROVENANCE and k not in used and k != "ports" and v not in (None, "", [], {})}
        return "; ".join("%s: %s" % (k, json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v) for k, v in a.items())

    def std(self, el, it, used=()):
        self.trace(el, it)
        self.asread(el, "ASREAD_" + sid(it["id"]), self.attrs_text(it, used))
        self.carrier[it["id"]] = el.get("id")
        self.obj_of[it["id"]] = el.get("id")

    def nodes_for(self, el, oid, it, n, size=None):
        ports = (it.get("attributes") or {}).get("ports") or []
        if ports:
            ns = []
            for k, p in enumerate(ports):
                node = self.b.obj(P + "PipingNode", "%s_N%d" % (oid, k + 1))
                self.b.pid(node, CTX + "#ports", "%s / %s" % (it["id"], p["port"]))
                sz = (p.get("size") or "").strip(); mm = SIMPLE_SIZE.match(sz)
                if up(p.get("status")) != "HOLD" and mm:
                    self.b.s(node, "NominalDiameterRepresentation", sz); self.b.s(node, "NominalDiameterNumericalValueRepresentation", mm.group(1))
                ns.append(node); self.carrier[(it["id"], p["port"])] = node.get("id")
            self.b.comp(el, "Nodes", ns); self.nodes[oid] = [x.get("id") for x in ns]; self.portful.add(oid)
        else:
            self.make_nodes(el, oid, n, size)

    def node_for(self, oid, role):
        if oid in self.portful:   # 0002A convention: edge does not name the port -> item ref only
            self.report["pipe end at port-ful item, port not named by the edge (SourceItem/TargetItem only, no node)"].append("%s (%s)" % (oid, role))
            return None
        ns = self.nodes.get(oid, []); k = self.node_used[oid]
        if k < len(ns):
            self.node_used[oid] += 1; return ns[k]
        self.report["more pipe ends than nodes (item ref only)"].append("%s (%s)" % (oid, role))
        return None

    def unmapped(self, it, why=""):
        n = self.b.ids[self.note("NOT MAPPED: " + it["type"], "%s [%s] %s %s%s" % (it["id"], it["type"], it.get("tag") or "", self.attrs_text(it), ("; " + why) if why else ""),
                                 oid="UNMAPPED_" + sid(it["id"]))][0]
        self.trace(n, it); self.carrier[it["id"]] = n.get("id")
        self.mapped[(it["type"], "Core/Note (not mapped)")] += 1
        self.report["not mapped (Core/Note NOT MAPPED)"].append("%s %s %s%s" % (it["id"], it["type"], it.get("tag") or "", (" - " + why) if why else ""))

    # ---------- run
    def run(self):
        b, m = self.b, self.m
        pm = b.obj("Plant/PlantModel", "PlantModel1")
        byk = defaultdict(list)
        for n in self.nodes_s:
            byk[n["kind"]].append(n)
        pipes = [e for e in self.edges_s if e["kind"] == "pipe"]
        opc = {o["id"]: o for o in m.get("off_page_connectors", []) if o.get("sheet") == self.sheet}
        sig_opc_items = {s["item_id"] for s in m.get("signal_connectors", [])}
        sig_opc_items |= {n["id"] for n in byk["offpage"] if any(o.get("kind") == "signal" and o.get("text", "").upper() in n["attributes"].get("text", "").upper()
                          and o.get("sheet_ref") == n.get("tag") for o in opc.values())
                          and not any(n["id"] in (e["source"], e["target"]) for e in pipes)}
        tagged, piping_el = [], {}
        # ----- piping items
        psv_tags = set()
        # inline instruments: exactly 2 pipes of one line end at the bubble -> InlineMeasuringElement (line stays continuous)
        inline = []
        for x in byk["instrument"]:
            pe_ = [e for e in pipes if x["id"] in (e["source"], e["target"])]
            if len(pe_) == 2 and len({e.get("line_id") for e in pe_}) == 1 and pe_[0].get("line_id"):
                inline.append(x)
        for it in byk["valve"] + byk["special"] + byk["spec_break"] + byk["junction"] + inline:
            t = it["type"]; oid = sid(it["id"])
            if it in inline:
                oid = "IME_" + oid
            cls = (P + "InlineMeasuringElement" if it in inline else None) or TYPES.get(t) or (P + "PropertyBreak" if it["kind"] == "spec_break" else None) or (P + "PipeTee" if it["kind"] == "junction" else None)
            if not cls:
                cls = next((v for k, v in GENERIC.items() if t.startswith(k)), None)
                if not cls and any(it["id"] in (e["source"], e["target"]) for e in pipes):
                    cls = P + "PipeFitting"
                if not cls:
                    self.unmapped(it, "not on any pipe; no DEXPI 2.0.1 class"); continue
                generic = True
            else:
                generic = False
            el = b.obj(cls, oid)
            tag = (it.get("tag") or "").strip()
            if cls == P + "SafetyValveOrFitting":
                b.s(el, "PositionNumber", tag); psv_tags.add(tag)
            elif tag and MI.prop(cls, "PipingComponentNumber"):
                b.s(el, "PipingComponentNumber", tag)
            if up(it.get("status")) == "HOLD" and MI.prop(cls, "OnHold"):
                b.enum(el, "OnHold", ENUM_ONHOLD, "OnHold")
            if cls == P + "PropertyBreak":
                b.enum(el, "PipingClassBreak", "Plant/Enumerations.PipingClassBreakClassification", "PipingClassBreak")
            size = (it.get("attributes") or {}).get("size")
            self.nodes_for(el, oid, it, NNODES.get(cls, 2), size if cls != P + "PipeReducer" else None)
            if it in inline:   # PIF of the same bubble gets the ASREAD_ note; here only trace + obj_of for the pipe ends
                self.trace(el, it); self.obj_of[it["id"]] = el.get("id")
            else:
                self.std(el, it, {"size"} if SIMPLE_SIZE.match(size or "") and cls != P + "PipeReducer" else ())
            if generic:
                self.asread(el, "ASREADFIT_" + oid, "%s %s (%s) drawn inline; DEXPI 2.0.1 has no class for it, exported as generic PipeFitting" % (it["id"], tag, t))
                self.report["specials exported as generic PipeFitting (no DEXPI class)"].append("%s %s (%s)" % (it["id"], tag, t))
            if (it.get("attributes") or {}).get("location_status", "").upper().startswith("INFERRED"):
                b.ref(el, "ReferencedNotes", [self.note("INFERRED", "%s location %s: %s" % (it["id"], it["attributes"]["location_status"], it["attributes"].get("note", "")), oid="INFLOC_" + oid)])
                self.report["items with INFERRED-LOCATION (INFERRED note)"].append(it["id"])
            if it in inline:
                self.asread(el, "ASREADIME_" + oid, "instrument %s %s drawn inline on line %s; exported as InlineMeasuringElement so the line is continuous; the instrument function is the ProcessInstrumentationFunction" % (it["id"], tag, next(e.get("line_id") for e in pipes if it["id"] in (e["source"], e["target"]))))
                self.report["inline instruments exported as InlineMeasuringElement"].append("%s %s" % (it["id"], tag))
            piping_el[oid] = el
            self.mapped[(t, cls)] += 1
        for it in byk["line_end"]:
            if it["type"] == "blind end":
                el = b.obj(P + "BlindFlange", sid(it["id"])); self.make_nodes(el, sid(it["id"]), 1)
                self.std(el, it); piping_el[el.get("id")] = el; self.mapped[(it["type"], P + "BlindFlange")] += 1
            else:
                self.report["line ends with no DEXPI item (Pipe end left open)"].append("%s %s: %s" % (it["id"], it["type"], it["attributes"].get("description", "")))
        for it in byk["offpage"]:
            if it["id"] in sig_opc_items:
                continue
            d_ = it["attributes"].get("direction")
            el = self.offpage_item(it, d_)
            self.carrier[it["id"]] = el.get("id"); piping_el[el.get("id")] = el
            if up(it.get("status")) == "HOLD":
                self.report["off-page connectors with HOLD"].append("%s %s" % (it["id"], it.get("tag")))
        # ----- equipment
        mot_of = defaultdict(list); noz_of = defaultdict(list)
        for e in self.edges_s:
            if e["kind"] == "mechanical":
                mot_of[e["source"]].append(e["target"]); self.stats["edge mechanical -> MotorAsComponent"] += 1
            elif e["kind"] == "tag_to_body":
                self.stats["edge tag_to_body -> ActuatingSystem.OperatedValveReference / bubble merge"] += 1
            elif e["kind"] == "nozzle":
                noz_of[e["target"]].append(e["source"]); self.stats["edge nozzle -> Nozzle"] += 1
        motors = {x for v in mot_of.values() for x in v}
        self.pump_noz = {}
        for it in byk["equipment"]:
            if it["id"] in motors:
                continue
            t = it["type"]
            cls = {"centrifugal pump": E + "CentrifugalPump"}.get(t) or (E + "Vessel" if "drum" in t or "vessel" in t else None)
            if not cls:
                self.unmapped(it, "equipment type has no mapping"); continue
            oid = sid(it["id"]); el = b.obj(cls, oid); a = it.get("attributes") or {}
            tag = it.get("tag") or ""
            b.s(el, "TagName", tag)
            mt = TAG_RE.match(tag)
            if mt:
                b.s(el, "TagNamePrefix", mt.group(1)); b.s(el, "TagNameSequenceNumber", mt.group(2)); b.s(el, "TagNameSuffix", mt.group(3))
            b.mls(el, "EquipmentDescription", a.get("name"))
            used = {"name"}
            if cls == E + "CentrifugalPump":
                mm = re.match(r"^\s*([\d.]+)\s*m3/hr?\s*$", a.get("design_capacity", ""), re.I)
                if mm:
                    b.pq(el, "DesignVolumeFlowRate", mm.group(1), "Core/PhysicalQuantities.VolumeFlowRateUnit", "MetreCubedPerHour"); used.add("design_capacity")
                mot = []
                for mid in mot_of.get(it["id"], []):
                    mi = self.N[mid]; me = b.obj(E + "MotorAsComponent", sid(mid))
                    mp = re.match(r"^\s*([\d.]+)\s*kw\s*$", (mi.get("attributes") or {}).get("motor_power", ""), re.I)
                    if mp:
                        b.pq(me, "NominalPower", mp.group(1), "Core/PhysicalQuantities.PowerUnit", "Kilowatt")
                    self.std(me, mi, {"motor_power"} if mp else ())
                    for p in (mi.get("attributes") or {}).get("ports") or []:
                        self.carrier[(mid, p["port"])] = me.get("id")
                    self.mapped[("electric motor driver", E + "MotorAsComponent")] += 1; mot.append(me)
                b.comp(el, "Motors", mot)
            noz = []
            for nid in noz_of.get(it["id"], []):
                n = self.N[nid]; ne = b.obj(E + "Nozzle", sid(nid))
                b.s(ne, "SubTagName", n.get("tag"))
                size = (n.get("attributes") or {}).get("size")
                self.make_nodes(ne, sid(nid), 1, size if up(n.get("status")) != "HOLD" else None)
                self.std(ne, n, {"equipment"} | ({"size"} if SIMPLE_SIZE.match(size or "") else set()))
                piping_el[sid(nid)] = None   # nozzle is a piping end, composed in equipment
                self.mapped[(n["type"], E + "Nozzle")] += 1; noz.append(ne)
            # pipes drawn to the pump body: one Nozzle per pipe end so the Pipe can terminate (no SubTagName, no size)
            for e in pipes:
                for w in ("source", "target"):
                    if e[w] == it["id"]:
                        k = len([x for x in noz if x.get("id").startswith(oid + "_NZ")]) + 1
                        ne = b.obj(E + "Nozzle", "%s_NZ%d" % (oid, k)); self.make_nodes(ne, ne.get("id"), 1)
                        b.pid(ne, CTX + "#edges", "%s %s end" % (e["id"], w))
                        self.asread(ne, "ASREAD_%s_NZ%d" % (oid, k), "pipe %s (%s) drawn to the %s body; no nozzle mark or size printed; Nozzle created only so the Pipe can terminate" % (e["id"], e.get("line_id"), tag))
                        self.pump_noz[(e["id"], w)] = ne.get("id"); noz.append(ne)
                        self.mapped[("pipe end at pump body", E + "Nozzle (no SubTagName)")] += 1
            for p in a.get("ports") or []:
                self.carrier[(it["id"], p["port"])] = oid
                self.report["equipment ports not exported as Nozzle (shaft coupling to motor; HOLD carried on the pump)"].append("%s %s" % (it["id"], p["port"]))
            b.comp(el, "Nozzles", noz)
            self.std(el, it, used)
            self.mapped[(t, cls)] += 1; tagged.append(el)

        # ----- pipes
        is_src = lambda o: o in b.ids and P + "PipingSourceItem" in MI.supers_closure(b.ids[o][1])
        is_tgt = lambda o: o in b.ids and P + "PipingTargetItem" in MI.supers_closure(b.ids[o][1])
        seg_conn = defaultdict(list); home = {}; self.pipe_info = {}; self.open_at = defaultdict(list)
        for e in pipes:
            lid = e["line_id"]
            def res(w):
                x = e[w]
                if (e["id"], w) in self.pump_noz:
                    return self.pump_noz[(e["id"], w)]
                return self.obj_of.get(x) if x in self.obj_of and self.obj_of[x] in b.ids and b.ids[self.obj_of[x]][1] != "Core/Note" else None
            so, to = res("source"), res("target")
            rev = False
            if (so and not is_src(so)) or (to and not is_tgt(to)):
                if (not so or is_tgt(so)) and (not to or is_src(to)):
                    so, to, rev = to, so, True
                    self.report["Pipe Source/Target reversed to fit off-page connector direction"].append("%s %s" % (e["id"], lid))
            if not so and not to:
                self.report["pipe edges not mapped (no piping item at either end)"].append(e["id"]); continue
            pe = b.obj(P + "Pipe", "%s_P%d" % (sid(lid), len(seg_conn[lid]) + 1))
            if so:
                b.ref(pe, "SourceItem", [so]); b.ref(pe, "SourceNode", [self.node_for(so, "source")])
            if to:
                b.ref(pe, "TargetItem", [to]); b.ref(pe, "TargetNode", [self.node_for(to, "target")])
            b.pid(pe, CTX + "#edges", "%s: %s -> %s" % (e["id"], e["source"], e["target"]))
            for w, o in (("source", so), ("target", to)):
                if not o:
                    x = e[w if not rev else ("target" if w == "source" else "source")]
                    n = self.N.get(x, {})
                    self.asread(pe, "ASREADOPEN%s_%s" % (w[0].upper(), pe.get("id")), "open %s end: drawn to %s %s (%s); no DEXPI piping item, Pipe end left open" % (w, x, n.get("tag") or "", n.get("type")))
                    self.open_at[x].append(pe); self.carrier.setdefault(x, pe.get("id"))
            fl = pipe_flow(e)
            if rev and fl in FLOW_OK:
                fl = "HOLD"; self.report["flow stated against reversed Pipe (treated as HOLD)"].append(e["id"])
            self.pipe_info[pe.get("id")] = dict(e=e, flow=fl, lid=lid)
            txt = "; ".join("%s: %s" % (k, e[k]) for k in ("size", "spec", "flow", "flow_status", "flow_basis", "line_weight") if e.get(k))
            self.asread(pe, "ASREADE_" + pe.get("id"), txt)
            if fl == "INFERRED":
                self.asread(pe, "INFFLOWP_" + pe.get("id"), "flow INFERRED, not drawn: " + (e.get("flow_basis") or self.line_of(lid).get("flow_basis") or self.line_of(lid).get("flow_inferred_from") or "-"))
            seg_conn[lid].append(pe); self.carrier[e["id"]] = pe.get("id")
            for o in (so, to):
                if o and o in piping_el and piping_el[o] is not None and o not in home:
                    home[o] = lid
            self.stats["edge pipe -> Pipe"] += 1
        seg_items = defaultdict(list)
        for o, el in piping_el.items():
            if el is None:
                continue
            seg_items[home.get(o, "UNASSIGNED")].append(el)
            if o not in home:
                self.report["piping items on no pipe (UNASSIGNED PipingNetworkSystem)"].append(o)
        # ----- lines -> PNS -> segments
        pns_list = []; self.seg_flow = Counter(); self.holdflow = []; self.pns_of = {}; self.seg_of = {}
        lids = [self.lid(l) for l in self.lines_s] + (["UNASSIGNED"] if seg_items.get("UNASSIGNED") else [])
        for lid in lids:
            l = self.line_of(lid)
            pns = b.obj(P + "PipingNetworkSystem", sid(lid)); self.pns_of[lid] = pns.get("id"); self.carrier[lid] = pns.get("id")
            ln = (l.get("line_no") or "").strip()
            mm = LINE_NO_RE.match(ln) if up(ln) != "HOLD" else None
            if mm:
                size, fluid, seq, spec, ins = mm.groups()
                b.s(pns, "LineNumber", seq); b.s(pns, "FluidCode", fluid); b.s(pns, "PipingClassCode", spec); b.s(pns, "InsulationType", ins)
                sm = SIMPLE_SIZE.match(size)
                if sm:
                    b.s(pns, "NominalDiameterRepresentation", size); b.s(pns, "NominalDiameterNumericalValueRepresentation", sm.group(1))
            else:
                if ln and up(ln) != "HOLD":
                    self.report["line_no not parsed (LineNumber empty, AS-READ)"].append("%s %s" % (lid, ln))
                fc = (l.get("fluid") or "").strip()
                if fc and up(fc) != "HOLD" and re.fullmatch(r"[A-Z]{1,4}", fc):
                    b.s(pns, "FluidCode", fc)
            if up(l.get("status")) == "HOLD":
                b.enum(pns, "OnHold", ENUM_ONHOLD, "OnHold")
            if lid != "UNASSIGNED":
                b.pid(pns, CTX + "#lines", lid)
            segs = self.segments(lid, seg_items[lid], seg_conn[lid])
            b.comp(pns, "Segments", segs)
            keys = ("kind", "line_no", "line_no_assigned", "line_no_basis", "size", "fluid", "fluid_description", "spec", "insulation", "from", "to",
                    "flow_direction", "flow_status", "flow_basis", "flow_inferred_from", "flow", "spec_breaks", "line_weight", "segment_holds", "note")
            self.asread(pns, "ASREAD_" + sid(lid), "; ".join("%s: %s" % (k, l[k]) for k in keys if l.get(k) not in (None, "", [], {})))
            pfl = [self.pipe_info[p.get("id")]["flow"] for p in seg_conn[lid]]
            if "HOLD" in pfl or up(l.get("flow_status")) not in ("", "OK", "INFERRED"):
                self.holdflow.append(lid)
            for sb in m.get("spec_breaks", []):
                if sb.get("sheet") == self.sheet and lid in self.sb_lines(sb):
                    self.asread(pns, "ASREADSB_%s_%s" % (sid(sb["id"]), sid(lid)), "spec break %s at %s: %s (status %s)" % (sb["id"], sb.get("tick_point_px"), sb.get("specs_as_read"), sb.get("status")))
            if lid == "UNASSIGNED":
                b.ref(pns, "ReferencedNotes", [self.note("DIGITIZATION: container, not a drawn line", "piping items in no pipe edge of the model", oid="NOTE_UNASSIGNED")])
            pns_list.append(pns); self.mapped[("line (%s)" % l.get("kind", "container"), P + "PipingNetworkSystem")] += 1
        for lid in self.holdflow:
            self.b.ref(b.ids[self.pns_of[lid]][0], "ReferencedNotes", [self.note("HOLD", "flow direction HOLD on %s: %d of %d Pipes have no drawn/inferred flow (flow not 'from->to' with status OK/INFERRED); FlowDirection not written, Pipe Source/Target is trace order" % (
                lid, sum(1 for p in seg_conn[lid] if self.pipe_info[p.get("id")]["flow"] == "HOLD"), len(seg_conn[lid])), oid="HOLDFLOW_" + sid(lid))])

        # ----- instrumentation
        pif = {}; sig_obj = {}; actsys = []
        insts = [x for x in byk["instrument"] if x.get("tag") not in psv_tags]
        for x in byk["instrument"]:
            if x.get("tag") in psv_tags:
                o = next(k for k, v in self.obj_of.items() if self.N.get(k, {}).get("tag") == x["tag"] and self.N[k]["kind"] == "valve")
                el = b.ids[self.obj_of[o]][0]; self.trace(el, x)
                self.asread(el, "ASREAD_" + sid(x["id"]), "bubble %s: %s" % (x["id"], self.attrs_text(x)))
                self.carrier[x["id"]] = el.get("id"); sig_obj[x["id"]] = el.get("id"); self.mapped[("instrument bubble of PSV", "merged into SafetyValveOrFitting")] += 1
        later = []
        for it in insts:
            a = it.get("attributes") or {}; fl = a.get("function_letters") or ""
            if re.fullmatch(r"[A-Z]{2,4}", fl) and fl[-1] in "EV" and len(fl) <= 3 and fl[1:] in ("E", "V", "DV", "DE"):
                later.append(it); continue
            oid = "PIF_" + sid(it["id"]); el = b.obj(I + "ProcessInstrumentationFunction", oid)
            if re.fullmatch(r"[A-Z]{2,5}", fl):
                b.s(el, "ProcessInstrumentationFunctionCategory", fl[0]); b.s(el, "ProcessInstrumentationFunctions", fl[1:])
            b.s(el, "ProcessInstrumentationFunctionNumber", a.get("loop"))
            loc = a.get("location") or ""
            if loc.lower().startswith("field"):
                b.enum(el, "Location", "Plant/Enumerations.LocationClassification", "Field")
            self.std(el, it, {"function_letters", "loop"}); pif[it["tag"]] = el; sig_obj[it["id"]] = oid
            self.mapped[("instrument", I + "ProcessInstrumentationFunction")] += 1
        for it in later:
            a = it["attributes"]; fl = a["function_letters"]; loop = a.get("loop")
            hosts = [t for t in pif if t.split("-", 1)[-1] == loop and t[0] == fl[0]]
            host = pif.get("%sT-%s" % (fl[:-1], loop))
            if host is None:
                host = next((pif[t] for t in hosts if re.match(r"^[A-Z]+C-", t)), None)
            if host is None and hosts:
                host = pif[hosts[0]]
            if fl.endswith("E"):
                oid = "PSGF_" + sid(it["id"]); el = b.obj(I + "ProcessSignalGeneratingFunction", oid)
                b.s(el, "ProcessSignalGeneratingFunctionNumber", it["tag"])
                fe = next((k for k, v in self.obj_of.items() if self.N.get(k, {}).get("tag") == it["tag"] and self.N[k]["kind"] in ("special", "valve")), None)
                if fe:
                    b.ref(el, "SensingLocation", [self.obj_of[fe]])
                self.mapped[("instrument (xE)", I + "ProcessSignalGeneratingFunction")] += 1
            else:
                oid = "AF_" + sid(it["id"]); el = b.obj(I + "ActuatingFunction", oid)
                b.s(el, "ActuatingFunctionNumber", it["tag"])
                tb = next((e["target"] for e in self.edges_s if e["kind"] == "tag_to_body" and e["source"] == it["id"]), None)
                v = self.N.get(tb) or next((n for n in byk["valve"] if n.get("tag") == it["tag"]), None)
                if v and v["id"] in self.obj_of:
                    asy = b.obj(I + "ActuatingSystem", "AS_" + sid(it["tag"])); b.s(asy, "ActuatingSystemNumber", it["tag"])
                    ovr = b.obj(I + "OperatedValveReference"); b.ref(ovr, "Valve", [self.obj_of[v["id"]]])
                    b.comp(asy, "OperatedValveReference", [ovr]); b.ref(el, "Systems", [asy.get("id")]); actsys.append(asy)
                    sig_obj.setdefault(v["id"], oid)      # signal lines that end at the valve body -> its actuating function
                    self.mapped[("control valve actuator", I + "ActuatingSystem")] += 1
                self.mapped[("instrument (xV)", I + "ActuatingFunction")] += 1
            self.std(el, it, {"function_letters", "loop"}); sig_obj[it["id"]] = oid
            if host is None:
                host = b.obj(I + "ProcessInstrumentationFunction", "PIF_" + sid(it["id"]))
                b.s(host, "ProcessInstrumentationFunctionCategory", fl[0]); b.s(host, "ProcessInstrumentationFunctionNumber", loop)
                pif["_" + it["tag"]] = host; self.report["xE/xV bubble without host PIF (own PIF created, no function letters invented)"].append(it["tag"])
            b.comp(host, "ProcessSignalGeneratingFunctions" if fl.endswith("E") else "ActuatingFunctions", [el])
        # instruments on a pipe end (tap points): SensingLocation = segment of that Pipe
        for it in byk["instrument"]:
            if it["id"] not in self.open_at:
                continue
            host = pif.get(it.get("tag"))
            for k, pe in enumerate(self.open_at[it["id"]]):
                if host is None or pe.get("id") not in self.seg_of:
                    continue
                g = b.obj(I + "ProcessSignalGeneratingFunction", "PSGFLINK%d_%s" % (k + 1, sid(it["id"])))
                b.ref(g, "SensingLocation", [self.seg_of[pe.get("id")]])
                self.asread(g, "ASREADLINK%d_%s" % (k + 1, sid(it["id"])), "added to carry SensingLocation of %s (pipe %s ends at the bubble); no element tag drawn" % (it["tag"], pe.get("id")))
                b.comp(host, "ProcessSignalGeneratingFunctions", [g]); self.mapped[("instrument tap on pipe", I + "ProcessSignalGeneratingFunction")] += 1
        # signal off-page connectors
        sig_conn = {}
        for n in byk["offpage"]:
            if n["id"] not in sig_opc_items:
                continue
            d_ = n["attributes"].get("direction")
            cls = I + ("FlowInSignalOffPageConnector" if d_ == "in" else "FlowOutSignalOffPageConnector")
            el = b.obj(cls, sid(n["id"])); txt = n["attributes"].get("text", "")
            self.text(el, "SignalConnectorDescription", re.sub(r"\s*/\s*" + re.escape(n.get("tag") or "") + r"$", "", txt).replace(" / ", " "))
            r = b.obj(I + "SignalOffPageConnectorReferenceByNumber"); b.s(r, "ReferencedDrawingNumber", n.get("tag")); b.comp(el, "ConnectorReference", [r])
            self.std(el, n, {"text"}); sig_obj[n["id"]] = el.get("id"); sig_conn[n["id"]] = el
            self.mapped[("off-page connector (signal, %s)" % d_, cls)] += 1
        tagmap = {n.get("tag"): n["id"] for n in self.nodes_s if n.get("tag") and n["id"] in sig_obj}
        def host_of(oid):
            el = b.ids[oid][0]
            while el is not None and el.get("type") != I + "ProcessInstrumentationFunction":
                el = el.getparent()
            return el
        sig_host = defaultdict(list); conn_host = defaultdict(list)
        for e in [e for e in self.edges_s if e["kind"] == "signal"]:
            typ = e.get("signal_type") or ""
            cls = I + ("MeasuringLineFunction" if typ.startswith("impulse") else "SignalLineFunction")
            oid = "SIG_" + sid(e["id"]); el = b.obj(cls, oid)
            ends = []
            for w, tx in (("source", "from_text"), ("target", "to_text")):
                x = e[w]; o = sig_obj.get(x)
                if not o and self.N.get(x, {}).get("kind") == "signal_end":
                    t_ = (self.N[x]["attributes"].get("text") or "").strip()
                    o = sig_obj.get(tagmap.get(t_))
                    if not o and t_.startswith("OPC"):
                        o = next((v.get("id") for k, v in sig_conn.items()), None) if len(sig_conn) == 1 else None
                    if o:
                        self.report["signal terminal resolved by its printed tag text"].append("%s %s -> %s" % (e["id"], t_, o))
                    else:
                        self.report["signal end not resolved (reference left empty, text in AS-READ)"].append("%s %s: %s" % (e["id"], w, t_))
                elif not o and x in self.obj_of:
                    o = self.obj_of[x]    # e.g. tap point that is a pipe node / valve body without actuating function
                ends.append(o)
            if typ.lower().startswith("electrical"):
                b.enum(el, "SignalConveyingType", "Plant/Enumerations.SignalConveyingTypeClassification", "ElectricalSignalConveying")
            for w, o in zip(("Source", "Target"), ends):
                want = I + "SignalConveyingFunction" + w
                if o and want not in MI.supers_closure(b.ids[o][1]):
                    self.report["signal end at a non-instrument object (tap / pipe node; reference left empty, id in AS-READ)"].append("%s %s -> %s" % (e["id"], w, o)); o = None
                b.ref(el, w, [o])
            b.pid(el, CTX + "#edges", e["id"])
            self.asread(el, "ASREAD_" + oid, "%s: %s -> %s; type: %s" % (e["id"], e.get("from_text"), e.get("to_text"), typ))
            self.carrier[e["id"]] = oid
            hel = next((h for h in (host_of(x) for x in ends if x and x in b.ids) if h is not None), None)
            if hel is None:
                hel = next(iter(pif.values()), None); self.report["signal lines with no PIF at either end (hosted in first PIF)"].append(e["id"])
            sig_host[hel].append(el)
            for x in (e["source"], e["target"]):
                xs = [x, tagmap.get((self.N.get(x, {}).get("attributes") or {}).get("text", "").strip())]
                for k in list(sig_conn):
                    if k in xs or (self.N.get(x, {}).get("kind") == "signal_end" and self.N[x]["attributes"].get("text", "").startswith("OPC")):
                        conn_host[hel].append(sig_conn.pop(k))
            self.stats["edge signal -> " + cls.split(".")[-1]] += 1
        for hel, els in sig_host.items():
            b.comp(hel, "SignalConveyingFunctions", els)
        for hel, els in conn_host.items():
            b.comp(hel, "SignalConnectors", els)
        for k, el in sig_conn.items():
            h = next(iter(pif.values())); b.comp(h, "SignalConnectors", [el]); self.report["signal connector with no signal line (hosted in first PIF)"].append(k)
        # ----- leftovers
        for it in self.nodes_s:
            if it["id"] in self.carrier or it["kind"] in ("signal_end", "line_end"):
                continue
            self.unmapped(it)
        for n in m.get("notes", []):
            if n.get("sheet") == self.sheet:
                nid = self.note("General note", n.get("text") or "(no text read)", oid="NOTE_" + sid(n["id"])); self.trace(b.ids[nid][0], n); self.carrier[n["id"]] = nid
        # ----- holds
        self.carry_holds(pm)
        # ----- metadata, assembly
        md = b.obj("Plant/Diagram.PlantMetaData", "PlantMetaData1")
        dn, rev = self.drawing()
        b.s(md, "DrawingNumber", dn); self.text(md, "DrawingName", self.title()); b.s(md, "RevisionNumber", rev)
        b.comp(pm, "ActuatingSystems", actsys); b.comp(pm, "MetaData", [md])
        b.comp(pm, "Notes", self.notes); b.comp(pm, "PipingNetworkSystems", pns_list)
        b.comp(pm, "ProcessInstrumentationFunctions", [v for v in pif.values() if v.getparent() is None]); b.comp(pm, "TaggedPlantItems", tagged)
        b.check_refs(); self.report["reference type problems (dropped)"] = b.problems
        for obj in list(pm.iter("Object")):
            seen = {}
            for r in obj.findall("References"):
                k = r.get("property")
                if k in seen:
                    seen[k].set("objects", seen[k].get("objects") + " " + r.get("objects")); obj.remove(r)
                else:
                    seen[k] = r
        root = etree.Element("Model", name="PID_" + sid(dn), uri="http://pid-digitization.local/" + dn)
        etree.SubElement(root, "Import", prefix="Core", source="https://data.dexpi.org/models/2.0.1/Core.xml")
        etree.SubElement(root, "Import", prefix="Plant", source="https://data.dexpi.org/models/2.0.1/Plant.xml")
        em = b.obj("Core/EngineeringModel"); b.comp(em, "ConceptualModel", [pm])
        b.dt(em, "ExportDateTime", datetime.datetime.now().replace(microsecond=0).isoformat())
        b.s(em, "OriginatingSystemName", "pid-digitization sheet_export.py (sheet %s; model.json md5 %s)" % (self.sheet, self.md5))
        root.append(em)
        return root

    # ---------- segments: split at PropertyBreak items; class/size/flow per segment
    def segments(self, lid, items, conns):
        b = self.b
        brk = {x.get("id") for x in items if x.get("type") == P + "PropertyBreak"}
        ends = lambda pe: [r.get("objects").lstrip("#") for r in pe.findall("References") if r.get("property") in ("SourceItem", "TargetItem")]
        par = {}
        def f(x):
            while par.get(x, x) != x:
                x = par[x]
            return x
        for pe in conns:
            par.setdefault(pe.get("id"), pe.get("id"))
            for o in ends(pe):
                if o in brk:
                    continue
                par.setdefault(o, o); par[f(o)] = f(pe.get("id"))
        groups = defaultdict(list); order = []
        for x in conns + [i for i in items if i.get("id") not in brk]:
            k = f(x.get("id")) if x.get("id") in par else x.get("id")
            if k not in groups:
                order.append(k)
            groups[k].append(x)
        for bi in [i for i in items if i.get("id") in brk]:
            k = next((f(pe.get("id")) for pe in conns if bi.get("id") in ends(pe)), None)
            if k is None:
                order.append(bi.get("id")); k = bi.get("id")
            groups[k].append(bi)
        if not order:
            order = ["_empty"]
        segs = []
        for n_, k in enumerate(order, 1):
            mem = groups.get(k, [])
            seg = b.obj(P + "PipingNetworkSegment", "%s_S%d" % (sid(lid), n_))
            b.s(seg, "SegmentNumber", "S%d" % n_)
            pp = [x for x in mem if x.get("type") == P + "Pipe"]
            es = [self.pipe_info[p.get("id")]["e"] for p in pp]
            specs = {(e.get("spec") or "").strip() for e in es}
            if len(specs) == 1 and up(next(iter(specs))) not in ("", "HOLD") and re.fullmatch(r"[A-Z0-9]+", next(iter(specs))):
                b.s(seg, "PipingClassCode", next(iter(specs)))
            elif len(specs) > 1:
                self.report["segment with more than one edge spec (PipingClassCode empty)"].append("%s S%d: %s" % (lid, n_, sorted(specs)))
            sizes = {(e.get("size") or "").strip() for e in es}
            if len(sizes) == 1 and SIMPLE_SIZE.match(next(iter(sizes))):
                s_ = next(iter(sizes)); b.s(seg, "NominalDiameterRepresentation", s_); b.s(seg, "NominalDiameterNumericalValueRepresentation", SIMPLE_SIZE.match(s_).group(1))
            fl = [self.pipe_info[p.get("id")]["flow"] for p in pp]
            if fl and all(x in FLOW_OK for x in fl):
                b.enum(seg, "FlowDirection", "Plant/Enumerations.PipingNetworkSegmentFlowClassification", "SingleFlowPipingNetworkSegment")
                kind = "INFERRED" if "INFERRED" in fl else "OK"
                self.seg_flow[kind] += 1
                if kind == "INFERRED":
                    b.ref(seg, "ReferencedNotes", [self.note("INFERRED", "flow direction of this segment is INFERRED for %d of %d Pipes (not drawn); see INFFLOWP_* notes" % (fl.count("INFERRED"), len(fl)), oid="INFFLOW_" + seg.get("id"))])
            else:
                self.seg_flow["none"] += 1
            if brk:
                self.report["segments of lines with a PropertyBreak"].append("%s %s: class %s, %d Pipes" % (lid, seg.get("id"), "/".join(sorted(specs)) or "-", len(pp)))
            b.comp(seg, "Items", [x for x in mem if x.get("type") != P + "Pipe"]); b.comp(seg, "Connections", pp)
            for p in pp:
                self.seg_of[p.get("id")] = seg.get("id")
            segs.append(seg)
        return segs

    # ---------- holds: one HOLD note per holds[] entry
    def hold_target(self, h):
        hid = h["id"]
        if "/" in hid:
            nid, port = hid.split("/", 1)
            if (nid, port) in self.carrier:
                return self.carrier[(nid, port)], "port"
            if nid in self.carrier:
                return self.carrier[nid], "port (item)"
        if hid in self.carrier:
            return self.carrier[hid], "line" if hid in self.pns_of else ("edge" if any(e["id"] == hid for e in self.edges_s) else "node")
        # cross-sheet holds: a line-number sequence in the id or the connector named in location
        for o in self.m.get("off_page_connectors", []):
            if o.get("sheet") != self.sheet:
                continue
            seq = re.findall(r"\d{6}", hid + " " + h.get("location", ""))
            if (seq and any(s_ in (o.get("line_no") or "") for s_ in seq)) or o["id"] in hid + h.get("location", ""):
                item = self.opc_item(o)
                if item and item in self.carrier:
                    return self.carrier[item], "connector"
        return None, "plant model"

    def opc_item(self, o):
        for n in self.nodes_s:
            if n["kind"] == "offpage" and n.get("tag") == o.get("sheet_ref") and n["attributes"].get("direction") == o.get("dir") and \
                    (o.get("text") or "").upper().replace(" ", "") in n["attributes"].get("text", "").upper().replace(" / ", "").replace(" ", ""):
                return n["id"]
        return None

    def carry_holds(self, pm):
        hs = [(k, h) for k, h in enumerate(self.m.get("holds", [])) if str(h.get("sheet", "")).split("/")[0] == self.sheet]
        self.holds_expected = len(hs); self.hold_kind = Counter()
        held = set()
        for k, h in hs:
            oid, kind = self.hold_target(h)
            flow = h.get("reason", "").lower().startswith("flow")
            nid = self.note("HOLD", "%s: %s%s" % (h["id"], h.get("reason") or "HOLD", (" [location: %s]" % h["location"]) if h.get("location") else ""), oid="HOLD%d_%s" % (k, sid(h["id"])))
            self.b.pid(self.b.ids[nid][0], HCTX, "holds[%d]: %s | %s" % (k, h["id"], h.get("reason")))
            if oid:
                self.b.ref(self.b.ids[oid][0], "ReferencedNotes", [nid])
            self.hold_log.append((k, h["id"], oid or "PlantModel1 (Notes)")); self.hold_kind[kind] += 1; held.add(h["id"].split("/")[0])
        # model items with status HOLD but no holds[] entry: extra HOLD note (not counted)
        for n in self.nodes_s:
            if up(n.get("status")) == "HOLD" and n["id"] not in held and n["id"] in self.carrier:
                nid = self.note("HOLD", "%s: %s" % (n["id"], n.get("hold_reason") or "HOLD"), oid="HOLDX_" + sid(n["id"]))
                self.b.ref(self.b.ids[self.carrier[n["id"]]][0], "ReferencedNotes", [nid]); self.report["model status HOLD without a holds[] entry (extra HOLD note)"].append(n["id"])

    # ---------- misc
    def lid(self, l):
        return l.get("line_id") or l.get("branch_id")

    def line_of(self, lid):
        return next((dict(l, kind=l.get("kind")) for l in self.lines_s if self.lid(l) == lid), {})

    def sb_lines(self, sb):
        ps = sb.get("line_id", "").split("/")
        return [p if p.startswith(self.sheet) else ps[0].split("-")[0] + "-" + p for p in ps]

    def drawing(self):
        for s in self.m.get("sheets", []):
            dn, _, rev = s.partition(" ")
            if dn.endswith("-" + self.sheet):
                return dn, rev
        return self.sheet, ""

    def title(self):
        f = os.path.join(self.job, "job.md")
        t = open(f).read() if os.path.exists(f) else ""
        mm = re.search(r"\b%s: ([^.]+)\." % self.sheet, t)
        return mm.group(1).strip() if mm else None


def write_report(ex, out, root, val, sem, path):
    oc = Counter(e.get("type") for e in root.iter("Object"))
    L = []; w = L.append
    dn, rev = ex.drawing()
    w("# DEXPI export report - %s rev %s (sheet %s)" % (dn, rev, ex.sheet)); w("")
    w("- Output: `%s`" % out)
    w("- Exporter: `python3 /workspace/dexpi/tools/sheet_export.py <job>` (DEXPI 2.0.1; reuses pid_to_dexpi.py B/Exporter + 0002A conventions)")
    w("- Source: `model/model.json` md5 `%s` (read-only)" % ex.md5)
    w("- XSD (`%s`): %s" % (os.path.relpath(XSD, "/workspace/dexpi"), val)); w("- Semantics (check_semantics.py): %s" % sem); w("")
    w("## Counts"); w("")
    pipes = sum(1 for _ in root.iter("Object") if _.get("type") == P + "Pipe")
    w("- Objects: %d; Pipes: %d; PipingNetworkSystems: %d; PipingNetworkSegments: %d" % (sum(oc.values()), pipes, oc[P + "PipingNetworkSystem"], oc[P + "PipingNetworkSegment"]))
    w("- Model input on this sheet: %d nodes, %d edges (%s), %d lines" % (len(ex.nodes_s), len(ex.edges_s), ", ".join("%s %d" % kv for kv in Counter(e["kind"] for e in ex.edges_s).items()), len(ex.lines_s)))
    w("- Edge mapping: " + ", ".join("%s: %d" % kv for kv in sorted(ex.stats.items())))
    w(""); w("| DEXPI class | count |"); w("|---|---|")
    for k, v in sorted(oc.items()):
        w("| %s | %d |" % (k, v))
    w(""); w("## Mapping (model kind/type -> DEXPI)"); w(""); w("| model | DEXPI | n |"); w("|---|---|---|")
    for (a, c), n in sorted(ex.mapped.items()):
        w("| %s | %s | %d |" % (a, c, n))
    w(""); w("## HOLDs"); w("")
    xml_h = sum(1 for p in root.iter("Object") if p.get("type") == "Core/PersistentIdentifier" and (p.findtext("Data[@property='Context']/String") == HCTX))
    w("- **HOLDs carried %d/%d** (model holds[] entries for sheet %s; HOLD notes with Context `%s` in the XML: %d)" % (len(ex.hold_log), ex.holds_expected, ex.sheet, HCTX, xml_h))
    w("- carried on: " + ", ".join("%s %d" % kv for kv in ex.hold_kind.items()))
    w(""); w("| holds[] | id | carrier |"); w("|---|---|---|")
    for k, h, o in ex.hold_log:
        w("| %d | %s | %s |" % (k, h, o))
    w(""); w("## Flow"); w("")
    fl = Counter(v["flow"] for v in ex.pipe_info.values())
    w("- Pipes: drawn (OK) %d, INFERRED %d, HOLD %d (flow not 'from->to' with status OK/INFERRED, incl. missing status)" % (fl["OK"], fl["INFERRED"], fl["HOLD"]))
    w("- Segments with FlowDirection=SingleFlowPipingNetworkSegment: %d (drawn %d, inferred %d); without FlowDirection: %d" % (ex.seg_flow["OK"] + ex.seg_flow["INFERRED"], ex.seg_flow["OK"], ex.seg_flow["INFERRED"], ex.seg_flow["none"]))
    w("- HOLDFLOW_ notes (lines): %d - %s" % (len(ex.holdflow), ", ".join(ex.holdflow)))
    w(""); w("## Unmappable items, adaptations, findings"); w("")
    for k, v in ex.report.items():
        if v:
            w("### %s (%d)" % (k, len(v)))
            for x in v:
                w("- %s" % x)
            w("")
    w("## Conventions"); w("")
    w("- Values as printed (e.g. differential_press kept in AS-READ text); units as drawn; no sizes/specs/tags/flow guessed.")
    w("- Spec breaks: segments split at PropertyBreak items present in the model; spec_breaks[] records without an item are carried as AS-READ notes on the line(s); PipingClassCode per segment only when all its Pipes carry one non-HOLD edge spec.")
    w("- Off-page connectors and signal lines as in pid_to_dexpi.py/model_export.py (0002A). CUL fluid meaning remains HOLD [TBC-CLIENT] (FluidCode CUL as drawn).")
    open(path, "w").write("\n".join(L) + "\n")


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("job"); ap.add_argument("--no-validate", action="store_true"); a = ap.parse_args()
    job = os.path.abspath(a.job); mf = os.path.join(job, "model", "model.json")
    raw = open(mf, "rb").read(); m = json.loads(raw); md5 = hashlib.md5(raw).hexdigest()
    os.makedirs(os.path.join(job, "dexpi"), exist_ok=True); os.makedirs(os.path.join(job, "deliver"), exist_ok=True)
    sheets = sorted({str(n["sheet"]).split("/")[0] for n in m["nodes"]})
    rc = 0
    for s in sheets:
        ex = SheetExporter(m, s, job); ex.md5 = md5
        root = ex.run()
        dn, _ = ex.drawing()
        out = os.path.join(job, "dexpi", dn + ".xml")
        etree.ElementTree(root).write(out, pretty_print=True, xml_declaration=True, encoding="UTF-8")
        val = sem = "skipped"
        if not a.no_validate:
            r = subprocess.run([sys.executable, VALIDATE, XSD, out], capture_output=True, text=True); val = (r.stdout + r.stderr).strip().replace("\n", " ")
            r2 = subprocess.run([sys.executable, SEMANTICS, out], capture_output=True, text=True); sem = (r2.stdout + r2.stderr).strip().replace("\n", " ")
            rc |= r.returncode | r2.returncode
        rp = os.path.join(job, "dexpi", "export_report_%s.md" % s)
        write_report(ex, out, root, val, sem, rp)
        for f in (out, rp):
            shutil.copy2(f, os.path.join(job, "deliver", os.path.basename(f)))
        print("%s: %s | %s | HOLDs carried %d/%d" % (s, val[:120], sem[-80:], len(ex.hold_log), ex.holds_expected))
    if hashlib.md5(open(mf, "rb").read()).hexdigest() != md5:
        print("WARNING model.json changed during export"); rc |= 1
    sys.exit(rc)


if __name__ == "__main__":
    main()
