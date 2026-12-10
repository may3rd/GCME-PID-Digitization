#!/usr/bin/env python3
"""build_combined_html.py - combined connectivity viewer parsed FROM DEXPI 2.0.1 XMLs.
Usage: python3 build_combined_html.py <job_dir> [--xml-0002A PATH] [--out PATH]
Reads <job>/dexpi/*.xml for each sheet of model.json + the 0002A XML, links sheets at model.connector_matches,
writes a self-contained HTML (cytoscape inlined; only the Barlow font link is external) styled like
<job>/input/reference_connectivity_0002A.html."""
import argparse, hashlib, json, os, re, sys
from lxml import etree
HERE = os.path.dirname(os.path.abspath(__file__))
CYTO = os.path.join(HERE, "..", "vendor", "cytoscape.min.js")
P, E, I = "Plant/Piping.", "Plant/ProcessEquipment.", "Plant/Instrumentation."
KIND = {P + "GateValve": "valve", P + "BallValve": "valve", P + "GlobeValve": "valve", P + "OperatedValve": "cv", P + "CheckValve": "check",
        P + "SafetyValveOrFitting": "psv", P + "LineBlind": "blind", P + "BlindFlange": "blind", P + "PipeTee": "tee",
        P + "FlowInPipeOffPageConnector": "opc_in", P + "FlowOutPipeOffPageConnector": "opc_out",
        I + "FlowInSignalOffPageConnector": "sopc", I + "FlowOutSignalOffPageConnector": "sopc",
        I + "ProcessInstrumentationFunction": "inst", I + "ProcessSignalGeneratingFunction": "sensor", I + "ActuatingFunction": "inst",
        E + "Nozzle": "nozzle"}
EQUIP = (E + "CentrifugalPump", E + "Vessel", E + "PressureVessel")
SHEETCOL = {"0002A": "#1f5fa8", "0002": "#0f9488", "0003": "#8a4fc4"}


def txt(o, prop):
    d = o.find("Data[@property='%s']" % prop)
    if d is None:
        return ""
    s = d.find(".//Data[@property='Value']/String")
    if s is None:
        s = d.find("String")
    if s is None:
        r = d.find("DataReference")
        return r.get("data").rsplit(".", 1)[-1] if r is not None else ""
    return s.text or ""


def refs(o, prop):
    return [x.lstrip("#") for r in o.findall("References[@property='%s']" % prop) for x in r.get("objects", "").split()]


