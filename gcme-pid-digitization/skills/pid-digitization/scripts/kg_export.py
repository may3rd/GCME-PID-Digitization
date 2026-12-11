#!/usr/bin/env python3
"""model/model.json  ->  kg/extract/page_NN.json  (pid-to-kg page-extraction schema).

Bridges the digitization model into the vendored pid-to-kg builder, so a frozen
model gains derived control loops, a DuckDB query layer and an extra QA pass
without re-reading the drawing.

HOLD discipline (Maetee's rule) is preserved, not translated away:
  - an edge with no drawn/inferable direction  -> flow_direction "hold"
    (connectivity is real, direction is NOT; see VENDORED.md)
  - a node with status HOLD                    -> listed in `unreadable`
  - signal purpose is never guessed            -> always "unknown"
  - nothing is invented to satisfy the schema

Input contract: model.json with top-level `nodes` and `edges` (merge.py shape).
Run AFTER the md5 freeze, on the frozen model only. The KG is a derived
deliverable; it never feeds back into model/.

Usage:  python3 kg_export.py <job-dir> [--out <job-dir>/kg/extract]
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import pathlib
import sys
from typing import Optional

# --- local kind -> pid-to-kg section + ontology kind -------------------------
# ponytail: a flat dict, not a rules engine. Unknown kinds fall through to
# "other" and keep their printed type in `name`, which is what the ontology says
# to do. Extend here when a new category shows up in symbols/items.json.
EQUIPMENT = {"equipment"}
COMPONENT = {"valve", "special_item", "special", "fitting"}
INSTRUMENT = {"instrument"}
# structural nodes the KG expresses as segments/refs instead of items
# Folded into their parent equipment through port_of / nozzle edges.
PORTLIKE = {"port", "nozzle"}
PORT_EDGE_KINDS = {"port_of", "nozzle"}
# Dropped outright: they carry no process meaning of their own.
STRUCTURAL = {"line_end", "signal_end", "note", "spec_break"}
# Drawn as a flag/arrow where a line leaves the sheet: its own section, and a valid line end.
OFFPAGE = {"offpage", "off_page_connector", "opc"}

PIPE_KINDS = {"pipe", "auxiliary_pipe", "process", "small_bore"}
CONF = {"high": 0.95, "medium": 0.7, "low": 0.5, "": 0.85}

VALVE_KIND = {
    "gate": "gate_valve", "globe": "globe_valve", "ball": "ball_valve",
    "butterfly": "butterfly_valve", "plug": "plug_valve", "check": "check_valve",
    "control": "control_valve", "relief": "relief_valve", "psv": "relief_valve",
    "needle": "needle_valve", "diaphragm": "diaphragm_valve", "knife": "knife_gate_valve",
    "three": "three_way_valve", "solenoid": "solenoid_valve", "reducer": "reducer",
    "strainer": "strainer", "blind": "blind", "spectacle": "spectacle_blind",
    "trap": "steam_trap", "sight": "sight_glass", "flame": "flame_arrestor",
    "rupture": "rupture_disc", "orifice": "other", "drain": "drain", "vent": "vent",
}
# NOTE: matched in order, so the specific term must come before the general one
# ("centrifugal pump" must hit centrifugal_pump, not pump).
EQUIP_KIND = {
    "centrifugal": "centrifugal_pump", "pump": "pump", "column": "column",
    "tower": "column", "drum": "vessel", "vessel": "vessel", "tank": "tank",
    "exchanger": "heat_exchanger", "cooler": "cooler", "heater": "heater",
    "compressor": "compressor", "blower": "blower", "fan": "fan", "filter": "filter",
    "separator": "separator", "reactor": "reactor", "coalescer": "separator",
    "motor": "motor", "agitator": "agitator", "mixer": "mixer", "silo": "silo",
}


def _kind(text: str, table: dict[str, str], default: str) -> str:
    t = (text or "").lower()
    for key, val in table.items():
        if key in t:
            return val
    return default


def _norm_bbox(bbox, width: int, height: int):
    """Pixel bbox on the 600 dpi sheet -> normalized 0-1, origin top-left."""
    if not bbox or len(bbox) != 4 or not width or not height:
        return None
    x0, y0, x1, y1 = bbox
    out = [x0 / width, y0 / height, x1 / width, y1 / height]
    if not all(0.0 <= v <= 1.0 for v in out) or out[0] >= out[2] or out[1] >= out[3]:
        return None
    return [round(v, 4) for v in out]


def _png_size(path: pathlib.Path) -> tuple[int, int]:
    """Width/height from a PNG IHDR header. Stdlib only: pillow is not a dependency here."""
    import struct
    with path.open("rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        return 0, 0
    return struct.unpack(">II", head[16:24])


def _coord_size(model: dict, job: Optional[pathlib.Path] = None) -> tuple[int, int]:
    cs = model.get("coordinate_system")
    if isinstance(cs, dict) and cs.get("width") and cs.get("height"):
        return int(cs["width"]), int(cs["height"])
    # coordinate_system is often just a sentence ("600 dpi rendered sheet, origin top-left"),
    # so take the size from the rendered sheet instead of dropping every bbox.
    if job:
        # the largest image in pages/ is the full sheet; the others are detail crops,
        # whose size would put every bbox out of range.
        sizes = [_png_size(png) for png in sorted((job / "pages").glob("*.png"))]
        sizes = [wh for wh in sizes if wh[0] and wh[1]]
        if sizes:
            return max(sizes, key=lambda wh: wh[0] * wh[1])
    return 0, 0


def _direction(edge: dict) -> str:
    """shown | inferred | bidirectional | none | hold -- never upgrade a HOLD to a drawn direction."""
    d = (edge.get("direction") or edge.get("flow") or "").strip()
    basis = (edge.get("direction_basis") or edge.get("flow_basis") or "").strip()
    status = (edge.get("flow_status") or "").upper()
    if status == "N/A" or d.startswith("N/A (dead end)"):
        return "none"  # R39 dead-end stub: no process flow
    if status == "HOLD" or (not d and not basis):
        return "hold"
    if d == "bidirectional":
        return "bidirectional"
    if status == "INFERRED" or d.upper().startswith("INFERRED") or basis.upper().startswith("INFERRED"):
        return "inferred"
    if basis:
        return "shown"
    return "hold"


def chain(edges: list[dict]) -> list[str]:
    """Order one line's pipe edges into a single node chain.

    Returns the node sequence. Falls back to edge order when the edges do not
    form one open chain (a loop, a fork, or a gap), which is reported by the
    caller rather than silently stitched.
    """
    succ = {e["source"]: e["target"] for e in edges}
    indeg = collections.Counter(e["target"] for e in edges)
    starts = [e["source"] for e in edges if indeg[e["source"]] == 0]
    if len(starts) != 1 or len(succ) != len(edges):
        return []
    seq, cur, seen = [starts[0]], starts[0], {starts[0]}
    while cur in succ:
        cur = succ[cur]
        if cur in seen:
            return []
        seq.append(cur)
        seen.add(cur)
    return seq if len(seq) == len(edges) + 1 else []


def convert(model: dict, page: int, job: Optional[pathlib.Path] = None,
            only_sheet: Optional[str] = None, model_md5: str = "") -> tuple[dict, list[str]]:
    warn: list[str] = []
    width, height = _coord_size(model, job)
    if not width:
        warn.append("no sheet size in coordinate_system and no pages/*.png: bbox omitted")

    all_nodes = model.get("nodes", [])
    if only_sheet is not None:
        keep = {n["id"] for n in all_nodes if str(n.get("sheet")) == only_sheet}
        nodes = {n["id"]: n for n in all_nodes if n["id"] in keep}
        model = dict(model, edges=[e for e in model.get("edges", [])
                                   if e.get("source") in keep and e.get("target") in keep])
    else:
        nodes = {n["id"]: n for n in all_nodes}
    equipment, components, instruments, unreadable = [], [], [], []
    offpage: list[dict] = []
    section: dict[str, str] = {}
    used: set[str] = set()   # a tag such as "CK" can sit on many symbols; ids must stay unique

    for nid, n in nodes.items():
        kind = n.get("kind") or n.get("category") or ""
        tag = (n.get("tag") or "").strip()
        typ = (n.get("type") or "").strip()
        status = (n.get("status") or "").upper()
        held = status == "HOLD"
        item = {
            "id": tag if tag and tag not in used else nid,
            # HOLD never gets a confidence that makes it look read.
            "confidence": 0.5 if held else CONF.get((n.get("confidence") or "").lower(), 0.85),
            "attributes": {k: str(v) for k, v in (n.get("attributes") or {}).items()
                           if isinstance(v, (str, int, float))},
        }
        used.add(item["id"])
        if tag:
            item["tag"] = tag
        if typ:
            item["name"] = typ
        bbox = _norm_bbox(n.get("bbox_px"), width, height)
        if bbox:
            item["bbox"] = bbox
        if held:
            item["notes"] = f"HOLD: {n.get('hold_reason', '') or 'not established'}"
            unreadable.append(f"{nid} ({tag or typ or kind}): HOLD - {n.get('hold_reason', '')}".strip(" -"))

        if kind in EQUIPMENT:
            item["kind"] = _kind(f"{typ} {tag}", EQUIP_KIND, "other")
            equipment.append(item)
            section[nid] = item["id"]
        elif kind in COMPONENT:
            item["kind"] = _kind(f"{typ} {tag}", VALVE_KIND, "other")
            components.append(item)
            section[nid] = item["id"]
        elif kind in INSTRUMENT:
            if not tag:
                warn.append(f"instrument {nid} has no tag: skipped (pid-to-kg needs tag or ISA letters)")
                continue
            item["location"] = "unknown"   # ponytail: local model does not record
            instruments.append(item)       # field/panel/DCS; never guessed here.
            section[nid] = item["id"]
        elif kind in OFFPAGE:
            a = n.get("attributes") or {}
            d = str(a.get("direction") or n.get("direction") or "").lower()
            opc = {"id": nid, "direction": "in" if d.startswith("in") else "out",
                   "confidence": item["confidence"]}
            if a.get("text"):
                opc["name"] = str(a["text"])
            if tag:
                opc["other_drawing"] = tag   # the flag names the sheet it continues on
            if item.get("bbox"):
                opc["bbox"] = item["bbox"]
            offpage.append(opc)
            section[nid] = nid
        elif "annotation" in kind:
            continue   # a label about an item, not an item
        elif kind == "junction":
            item["kind"] = "tee"          # a real ontology kind: keeps the chain joined
            item.pop("tag", None)
            components.append(item)
            section[nid] = item["id"]
        elif kind in PORTLIKE or kind in STRUCTURAL:
            continue   # ports fold into their equipment below; the rest carry no process meaning
        else:
            item["kind"] = "other"
            components.append(item)
            section[nid] = item["id"]
            warn.append(f"node {nid}: unmapped kind {kind!r} -> component 'other'")

    # A port or nozzle belongs to its equipment, not to a line: point it at the parent,
    # so a line ending on a port ends on the equipment instead of inventing a boundary.
    for e in model.get("edges", []):
        if (e.get("kind") or "") in PORT_EDGE_KINDS:
            parent = section.get(e.get("target"))
            if parent:
                section[e.get("source")] = parent
    bytag = {n.get("tag"): section.get(nid) for nid, n in nodes.items() if n.get("tag")}
    for nid, n in nodes.items():
        if (n.get("kind") or n.get("category") or "") in PORTLIKE and nid not in section:
            parent = bytag.get((n.get("attributes") or {}).get("equipment") or n.get("parent"))
            if parent:
                section[nid] = parent

    # A tag drawn as both a bubble and a body (PSV-0801B, FV-0502, XV-...) is ONE
    # device. pid-to-kg models it as the component (the final element); keeping both
    # would be a duplicate id and would give the loop two members for one valve.
    comp_ids = {c["id"] for c in components}
    dropped = [i for i in instruments if i["id"] in comp_ids]
    if dropped:
        instruments = [i for i in instruments if i["id"] not in comp_ids]
        warn.append(f"{len(dropped)} tag(s) drawn as both bubble and body collapsed onto the "
                    f"component: {', '.join(sorted(d['id'] for d in dropped))}")

    # --- lines: group pipe edges by line number, order into a chain ----------
    edges = model.get("edges", [])
    by_line: dict[str, list[dict]] = collections.defaultdict(list)
    for e in edges:
        if (e.get("kind") or "") in PIPE_KINDS:
            by_line[e.get("line_number") or e.get("line_no") or e.get("line_id") or "?"].append(e)

    equip_ids = {e["id"] for e in equipment}
    lines, boundaries = [], []
    seen_ends: set[str] = set()
    for i, (lno, es) in enumerate(sorted(by_line.items()), start=1):
        seq = chain(es)
        if not seq:
            warn.append(f"line {lno}: {len(es)} edges do not form one open chain (fork, loop or gap) - "
                        f"exported as separate stubs, check model/edges.csv")
            for k, e in enumerate(es, start=1):
                seq2 = [e["source"], e["target"]]
                lines.append(_line(f"L{i}_{k}", lno, seq2, section, [e], equip_ids, seen_ends, warn))
            continue
        lines.append(_line(f"L{i}", lno, seq, section, es, equip_ids, seen_ends, warn))

    # endpoints that are not items become boundaries so the chain has two ends
    for end in sorted(seen_ends):
        if end in section.values():
            continue
        n = nodes.get(end, {})
        label = (n.get("tag") or (n.get("attributes") or {}).get("label")
                 or (n.get("attributes") or {}).get("description") or end)
        boundaries.append({"id": end, "name": str(label), "direction": "source",
                           "confidence": 0.5,
                           "notes": "endpoint carried over from the digitization model; "
                                    "direction source/sink not established"})

    # An impulse line is a process tap: it says WHERE the instrument senses, which is
    # `measures`, not a signal. Mapping it to SIGNAL_TO loses the location and leaves the
    # transmitter flagged instrument_not_located.
    by_item = {i["id"]: i for i in instruments}
    for e in edges:
        if (e.get("kind") or "") not in ("impulse", "instrument_link"):
            continue
        for a, b in ((e.get("source"), e.get("target")), (e.get("target"), e.get("source"))):
            inst = by_item.get(section.get(a) or "")
            tgt = section.get(b)
            if inst is not None and tgt and tgt != inst["id"] and "measures" not in inst:
                inst["measures"] = {"item": tgt}
                break

    signals = []
    for e in edges:
        if (e.get("kind") or "") == "signal":
            src, dst = section.get(e.get("source"), e.get("source")), section.get(e.get("target"), e.get("target"))
            if not src or not dst:
                continue
            signals.append({"from": src, "to": dst,
                            "type": _signal_type(e.get("signal_type") or e.get("type") or ""),
                            "purpose": "unknown",   # never inferred: local model does not record it
                            "confidence": 0.85})

    sheet = {
        # merge_pipes.py stores the title block as a dict under "drawing"
        "drawing_number": str((model.get("drawing") or {}).get("drawing_no", "") if isinstance(model.get("drawing"), dict) else (model.get("drawing") or "")) or str(model.get("drawing_no") or model.get("job") or ""),
        "revision": str(model.get("revision") or ((model.get("drawing") or {}).get("revision", "") if isinstance(model.get("drawing"), dict) else "")),
        "drawing_type": "pid",
    }
    sheet = {k: v for k, v in sheet.items() if v}
    sheet.setdefault("drawing_type", "pid")
    if model_md5:
        # auditability: the KG must name the exact frozen model it was built from
        sheet["legend_notes"] = [f"built by kg_export.py from model/model.json md5 {model_md5}"]

    # The drawn flags (kind "offpage" nodes) and the model's top-level off_page_connectors
    # list describe the SAME physical connectors under different ids, so taking both would
    # double them. Prefer the nodes, which carry the symbol and its bbox.
    from_nodes = bool(offpage)
    have = {o["id"] for o in offpage}
    for opc in model.get("off_page_connectors", []):
        if not isinstance(opc, dict) or str(opc.get("id") or "") in have or from_nodes:
            continue
        if only_sheet is not None and opc.get("sheet") is not None \
                and str(opc["sheet"]) != only_sheet:
            continue
        d = str(opc.get("direction") or opc.get("dir") or "").lower()
        offpage.append({
            "id": str(opc.get("id") or opc.get("connector_id") or f"OPC{len(offpage) + 1}"),
            "direction": "in" if d.startswith("in") else "out",
            **({"other_drawing": str(opc["sheet_ref"])} if opc.get("sheet_ref") else {}),
            **({"other_drawing": str(opc["other_drawing"])} if opc.get("other_drawing") else {}),
            **({"name": str(opc["label"])} if opc.get("label") else {}),
            **({"line_number": str(opc["line_no"])} if opc.get("line_no") else {}),
            **({"name": str(opc["text"])} if opc.get("text") else {}),
            "confidence": 0.85,
        })

    page_json = {
        "schema_version": "1.0",
        "page": page,
        "sheet": sheet,
        "equipment": equipment,
        "components": components,
        "instruments": instruments,
        "lines": lines,
        "signals": signals,
        "off_page_connectors": offpage,
        "boundaries": boundaries,
        "tiles_reviewed": [],   # deliberately empty: tile coverage is the checker's job,
        "unreadable": unreadable,   # so pid-to-kg's tiles_not_reviewed warning is N/A here
    }
    for h in model.get("holds", []):
        # on a multi-sheet model each page keeps only its own holds
        if only_sheet is not None and isinstance(h, dict) and h.get("sheet") is not None \
                and str(h["sheet"]) != only_sheet:
            continue
        page_json["unreadable"].append(h if isinstance(h, str)
                                       else f"{h.get('id', '')} {h.get('ref', '')}: {h.get('reason', '')}".strip())
    return page_json, warn


def _signal_type(text: str) -> str:
    t = (text or "").lower()
    # "dashed" names the line style, not the medium: that stays unknown (legend rule).
    for key, val in (("pneumatic", "pneumatic"), ("electric", "electrical"),
                     ("software", "software"), ("capillary", "capillary"), ("hydraulic", "hydraulic"),
                     ("wireless", "wireless")):
        if key in t:
            return val
    return "unknown"


def _weakest(edges: list[dict]) -> str:
    """A line is only as directed as its weakest edge: one HOLD edge holds the line."""
    got = {_direction(e) for e in edges}
    return next((d for d in ("hold", "inferred", "bidirectional", "none") if d in got and (d != "none" or got == {"none"})), "shown")


def _line(lid: str, lno: str, seq: list[str], section: dict[str, str],
          edges: list[dict], equip_ids: set, seen_ends: set, warn: list) -> dict:
    """One Line from a node chain: ends become from/to, the middle becomes path."""
    for end in (seq[0], seq[-1]):
        if section.get(end) is None:
            seen_ends.add(end)
    frm = section.get(seq[0]) or seq[0]
    to = section.get(seq[-1]) or seq[-1]
    path = []
    for n in seq[1:-1]:
        m = section.get(n)
        if m is None:
            continue
        if m in equip_ids:
            # a line does not run through equipment; it ends at it
            warn.append(f"line {lno}: equipment {m} appears mid-chain and was dropped from the path - "
                        f"the line should be split there, check model/edges.csv")
            continue
        path.append(m)
    out = {"id": lid, "from": frm, "to": to, "path": path,
           "flow_direction": _weakest(edges), "confidence": 0.85}
    if lno and lno != "?":
        out["line_number"] = lno
    size = edges[0].get("size")
    if size:
        out["size"] = str(size)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job", help="job directory holding model/model.json")
    ap.add_argument("--out", help="output dir (default <job>/extract, beside hints/)")
    ap.add_argument("--quiet", action="store_true", help="write the files, print nothing")
    ap.add_argument("--write-tiles", action="store_true",
                    help="also write pages/page_NN/tiles.json describing the local 600 dpi sheet, "
                         "so vendor make_hints.py can run without re-rendering it")
    ap.add_argument("--page", type=int, default=1, help="page number of the first sheet (default 1)")
    a = ap.parse_args(argv)

    job = pathlib.Path(a.job)
    mpath = job / "model" / "model.json"
    if not mpath.exists():
        mpath = job if job.suffix == ".json" else mpath
    if not mpath.exists():
        print(f"error: {mpath} not found", file=sys.stderr)
        return 2
    model = json.loads(mpath.read_text(encoding="utf-8"))
    if "nodes" not in model or "edges" not in model:
        print(f"error: {mpath} has no top-level 'nodes'/'edges'.\n"
              f"       kg_export expects merge.py's model shape. Keys found: {sorted(model)}",
              file=sys.stderr)
        return 2
    if not model["edges"]:
        print(f"error: {mpath} has no edges: the model has not been connected yet.\n"
              f"       Run the line merge first; a KG built from this would show no flow at all.",
              file=sys.stderr)
        return 2

    model_md5 = hashlib.md5(mpath.read_bytes()).hexdigest()
    if a.write_tiles:
        _write_tiles(job, a.page, a.quiet)
    sheets = sorted({str(n.get("sheet")) for n in model["nodes"] if n.get("sheet") is not None})
    jobs = [(a.page, None)] if len(sheets) < 2 else [(a.page + i, sh) for i, sh in enumerate(sheets)]
    if len(sheets) > 1:
        print(f"model holds {len(sheets)} sheets ({', '.join(sheets)}): one page file each, "
              f"pages {jobs[0][0]}-{jobs[-1][0]}")
    # <job>/extract, not <job>/kg/extract: build_kg.py reads <work>/extract and <work>/hints,
    # so the work dir must be <job> for the possible_missed_tags check to fire.
    out = pathlib.Path(a.out) if a.out else job / "extract"
    out.mkdir(parents=True, exist_ok=True)
    rc = 0
    for pg, sh in jobs:
        page_json, warn = convert(model, pg, job, sh, model_md5)
        f = out / f"page_{pg:02d}.json"
        f.write_text(json.dumps(page_json, indent=1, ensure_ascii=False), encoding="utf-8")
        _report(f, page_json, warn, a.quiet)
    return rc


def _write_tiles(job: pathlib.Path, page: int, quiet: bool) -> None:
    """Describe the job's own 600 dpi sheet as a single tile.

    The vendored `make_hints.py` reads `pages/page_NN/tiles.json` for the page size and
    rotation. Writing it here lets the text-layer hint path run against the 600 dpi render
    the job already has, instead of `render_pages.py`, which would re-render at its own dpi
    and break the pixel coordinates the overlay and check scripts depend on.
    ponytail: one tile covering the whole sheet. Hint positions are then sheet-relative,
    which is all the possible_missed_tags check needs; split it per tile only if a check
    ever needs tile-level positions.
    """
    w, h = _coord_size({}, job)
    if not w:
        if not quiet:
            print("  --write-tiles: no pages/*.png to size the sheet from, skipped")
        return
    d = job / "pages" / f"page_{page:02d}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "tiles.json").write_text(json.dumps({
        "page": page, "width": w, "height": h, "rotation": 0,
        "tiles": [{"name": "r1c1", "px": [0, 0, w, h], "norm": [0.0, 0.0, 1.0, 1.0], "blank": False}],
    }, indent=1), encoding="utf-8")
    if not quiet:
        print(f"  wrote {d / 'tiles.json'} ({w}x{h}, one tile) for vendor make_hints.py")


def _report(f, page_json, warn, quiet: bool) -> None:
    held = sum(1 for l in page_json["lines"] if l["flow_direction"] == "hold")
    if quiet:
        return
    print(f"wrote {f}")
    print(f"  equipment {len(page_json['equipment'])}  components {len(page_json['components'])}  "
          f"instruments {len(page_json['instruments'])}  lines {len(page_json['lines'])}  "
          f"signals {len(page_json['signals'])}  boundaries {len(page_json['boundaries'])}  "
          f"unreadable {len(page_json['unreadable'])}")
    if held:
        print(f"  {held}/{len(page_json['lines'])} lines carry flow_direction=hold "
              f"(direction not drawn; upstream/downstream across them is not reliable)")
    for w in warn:
        print(f"  warn: {w}")


def _selfcheck(quiet: bool = False) -> None:
    """One runnable check: the HOLD-sensitive parts of the mapping."""
    model = {
        "coordinate_system": {"width": 1000, "height": 1000},
        "drawing": "TEST-001", "revision": "A",
        "nodes": [
            {"id": "E1", "kind": "equipment", "tag": "P-101", "type": "centrifugal pump",
             "bbox_px": [100, 100, 200, 200], "status": "CONFIRMED", "confidence": "high"},
            {"id": "E2", "kind": "equipment", "tag": "V-201", "type": "drum",
             "bbox_px": [800, 100, 900, 200], "status": "CONFIRMED"},
            {"id": "C1", "kind": "valve", "tag": "FV-0502", "type": "control valve",
             "bbox_px": [400, 100, 440, 140], "status": "CONFIRMED"},
            {"id": "C2", "kind": "valve", "type": "check valve", "bbox_px": [300, 100, 340, 140],
             "status": "HOLD", "hold_reason": "symbol not in legend"},
            {"id": "N1", "kind": "nozzle", "tag": "N1", "status": "CONFIRMED"},
            {"id": "PT1", "kind": "port", "status": "CONFIRMED"},
            {"id": "J1", "kind": "junction", "type": "tee", "status": "CONFIRMED"},
            {"id": "I1", "kind": "instrument", "tag": "FIC-0502", "type": "controller",
             "bbox_px": [400, 300, 440, 340], "status": "CONFIRMED"},
            {"id": "I2", "kind": "instrument", "tag": "FT-0502", "type": "transmitter",
             "bbox_px": [300, 300, 340, 340], "status": "CONFIRMED"},
        ],
        "edges": [
            {"id": "e1", "kind": "pipe", "line_number": "25-001", "source": "E1", "target": "C2",
             "direction": None, "direction_basis": None},
            {"id": "e2", "kind": "pipe", "line_number": "25-001", "source": "C2", "target": "J1"},
            {"id": "e3", "kind": "pipe", "line_number": "25-001", "source": "J1", "target": "C1"},
            {"id": "e4", "kind": "pipe", "line_number": "25-001", "source": "C1", "target": "PT1"},
            {"id": "p1", "kind": "port_of", "source": "PT1", "target": "E2"},
            {"id": "e5", "kind": "pipe", "line_number": "25-002", "source": "E2", "target": "E1",
             "flow_status": "INFERRED", "flow_basis": "INFERRED pump suction"},
            {"id": "s1", "kind": "signal", "source": "I2", "target": "I1", "signal_type": "dashed"},
            {"id": "t1", "kind": "impulse", "source": "I2", "target": "J1"},
        ],
        "holds": [{"id": "H1", "ref": "25-003", "reason": "line number illegible"}],
    }
    p, warn = convert(model, 1)

    assert [e["id"] for e in p["equipment"]] == ["P-101", "V-201"], p["equipment"]
    assert p["equipment"][0]["kind"] == "centrifugal_pump"
    assert p["equipment"][0]["bbox"] == [0.1, 0.1, 0.2, 0.2]
    # control valve stays a component, never an instrument
    kinds = {c["id"]: c["kind"] for c in p["components"]}
    assert kinds["FV-0502"] == "control_valve", kinds
    assert kinds["C2"] == "check_valve", kinds
    # a nozzle/port is not an item of its own; a tee is a component so the chain stays joined
    assert "N1" not in kinds and "PT1" not in kinds, kinds
    assert kinds["J1"] == "tee", kinds
    # HOLD node is recorded as unreadable, and never silently read
    assert any("C2" in u and "HOLD" in u for u in p["unreadable"]), p["unreadable"]
    assert any("25-003" in u for u in p["unreadable"]), p["unreadable"]
    # tee is dropped from path, chain keeps order
    l1 = next(l for l in p["lines"] if l.get("line_number") == "25-001")
    assert l1["from"] == "P-101" and l1["to"] == "V-201", l1
    # the tee stays on the path, and the line ends on the equipment behind the port
    assert l1["path"] == ["C2", "J1", "FV-0502"], l1
    assert not p["boundaries"], p["boundaries"]   # no invented boundary for the port
    # direction not drawn -> hold, never "shown"
    assert l1["flow_direction"] == "hold", l1
    l2 = next(l for l in p["lines"] if l.get("line_number") == "25-002")
    assert l2["flow_direction"] == "inferred", l2
    # signal purpose is never guessed
    # a dashed line names the style, not the medium: type stays unknown
    assert p["signals"] == [{"from": "FT-0502", "to": "FIC-0502",
                             "type": "unknown", "purpose": "unknown", "confidence": 0.85}], p["signals"]
    # HOLD node keeps a HOLD-level confidence and a note, never a "read clearly" score
    c2 = next(c for c in p["components"] if c["id"] == "C2")
    assert c2["confidence"] == 0.5 and c2["notes"].startswith("HOLD:"), c2
    # an impulse tap is where the instrument senses, not a signal
    ft = next(i for i in p["instruments"] if i["id"] == "FT-0502")
    assert ft["measures"] == {"item": "J1"}, ft
    assert all(sig["from"] != "FT-0502" or sig["to"] == "FIC-0502" for sig in p["signals"])
    assert len(p["signals"]) == 1, p["signals"]
    assert p["tiles_reviewed"] == []
    assert not warn, warn

    # one HOLD edge holds the whole line, even when the first edge is drawn
    mixed = dict(model, edges=[
        {"id": "m1", "kind": "pipe", "line_number": "25-010", "source": "E1", "target": "C1",
         "flow_basis": "arrow at pump discharge"},
        {"id": "m2", "kind": "pipe", "line_number": "25-010", "source": "C1", "target": "E2"},
    ])
    pm, _ = convert(mixed, 1)
    lm = next(l for l in pm["lines"] if l.get("line_number") == "25-010")
    assert lm["flow_direction"] == "hold", lm

    # two sheets: the same tag on both must go to different page files, not collide
    two = {
        "coordinate_system": {"width": 1000, "height": 1000},
        "nodes": [
            {"id": "a1", "sheet": "S1", "kind": "equipment", "tag": "P-101", "type": "pump",
             "status": "CONFIRMED"},
            {"id": "a2", "sheet": "S1", "kind": "valve", "tag": "HV-1", "type": "gate",
             "status": "CONFIRMED"},
            {"id": "b1", "sheet": "S2", "kind": "equipment", "tag": "P-101", "type": "pump",
             "status": "CONFIRMED"},
            {"id": "b2", "sheet": "S2", "kind": "valve", "tag": "HV-2", "type": "gate",
             "status": "CONFIRMED"},
        ],
        "edges": [
            {"id": "x1", "kind": "pipe", "line_number": "L-1", "source": "a1", "target": "a2"},
            {"id": "x2", "kind": "pipe", "line_number": "L-2", "source": "b1", "target": "b2"},
        ],
        "off_page_connectors": [{"id": "OPC1", "direction": "out", "sheet_ref": "S2",
                                 "label": "TO S2", "line_no": "L-1"}],
    }
    p1, _ = convert(two, 1, None, "S1", "abc123")
    p2, _ = convert(two, 2, None, "S2", "abc123")
    assert [c["id"] for c in p1["components"]] == ["HV-1"], p1["components"]
    assert [c["id"] for c in p2["components"]] == ["HV-2"], p2["components"]
    assert len(p1["lines"]) == 1 and p1["lines"][0]["line_number"] == "L-1", p1["lines"]
    assert p1["off_page_connectors"][0]["other_drawing"] == "S2", p1["off_page_connectors"]
    assert "abc123" in p1["sheet"]["legend_notes"][0], p1["sheet"]

    # a forked line must not be silently stitched
    forked = dict(model, edges=[
        {"id": "f1", "kind": "pipe", "line_number": "25-009", "source": "E1", "target": "J1"},
        {"id": "f2", "kind": "pipe", "line_number": "25-009", "source": "E1", "target": "C1"},
    ])
    _, w2 = convert(forked, 1)
    assert any("do not form one open chain" in x for x in w2), w2

    # a repeated tag (two "CK" check valves) must not make two items with one id
    ck = dict(model, nodes=[{"id": "K1", "kind": "valve", "tag": "CK"},
                            {"id": "K2", "kind": "valve", "tag": "CK"}], edges=[])
    pk, _ = convert(ck, 1)
    assert [c["id"] for c in pk["components"]] == ["CK", "K2"], pk["components"]
    if not quiet:
        print("kg_export self-check OK")


if __name__ == "__main__":
    if "--selfcheck" in sys.argv:
        _selfcheck(quiet="--quiet" in sys.argv)
    else:
        raise SystemExit(main())
