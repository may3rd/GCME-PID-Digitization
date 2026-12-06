#!/usr/bin/env python3
"""pid_to_dexpi.py - export a pid-digitization job folder to a DEXPI 2.0.1 XML draft.

Usage:
  python3 pid_to_dexpi.py <job_dir> [--out FILE] [--source auto|readers|model]
                          [--line-number sequence|full] [--no-as-read-notes] [--no-validate]

Default output: <job_dir>/dexpi/<drawing_no>.xml
Input adapters normalise the job into one dict (see Job contract in ReaderFilesAdapter.load):
  * ReaderFilesAdapter - symbols/items.json + lines/lines.csv + lines/connections.json (+ instrument_signals)
  * ModelAdapter       - the Lead's merged model/ (model/model.json in the same normalised schema)
Rules enforced here:
  * every class / property / enum literal is looked up in the 2.0.1 model files (tools/model_index.py);
    an unknown name raises - nothing is invented.
  * reference targets are type-checked against the ReferenceProperty's declared type.
  * engineering values are only written when they parse unambiguously; everything else goes to an
    'AS-READ' Core/Note verbatim. HOLD -> OnHold enum where the class has it, plus a 'HOLD' Core/Note.
"""
import argparse, csv, datetime, json, os, re, subprocess, sys
from collections import Counter, defaultdict, OrderedDict
from lxml import etree

HERE = os.path.dirname(os.path.abspath(__file__))
DEXPI = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import model_index as MI  # noqa: E402

XSD = os.path.join(DEXPI, "schema", "dexpi-xml-models-2.0.1", "DEXPI_XML_Schema.xsd")
VALIDATE = os.path.join(DEXPI, "validate.py")
SEMANTICS = os.path.join(HERE, "check_semantics.py")

# --------------------------------------------------------------------------- adapters
class ReaderFilesAdapter:
    name = "readers"

    def __init__(self, job):
        self.job = job

    def _p(self, *a):
        return os.path.join(self.job, *a)

    def load(self):
        jb = json.load(open(self._p("job.json")))
        items = json.load(open(self._p("symbols", "items.json")))
        if isinstance(items, dict):
            items = items.get("items", [])
        lines = list(csv.DictReader(open(self._p("lines", "lines.csv"), encoding="utf-8")))
        conn = json.load(open(self._p("lines", "connections.json")))
        sig_csv = self._p("lines", "instrument_signals.csv")
        signals = list(csv.DictReader(open(sig_csv, encoding="utf-8"))) if os.path.exists(sig_csv) else conn.get("signals", [])
        signals = [dict(r, id=r.get("sig_id") or r.get("id"), type=r.get("line_type") or r.get("type", "")) for r in signals]
        topo = OrderedDict((t["line_id"], t) for t in conn.get("process_lines_by_item", []))
        return {
            "source": "readers",
            "ctx_items": "pid-digitization/symbols/items.json",
            "ctx_lines": "pid-digitization/lines/lines.csv",
            "ctx_signals": "pid-digitization/lines/instrument_signals.csv",
            "drawing": jb.get("title_block", {}),
            "items": items,                       # [{id, category, tag, type, attributes, status, hold_reason, ...}]
            "lines": lines,                       # [{line_id, line_no, size, fluid, sequence, spec, insulation, status, hold_reason, ...}]
            "topology": topo,                     # line_id -> {from, to, inline_order}
            "inline_edges": conn.get("inline_edges", []),
            "offpage": conn.get("off_page_connectors", []),   # [{sheet_ref, label, dir, line}]
            "signals": signals,                   # [{id, from, to, type|line_type, note}]
            "unnumbered": conn.get("unnumbered_small_bore", []),
        }


class ModelAdapter(ReaderFilesAdapter):
    """Reads the Lead's merged model fresh on every call: model/model.json (nodes/edges/lines/notes, source of
    truth) + model/holds.csv + job.json title block. Graph export is done by model_export.ModelExporter."""
    name = "model"

    def load(self):
        import model_export
        return model_export.load_model(self.job)


def pick_adapter(job, source):
    if source == "model" or (source == "auto" and os.path.exists(os.path.join(job, "model", "model.json"))):
        return ModelAdapter(job)
    return ReaderFilesAdapter(job)

# --------------------------------------------------------------------------- XML builder (checked)
class Unknown(Exception):
    pass


def check_class(cls):
    c = MI.CLASSES.get(cls)
    if not c:
        raise Unknown("class not in 2.0.1 model files: " + cls)
    if c.get("kind") not in (None, "ConcreteClass") and c.get("abstract", False):
        raise Unknown("abstract class: " + cls)
    return c


def check_prop(cls, name, kind):
    r = MI.prop(cls, name)
    if not r:
        raise Unknown("property %s not on %s" % (name, cls))
    if r[1] != kind:
        raise Unknown("property %s.%s is %s not %s" % (cls, name, r[1], kind))
    return r


def check_enum(enum_q, lit):
    e = MI.ENUMS.get(enum_q)
    if not e or lit not in e["literals"]:
        raise Unknown("enum literal %s.%s not in model files" % (enum_q, lit))
    return enum_q + "." + lit


