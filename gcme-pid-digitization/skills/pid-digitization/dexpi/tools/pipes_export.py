"""DEXPI 2.0.1 Plant export for a single-sheet model built by scripts/merge_pipes.py (first used on
14780-8120-25-21-0008).

  python3 <plugin>/skills/dexpi/tools/pipes_export.py [--job <job root, default cwd>]
Writes dexpi/<drawing_no>.xml, dexpi/unmapped.json, dexpi/export_counts.json. Read-only on model/.
Gate after export: validate.py (XSD), check_semantics.py, check_sizes.py, dexpi_graph.py --compare.
A node type missing from CLS/EQ stops the export ("no class for ..."): add one line to CLS/EQ with a
class looked up in schema/dexpi-xml-models-2.0.1/Plant.xml (never a guess); do not write a job-local exporter.

Why not model_export.py: model_export.ModelExporter targets the 0002-series schema (nodes/edges with run_side,
segment_id, side_map, sheet_ref/dir off-page rows, equipment types static mixer/column). This model has
`annotates` edges, lines with ordered `nodes`, off-page rows {item_id,line_id,direction FROM/TO} and
other type strings. It reuses the checked builder pid_to_dexpi.B (every class/property/enum looked up
in the 2.0.1 model files; nothing invented) and the same Note/PersistentIdentifier conventions.

Mapping rules (job-specific, see export_report.md):
  * process edge -> one Plant/Piping.Pipe (PersistentIdentifier = edge id) in the line's single segment;
    Source/Target as in the model edge. A Pipe end at an instrument (TE/FT/FXT/PI tap) is left open
    (PipingTargetItem cannot be an instrumentation function); the instrument gets a ProcessSignalGenerating
    Function whose SensingLocation is the piping item at the other end.
  * segment FlowDirection only when every edge of the line is flow_status DRAWN or INFERRED; INFERRED gets
    an AS-READ note. HOLD flow: no FlowDirection, HOLD note.
  * every holds.csv row -> exactly one Core/Note 'HOLD' with PersistentIdentifier (holds.csv, 'row N: ...').
    item -> its object; line -> the line's segment; signal -> its SignalLineFunction; reader row on a line
    -> PipingNetworkSystem; other rows (isolated, reader not on a line) -> PlantModel.Notes only.
  * annotates bubble -> valve/orifice body (PSV, FV, FE): bubble id merged into the body object (second
    PersistentIdentifier). Alarm flag -> instrument: merged into that instrument's PIF. sqrt block ->
    FIC/UC: not mapped as an edge (the drawn signal line carries it), listed in unmapped.json.
  * FIC -> control valve signal: Target = ActuatingFunction (in the FIC PIF) whose ActuatingSystem
    references the OperatedValve; edge listed in unmapped.json (DEXPI target is not the valve body).
"""
import argparse, collections, csv, datetime, hashlib, json, os, re, sys

ap = argparse.ArgumentParser()
ap.add_argument("--job", default=os.getcwd())
ap.add_argument("--tools", default=os.path.dirname(os.path.abspath(__file__)))
A = ap.parse_args()
sys.path.insert(0, A.tools)
from lxml import etree  # noqa: E402
import model_index as MI  # noqa: E402
from pid_to_dexpi import B, P, E, I, sid, SIMPLE_SIZE, TAG_RE, ENUM_ONHOLD, PROVENANCE  # noqa: E402

JOB = A.job
MODEL_CTX, HOLDS_CTX = "pid-digitization/model/model.json", "pid-digitization/model/holds.csv"
raw = open(os.path.join(JOB, "model", "model.json"), "rb").read()
m = json.loads(raw)
HR = list(csv.DictReader(open(os.path.join(JOB, "model", "holds.csv"), encoding="utf-8")))
jb = json.load(open(os.path.join(JOB, "job.json")))
tb = dict(jb.get("title_block") or {})
tb.setdefault("drawing_no", jb.get("drawing_no") or jb.get("job") or os.path.basename(os.path.abspath(JOB)))  # run_terra_pipeline writes it top-level
N = {n["id"]: n for n in m["nodes"]}
EDGES = m["edges"]
PROC = [e for e in EDGES if e["kind"] == "process"]
PIPE_IDS = [L["line_id"] for L in m["lines"]]  # model order
SIG_IDS = {e["line_id"] for e in EDGES if e["kind"] == "signal"}
b = B()
_ref = b.ref


def _merged_ref(parent, prop, ids):
    """one References element per property: extend an existing one (a 2nd element would hide the 1st from readers)"""
    ids = [i for i in ids if i]
    ex = parent.find("References[@property='%s']" % prop) if ids else None
    if ex is None:
        return _ref(parent, prop, ids)
    ex.set("objects", ex.get("objects") + " " + " ".join("#" + i for i in ids))
    next(t for t in b.refs if t[3] is ex)[2].extend(ids)


b.ref = _merged_ref
notes, unm, report = [], [], collections.defaultdict(list)
obj = {}             # model node id -> DEXPI object id (primary)
nodes_of = {}        # object id -> [PipingNode ids]
port_node = {}       # (model id, port) -> node id
used = collections.Counter()
mapped = collections.Counter()