def parse(path, sheet):
    root = etree.parse(path).getroot()
    objs = {o.get("id"): o for o in root.iter("Object") if o.get("id")}
    notes = {i: (txt(o, "NoteClassification"), txt(o, "NoteText")) for i, o in objs.items() if o.get("type") == "Core/Note"}
    md = next((o for o in objs.values() if o.get("type") == "Plant/Diagram.PlantMetaData"), None)
    meta = {k: txt(md, k) for k in ("DrawingNumber", "DrawingName", "RevisionNumber", "ProjectNumber", "EnterpriseName")} if md is not None else {}
    pid = lambda o: [txt(p, "Value") for p in o.findall("Components[@property='PersistentIdentifiers']/Object")] if o is not None else []
    q = lambda i: "%s:%s" % (sheet, i)
    def nn(o):
        ns = [notes[r] for r in refs(o, "ReferencedNotes") if r in notes]
        return ns, any(c == "HOLD" for c, _ in ns), any(c == "INFERRED" for c, _ in ns)
    nodes, edges = {}, []
    def label(o):
        for k in ("TagName", "PositionNumber", "PipingComponentNumber", "SubTagName", "ProcessSignalGeneratingFunctionNumber", "ActuatingFunctionNumber"):
            v = txt(o, k)
            if v:
                return v
        if o.get("type") == I + "ProcessInstrumentationFunction":
            c, f, n = txt(o, "ProcessInstrumentationFunctionCategory"), txt(o, "ProcessInstrumentationFunctions"), txt(o, "ProcessInstrumentationFunctionNumber")
            if c or n:
                return "%s%s-%s" % (c, f, n)
        r = o.find(".//Data[@property='ReferencedDrawingNumber']")
        if r is not None:
            return (txt(o, "PipeConnectorDescription") or txt(o, "SignalConnectorDescription") or "")[:28] + " / " + r.findtext("String")
        return ""
    def add(o, kind):
        ns, hold, inf = nn(o)
        nodes[o.get("id")] = dict(id=q(o.get("id")), sheet=sheet, parent="SHEET_" + sheet, kind=kind, cls=o.get("type").split("/")[-1], label=label(o),
                                  desc=txt(o, "EquipmentDescription") or txt(o, "PipeConnectorDescription") or txt(o, "SignalConnectorDescription"),
                                  ref=txt(o, "ReferencedDrawingNumber") if False else (o.findtext(".//Data[@property='ReferencedDrawingNumber']/String") or ""),
                                  hold=hold, inferred=inf, notes=["%s: %s" % n for n in ns], src=pid(o)[:2])
    for i, o in objs.items():
        t = o.get("type")
        if t in EQUIP:
            add(o, "equip")
        elif t in KIND:
            add(o, KIND[t])
        elif t.startswith(P) and o.find("Components[@property='Nodes']") is not None and t != P + "Pipe":
            add(o, "fitting")
    # Pipes
    for pns in (o for o in objs.values() if o.get("type") == P + "PipingNetworkSystem"):
        ln = txt(pns, "LineNumber"); lid = next(iter(pid(pns)), "")
        pns_notes, pns_hold, _ = nn(pns)
        holdflow = any(c == "HOLD" and "flow direction HOLD" in t_ for c, t_ in pns_notes)
        for seg in pns.findall("Components[@property='Segments']/Object"):
            sn, shold, sinf = nn(seg)
            flow = txt(seg, "FlowDirection") == "SingleFlowPipingNetworkSegment"
            for pe in seg.findall("Components[@property='Connections']/Object"):
                pn, phold, pinf = nn(pe)
                ends = []
                for w in ("SourceItem", "TargetItem"):
                    r = refs(pe, w)
                    if r and r[0] in objs and objs[r[0]].get("type") == E + "Nozzle" and r[0] not in nodes:
                        add(objs[r[0]], "nozzle")
                    if r and r[0] in nodes:
                        ends.append(nodes[r[0]]["id"])
                    else:
                        tid = pe.get("id") + "_open" + w[0]
                        nodes[tid] = dict(id=q(tid), sheet=sheet, parent="SHEET_" + sheet, kind="open", cls="open pipe end", label="open end", notes=["%s: %s" % n for n in pn if "open" in n[1]], hold=False, inferred=False, src=[])
                        ends.append(q(tid))
                edges.append(dict(s=ends[0], t=ends[1], kind="process", sheet=sheet, line=ln or lid, lineid=lid, fluid=txt(pns, "FluidCode"), size=txt(seg, "NominalDiameterRepresentation") or txt(pns, "NominalDiameterRepresentation"),
                                  pclass=txt(seg, "PipingClassCode"), seg=txt(seg, "SegmentNumber"), flow=flow, inferred=flow and (sinf or pinf), hold=pns_hold or shold or phold or holdflow or not flow,
                                  holdflow=holdflow or not flow, notes=["%s: %s" % n for n in pn + sn], src=pid(pe)[:1]))
    # nozzles -> equipment
    for o in objs.values():
        if o.get("type") in EQUIP:
            for nz in o.findall("Components[@property='Nozzles']/Object"):
                if nz.get("id") not in nodes:
                    add(nz, "nozzle")
                edges.append(dict(s=nodes[nz.get("id")]["id"], t=nodes[o.get("id")]["id"], kind="tap", sheet=sheet, line="nozzle of " + nodes[o.get("id")]["label"]))
    # instrumentation
    for o in objs.values():
        t = o.get("type")
        if t in (I + "SignalLineFunction", I + "MeasuringLineFunction"):
            ns, hold, _ = nn(o)
            s_, t_ = (refs(o, "Source") or [None])[0], (refs(o, "Target") or [None])[0]
            ends = []
            for w, x in (("S", s_), ("T", t_)):
                if x in nodes:
                    ends.append(nodes[x]["id"])
                else:
                    tid = o.get("id") + "_open" + w
                    nodes[tid] = dict(id=q(tid), sheet=sheet, parent="SHEET_" + sheet, kind="open", cls="unresolved signal end", label="", notes=[n for c, n in ns if c == "AS-READ"], hold=False, inferred=False, src=[])
                    ends.append(q(tid))
            edges.append(dict(s=ends[0], t=ends[1], kind="sense" if "Measuring" in t else "signal", sheet=sheet, line=o.get("id"), hold=hold, notes=["%s: %s" % n for n in ns], src=pid(o)[:1]))
        if t == I + "ProcessSignalGeneratingFunction":
            for x in refs(o, "SensingLocation"):
                tgt = nodes.get(x, {}).get("id")
                if not tgt:   # sensing location = segment -> first item/pipe end of it
                    seg = objs.get(x)
                    it = next((i_.get("id") for i_ in seg.iter("Object") if i_.get("id") in nodes), None) if seg is not None else None
                    tgt = nodes[it]["id"] if it else None
                if tgt:
                    edges.append(dict(s=nodes[o.get("id")]["id"], t=tgt, kind="tap", sheet=sheet, line="sensing location"))
        if t == I + "ActuatingFunction":
            for sy in refs(o, "Systems"):
                for v in (objs[sy].iter("Object") if sy in objs else []):
                    for vv in refs(v, "Valve"):
                        if vv in nodes:
                            edges.append(dict(s=nodes[o.get("id")]["id"], t=nodes[vv]["id"], kind="signal", sheet=sheet, line="actuates"))
    # PIF -> its PSGF/AF children
    for o in objs.values():
        if o.get("type") == I + "ProcessInstrumentationFunction":
            for c in o.findall("Components/Object"):
                if c.get("id") in nodes and c.get("type") != I + "ProcessInstrumentationFunction" and nodes[c.get("id")]["kind"] in ("sensor", "inst"):
                    edges.append(dict(s=nodes[o.get("id")]["id"], t=nodes[c.get("id")]["id"], kind="signal", sheet=sheet, line="function of " + nodes[o.get("id")]["label"]))
    gnotes = [t_ for c, t_ in notes.values() if c == "General note"]
    return dict(meta=meta, nodes=list(nodes.values()), edges=edges, objs=objs, raw=nodes, notes=gnotes)