class B:
    def __init__(self):
        self.ids = {}           # id -> (element, class)
        self.refs = []          # (owner_cls, prop, [ids], element)
        self.problems = []

    def obj(self, cls, oid=None):
        check_class(cls)
        e = etree.Element("Object", type=cls)
        if oid:
            if oid in self.ids:
                raise ValueError("duplicate id " + oid)
            e.set("id", oid)
            self.ids[oid] = (e, cls)
        return e

    def comp(self, parent, prop, children):
        children = [c for c in children if c is not None]
        if not children:
            return None
        check_prop(parent.get("type"), prop, "CompositionProperty")
        c = etree.SubElement(parent, "Components", property=prop)
        for ch in children:
            c.append(ch)
        return c

    def ref(self, parent, prop, ids):
        ids = [i for i in ids if i]
        if not ids:
            return
        check_prop(parent.get("type"), prop, "ReferenceProperty")
        r = etree.SubElement(parent, "References", property=prop, objects=" ".join("#" + i for i in ids))
        self.refs.append((parent.get("type"), prop, ids, r, parent))

    def _data(self, parent, prop):
        check_prop(parent.get("type") or parent.get("type"), prop, "DataProperty")
        return etree.SubElement(parent, "Data", property=prop)

    def s(self, parent, prop, val):
        if val is None or str(val).strip() == "":
            return
        etree.SubElement(self._data(parent, prop), "String").text = str(val)

    def i(self, parent, prop, val):
        if val is None:
            return
        etree.SubElement(self._data(parent, prop), "Integer").text = str(int(val))

    def dt(self, parent, prop, val):
        etree.SubElement(self._data(parent, prop), "DateTime").text = val

    def enum(self, parent, prop, enum_q, lit):
        etree.SubElement(self._data(parent, prop), "DataReference", data=check_enum(enum_q, lit))

    def mls(self, parent, prop, text, lang="en"):
        if not text:
            return
        d = self._data(parent, prop)
        a = etree.SubElement(d, "AggregatedDataValue", type="Core/DataTypes.MultiLanguageString")
        s = etree.SubElement(a, "Data", property="SingleLanguageStrings")
        sl = etree.SubElement(s, "AggregatedDataValue", type="Core/DataTypes.SingleLanguageString")
        etree.SubElement(etree.SubElement(sl, "Data", property="Language"), "String").text = lang
        etree.SubElement(etree.SubElement(sl, "Data", property="Value"), "String").text = text

    def pq(self, parent, prop, value, unit_enum, unit_lit):
        d = self._data(parent, prop)
        a = etree.SubElement(d, "AggregatedDataValue", type="Core/PhysicalQuantities.PhysicalQuantity")
        etree.SubElement(etree.SubElement(a, "Data", property="Unit"), "DataReference", data=check_enum(unit_enum, unit_lit))
        etree.SubElement(etree.SubElement(a, "Data", property="Value"), "Double").text = repr(float(value))

    def pid(self, parent, ctx, val):
        p = self.obj("Core/PersistentIdentifier")
        self.s(p, "Context", ctx)
        self.s(p, "Value", val)
        self.comp(parent, "PersistentIdentifiers", [p])

    def check_refs(self):
        """drop + report references whose target class is not compatible with the declared type"""
        for cls, prop, ids, r, parent in self.refs:
            want = set(MI.prop_types(cls, prop))
            bad = [i for i in ids if i not in self.ids or not (MI.supers_closure(self.ids[i][1]) & want)]
            if bad:
                self.problems.append("ref %s.%s -> %s not of type %s (dropped)" % (cls, prop, bad, sorted(want)))
                keep = [i for i in ids if i not in bad]
                if keep:
                    r.set("objects", " ".join("#" + i for i in keep))
                else:
                    parent.remove(r)

# --------------------------------------------------------------------------- mapping tables
P = "Plant/Piping."
E = "Plant/ProcessEquipment."
I = "Plant/Instrumentation."
VALVES = {"gate valve": P + "GateValve", "gate valve (drain/vent)": P + "GateValve", "check valve": P + "CheckValve",
          "ball valve": P + "BallValve", "control valve": P + "OperatedValve",
          "pressure safety valve body": P + "SafetyValveOrFitting"}
SPECIALS = {"reducer": P + "PipeReducer", "spectacle blind": P + "LineBlind", "blankoff (blind)": P + "BlindFlange",
            "piping spec break": P + "PropertyBreak", "T-strainer": P + "Strainer", "Y-strainer": P + "Strainer",
            "sight flow indicator": P + "SightGlass",
            "flow element primary (orifice flange pair)": P + "FlowMeasuringElement"}
NODES = {P + "BlindFlange": 1, P + "FlowInPipeOffPageConnector": 1, P + "FlowOutPipeOffPageConnector": 1,
         E + "Nozzle": 1, P + "PipeTee": 3}
# attributes consumed by a DEXPI property (others go to the AS-READ note); provenance keys never exported
PROVENANCE = {"bbox_px", "data_box_px", "crop_file", "assoc_basis", "type_basis_detail", "tag_as_printed_basis",
              "verified_600dpi", "dist_px"}
SIMPLE_SIZE = re.compile(r'^\s*(\d+(?:-\d+/\d+)?|\d+/\d+)"\s*$')
TAG_RE = re.compile(r"^([A-Z]+)-(\d+)([A-Z]*)$")
ENUM_ONHOLD = "Plant/Enumerations.OnHoldClassification"


def sid(x):
    return re.sub(r"[^A-Za-z0-9_]", "_", x)