CLS = {"gate valve": P + "GateValve", "check valve": P + "CheckValve", "control valve": P + "OperatedValve",
       "PSV": P + "SafetyValveOrFitting", "valve, bowtie with open centre circle": P + "OperatedValve",
       "concentric reducer": P + "PipeReducer", "spectacle blind": P + "LineBlind", "blank-off": P + "BlindFlange",
       "removable spool": P + "PipeFitting", "orifice plate (flow element body)": P + "FlowMeasuringElement",
       "Coriolis flow meter (flow element)": P + "MassFlowMeasuringElement", "pipe class break": P + "PropertyBreak",
       "strainer (T-type)": P + "Strainer", "SN item (box tag)": P + "PipeFitting", "branch tee": P + "PipeTee",
       # 14780-8120-25-21-0010 (classes looked up in schema/dexpi-xml-models-2.0.1/Plant.xml)
       "safety relief valve": P + "SafetyValveOrFitting", "ball valve": P + "BallValve", "globe valve": P + "GlobeValve",
       "reducer": P + "PipeReducer", "blankoff": P + "BlindFlange", "orifice flow element": P + "FlowMeasuringElement",
       "inline item box": P + "PipeFitting", "pressure pickup (pilot sensing point)": P + "PipeFitting",
       # type strings run_terra_pipeline.normalize_type emits (classes looked up in Plant.xml, package Piping)
       "butterfly valve": P + "ButterflyValve", "plug valve": P + "PlugValve", "needle valve": P + "NeedleValve",
       "blind flange": P + "BlindFlange", "spec break": P + "PropertyBreak", "strainer": P + "Strainer", "flange": P + "Flange"}
EQ = {"centrifugal pump": E + "CentrifugalPump", "shell and tube heat exchanger": E + "TubularHeatExchanger", "vessel (column)": E + "ProcessColumn",
      # Plant.xml package ProcessEquipment
      "vessel": E + "Vessel", "pressure vessel": E + "PressureVessel", "drum": E + "Vessel", "tank": E + "Tank",
      "column": E + "ProcessColumn", "tower": E + "ProcessColumn"}
eq_cls = lambda n: EQ.get(n["type"]) or EQ.get((n["type"] or "").strip().lower())
FALLBACK = P + "PipeFitting"  # type with no class: generic placeholder, OnHold + AS-READ note (never a guessed class)
inbound = lambda d: str(d or "").strip().lower() in ("from", "in", "incoming")  # pipeline writes in/out
SKIP_ATTR = lambda k: k in PROVENANCE or k.endswith("_px") or k in ("ports",)


def fits(cls, prop, oid):
    """oid's class is allowed in cls.prop (the check b.check_refs would otherwise fail the export on)"""
    return bool(oid) and oid in b.ids and bool(MI.supers_closure(b.ids[oid][1]) & set(MI.prop_types(cls, prop)))


def note(cls_txt, text, oid, ident=None):
    n = b.obj("Core/Note", oid)
    b.s(n, "LocalNoteIdentifier", ident)
    b.s(n, "NoteClassification", cls_txt)
    b.mls(n, "NoteText", text)
    notes.append(n)
    return oid


def pid(el, val, ctx=MODEL_CTX):
    p = b.obj("Core/PersistentIdentifier")
    b.s(p, "Context", ctx); b.s(p, "Value", val)
    b.comp(el, "PersistentIdentifiers", [p])


def text(el, prop, val):
    (b.mls if "Core/DataTypes.MultiLanguageString" in MI.prop_types(el.get("type"), prop) else b.s)(el, prop, val)


def asread(el, n, extra=None):
    a = {k: v for k, v in (n.get("attributes") or {}).items() if not SKIP_ATTR(k) and v not in (None, "", [], {})}
    a.update(extra or {})
    if n.get("type_basis"): a["type_basis"] = n["type_basis"]
    if a:
        b.ref(el, "ReferencedNotes", [note("AS-READ", "%s [%s] %s" % (n["id"], n.get("type", ""), "; ".join("%s: %s" % kv for kv in a.items())), "ASREAD_" + sid(n["id"]))])


# ---------- HOLD ledger: one note per holds.csv row
hold_idx = collections.defaultdict(list)
for k, r in enumerate(HR):
    hold_idx[(r["category"], r["ref"])].append(k)
carried = {}


def hold_notes(category, ref, el=None):
    out = []
    for k in hold_idx.get((category, ref), []):
        if k in carried: continue
        r = HR[k]
        nid = note("HOLD", "%s %s: %s - %s (sheet %s, location %s, source %s)" % (r["category"], r["ref"], r["what"], r["reason"], r["sheet"], r["location"], r["source"]), "HOLD_R%03d" % (k + 2))
        pid(b.ids[nid][0], "row %d: %s | %s | %s" % (k + 2, r["category"], r["ref"], r["what"]), HOLDS_CTX)
        carried[k] = el.get("id") if el is not None else "PlantModel.Notes"
        out.append(nid)
    if el is not None: b.ref(el, "ReferencedNotes", out)
    return out


# size HOLD rows ('line', <line>, 'size A->B') -> the one process edge A-B of that line (carried on its Pipe)
size_row = {}
for k, r in enumerate(HR):
    if r["category"] == "line" and r["what"].startswith("size ") and "->" in r["what"]:
        a_, b_ = (x.strip() for x in r["what"][5:].split("->"))
        es = [e["id"] for e in PROC if e["line_id"] == r["ref"] and {e["source"], e["target"]} == {a_, b_}]
        assert len(es) == 1, ("size HOLD row does not match exactly one edge", k + 2, es)
        assert es[0] not in size_row, ("two size HOLD rows on one edge", es[0])
        size_row[es[0]] = k
