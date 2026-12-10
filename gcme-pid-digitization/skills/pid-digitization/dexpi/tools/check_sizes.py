"""Size check for dexpi/<drawing_no>.xml against model/model.json + holds.csv. Exit 0 ok / 1 fail.
  python3 <plugin>/skills/dexpi/tools/check_sizes.py [--quiet]   (cwd = job root)
Rules: PNS+segment NominalDiameter only on lines whose every stretch is OK with one SIMPLE_SIZE-parsable size (value verbatim);
every other Pipe has an AS-READ SIZE_ note with its edge size string verbatim (OK stretch) or the HOLD note of its holds.csv row
(HOLD stretch); every holds.csv row carried by exactly one HOLD note.
"""
import csv, json, os, re, sys
from lxml import etree

J = os.getcwd()
SIMPLE_SIZE = re.compile(r'^\s*(\d+(?:-\d+/\d+)?|\d+/\d+)"\s*$')   # same as pid_to_dexpi.SIMPLE_SIZE
m = json.load(open(os.path.join(J, "model", "model.json"), encoding="utf-8"))
HR = list(csv.DictReader(open(os.path.join(J, "model", "holds.csv"), encoding="utf-8")))
x = etree.parse(os.path.join(J, "dexpi", (lambda jb: (jb.get("title_block") or {}).get("drawing_no") or jb.get("drawing_no") or jb.get("job"))(json.load(open(os.path.join(J, "job.json")))) + ".xml"))
ob = {o.get("id"): o for o in x.iter("Object") if o.get("id")}
pid = lambda o: [v.text for v in o.findall("Components[@property='PersistentIdentifiers']/Object/Data[@property='Value']/String")]
by_pid = {}
for o in ob.values():
    for v in pid(o): by_pid.setdefault(v, o)
dat = lambda o, p: o.findtext("Data[@property='%s']/String" % p)
refs = lambda o, p: [r.lstrip("#") for e in o.findall("References[@property='%s']" % p) for r in e.get("objects").split()]
err = []
nd_lines = 0
for L in m["lines"]:
    pns = by_pid[L["line_id"]]; seg = pns.find("Components[@property='Segments']/Object")
    vals = {(s["size"], s["status"]) for s in L["edge_sizes"]}
    sz = next(iter(vals))[0] if len(vals) == 1 and next(iter(vals))[1] == "OK" else ""
    want = sz if SIMPLE_SIZE.match(sz) else None
    nd_lines += want is not None
    for o in (pns, seg):
        if dat(o, "NominalDiameterRepresentation") != want: err.append("%s %s ND %r != %r" % (L["line_id"], o.get("type"), dat(o, "NominalDiameterRepresentation"), want))
    for e in (e for e in m["edges"] if e["kind"] == "process" and e["line_id"] == L["line_id"]):
        pe = by_pid[e["id"]]; ns = [ob[r] for r in refs(pe, "ReferencedNotes")]
        sizen = [n for n in ns if n.get("id").startswith("SIZE_")]
        holdn = [n for n in ns if n.get("id").startswith("HOLD_R")]
        if want:
            if sizen or holdn: err.append("%s has size/HOLD note on an ND line" % e["id"])
        elif e["size_status"] == "HOLD":
            rows = [k for k, r in enumerate(HR) if r["ref"] == e["line_id"] and r["what"].startswith("size ") and {s.strip() for s in r["what"][5:].split("->")} == {e["source"], e["target"]}]
            if len(rows) != 1 or [n.get("id") for n in holdn] != ["HOLD_R%03d" % (rows[0] + 2)] or sizen: err.append("%s HOLD stretch not carried by its row %s" % (e["id"], rows))
        else:
            t = sizen[0].findtext(".//Data[@property='NoteText']//Data[@property='Value']/String") if len(sizen) == 1 else ""
            if not (t or "").startswith("%s size %s (" % (e["id"], e["size"])) or holdn: err.append("%s OK stretch note wrong: %r" % (e["id"], t))
hn = [o for o in ob.values() if o.get("type") == "Core/Note" and dat(o, "NoteClassification") == "HOLD"]
rows = sorted(int(re.match(r"row (\d+):", v).group(1)) for o in hn for v in pid(o))
if rows != list(range(2, len(HR) + 2)): err.append("HOLD notes %d do not carry holds.csv rows 2..%d exactly once" % (len(hn), len(HR) + 1))
if "--quiet" not in sys.argv:
    print("lines %d, ND written %d, HOLD notes %d / holds.csv %d, errors %d" % (len(m["lines"]), nd_lines, len(hn), len(HR), len(err)))
    for s in err[:30]: print(" ", s)
sys.exit(1 if err else 0)