class Exporter:
    def __init__(self, d, line_number="sequence", as_read=True):
        self.d, self.b, self.as_read = d, B(), as_read
        self.line_number = line_number
        self.notes = []                       # Core/Note objects for PlantModel.Notes
        self.report = defaultdict(list)
        self.items = {i["id"]: i for i in d["items"]}
        self.obj_of = {}                      # SR id -> DEXPI object id (piping/equipment/instrument)
        self.nodes = {}                       # object id -> [node ids]
        self.node_used = defaultdict(int)
        self.composed = {}                    # piping object id -> segment line it is composed in
        self.mapped = Counter()               # (input bucket, dexpi class) -> count
        self.handled = set()                  # SR ids represented by a DEXPI object

    # ---------------- notes
    def note(self, cls_txt, text, ident=None, oid=None):
        n = self.b.obj("Core/Note", oid or "NOTE_%d" % (len(self.notes) + 1))
        self.b.s(n, "LocalNoteIdentifier", ident)
        self.b.s(n, "NoteClassification", cls_txt)
        self.b.mls(n, "NoteText", text)
        self.notes.append(n)
        return n.get("id")

    def attach_notes(self, el, it, used=()):
        """HOLD note + AS-READ note for item dict `it`; returns nothing (adds ReferencedNotes)."""
        ids = []
        if (it.get("status") or "").upper() == "HOLD":
            ids.append(self.note("HOLD", it.get("hold_reason") or "HOLD (no reason given)", oid="HOLD_" + sid(it["id"])))
        if self.as_read:
            a = {k: v for k, v in (it.get("attributes") or {}).items() if k not in PROVENANCE and k not in used and v not in (None, "")}
            if a:
                ids.append(self.note("AS-READ", "; ".join("%s: %s" % (k, v) for k, v in a.items()), oid="ASREAD_" + sid(it["id"])))
        self.b.ref(el, "ReferencedNotes", ids)

    def trace(self, el, it, ctx=None):
        self.b.pid(el, ctx or self.d["ctx_items"], it["id"])

    # ---------------- piping objects
    def make_nodes(self, el, oid, n, size=None):
        ns = []
        for k in range(n):
            node = self.b.obj(P + "PipingNode", "%s_N%d" % (oid, k + 1))
            m = SIMPLE_SIZE.match(size or "")
            if m:
                self.b.s(node, "NominalDiameterRepresentation", size.strip())
                self.b.s(node, "NominalDiameterNumericalValueRepresentation", m.group(1))
            ns.append(node)
        self.b.comp(el, "Nodes", ns)
        self.nodes[oid] = [x.get("id") for x in ns]

    def piping_item(self, it):
        t = it["type"]
        cls = VALVES.get(t) or SPECIALS.get(t)
        oid = sid(it["id"])
        el = self.b.obj(cls, oid)
        a = it.get("attributes") or {}
        used = set()
        tag = (it.get("tag") or "").strip()
        if cls == P + "SafetyValveOrFitting":
            self.b.s(el, "PositionNumber", tag)
            # merge the PSV bubble (instrument item with same tag)
            for j in self.d["items"]:
                if j["category"] == "instrument" and j.get("tag") == tag:
                    self.merged_bubbles.append(j["id"])
                    self.trace(el, j)
                    if self.as_read:
                        x = {k: v for k, v in j["attributes"].items() if k not in PROVENANCE}
                        self.b.ref(el, "ReferencedNotes", [self.note("AS-READ", "bubble %s: %s" % (j["id"], "; ".join("%s: %s" % kv for kv in x.items())), oid="ASREAD_" + sid(j["id"]))])
        elif tag and MI.prop(cls, "PipingComponentNumber"):
            self.b.s(el, "PipingComponentNumber", tag)
        if (it.get("status") or "").upper() == "HOLD" and MI.prop(cls, "OnHold"):
            self.b.enum(el, "OnHold", ENUM_ONHOLD, "OnHold")
        if cls == P + "PropertyBreak":
            # a spec break: class change is stated, which classes on which side is not -> text AS-READ
            self.b.enum(el, "PipingClassBreak", "Plant/Enumerations.PipingClassBreakClassification", "PipingClassBreak")
        size = a.get("size")
        n = NODES.get(cls, 2)
        self.make_nodes(el, oid, n, size if cls != P + "PipeReducer" else None)
        if size and SIMPLE_SIZE.match(size) and cls != P + "PipeReducer":
            used.add("size")
        self.trace(el, it)
        self.attach_notes(el, it, used)
        self.obj_of[it["id"]] = oid
        self.mapped[(it["type"], cls)] += 1
        return el

    def offpage_item(self, it, direction):
        cls = P + ("FlowInPipeOffPageConnector" if direction == "in" else "FlowOutPipeOffPageConnector")
        oid = sid(it["id"])
        el = self.b.obj(cls, oid)
        txt = (it.get("attributes") or {}).get("text", "")
        tag = it.get("tag") or ""
        desc = txt[len(tag):].strip() if txt.startswith(tag) else txt
        self.text(el, "PipeConnectorDescription", desc)
        r = self.b.obj(P + "PipeOffPageConnectorReferenceByNumber")
        self.b.s(r, "ReferencedDrawingNumber", tag)
        self.b.comp(el, "ConnectorReference", [r])
        self.make_nodes(el, oid, 1)
        self.trace(el, it)
        self.attach_notes(el, it, {"text"})
        self.obj_of[it["id"]] = oid
        self.mapped[("off-page connector (pipe, %s)" % direction, cls)] += 1
        return el

    # ---------------- run
    def run(self):
        d, b = self.d, self.b
        self.merged_bubbles = []
        pm = b.obj("Plant/PlantModel", "PlantModel1")
        tagged, pns_list, pifs, actsys = [], [], [], []
        items_by_cat = defaultdict(list)
        for it in d["items"]:
            items_by_cat[it["category"]].append(it)

        # off-page connector direction from connections (line endpoint + off_page_connectors.dir)
        line_dir = defaultdict(list)
        for o in d["offpage"]:
            line_dir[(o.get("line"), o.get("sheet_ref"))].append(o)
        op_dir, op_signal = {}, {}
        for lid, t in d["topology"].items():
            for end in ("from", "to"):
                ep = t.get(end) or {}
                if ep.get("item") in self.items and self.items[ep["item"]]["category"] == "offpage":
                    it = self.items[ep["item"]]
                    cand = line_dir.get((lid, it.get("tag")), [])
                    dirs = {c["dir"] for c in cand}
                    if len(dirs) == 1:
                        op_dir[it["id"]] = dirs.pop()
                    else:  # fall back to endpoint role
                        self.report["offpage_dir_from_endpoint_role"].append(it["id"])
                        op_dir[it["id"]] = "in" if end == "from" else "out"
        for it in items_by_cat["offpage"]:
            if it["id"] in op_dir:
                continue
            txt = (it.get("attributes") or {}).get("text", "").lower()
            sig = [o for o in d["offpage"] if o.get("sheet_ref") == it.get("tag") and str(o.get("line", "")).startswith("S")]
            lab = [o for o in sig if o.get("label", "").lower() in txt]
            if lab:
                op_signal[it["id"]] = (lab[0]["dir"], [lab[0]["line"]])
            elif "signal" in txt and sig and len({o["dir"] for o in sig}) == 1:
                op_signal[it["id"]] = (sig[0]["dir"], [o["line"] for o in sig])  # ambiguous which signal
                self.report["ambiguous_signal_connectors"].append("%s -> one of %s" % (it["id"], [o["line"] for o in sig]))

        # ---------------- piping objects (created now, composed into segments later)
        piping_el = {}
        for it in d["items"]:
            if it["category"] in ("valve", "special") and (it["type"] in VALVES or it["type"] in SPECIALS):
                piping_el[sid(it["id"])] = self.piping_item(it)
            elif it["category"] == "offpage" and it["id"] in op_dir:
                piping_el[sid(it["id"])] = self.offpage_item(it, op_dir[it["id"]])

        # ---------------- equipment
        eq_by_tag = {}
        nozzles_by_eq = defaultdict(list)
        for it in items_by_cat["nozzle"]:
            nozzles_by_eq[(it.get("attributes") or {}).get("equipment")].append(it)
        motors_by_pump = defaultdict(list)
        for it in items_by_cat["equipment"]:
            if it["type"].startswith("electric motor"):
                motors_by_pump[(it.get("attributes") or {}).get("driver_of")].append(it)
        for it in items_by_cat["equipment"]:
            t = it["type"]
            if t.startswith("electric motor"):
                continue
            if t == "static mixer":
                cls = E + "StaticMixer"
            elif t.startswith("column"):
                cls = E + "ProcessColumn"
            elif t == "centrifugal pump":
                cls = E + "CentrifugalPump"
            else:
                self.unmapped(it); continue
            oid = sid(it["id"])
            el = b.obj(cls, oid)
            a = it.get("attributes") or {}
            used = {"name"}
            tag = it.get("tag") or ""
            b.s(el, "TagName", tag)
            m = TAG_RE.match(tag)
            if m:
                b.s(el, "TagNamePrefix", m.group(1)); b.s(el, "TagNameSequenceNumber", m.group(2)); b.s(el, "TagNameSuffix", m.group(3))
            b.mls(el, "EquipmentDescription", a.get("name"))
            if cls == E + "CentrifugalPump":
                mm = re.match(r"^\s*([\d.]+)\s*m3/hr?\s*$", a.get("design_capacity", ""), re.I)
                if mm:
                    b.pq(el, "DesignVolumeFlowRate", mm.group(1), "Core/PhysicalQuantities.VolumeFlowRateUnit", "MetreCubedPerHour"); used.add("design_capacity")
                mot = []
                for mi in motors_by_pump.get(tag, []):
                    me = b.obj(E + "MotorAsComponent", sid(mi["id"]))
                    mp = re.match(r"^\s*([\d.]+)\s*kw\s*$", a.get("motor_power", ""), re.I)
                    if mp:
                        b.pq(me, "NominalPower", mp.group(1), "Core/PhysicalQuantities.PowerUnit", "Kilowatt"); used.add("motor_power")
                    self.trace(me, mi); self.attach_notes(me, mi, {"driver_of"}); self.handled.add(mi["id"])
                    self.mapped[(mi["type"].split(" driver")[0], E + "MotorAsComponent")] += 1
                    mot.append(me)
                b.comp(el, "Motors", mot)
            noz = []
            for n in nozzles_by_eq.get(tag, []):
                ne = b.obj(E + "Nozzle", sid(n["id"]))
                b.s(ne, "SubTagName", n.get("tag"))
                size = (n.get("attributes") or {}).get("size")
                self.make_nodes(ne, sid(n["id"]), 1, size)
                self.trace(ne, n)
                self.attach_notes(ne, n, {"equipment"} | ({"size"} if SIMPLE_SIZE.match(size or "") else set()))
                self.obj_of[n["id"]] = sid(n["id"])
                self.mapped[(n["type"], E + "Nozzle")] += 1
                noz.append(ne)
            b.comp(el, "Nozzles", noz)
            if cls == E + "ProcessColumn":
                trays = [x for x in items_by_cat["special"] if x["type"] == "vessel internal: trays"]
                if trays:
                    sec = b.obj(E + "SubTaggedColumnSection", oid + "_SECTION")   # container required to hold Internals
                    ta = []
                    for tr in trays:
                        te = b.obj(E + "ColumnTraysArrangement", sid(tr["id"]))
                        self.trace(te, tr); self.attach_notes(te, tr)
                        self.mapped[(tr["type"], E + "ColumnTraysArrangement")] += 1
                        self.done_special.add(tr["id"])
                        ta.append(te)
                    b.comp(sec, "Internals", ta)
                    b.comp(el, "ColumnSections", [sec])
            self.trace(el, it)
            self.attach_notes(el, it, used)
            self.obj_of[it["id"]] = oid
            self.mapped[(t, cls)] += 1
            eq_by_tag[tag] = oid
            tagged.append(el)

        # ---------------- piping network systems
        line_rows = {l["line_id"]: l for l in d["lines"]}
        seg_items = defaultdict(list)          # line_id -> [element]
        seg_conn = defaultdict(list)
        seg_ends = {}
        tees = {}                               # key -> (tee oid, parent line)
        valid_src = lambda oid: oid in self.b.ids and P + "PipingSourceItem" in MI.supers_closure(self.b.ids[oid][1])
        valid_tgt = lambda oid: oid in self.b.ids and P + "PipingTargetItem" in MI.supers_closure(self.b.ids[oid][1])

        def tee_for(lid, ep):
            parents = [p for p in re.findall(r"L\d+", ep.get("line", "")) if p != lid]
            mc = re.search(r"\((\d+),(\d+)\)", ep.get("type", "") or "")
            key = "TEE_%s_%s" % mc.groups() if mc else "TEE_%s_%s" % (parents[0] if parents else "X", lid)
            if key not in tees:
                el = b.obj(P + "PipeTee", key)
                self.make_nodes(el, key, 3)
                parent = parents[0] if parents and parents[0] in line_rows else lid
                tees[key] = parent
                seg_items[parent].append(el)
                self.composed[key] = parent
                self.mapped[("line-to-line junction (tee)", P + "PipeTee")] += 1
                self.report["tees_without_run_position"].append("%s on %s (%s)" % (key, parent, ep.get("type") or "untyped"))
            return key

        def resolve(lid, ep):
            if not ep:
                return None
            if "line" in ep:
                return tee_for(lid, ep)
            x = ep.get("port") or ep.get("item")
            return self.obj_of.get(x) if x else None

        def free_node(oid, role):
            ns = self.nodes.get(oid, [])
            k = self.node_used[oid]
            if k < len(ns):
                self.node_used[oid] += 1
                return ns[k]
            self.report["over_connected_items"].append("%s (%s)" % (oid, role))
            return None

        for lid, t in d["topology"].items():
            if lid not in line_rows:
                self.report["topology_lines_not_in_lines_csv"].append(lid)
            chain_ids = []
            frm, to = t.get("from") or {}, t.get("to") or {}
            raw = [("ep", frm)] + [("it", x) for x in t.get("inline_order", [])] + [("ep", to)]
            seq = []
            for kind, x in raw:
                if kind == "ep":
                    oid = resolve(lid, x)
                    srcid = x.get("port") or x.get("item") or x.get("line")
                else:
                    oid = self.obj_of.get(x); srcid = x
                    if oid in self.nodes and oid and self.b.ids[oid][1] == E + "Nozzle" and False:
                        pass
                    if x in self.items and self.items[x]["category"] == "equipment":
                        oid = None
                if oid is None:
                    seq.append(None)
                    if srcid:
                        self.report["chain_breaks_non_piping"].append("%s: %s" % (lid, srcid))
                    continue
                if seq and seq[-1] == oid:
                    continue
                seq.append(oid)
            # off-page connector direction vs reader order
            real = [s for s in seq if s]
            if real and ((self.b.ids[real[0]][1] == P + "FlowOutPipeOffPageConnector") or (self.b.ids[real[-1]][1] == P + "FlowInPipeOffPageConnector")):
                seq.reverse()
                self.report["lines_reversed_to_match_offpage_dir"].append(lid)
            # compose items not yet composed (nozzles live on equipment)
            for oid in seq:
                if oid and oid not in self.composed and self.b.ids[oid][1] != E + "Nozzle":
                    if oid in piping_el:
                        seg_items[lid].append(piping_el[oid]); self.composed[oid] = lid
                elif oid and oid in self.composed and self.composed[oid] != lid and not oid.startswith("TEE_"):
                    self.report["items_on_several_lines"].append("%s composed in %s, referenced from %s" % (oid, self.composed[oid], lid))
            first = last = None
            for a_, c_ in zip(seq, seq[1:]):
                if not a_ or not c_:
                    continue
                if not valid_src(a_) or not valid_tgt(c_):
                    self.report["connections_skipped_type"].append("%s: %s->%s" % (lid, a_, c_)); continue
                pe = b.obj(P + "Pipe", "%s_P%d" % (lid, len(seg_conn[lid]) + 1))
                sn, tn = free_node(a_, "source"), free_node(c_, "target")
                b.ref(pe, "SourceItem", [a_]); b.ref(pe, "SourceNode", [sn])
                b.ref(pe, "TargetItem", [c_]); b.ref(pe, "TargetNode", [tn])
                seg_conn[lid].append(pe)
                first = first or (a_, sn)
                last = (c_, tn)
            seg_ends[lid] = (first, last)

        unrefd = [oid for oid in piping_el if oid not in self.composed]
        for oid in unrefd:   # piping items no line refers to: keep them in a catch-all line-less system
            self.report["piping_items_on_no_line"].append(oid)

        lines_out = list(d["lines"])
        if unrefd:   # container for read-but-untraced piping items (NOT a drawn line): no line data, flagged by note
            lines_out.append({"line_id": "UNASSIGNED", "status": "", "_container": True})
            seg_items["UNASSIGNED"] = [piping_el[o] for o in unrefd]
            for o in unrefd:
                self.composed[o] = "UNASSIGNED"
        for l in lines_out:
            lid = l["line_id"]
            pns = b.obj(P + "PipingNetworkSystem", sid(lid))
            seq_no = (l.get("sequence") or "").strip()
            ln = l.get("line_no", "").strip()
            ln = "" if ln.startswith("(") else ln
            b.s(pns, "LineNumber", seq_no if self.line_number == "sequence" else ln)
            b.s(pns, "FluidCode", l.get("fluid"))
            b.s(pns, "PipingClassCode", l.get("spec"))
            b.s(pns, "InsulationType", l.get("insulation"))
            m = SIMPLE_SIZE.match(l.get("size") or "")
            if m:
                b.s(pns, "NominalDiameterRepresentation", l["size"].strip())
                b.s(pns, "NominalDiameterNumericalValueRepresentation", m.group(1))
            hold = (l.get("status") or "").upper() == "HOLD"
            if hold:
                b.enum(pns, "OnHold", ENUM_ONHOLD, "OnHold")
            seg = b.obj(P + "PipingNetworkSegment", sid(lid) + "_S1")
            b.s(seg, "SegmentNumber", "S1")
            b.s(seg, "FluidCode", l.get("fluid"))
            b.s(seg, "InsulationType", l.get("insulation"))
            has_break = any(b.ids[x.get("id")][1] == P + "PropertyBreak" for x in seg_items[lid] if x.get("id"))
            if not has_break and not (l.get("spec_breaks") or "").strip():
                b.s(seg, "PipingClassCode", l.get("spec"))
            if m:
                b.s(seg, "NominalDiameterRepresentation", l["size"].strip())
                b.s(seg, "NominalDiameterNumericalValueRepresentation", m.group(1))
            if hold:
                b.enum(seg, "OnHold", ENUM_ONHOLD, "OnHold")
            b.comp(seg, "Items", seg_items[lid])
            b.comp(seg, "Connections", seg_conn[lid])
            (first, last) = seg_ends.get(lid, (None, None))
            if first:
                b.ref(seg, "SourceItem", [first[0]]); b.ref(seg, "SourceNode", [first[1]])
            if last:
                b.ref(seg, "TargetItem", [last[0]]); b.ref(seg, "TargetNode", [last[1]])
            b.comp(pns, "Segments", [seg])
            notes = []
            if l.get("_container"):
                notes.append(self.note("DIGITIZATION: container, not a drawn line",
                    "Piping items read on the sheet but not on any traced line in connections.json (no inline_order position). Lead to assign.", oid="NOTE_UNASSIGNED"))
            else:
                b.pid(pns, d["ctx_lines"], lid)
            if hold:
                notes.append(self.note("HOLD", l.get("hold_reason") or "HOLD", oid="HOLD_" + sid(lid)))
            if self.as_read:
                keep = ["line_no", "size", "spec_breaks", "pwht", "flow_direction", "flow_basis", "inline_and_notes"]
                txt = "; ".join("%s: %s" % (k, l[k]) for k in keep if (l.get(k) or "").strip())
                if txt:
                    notes.append(self.note("AS-READ", txt, oid="ASREAD_" + sid(lid)))
            b.ref(pns, "ReferencedNotes", notes)
            self.mapped[("line (lines.csv row)" if not l.get("_container") else "untraced piping items (container)", P + "PipingNetworkSystem")] += 1
            pns_list.append(pns)
        self.mapped[("unnumbered small bore (free text)", "Core/Note")] += 0
        for u in d.get("unnumbered", []):
            self.note("UNMAPPED: unnumbered small-bore line", "%s: from %s to %s" % (u.get("id"), u.get("from"), u.get("to")), oid="UNMAPPED_" + sid(u.get("id", "U")))
            self.mapped[("unnumbered small bore (free text)", "Core/Note")] += 1

        # ---------------- instrumentation
        pif_by_tag, sig_obj = {}, {}
        insts = [x for x in items_by_cat["instrument"] if x["id"] not in self.merged_bubbles]
        fblocks = [x for x in insts if not x.get("tag")]
        tagged_i = [x for x in insts if x.get("tag")]
        loc_map = lambda s: "Field" if s.lower().startswith("field") else ("CentralLocation" if s.startswith("DCS shared") else None)
        pif_el = {}
        later = []
        for it in tagged_i:
            a = it.get("attributes") or {}
            fl = a.get("function_letters") or ""
            if re.fullmatch(r"[A-Z]{2,4}", fl) and fl[1:] in ("E", "V"):
                later.append(it); continue
            oid = "PIF_" + sid(it["id"])
            el = b.obj(I + "ProcessInstrumentationFunction", oid)
            used = {"loop", "location"}
            if re.fullmatch(r"[A-Z]{2,5}", fl):
                b.s(el, "ProcessInstrumentationFunctionCategory", fl[0])
                b.s(el, "ProcessInstrumentationFunctions", fl[1:]); used.add("function_letters")
            else:
                self.report["instrument_letters_not_parsed"].append("%s %s" % (it["id"], it["tag"]))
            b.s(el, "ProcessInstrumentationFunctionNumber", a.get("loop"))
            loc = loc_map(a.get("location") or "")
            if loc:
                b.enum(el, "Location", "Plant/Enumerations.LocationClassification", loc)
            self.trace(el, it); self.attach_notes(el, it, used)
            pif_el[it["tag"]] = el; sig_obj[it["tag"]] = oid; self.handled.add(it["id"])
            self.mapped[("instrument bubble", I + "ProcessInstrumentationFunction")] += 1
        for it in later:   # xE -> PSGF in loop transmitter; xV -> ActuatingFunction in loop controller
            a = it["attributes"]; fl = a["function_letters"]; loop = a.get("loop")
            if fl.endswith("E"):
                host = next((pif_el[t] for t in pif_el if t == "%sT-%s" % (fl[0], loop)), None)
                oid = "PSGF_" + sid(it["id"])
                el = b.obj(I + "ProcessSignalGeneratingFunction", oid)
                b.s(el, "ProcessSignalGeneratingFunctionNumber", it["tag"])
                fe = [x for x in d["items"] if (x.get("attributes") or {}).get("element_of") == it["tag"]]
                if fe and fe[0]["id"] in self.obj_of:
                    b.ref(el, "SensingLocation", [self.obj_of[fe[0]["id"]]])
                else:
                    self.report["sensing_location_unknown"].append(it["tag"])
                self.mapped[("instrument bubble (xE element)", I + "ProcessSignalGeneratingFunction")] += 1
            else:
                host = next((pif_el[t] for t in pif_el if re.fullmatch(r"%s[A-Z]*C-%s" % (fl[0], re.escape(loop)), t)), None)
                oid = "AF_" + sid(it["id"])
                el = b.obj(I + "ActuatingFunction", oid)
                b.s(el, "ActuatingFunctionNumber", it["tag"])
                valve = next((x for x in items_by_cat["valve"] if x.get("tag") == it["tag"]), None)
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
                self.mapped[("instrument bubble (xV)", I + "ActuatingFunction")] += 1
            self.trace(el, it); self.attach_notes(el, it, {"function_letters", "loop", "location"})
            sig_obj[it["tag"]] = oid; self.handled.add(it["id"])
            if host is None:
                self.report["xE_xV_without_host_pif"].append(it["tag"])
                host = b.obj(I + "ProcessInstrumentationFunction", "PIF_" + sid(it["id"]))
                b.s(host, "ProcessInstrumentationFunctionCategory", fl[0]); b.s(host, "ProcessInstrumentationFunctionNumber", loop)
                pif_el[it["tag"]] = host
            b.comp(host, "ProcessSignalGeneratingFunctions" if fl.endswith("E") else "ActuatingFunctions", [el])

        # signal off-page connectors
        sig_conn_ids = {}
        for it in items_by_cat["offpage"]:
            if it["id"] not in op_signal:
                continue
            dr, sigs = op_signal[it["id"]]
            cls = I + ("FlowInSignalOffPageConnector" if dr == "in" else "FlowOutSignalOffPageConnector")
            oid = sid(it["id"])
            el = b.obj(cls, oid)
            txt = it["attributes"].get("text", "")
            self.text(el, "SignalConnectorDescription", txt[len(it.get("tag") or ""):].strip())
            r = b.obj(I + "SignalOffPageConnectorReferenceByNumber")
            b.s(r, "ReferencedDrawingNumber", it.get("tag"))
            b.comp(el, "ConnectorReference", [r])
            self.trace(el, it); self.attach_notes(el, it)
            sig_conn_ids[it["id"]] = (oid, el, sigs)
            self.mapped[("off-page connector (signal, %s)" % dr, cls)] += 1

        sig_rows = d["signals"]
        conn_host = {}
        def endpoint(txt, role):
            txt = (txt or "").strip()
            if txt.upper().startswith("OPC"):
                ref = re.search(r"\d+-\d+", txt)
                c = [v for k, v in sig_conn_ids.items() if ref and self.items[k].get("tag") == ref.group(0)]
                lab = [v for v in c if self.items_text(v[0]).lower().split(" ", 1)[-1] in txt.lower()]
                if len(lab) == 1:
                    return lab[0][0], True
                if len(c) == 1:
                    return c[0][0], True
                return None, True
            tag = re.sub(r"\s+loop box$", "", txt)
            return sig_obj.get(tag), False

        for s in sig_rows:
            typ = (s.get("type") or s.get("line_type") or "")
            cls = I + ("MeasuringLineFunction" if typ.startswith("impulse") else "SignalLineFunction")
            oid = "SIG_" + sid(s["id"])
            el = b.obj(cls, oid)
            src, src_c = endpoint(s.get("from"), "source")
            tgt, tgt_c = endpoint(s.get("to"), "target")
            if typ.lower().startswith("electrical"):
                b.enum(el, "SignalConveyingType", "Plant/Enumerations.SignalConveyingTypeClassification", "ElectricalSignalConveying")
            for fb in fblocks:
                mfb = re.search(r"on (\S+) input", fb["attributes"].get("function_letters", ""))
                if mfb and (s.get("to") or "").strip() == mfb.group(1) and "sqrt" in (typ + (s.get("note") or "")).lower():
                    b.s(el, "SignalProcessControlFunctions", fb["attributes"].get("text"))
                    b.pid(el, d["ctx_items"], fb["id"])
                    self.mapped[("function block (sqrt)", "SignalConveyingFunction.SignalProcessControlFunctions")] += 1
                    fb["_done"] = True
            b.ref(el, "Source", [src]); b.ref(el, "Target", [tgt])
            if not src or not tgt:
                self.report["signal_ends_unresolved"].append("%s %s -> %s" % (s["id"], s.get("from") if not src else "", s.get("to") if not tgt else ""))
            b.pid(el, d["ctx_signals"], s["id"])
            if self.as_read:
                b.ref(el, "ReferencedNotes", [self.note("AS-READ", "%s: from %s; to %s; type %s; %s" % (s["id"], s.get("from"), s.get("to"), typ, s.get("note") or ""), oid="ASREAD_" + sid(s["id"]))])
            host_tag = next((t for t in (s.get("from"), s.get("to")) if t in pif_el), None)
            if host_tag is None:
                ht = next((t for t in (s.get("from"), s.get("to")) if t and re.sub(r"\s+loop box$", "", t) in pif_el), None)
                host_tag = re.sub(r"\s+loop box$", "", ht) if ht else None
            if host_tag is None:
                # xE/xV source/target: host is their PIF
                for t in (s.get("from"), s.get("to")):
                    o = sig_obj.get(t)
                    if o:
                        par = b.ids[o][0].getparent()
                        while par is not None and par.get("type") != I + "ProcessInstrumentationFunction":
                            par = par.getparent()
                        if par is not None:
                            host_tag = par; break
            hel = host_tag if isinstance(host_tag, etree._Element) else pif_el.get(host_tag)
            if hel is None:
                self.report["signals_without_host"].append(s["id"]); continue
            self._sig_host = getattr(self, "_sig_host", defaultdict(list))
            self._sig_host[hel].append(el)
            self.mapped[("signal (%s)" % ("impulse" if "Measuring" in cls else "other"), cls)] += 1
            for k, (coid, cel, sigs) in sig_conn_ids.items():
                if s["id"] in sigs:
                    conn_host.setdefault(coid, (hel, cel))
        for hel, els in getattr(self, "_sig_host", {}).items():
            b.comp(hel, "SignalConveyingFunctions", els)
        hostc = defaultdict(list)
        for coid, (hel, cel) in conn_host.items():
            hostc[hel].append(cel)
        for hel, els in hostc.items():
            b.comp(hel, "SignalConnectors", els)
        for fb in fblocks:
            if not fb.get("_done"):
                self.unmapped(fb)
        pifs = list(pif_el.values())

        # ---------------- specials / notes not otherwise mapped
        for it in d["items"]:
            if it["id"] in self.obj_of or it["id"] in self.handled or it["id"] in self.merged_bubbles or it["id"] in self.done_special or it["id"] in sig_conn_ids:
                continue
            if it["category"] == "note":
                txt = (it.get("attributes") or {}).get("text") or json.dumps({k: v for k, v in (it.get("attributes") or {}).items() if k not in PROVENANCE}, ensure_ascii=False)
                mnum = re.match(r"Note (\d+)$", it["type"])
                nid = self.note(it["type"], txt, ident=mnum.group(1) if mnum else None, oid="NOTE_" + sid(it["id"]))
                n = b.ids[nid][0]; self.trace(n, it)
                if (it.get("status") or "").upper() == "HOLD":
                    b.ref(n, "ReferencedNotes", [self.note("HOLD", it.get("hold_reason") or "HOLD", oid="HOLD_" + sid(it["id"]))])
                self.mapped[(it["type"] if it["type"].startswith(("Note", "General")) else "note: " + it["type"], "Core/Note")] += 1
                continue
            if it["category"] == "instrument" and it.get("_done"):
                continue
            self.unmapped(it)

        # ---------------- MetaData
        tb = d.get("drawing", {})
        md = b.obj("Plant/Diagram.PlantMetaData", "PlantMetaData1")
        b.s(md, "DrawingNumber", tb.get("drawing_no"))
        b.mls(md, "DrawingName", tb.get("title")) if MI.prop("Plant/Diagram.PlantMetaData", "DrawingName") and "MultiLanguageString" in str(MI.prop_types("Plant/Diagram.PlantMetaData", "DrawingName")) else b.s(md, "DrawingName", tb.get("title"))
        b.s(md, "RevisionNumber", tb.get("revision"))
        b.s(md, "ProjectNumber", tb.get("project_no"))
        b.s(md, "EnterpriseName", tb.get("owner"))
        if self.as_read:
            keep = {k: tb[k] for k in ("revision_desc", "revision_date", "prior_revs", "contractor", "licensor", "based_on") if tb.get(k)}
            b.ref(md, "ReferencedNotes", [self.note("AS-READ", "; ".join("%s: %s" % kv for kv in keep.items()), oid="ASREAD_TITLEBLOCK")]) if keep else None

        # ---------------- assemble
        b.comp(pm, "ActuatingSystems", actsys)
        b.comp(pm, "MetaData", [md])
        b.comp(pm, "Notes", self.notes)
        b.comp(pm, "PipingNetworkSystems", pns_list)
        b.comp(pm, "ProcessInstrumentationFunctions", pifs)
        b.comp(pm, "TaggedPlantItems", tagged)
        b.check_refs()
        self.report["reference_type_problems"] = b.problems

        root = etree.Element("Model", name="PID_" + sid(tb.get("drawing_no", "drawing")), uri="http://pid-digitization.local/" + tb.get("drawing_no", "drawing"))
        etree.SubElement(root, "Import", prefix="Core", source="https://data.dexpi.org/models/2.0.1/Core.xml")
        etree.SubElement(root, "Import", prefix="Plant", source="https://data.dexpi.org/models/2.0.1/Plant.xml")
        em = b.obj("Core/EngineeringModel")
        b.comp(em, "ConceptualModel", [pm])
        b.dt(em, "ExportDateTime", datetime.datetime.now().replace(microsecond=0).isoformat())
        b.s(em, "OriginatingSystemName", "pid-digitization pid_to_dexpi.py (%s adapter)" % d["source"])
        root.append(em)
        return root

    def text(self, el, prop, val):
        if "Core/DataTypes.MultiLanguageString" in MI.prop_types(el.get("type"), prop):
            self.b.mls(el, prop, val)
        else:
            self.b.s(el, prop, val)

    def items_text(self, oid):
        return (self.items.get(oid.replace("_", "-"), {}).get("attributes") or {}).get("text", "")

    done_special = set()

    def unmapped(self, it):
        t = "HOLD; NOT MAPPED" if (it.get("status") or "").upper() == "HOLD" else "NOT MAPPED"
        a = {k: v for k, v in (it.get("attributes") or {}).items() if k not in PROVENANCE}
        txt = "%s [%s] %s%s%s" % (it["id"], it["type"], (it.get("tag") or "") + " ", "; ".join("%s: %s" % kv for kv in a.items()),
                                  (" | HOLD: " + it.get("hold_reason")) if it.get("hold_reason") else "")
        n = self.b.ids[self.note(t + ": " + it["type"], txt, oid="UNMAPPED_" + sid(it["id"]))][0]
        self.trace(n, it)
        self.mapped[(it["type"], "Core/Note (not mapped)")] += 1
        self.report["not_mapped_items"].append("%s %s" % (it["id"], it["type"]))