assert set(size_row) == {e["id"] for e in PROC if e.get("size_status") == "HOLD"}, "size HOLD rows != HOLD-size edges"


def hold_row(k, el):
    """carry one holds.csv row (by index) on el"""
    r = HR[k]
    nid = note("HOLD", "%s %s: %s - %s (sheet %s, location %s, source %s)" % (r["category"], r["ref"], r["what"], r["reason"], r["sheet"], r["location"], r["source"]), "HOLD_R%03d" % (k + 2))
    pid(b.ids[nid][0], "row %d: %s | %s | %s" % (k + 2, r["category"], r["ref"], r["what"]), HOLDS_CTX)
    carried[k] = el.get("id")
    b.ref(el, "ReferencedNotes", [nid])


def make_nodes(el, oid, n):
    ns = [b.obj(P + "PipingNode", "%s_N%d" % (oid, k + 1)) for k in range(n)]
    b.comp(el, "Nodes", ns)
    nodes_of[oid] = [x.get("id") for x in ns]
    return ns


def onhold(el, n):
    if (n.get("status") or "").upper() == "HOLD" and MI.prop(el.get("type"), "OnHold"):
        b.enum(el, "OnHold", ENUM_ONHOLD, "OnHold")


# ---------- annotations (bubble/flag -> body)
ann = [e for e in EDGES if e["kind"] == "annotates"]
merge_into = {}      # annotator id -> annotated id
for e in ann:
    s, t = N[e["source"]], N[e["target"]]
    if s["type"] == "square root function block":
        unm.append([e["id"], "annotates", "sqrt block -> %s association; the drawn signal line %s carries the same link; not a DEXPI relation of its own" % (t["tag"], next((x["id"] for x in EDGES if x["kind"] == "signal" and {x["source"], x["target"]} == {s["id"], t["id"]}), "-"))])
    else:
        merge_into[s["id"]] = t["id"]

# ---------- piping items
op_row = {o["item_id"]: o for o in m["off_page_connectors"]}
piping = {}
for n in m["nodes"]:
    k = n["kind"]
    cls = None
    unmapped_type = False
    if k in ("valve", "special", "reducer", "spec_break", "junction") or (k == "equipment" and n["type"] in CLS):
        cls = CLS.get(n["type"]) or CLS.get((n["type"] or "").strip().lower())
        if not cls:  # no class for this type: placeholder object on HOLD, listed, so the pipes through it stay connected
            cls, unmapped_type = FALLBACK, True
            unm.append([n["id"], n["type"], "no DEXPI class mapped for this type: generic PipeFitting placeholder, OnHold"])
            report["type without DEXPI class (PipeFitting placeholder, OnHold)"].append("%s %r" % (n["id"], n["type"]))
    elif k == "offpage" and n["id"] in op_row and op_row[n["id"]]["line_id"] in PIPE_IDS:
        cls = P + ("FlowInPipeOffPageConnector" if inbound(op_row[n["id"]]["direction"]) else "FlowOutPipeOffPageConnector")
    if not cls: continue
    oid = sid(n["id"])
    el = b.obj(cls, oid)
    tag = (n.get("tag") or "").strip()
    tprop = next((x for x in ("PipingComponentNumber", "PositionNumber") if MI.prop(cls, x)), None)
    if tag and tprop:  # off-page connectors have neither; their text goes to PipeConnectorDescription
        b.s(el, tprop, tag)
    onhold(el, n)
    if unmapped_type and (n.get("status") or "").upper() != "HOLD" and MI.prop(cls, "OnHold"):
        b.enum(el, "OnHold", ENUM_ONHOLD, "OnHold")
    if cls == P + "PropertyBreak":
        b.enum(el, "PipingClassBreak", "Plant/Enumerations.PipingClassBreakClassification", "PipingClassBreak")
    if cls == P + "PipeFitting" and n["type"] == "removable spool":
        b.s(el, "PipingComponentName", (n.get("attributes") or {}).get("text"))
    if "OffPageConnector" in cls:
        o = op_row[n["id"]]
        text(el, "PipeConnectorDescription", o.get("text"))
        r = b.obj(P + "PipeOffPageConnectorReferenceByNumber", "REF_" + oid)
        b.s(r, "ReferencedDrawingNumber", o.get("destination"))
        b.comp(el, "ConnectorReference", [r])
    ports = n.get("ports") or []
    if ports:
        for p_, x in zip(ports, make_nodes(el, oid, len(ports))):
            port_node[(n["id"], p_["port"])] = x.get("id")
            pid(x, "%s / port %s" % (n["id"], p_["port"]))
    else:
        make_nodes(el, oid, 3 if cls == P + "PipeTee" else 1 if cls in (P + "BlindFlange",) or "OffPageConnector" in cls else 2)
    pid(el, n["id"])
    hold_notes("item", n["id"], el)
    extra = {}
    if cls == P + "PropertyBreak":
        for sb in m["spec_breaks"]:
            if sb["item_id"] == n["id"]:
                extra["spec_break %s" % sb["line_id"]] = "%s toward %s / %s toward %s (status %s)" % (sb["spec_a_side"]["spec"], sb["spec_a_side"]["toward"], sb["spec_b_side"]["spec"], sb["spec_b_side"]["toward"], sb["status"])
    if n["type"] == "valve, bowtie with open centre circle":
        extra["DEXPI class"] = "generic OperatedValve (valve type HOLD, not refined)"
    if n["type"] == "SN item (box tag)" or unmapped_type:
        extra["DEXPI class"] = "generic PipeFitting placeholder (item type HOLD)" + (" - type %r has no mapped class" % n["type"] if unmapped_type else "")
    if "OffPageConnector" in cls:
        extra.update({"off_page_row": "%s %s %s" % (op_row[n["id"]]["direction"], op_row[n["id"]]["destination"], op_row[n["id"]].get("note", ""))})
    asread(el, n, extra)
    obj[n["id"]] = oid
    piping[n["id"]] = el
    mapped[(n["type"], cls)] += 1

