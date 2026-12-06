"""Index of DEXPI 2.0.1 model files: class -> (file, line, abstract, supers, own props with line).
Used by pid_to_dexpi.py and the mapping doc to cite file:line. Written by Grok Bot; not official."""
import pathlib
from lxml import etree
MODELDIR = pathlib.Path(__file__).resolve().parent.parent / "schema/dexpi-xml-models-2.0.1"
def build():
    classes, enums = {}, {}
    for f in ("Core.xml", "Plant.xml"):
        root = etree.parse(str(MODELDIR / f)).getroot(); m = root.get("name")
        def walk(el, prefix):
            for c in el:
                if c.tag == "Package": walk(c, prefix + c.get("name") + ".")
                elif c.tag in ("ConcreteClass", "AbstractClass"):
                    q = f"{m}/{prefix}{c.get('name')}"
                    sup = [m + s if s.startswith("/") else s for s in (c.get("superTypes") or "").split()]
                    props = {p.get("name"): (p.tag, p.sourceline) for p in c
                             if p.tag in ("CompositionProperty", "DataProperty", "ReferenceProperty")}
                    for p in c:
                        if p.tag in ("CompositionProperty", "DataProperty", "ReferenceProperty"):
                            PROPTYPES[(q, p.get("name"))] = [
                                (m + t if t.startswith("/") else t)
                                for t in (r.get("type") for r in p.iter("ClassReference", "DataTypeReference")) if t]
                    classes[q] = dict(file=f, line=c.sourceline, abstract=c.tag == "AbstractClass", supers=sup, props=props)
                elif c.tag == "Enumeration":
                    q = f"{m}/{prefix}{c.get('name')}"
                    enums[q] = dict(file=f, line=c.sourceline,
                                    literals={l.get("name"): l.sourceline for l in c if l.tag == "EnumerationLiteral"})
        walk(root, "")
    return classes, enums
PROPTYPES = {}  # (class, prop) -> declared type names (qualified)
CLASSES, ENUMS = build()
def supers_closure(cls):
    out, todo = set(), [cls]
    while todo:
        c = todo.pop()
        if c in out: continue
        out.add(c); todo += CLASSES.get(c, {}).get("supers", [])
    return out
def prop_types(cls, name):
    r = prop(cls, name)
    return PROPTYPES.get((r[0], name), []) if r else []
def prop(cls, name, seen=None):
    """Return (owner_class, kind, file, line) for property name on cls or a supertype, else None."""
    seen = seen or set()
    if cls in seen or cls not in CLASSES: return None
    seen.add(cls); c = CLASSES[cls]
    if name in c["props"]:
        k, l = c["props"][name]; return (cls, k, c["file"], l)
    for s in c["supers"]:
        r = prop(s, name, seen)
        if r: return r
    return None
def cite_class(cls):
    c = CLASSES[cls]; return f"{c['file']}:{c['line']}"
if __name__ == "__main__":
    import sys
    for a in sys.argv[1:]:
        if "#" in a:
            c, p = a.split("#"); print(a, prop(c, p))
        elif a in CLASSES:
            c = CLASSES[a]; print(a, cite_class(a), "abstract" if c["abstract"] else "concrete", c["supers"])
        elif a in ENUMS: print(a, ENUMS[a]["file"], ENUMS[a]["line"], list(ENUMS[a]["literals"])[:40])
        else: print(a, "NOT FOUND")