# --------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("job")
    ap.add_argument("--out")
    ap.add_argument("--source", default="auto", choices=["auto", "readers", "model"])
    ap.add_argument("--line-number", default="sequence", choices=["sequence", "full"])
    ap.add_argument("--no-as-read-notes", action="store_true")
    ap.add_argument("--no-validate", action="store_true")
    a = ap.parse_args()
    ad = pick_adapter(a.job, a.source)
    for attempt in range(1, 4):            # re-export if model.json changes while we work
        d = ad.load()
        if ad.name == "model":
            import model_export
            ex = model_export.ModelExporter(d, a.line_number, not a.no_as_read_notes)
        else:
            ex = Exporter(d, a.line_number, not a.no_as_read_notes)
        root = ex.run()
        out = a.out or os.path.join(a.job, "dexpi", d["drawing"].get("drawing_no", "drawing") + ".xml")
        if ad.name != "model" or os.stat(d["model_path"]).st_mtime_ns == d["model_mtime_ns"]:
            break
        print("model.json changed during export (attempt %d) - re-running" % attempt)
    else:
        raise SystemExit("model.json kept changing; nothing written")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    etree.ElementTree(root).write(out, pretty_print=True, xml_declaration=True, encoding="UTF-8")
    print("adapter: %s  ->  %s" % (ad.name, out))
    if ad.name == "model":
        import model_export
        rc = model_export.finish(ex, d, root, out, a, VALIDATE, XSD, SEMANTICS)
        return rc
    # counts
    inp = Counter("%s / %s" % (i["category"], i["type"]) for i in d["items"])
    print("\n== input counts ==")
    print("items: %d   lines: %d   topology lines: %d   inline_edges: %d   signals: %d   off-page entries: %d   unnumbered small bore: %d"
          % (len(d["items"]), len(d["lines"]), len(d["topology"]), len(d.get("inline_edges", [])), len(d["signals"]), len(d["offpage"]), len(d.get("unnumbered", []))))
    print("HOLD items: %d (%s)   HOLD lines: %d" % (sum(1 for i in d["items"] if (i.get("status") or "").upper() == "HOLD"),
          ", ".join(i["id"] for i in d["items"] if (i.get("status") or "").upper() == "HOLD"), sum(1 for l in d["lines"] if (l.get("status") or "").upper() == "HOLD")))
    print("\n== input type -> DEXPI class (count) ==")
    for (k, c), n in sorted(ex.mapped.items(), key=lambda x: (x[0][1], x[0][0])):
        if n:
            print("  %-48s -> %-55s %3d" % (k[:48], c, n))
    oc = Counter(e.get("type") for e in root.iter("Object"))
    print("\n== output objects per DEXPI class ==")
    for c, n in sorted(oc.items()):
        print("  %-60s %4d" % (c, n))
    print("  total objects: %d" % sum(oc.values()))
    pipes = oc.get(P + "Pipe", 0)
    print("\nconnections: %d Pipe objects (reader inline_edges %d + endpoint links)" % (pipes, len(d.get("inline_edges", []))))
    print("\n== exporter report ==")
    for k, v in ex.report.items():
        if v:
            print("  %s (%d): %s" % (k, len(v), "; ".join(map(str, v))))

    if not a.no_validate:
        print("\n== XSD validation ==")
        r = subprocess.run([sys.executable, VALIDATE, XSD, out], capture_output=True, text=True)
        print((r.stdout + r.stderr).strip())
        print("\n== check_semantics ==")
        r2 = subprocess.run([sys.executable, SEMANTICS, out], capture_output=True, text=True)
        print((r2.stdout + r2.stderr).strip()[-3000:])
        return r.returncode or r2.returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