# bubbles merged into bodies (PSV / FV / FE)
for a_, t_ in merge_into.items():
    if t_ in piping:
        pid(piping[t_], a_)
        obj[a_] = obj[t_]
        asread(piping[t_], N[a_], {"merged": "bubble %s %s merged into body %s" % (a_, N[a_]["tag"], t_)})
        mapped[(N[a_]["type"] + " (merged into body)", b.ids[obj[t_]][1])] += 1

# ---------- equipment
tagged = []
motors = collections.defaultdict(list)
for e in EDGES:
    if e["kind"] == "driver": motors[e["target"]].append(e["source"])
for n in m["nodes"]:
    if n["kind"] != "equipment" or n["id"] in obj: continue
    cls = eq_cls(n)
    if not cls:  # listed, not silently dropped
        unm.append([n["id"], n["type"], "equipment type has no DEXPI class mapped (add one to EQ from Plant.xml)"])
        report["equipment without DEXPI class (not exported)"].append("%s %s %r" % (n["id"], n.get("tag", ""), n["type"])); continue
    oid = sid(n["id"])
    el = b.obj(cls, oid)
    tag = n["tag"]
    b.s(el, "TagName", tag)
    mt = TAG_RE.match(tag)
    if mt:
        b.s(el, "TagNamePrefix", mt.group(1)); b.s(el, "TagNameSequenceNumber", mt.group(2)); b.s(el, "TagNameSuffix", mt.group(3))
    b.mls(el, "EquipmentDescription", (n.get("attributes") or {}).get("name"))
    noz = []
    for k, p_ in enumerate(n.get("ports") or []):
        ne = b.obj(E + "Nozzle", "%s_NZ%d" % (oid, k + 1))
        nd = make_nodes(ne, ne.get("id"), 1)[0]
        port_node[(n["id"], p_["port"])] = nd.get("id")
        pid(ne, "%s / port %s (exporter-created Nozzle, no nozzle tag drawn)" % (n["id"], p_["port"]))
        noz.append(ne); mapped[("equipment port", E + "Nozzle")] += 1
    mot = []
    for mid in motors.get(n["id"], []):
        me = b.obj(E + "MotorAsComponent", sid(mid))
        pid(me, mid); asread(me, N[mid]); hold_notes("item", mid, me)
        obj[mid] = sid(mid); mot.append(me); mapped[(N[mid]["type"].split(" (")[0], E + "MotorAsComponent")] += 1
    b.comp(el, "Motors", mot)
    b.comp(el, "Nozzles", noz)
    pid(el, n["id"]); onhold(el, n); hold_notes("item", n["id"], el); asread(el, n)
    obj[n["id"]] = oid; tagged.append(el); mapped[(n["type"], cls)] += 1

# ---------- instrumentation functions
pif = {}             # model id -> PIF/PCF element
for n in m["nodes"]:
    if n["kind"] != "instrument" or n["id"] in merge_into or n["id"] in m.get("signal_annotations", []): continue
    a = n.get("attributes") or {}
    if n["type"] == "square root function block":
        el = b.obj(I + "ProcessControlFunction", "PCF_" + sid(n["id"]))
    else:
        el = b.obj(I + "ProcessInstrumentationFunction", "PIF_" + sid(n["id"]))
        fl, tag = a.get("function_letters", ""), n.get("tag") or ""
        if re.fullmatch(r"[A-Z]{2,6}", fl) and tag.startswith(fl + " "):
            b.s(el, "ProcessInstrumentationFunctionCategory", fl[0])
            b.s(el, "ProcessInstrumentationFunctions", fl[1:])
            b.s(el, "ProcessInstrumentationFunctionNumber", tag[len(fl) + 1:])
        else:
            report["instrument tag not split (letters/number left empty)"].append("%s %r" % (n["id"], tag))
        loc = (a.get("location") or "").lower()
        lit = "Field" if loc.startswith("field") else "CentralLocation" if loc.startswith("dcs") else None
        if lit: b.enum(el, "Location", "Plant/Enumerations.LocationClassification", lit)
    pid(el, n["id"]); hold_notes("item", n["id"], el); asread(el, n)
    obj[n["id"]] = el.get("id"); pif[n["id"]] = el
    mapped[(n["type"], el.get("type"))] += 1
for a_, t_ in merge_into.items():          # alarm flags -> PIF of their instrument
    if t_ in pif:
        pid(pif[t_], a_); obj[a_] = obj[t_]
        asread(pif[t_], N[a_], {"merged": "flag %s merged into %s" % (a_, N[t_]["tag"])})
        mapped[(N[a_]["type"] + " (merged into PIF)", pif[t_].get("type"))] += 1
