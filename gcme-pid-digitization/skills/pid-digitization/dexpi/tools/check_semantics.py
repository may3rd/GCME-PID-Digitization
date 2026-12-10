"""Lightweight semantic check of a DEXPI XML instance against the DEXPI XML model files
(Builtin/Core/Plant/Process.xml from the 2.0.1 spec _static folder).
Checks: Object@type is a known ConcreteClass; each Components/Data/References@property
is declared on that class or a supertype with the matching kind; #id references resolve.
It does NOT check multiplicities or data types. Written by Grok Bot; not an official DEXPI tool."""
import sys, pathlib
from lxml import etree
MODELDIR = pathlib.Path(__file__).resolve().parent.parent / "schema/dexpi-xml-models-2.0.1"
classes = {}  # qname -> dict(abstract, supers, props{name:kind})
def load(path):
    root = etree.parse(str(path)).getroot(); m = root.get("name")
    def walk(el, prefix):
        for c in el:
            if c.tag == "Package": walk(c, prefix + c.get("name") + ".")
            elif c.tag in ("ConcreteClass", "AbstractClass"):
                q = f"{m}/{prefix}{c.get('name')}"
                sup = []
                for s in (c.get("superTypes") or "").split():
                    sup.append(m + s if s.startswith("/") else s)
                props = {p.get("name"): p.tag for p in c if p.tag in ("CompositionProperty","DataProperty","ReferenceProperty")}
                classes[q] = dict(abstract=c.tag=="AbstractClass", supers=sup, props=props)
    walk(root, "")
for f in ("Core.xml","Plant.xml","Process.xml"): load(MODELDIR/f)
def allprops(q, seen=None):
    seen = seen or set(); out = {}
    if q in seen or q not in classes: return out
    seen.add(q)
    for s in classes[q]["supers"]: out.update(allprops(s, seen))
    out.update(classes[q]["props"]); return out
KIND = {"Components":"CompositionProperty","Data":"DataProperty","References":"ReferenceProperty"}
doc = etree.parse(sys.argv[1]); errs = []
ids = {o.get("id") for o in doc.iter("Object") if o.get("id")}
for o in doc.iter("Object"):
    t = o.get("type")
    if t not in classes: errs.append(f"line {o.sourceline}: unknown class {t}"); continue
    if classes[t]["abstract"]: errs.append(f"line {o.sourceline}: abstract class {t}")
    props = allprops(t)
    for ch in o:
        if ch.tag not in KIND: continue
        p = ch.get("property")
        if p not in props: errs.append(f"line {ch.sourceline}: {t} has no property {p}")
        elif props[p] != KIND[ch.tag]: errs.append(f"line {ch.sourceline}: {t}.{p} is {props[p]}, used as <{ch.tag}>")
        if ch.tag == "References":
            for r in ch.get("objects").split():
                if r.startswith("#") and r[1:] not in ids: errs.append(f"line {ch.sourceline}: dangling ref {r}")
print(f"{sys.argv[1]}: {len(list(doc.iter('Object')))} objects, {len(errs)} semantic issues")
for e in errs[:30]: print("  ", e)