md5 = lambda f: hashlib.md5(open(f, "rb").read()).hexdigest()
MODEL_LINK_KINDS = ("tag_to_body", "annotates")   # R3-7: drawn as own toggleable layers, not pipes/signals


sidm0 = lambda x: "M" + re.sub(r"[^A-Za-z0-9]", "_", x)
norm = lambda t: re.sub(r"[\s/]+", " ", t or "").strip().upper()   # R4: model text 'FROM LEVEL / CONTROLLER' == drawing 'FROM LEVEL CONTROLLER'


def model_links(m, sheets):
    """model edges of kind tag_to_body / annotates -> viewer links between the XML objects that carry the model ids"""
    by_src = {}   # model id -> viewer node id, via the exporter's xs:ID rule (sid: 'M' + non-alnum -> '_', optional class prefix)
    for S in sheets.values():
        for k, n in S["raw"].items():
            mm = re.match(r"^(?:[A-Z]+_)?(M\d{4}_[A-Z]+_\d+)$", k)
            if mm:
                key = mm.group(1)
                if k == key or key not in by_src:
                    by_src[key] = n["id"]
    for S in sheets.values():   # R4: the PersistentIdentifier Value is the model id itself
        for n in S["raw"].values():
            for x in n.get("src") or []:
                if x:
                    by_src.setdefault(sidm0(x), n["id"])
    sidm = lambda x: "M" + re.sub(r"[^A-Za-z0-9]", "_", x)
    mn = {n["id"]: n for n in m.get("nodes", [])}
    out, extra = [], []
    for e in m.get("edges", []):
        if e.get("kind") not in MODEL_LINK_KINDS or str(e.get("sheet")) not in sheets:
            continue
        ends = []
        for w in ("source", "target"):
            x = e[w]; nid = by_src.get(sidm(x))
            if not nid:   # model item not exported as a viewer node (e.g. a tag or annotation): add a small placeholder
                nid = "%s:MODEL_%s" % (e["sheet"], x); n0 = mn.get(x, {})
                if nid not in [z["id"] for z in extra]:
                    extra.append(dict(id=nid, sheet=e["sheet"], parent="SHEET_" + e["sheet"], kind="mref", cls="model item (no DEXPI object)",
                                      label=n0.get("tag") or x, desc=n0.get("type", ""), ref="", hold=False, inferred=False, notes=[], src=[x]))
            ends.append(nid)
        out.append(dict(s=ends[0], t=ends[1], kind=e["kind"], sheet=e["sheet"], line="%s: %s -> %s" % (e["id"], e["source"], e["target"]), mid=e["id"]))
    return out, extra