for x in m.get("signal_annotations", []):  # text on signal lines, no edge: notes only
    nid = note("AS-READ: text on signal line", "%s [%s] %s; %s" % (x, N[x]["type"], (N[x]["attributes"] or {}).get("text", ""), (N[x]["attributes"] or {}).get("on_signal_between", "")), "SIGTEXT_" + sid(x))
    pid(b.ids[nid][0], x)
    unm.append([x, N[x]["type"], "text on a signal line with no edge in the model; carried as Core/Note SIGTEXT_%s" % sid(x)])
    mapped[(N[x]["type"], "Core/Note")] += 1

# instrument taps (process edge ending at an instrument) -> PSGF.SensingLocation
psgf = collections.defaultdict(list)
for e in PROC:
    for end, other in (("target", "source"), ("source", "target")):
        if N[e[end]]["kind"] == "instrument":
            psgf[e[end]].append(e[other])
            unm.append([e[end], N[e[end]]["type"], "instrument %s at pipe end of %s: DEXPI Pipe cannot end at an instrumentation function; Pipe end left open, PSGF SensingLocation -> %s" % (N[e[end]]["tag"], e["id"], e[other])])
for iid, others in psgf.items():
    g = b.obj(I + "ProcessSignalGeneratingFunction", "PSGF_" + sid(iid))
    b.ref(g, "SensingLocation", [obj.get(o) for o in others if o in obj])
    pid(g, "%s sensing function (exporter-created)" % iid)
    b.comp(pif[iid], "ProcessSignalGeneratingFunctions", [g])
    mapped[("instrument tap (process edge to instrument)", I + "ProcessSignalGeneratingFunction")] += 1

# signal off-page connectors -> composed in the PIF at the other end of their signal
sig = [e for e in EDGES if e["kind"] == "signal"]
for n in m["nodes"]:
    if n["kind"] != "offpage" or n["id"] in obj: continue
    o = op_row.get(n["id"])
    if not o or o["line_id"] not in SIG_IDS:
        report["off-page connector not mapped"].append(n["id"]); continue
    cls = I + ("FlowInSignalOffPageConnector" if inbound(o["direction"]) else "FlowOutSignalOffPageConnector")
    el = b.obj(cls, sid(n["id"]))
    text(el, "SignalConnectorDescription", o.get("text"))
    r = b.obj(I + "SignalOffPageConnectorReferenceByNumber", "REF_" + sid(n["id"]))
    b.s(r, "ReferencedDrawingNumber", o.get("destination"))
    b.comp(el, "ConnectorReference", [r])
    pid(el, n["id"]); hold_notes("item", n["id"], el); asread(el, n)
    obj[n["id"]] = sid(n["id"])
    host = next(x for e in sig if n["id"] in (e["source"], e["target"]) for x in (e["source"], e["target"]) if x in pif)
    b.comp(pif[host], "SignalConnectors", [el])
    mapped[("off-page connector (signal, %s)" % o["direction"], cls)] += 1

# control valve actuation: AF in the FIC PIF + ActuatingSystem -> OperatedValve
actsys, af_of = [], {}
for e in sig:
    v = N[e["target"]]
    if v["kind"] == "valve" and e["target"] not in af_of and e["source"] in pif and e["target"] in obj:
        h = pif[e["source"]]; vo = obj[e["target"]]
        af = b.obj(I + "ActuatingFunction", "AF_" + vo)
        b.s(af, "ActuatingFunctionNumber", v["tag"])
        asy = b.obj(I + "ActuatingSystem", "AS_" + vo); b.s(asy, "ActuatingSystemNumber", v["tag"])
        ca = b.obj(I + "ControlledActuator", "CA_" + vo)
        ovr = b.obj(I + "OperatedValveReference", "OVR_" + vo); b.ref(ovr, "Valve", [vo])
        b.comp(asy, "ControlledActuator", [ca]); b.comp(asy, "OperatedValveReference", [ovr])
        b.ref(af, "Systems", [asy.get("id")])
        pid(af, "actuating function of %s %s (exporter-created)" % (e["target"], v["tag"]))
        b.comp(h, "ActuatingFunctions", [af]); actsys.append(asy); af_of[e["target"]] = af.get("id")
        mapped[("control valve actuation", I + "ActuatingFunction + ActuatingSystem")] += 1

host_sigs = collections.defaultdict(list)
for e in sig:
    if e["source"] not in pif and e["target"] not in pif:  # no instrument end: nothing in DEXPI can compose it
        unm.append([e["id"], "signal", "neither end (%s, %s) is an instrumentation function; not exported" % (e["source"], e["target"])])
        report["signal without instrument end (not exported)"].append(e["id"]); continue
    el = b.obj(I + "SignalLineFunction", sid(e["id"]))
    ends = []
    for w, prop in (("source", "Source"), ("target", "Target")):
        x = e[w]; o = af_of.get(x) or obj.get(x)
        if o and not fits(I + "SignalLineFunction", prop, o):  # signal drawn to a pipe item / tee / vessel: end left open
            unm.append([e["id"], "signal", "%s end %s (%s) is not a DEXPI signal %s; end left open" % (w, x, N[x]["type"] if x in N else "tee", prop.lower())])
            o = None
        ends.append(o)
    b.ref(el, "Source", [ends[0]]); b.ref(el, "Target", [ends[1]])
    if e["target"] in af_of:
        pid(el, "%s (target valve body %s mapped to its ActuatingFunction)" % (e["id"], e["target"]))
        unm.append([e["id"], "signal", "target is control valve body %s %s; DEXPI SignalLineFunction.Target must be a SignalConveyingFunctionTarget, so it points to ActuatingFunction %s (ActuatingSystem -> OperatedValve %s)" % (e["target"], N[e["target"]]["tag"], af_of[e["target"]], obj[e["target"]])])
    else:
        pid(el, e["id"])
    hold_notes("signal", e["id"], el)
    host = e["source"] if e["source"] in pif else e["target"]
    host_sigs[host].append(el)
    mapped[("signal edge (signal_type HOLD)", I + "SignalLineFunction")] += 1
for h, els in host_sigs.items():
    b.comp(pif[h], "SignalConveyingFunctions", els)

# ---------- lines -> PipingNetworkSystem / one segment / Pipes
line_of_item = {}
for L in m["lines"]:                      # compose each piping item in the first line that has it in its run, else first line listing it
    for x in L["run"]:
        if x in piping: line_of_item.setdefault(x, L["line_id"])
for L in m["lines"]:
    for x in L["nodes"]:
        if x in piping: line_of_item.setdefault(x, L["line_id"])
pns_list = []
for L in m["lines"]:
    lid = L["line_id"]; oid = sid(lid)
    pns = b.obj(P + "PipingNetworkSystem", oid)
    ok = L.get("line_no_status") == "OK"
    b.s(pns, "LineNumber", L.get("line_no") if ok else None)
    clean = lambda v: None if v in (None, "") or "HOLD" in str(v).upper() or "/" in str(v) and not SIMPLE_SIZE.match(str(v)) else v  # 'B1A1/B2A1' = two classes across a break: AS-READ only
    b.s(pns, "FluidCode", clean(L.get("fluid"))); b.s(pns, "PipingClassCode", clean(L.get("spec"))); b.s(pns, "InsulationType", clean(L.get("insulation")))
    # NominalDiameter only when every stretch (model.lines edge_sizes) is OK with one size SIMPLE_SIZE parses; else per-Pipe notes
    les = [e for e in PROC if e["line_id"] == lid]
    st = L.get("edge_sizes") or []
    assert len(st) == len(L["nodes"]) - 1 == len(les), ("edge_sizes / nodes / edges count", lid)
    took = set()
    for k_, x_ in enumerate(st):   # stretch k = nodes[k]..nodes[k+1]; must equal that edge's own size fields
        ek = [e for e in les if e["id"] not in took and {e["source"], e["target"]} == {L["nodes"][k_], L["nodes"][k_ + 1]}][:1]  # a loop line (T-x-T) has two edges on one node pair
        took.update(e["id"] for e in ek)
        assert len(ek) == 1 and (ek[0]["size"], ek[0]["size_status"]) == (x_["size"], x_["status"]), ("stretch/edge size mismatch", lid, k_)
    vals = {(x_["size"], x_["status"]) for x_ in st}
    sz = next(iter(vals))[0] if len(vals) == 1 and next(iter(vals))[1] == "OK" else ""
    mm = SIMPLE_SIZE.match(sz)
    if mm:
        b.s(pns, "NominalDiameterRepresentation", sz); b.s(pns, "NominalDiameterNumericalValueRepresentation", mm.group(1))
        report["NominalDiameter written (all stretches OK, one size)"].append("%s %s" % (lid, sz))
    elif sz:
        report["NominalDiameter left empty: one OK size but glyph not parsed by SIMPLE_SIZE (per-Pipe AS-READ)"].append("%s %s" % (lid, sz))
        unm.append([lid, "line size", "all %d stretches %s OK, but %s is not parsed by SIMPLE_SIZE (no conversion): PNS/segment NominalDiameter empty, size carried per Pipe as AS-READ note SIZE_* (Plant/Piping.Pipe has no NominalDiameter property, Plant.xml:4906)" % (len(st), sz, sz)])
    else:
        report["NominalDiameter left empty: stretches differ or HOLD (per-Pipe AS-READ / HOLD)"].append("%s %s" % (lid, "+".join("%s %s x%d" % (v[0] or "-", v[1], sum(1 for x_ in st if (x_["size"], x_["status"]) == v)) for v in sorted(vals))))
        unm.append([lid, "line size", "stretch sizes %s: PNS/segment NominalDiameter empty; each OK stretch carried on its Pipe as AS-READ note SIZE_*, each HOLD stretch as its holds.csv HOLD note on the Pipe (Plant/Piping.Pipe has no NominalDiameter property, Plant.xml:4906)" % ", ".join("%s %s x%d" % (v[0] or "(none)", v[1], sum(1 for x_ in st if (x_["size"], x_["status"]) == v)) for v in sorted(vals))])
    if L.get("size") and sz and L["size"] != sz:
        report["line-level size string differs from stretch glyph (flag, not changed)"].append("%s line size %r, stretches %r" % (lid, L["size"], sz))
    if (L.get("status") or "").upper() == "HOLD": b.enum(pns, "OnHold", ENUM_ONHOLD, "OnHold")
    seg = b.obj(P + "PipingNetworkSegment", oid + "_S1")
    b.s(seg, "SegmentNumber", "S1")
    b.s(seg, "FluidCode", clean(L.get("fluid"))); b.s(seg, "InsulationType", clean(L.get("insulation")))
    items = [piping[x] for x in L["nodes"] if x in piping and line_of_item.get(x) == lid]
    has_brk = any(N[x]["kind"] == "spec_break" for x in L["nodes"])
    if not has_brk: b.s(seg, "PipingClassCode", clean(L.get("spec")))
    else: report["segment PipingClassCode left empty (PropertyBreak on line; sides in AS-READ of the break)"].append(lid)
    if mm:
        b.s(seg, "NominalDiameterRepresentation", sz); b.s(seg, "NominalDiameterNumericalValueRepresentation", mm.group(1))
    fs = {e["flow_status"] for e in les}
    if les and fs <= {"DRAWN", "INFERRED"}:
        b.enum(seg, "FlowDirection", "Plant/Enumerations.PipingNetworkSegmentFlowClassification", "SingleFlowPipingNetworkSegment")
        report["FlowDirection SingleFlow (%s)" % "+".join(sorted(fs))].append(lid)
    elif les:
        report["FlowDirection left empty (flow_status %s)" % "+".join(sorted(fs))].append(lid)
    if hold_idx.get(("line", lid)): b.enum(seg, "OnHold", ENUM_ONHOLD, "OnHold")
    conns = []
    for e in les:
        pe = b.obj(P + "Pipe", sid(e["id"]))
        for w, ri, rn in (("source", "SourceItem", "SourceNode"), ("target", "TargetItem", "TargetNode")):
            x = e[w]; o = obj.get(x)
            if N[x]["kind"] == "instrument" or o is None or o.startswith(("PIF_", "PCF_")):
                report["Pipe end left open (instrument tap)"].append("%s %s %s" % (e["id"], w, x)); continue
            pn = e.get(w + "_port")
            if (x, pn) in port_node:
                nd = port_node[(x, pn)]
            elif N[x].get("ports") or N[x]["kind"] == "equipment":
                nd = None   # ports named by position only: never pick one for an edge that does not name it
                report["edge does not name a port of a port-ful item (item ref only, no node)"].append("%s %s" % (e["id"], x))
            else:
                ns = [z for z in nodes_of.get(o, []) if z not in used]
                nd = ns[0] if ns else None
                if nd is None: report["over-connected (more pipes than nodes; item ref only)"].append("%s %s" % (e["id"], x))
            if nd: used[nd] += 1
            item_ref = b.ids[nd][0].getparent().getparent().get("id") if nd and b.ids[nd][0].getparent().getparent().get("type") == E + "Nozzle" else o
            if not fits(P + "Pipe", ri, item_ref):  # e.g. equipment end with no named nozzle: never point a Pipe at the vessel body
                report["Pipe end left open (end is not a piping item / nozzle)"].append("%s %s %s" % (e["id"], w, x)); continue
            b.ref(pe, ri, [item_ref]); b.ref(pe, rn, [nd])
        pid(pe, e["id"])
        if not mm:
            if e["size_status"] == "HOLD":
                hold_row(size_row[e["id"]], pe)
            else:
                b.ref(pe, "ReferencedNotes", [note("AS-READ: size", "%s size %s (stretch status %s; basis %s)" % (e["id"], e["size"], e["size_status"], e.get("size_basis", "")), "SIZE_" + sid(e["id"]))])
                mapped[("stretch size (line not one OK size)", "Core/Note AS-READ on Pipe")] += 1
        conns.append(pe)
    b.comp(seg, "Items", items); b.comp(seg, "Connections", conns)
    b.comp(pns, "Segments", [seg])
    for k in ("line",):
        hold_notes(k, lid, seg)
    hold_notes("reader", lid, pns)
    extra = {kk: L[kk] for kk in ("line_no", "line_no_status", "line_no_basis", "size", "fluid", "spec", "insulation", "thickness_class", "thickness_basis", "service", "flow", "flow_status", "direction_basis", "from", "to") if L.get(kk) not in (None, "")}
    nid = note("AS-READ", "%s: %s" % (lid, "; ".join("%s: %s" % kv for kv in extra.items())), "ASREAD_" + oid)
    b.ref(pns, "ReferencedNotes", [nid])
    if "INFERRED" in fs and fs <= {"DRAWN", "INFERRED"}:
        b.ref(seg, "ReferencedNotes", [note("AS-READ", "FlowDirection INFERRED, not drawn (pid-trace-rules: pump discharge / PSV inlet-outlet): %s" % L.get("direction_basis", ""), "INFFLOW_" + oid)])
    pid(pns, lid)
    pns_list.append(pns); mapped[("line (model.lines)", P + "PipingNetworkSystem")] += 1
    mapped[("process edge", P + "Pipe")] += len(conns)