def opc_for_line(S, lineid=None, seq=None):
    """pipe OPC node id on the PNS whose model line id == lineid, or whose LineNumber/notes contain seq"""
    for pns in (o for o in S["objs"].values() if o.get("type") == P + "PipingNetworkSystem"):
        ids = [p.findtext("Data[@property='Value']/String") for p in pns.findall("Components[@property='PersistentIdentifiers']/Object")]
        if (lineid and lineid in ids) or (seq and seq == (pns.findtext("Data[@property='LineNumber']/String") or "")):
            for o in pns.iter("Object"):
                if S["raw"].get(o.get("id"), {}).get("kind", "").startswith("opc"):
                    return S["raw"][o.get("id")]["id"]
    return None


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("job")
    ap.add_argument("--xml-0002A", default="/workspace/pid-digitization/14780-8120-25-25-0002A/deliver/14780-8120-25-25-0002A.xml")
    ap.add_argument("--out"); a = ap.parse_args()
    job = os.path.abspath(a.job); m = json.load(open(os.path.join(job, "model", "model.json")))
    sheets = {}
    sheets["0002A"] = parse(a.xml_0002A, "0002A")
    mpath = os.path.join(job, "model", "model.json")
    sources = [dict(role="model", file=mpath, md5=md5(mpath)), dict(role="0002A XML", file=a.xml_0002A, md5=md5(a.xml_0002A))]
    for s in m["sheets"]:
        dn = s.split()[0]; sh = dn.rsplit("-", 1)[-1]
        xp = os.path.join(job, "dexpi", dn + ".xml")
        sheets[sh] = parse(xp, sh); sources.append(dict(role=sh + " XML", file=xp, md5=md5(xp)))
    holds = {h["id"]: h for h in m.get("holds", []) if "/" in str(h.get("sheet")) or "OPC" in h.get("location", "")}
    links, matched = [], set()
    opcs = {o["id"]: o for o in m.get("off_page_connectors", [])}
    for cm in m.get("connector_matches", []):
        o = opcs[cm["connector"]]; S = sheets[o["sheet"]]; other = re.match(r"(\S+)", cm["matched_to"]).group(1)
        T = sheets.get(other)
        if o.get("kind") == "signal":
            cand = [n for n in S["nodes"] if n["kind"] == "sopc" and n["ref"] == o["sheet_ref"]]
            src = next((n["id"] for n in cand if norm(n["desc"]) == norm(o["text"])), None)
            tdesc = re.search(r"\(([^,)]+)", cm["matched_to"]); tdesc = tdesc.group(1) if tdesc else ""
            tgt = next((n["id"] for n in T["nodes"] if n["kind"] == "sopc" and n["ref"].endswith("25-" + o["sheet"]) and norm(n["desc"]) == norm(tdesc)), None)
            kind = "xsignal"
        else:
            src = opc_for_line(S, lineid=o["line"])
            seq = re.search(r"-(\d{2}-\d{6})-", cm["matched_to"]); tgt = opc_for_line(T, seq=seq.group(1) if seq else None)
            kind = "xlink"
        hs = [h for h in m["holds"] if (o["id"] in h.get("location", "") or (cm["connector"] in h["id"])) or
              (re.search(r"\d{6}", o.get("line_no", "")) and re.search(r"\d{6}", o.get("line_no", "")).group(0) in h["id"])]
        node_item = next((n for n in m["nodes"] if n["kind"] == "offpage" and n["sheet"] == o["sheet"] and norm(n["attributes"].get("text", "")).startswith(norm(o["text"]))), None)
        if node_item:
            hs += [h for h in m["holds"] if h["id"] == node_item["id"] and "/" in str(h["sheet"])]
        uniq = []
        for h in hs:
            if (h["id"], h["reason"]) not in [(u["id"], u["reason"]) for u in uniq]:
                uniq.append(h)
        flag = "flag" in cm.get("result", "") or "not confirmed" in " ".join(h["reason"] for h in uniq)
        links.append(dict(s=src, t=tgt, kind=kind, line="%s ↔ %s" % (cm["connector"], cm["matched_to"]), result=cm["result"], hold=bool(uniq) or flag,
                          holds=["%s: %s" % (h["id"], h["reason"]) for h in uniq], ok=bool(src and tgt)))
        matched |= {src, tgt}
    G = dict(sheets={k: dict(meta=v["meta"], color=SHEETCOL.get(k, "#666"), notes=v["notes"]) for k, v in sheets.items()},
             nodes=[n for v in sheets.values() for n in v["nodes"]], edges=[e for v in sheets.values() for e in v["edges"]], links=links)
    G["sources"] = sources
    G["mlinks"], extra = model_links(m, {k: v for k, v in sheets.items() if k != "0002A"})
    G["nodes"] += extra
    for n in G["nodes"]:
        n["terminal"] = n["kind"] in ("opc_in", "opc_out", "sopc") and n["id"] not in matched
    G["counts"] = dict(nodes=len(G["nodes"]), edges=len(G["edges"]), links=len(links), per_sheet={k: dict(nodes=len(v["nodes"]), edges=len(v["edges"])) for k, v in sheets.items()},
                       terminals=sum(n["terminal"] for n in G["nodes"]),
                       model_links={k: sum(l["kind"] == k for l in G["mlinks"]) for k in MODEL_LINK_KINDS}, model_link_placeholders=len(extra))
    ref = open(os.path.join(job, "input", "reference_connectivity_0002A.html")).read()
    head = ref.split('<script src="https://cdn.jsdelivr.net')[0]
    head = head.replace("<title>Connectivity – 14780-8120-25-25-0002A</title>", "<title>Connectivity – 14780-8120-25-25-0002A / 0002 / 0003 combined</title>")
    head = head.replace('placeholder="Find tag, e.g. PSV-0201A"', 'placeholder="Find tag, e.g. PSV-0301A"')
    head = head.replace('<button id="bTees" aria-pressed="true">Junctions</button>', '<button id="bTees" aria-pressed="true">Junctions</button><button id="bHold" aria-pressed="false">HOLD view</button><button id="bLinks" aria-pressed="false">Sheet links</button><button id="bTagBody" aria-pressed="true">Tag→body</button><button id="bAnnot" aria-pressed="true">Annotations</button>')
    js = open(os.path.join(HERE, "combined_view.js")).read()
    html = head + "<script>/* cytoscape 3.28.1 (MIT) inlined for offline use */\n" + open(CYTO).read().replace("</script", "<\\/script") + "\n</script>\n<script>\nconst G=" + \
        json.dumps(G, ensure_ascii=False).replace("</", "<\\/") + ";\n" + js + "\n</script></body></html>\n"
    out = a.out or os.path.join(job, "deliver", "connectivity_combined_0002A_0002_0003.html")
    open(out, "w").write(html)
    print(json.dumps(dict(out=out, **G["counts"], links_detail=[(l["line"], l["ok"], l["hold"]) for l in links])))


if __name__ == "__main__":
    main()