orphan = [x for x in piping if x not in line_of_item]
if orphan:  # floating items (on no traced line): one OnHold system so they stay in the model, never attached to a guessed line
    pns = b.obj(P + "PipingNetworkSystem", "UNCONNECTED")
    seg = b.obj(P + "PipingNetworkSegment", "UNCONNECTED_S1")
    b.enum(pns, "OnHold", ENUM_ONHOLD, "OnHold"); b.enum(seg, "OnHold", ENUM_ONHOLD, "OnHold")
    b.ref(pns, "ReferencedNotes", [note("HOLD", "piping items on no traced line (floating): %s" % ", ".join(orphan), "HOLD_UNCONNECTED")])
    b.comp(seg, "Items", [piping[x] for x in orphan]); b.comp(pns, "Segments", [seg])
    pid(pns, "piping items on no line (exporter-created)")
    pns_list.append(pns); report["piping items on no line (system UNCONNECTED, OnHold)"].extend(orphan)

# ---------- model notes, remaining holds, metadata
for n in m["notes"]:
    nid = note("DRAWING NOTE: " + n["kind"], n.get("text") or "", "NOTE_" + sid(n["id"]))
    pid(b.ids[nid][0], n["id"]); hold_notes("note", n["id"], b.ids[nid][0])
    mapped[("model note (%s)" % n["kind"], "Core/Note")] += 1
for k, r in enumerate(HR):               # isolated / reader rows not on a line: carried in PlantModel.Notes only
    if k not in carried:
        nid = hold_notes(r["category"], r["ref"], None)[0]
        tg = []
        if r["category"] == "reader":   # hang on the PNS of the lines named in ref (a..b = range), or on E-2102's exporter-created nozzles
            named = [x for x in PIPE_IDS if re.search(r"(?<![\w-])%s(?![\w])" % re.escape(x), r["ref"])]
            if ".." in r["ref"] and len(named) == 2:  # a..b = model-order range of pipes
                i0, i1 = sorted(PIPE_IDS.index(x) for x in named); named = PIPE_IDS[i0:i1 + 1]
            tg = [sid(x) for x in named if sid(x) in b.ids]
            if r["ref"] in N and N[r["ref"]]["kind"] == "equipment":
                tg = [x for x in b.ids if x.startswith(sid(r["ref"]) + "_NZ") and b.ids[x][1] == E + "Nozzle"]
        for t in tg: b.ref(b.ids[t][0], "ReferencedNotes", [nid])
        if tg:
            carried[k] = " ".join(tg); continue
        report["HOLD rows carried as PlantModel note only (object not HOLD in the model)"].append("row %d %s %s" % (k + 2, r["category"], r["ref"]))
assert len(carried) == len(HR), (len(carried), len(HR))
md = b.obj("Plant/Diagram.PlantMetaData", "PlantMetaData1")
b.s(md, "DrawingNumber", tb.get("drawing_no")); text(md, "DrawingName", " / ".join(tb.get("title") or []))
b.s(md, "RevisionNumber", tb.get("revision")); b.s(md, "ProjectNumber", tb.get("proj_no")); b.s(md, "EnterpriseName", tb.get("client"))
keep = {k: tb[k] for k in ("revision_description", "revision_date", "contractors", "licensor_basis", "revision_history", "issue_status") if tb.get(k)}
b.ref(md, "ReferencedNotes", [note("AS-READ", "title block: " + "; ".join("%s: %s" % kv for kv in keep.items()), "ASREAD_TITLEBLOCK")])
for n in m["nodes"]:
    if n["id"] not in obj and n["id"] not in m.get("signal_annotations", []):
        report["model node without DEXPI object"].append("%s %s" % (n["id"], n["type"]))

pm = b.obj("Plant/PlantModel", "PlantModel1")
b.comp(pm, "ActuatingSystems", actsys); b.comp(pm, "MetaData", [md]); b.comp(pm, "Notes", notes)
b.comp(pm, "PipingNetworkSystems", pns_list); b.comp(pm, "ProcessInstrumentationFunctions", list(pif.values()))
b.comp(pm, "TaggedPlantItems", tagged)
b.check_refs()
assert not b.problems, b.problems
root = etree.Element("Model", name="PID_" + sid(tb["drawing_no"]), uri="http://pid-digitization.local/" + tb["drawing_no"])
etree.SubElement(root, "Import", prefix="Core", source="https://data.dexpi.org/models/2.0.1/Core.xml")
etree.SubElement(root, "Import", prefix="Plant", source="https://data.dexpi.org/models/2.0.1/Plant.xml")
em = b.obj("Core/EngineeringModel")
b.comp(em, "ConceptualModel", [pm])
b.dt(em, "ExportDateTime", datetime.datetime.fromtimestamp(os.stat(os.path.join(JOB, "model", "model.json")).st_mtime).replace(microsecond=0).isoformat())  # deterministic: model.json mtime
b.s(em, "OriginatingSystemName", "pid-digitization skills/dexpi/tools/pipes_export.py (on pid_to_dexpi.B), model.json md5 " + hashlib.md5(raw).hexdigest())
root.append(em)
out = os.path.join(JOB, "dexpi", tb["drawing_no"] + ".xml")
etree.ElementTree(root).write(out, pretty_print=True, xml_declaration=True, encoding="UTF-8")
json.dump(unm, open(os.path.join(JOB, "dexpi", "unmapped.json"), "w"), indent=1, ensure_ascii=False)
oc = collections.Counter(o.get("type") for o in root.iter("Object"))
hn = sum(1 for n in notes if n.findtext(".//Data[@property='NoteClassification']/String") == "HOLD")
json.dump({"model_md5": hashlib.md5(raw).hexdigest(), "objects_by_class": dict(sorted(oc.items())), "mapped": {"%s -> %s" % k: v for k, v in sorted(mapped.items())},
           "report": {k: v for k, v in report.items()}, "hold_notes": hn, "holds_csv_rows": len(HR), "carried_on": {"row %d" % (k + 2): v for k, v in sorted(carried.items())}},
          open(os.path.join(JOB, "dexpi", "export_counts.json"), "w"), indent=1, ensure_ascii=False)
print(out, "objects", sum(oc.values()), "HOLD notes", hn, "/", len(HR), "unmapped rows", len(unm))
for k, v in report.items(): print(" ", k, len(v))
