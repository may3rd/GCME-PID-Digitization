#!/usr/bin/env python3
"""Post-process canonical items & connections: clean equipment/valve/instrument lists, merge lock labels,
reclassify LG/LT & instrument connections as non-pipe impulse tubes (kept in connectivity graph, dashed in overlays,
excluded from process line list), retain bypass lines in line list, bind all nozzles to parent equipment,
render mandatory audit/ per-tile & merged overlays, run merge/build/connectivity/KG, and render
KnowledgeGraph HTML using assets/knowledge-graph-template.html."""
from __future__ import annotations

import collections
import concurrent.futures
import copy
import csv
import hashlib
import json
import math
import os
import re
import shutil
import sys
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

Image.MAX_IMAGE_PIXELS = None

EQUIP_TAG_RE = re.compile(r"\b([A-Z]{1,3}-\d{3,4}[A-Z]?(?:/[A-Z])?)\b")
INST_PREFIX_RE = re.compile(r"^(?:LG|LT|LI|LIC|LSH|LSL|PI|PT|PIC|PDI|PDT|PDAH|TI|TT|TIC|FI|FT|FIC|AI|AT|AIC|FE|TE|PE|AE)[-\s]?\d", re.I)
DATA_BLOCK_WORDS = (
    "SERVICE", "DESIGN", "OPERATING", "INSULATION", "CAPACITY", "DIAMETER",
    "LENGTH", "PRESS", "TEMP", "POWER", "GRAVITY", "SEE STD", "NOTE", "MISC",
    "HEAD", "ITEM NO", "MOTOR", "GENERAL", "TITLE", "REVISION", "SCALE",
)
LOCK_POS_STATES = {"LO", "LC", "NC", "NO", "CSC", "CSO"}
FAIL_POS_STATES = {"FC", "FO", "FL", "FF", "FAL"}
PSV_TAG_RE = re.compile(r"^(?:PSV|PRV|RV|SV)[-\s]?\d", re.I)
CV_TAG_RE = re.compile(r"^(?:PV|PDV|FV|LV|TV|XV|PCV|PDCV|FCV|LCV|TCV|HCV|SDV|BDV|MOV|HV)[-\s]?\d", re.I)
SIZE_CALLOUT_RE = re.compile(r'^(?:\d+(?:\s*\d+/\d+|/\d+)?|[¼½¾])\s*["\'”]\s*(?:[Xx×]\s*(?:\d+(?:/\d+)?|[¼½¾])\s*["\'”]?|[A-Z]{0,2})$')
LINE_NUM_RE = re.compile(
    r'(?P<size>\d+(?:\s*\d+/\d+|/\d+|[½¼¾])?|[½¼¾])["\'”]\s*[-–]\s*'  # 3", 1½", ¾"
    r'(?P<service>[A-Z][A-Z0-9.]{0,5})\s*[-–]\s*(?P<unit>\d{2,4})\s*[-–]\s*(?P<seq>\d{4,6}[A-Z]?)'  # service PYL, F, S1.5, SC40
    r'(?:\s*[-–]\s*(?P<spec>[A-Z0-9]{2,6}))?(?:\s*[-–]\s*(?P<ins>[A-Z0-9]{1,4}))?'
)
LINE_PALETTE = [
    (224, 83, 31), (31, 111, 209), (15, 148, 136), (138, 79, 196),
    (199, 154, 0), (184, 50, 122), (79, 138, 43), (160, 82, 45),
    (29, 78, 216), (220, 38, 38),
]
CAT_COLORS = {
    "equipment": (29, 78, 216),
    "valve": (217, 119, 6),
    "instrument": (21, 128, 61),
    "special": (15, 118, 110),
    "offpage": (124, 45, 18),
    "junction": (109, 40, 217),
}


SIZE_TXT = re.compile(r'^\s*(\d+\s?\d/\d+|\d+/\d+|\d*[¼½¾]|\d+)"')


def printed_size(item: dict) -> str:
    """Printed nominal size of an inline item (valve callout), as drawn; '' when none is printed."""
    a = item.get("attributes") or {}
    for k in ("size_as_drawn", "body_size_as_drawn", "printed_text", "text"):
        m = SIZE_TXT.match(str(a.get(k) or ""))
        if m: return m.group(0).strip()
    return ""


def bypass_size(main: str, valves: list[str], note: str = "", reducer: bool = False) -> tuple[str, str, str, list[str]]:
    """R25 bypass line size -> (size, status, basis, candidates). The printed bypass valve size always wins (over the
    main-line size and any size note). No valve size: a printed size note with a leader to the bypass sets it.
    Valves printed with different sizes, a reducer on the bypass, or nothing printed keeps the size HOLD."""
    cands = list(dict.fromkeys(v for v in [main, *valves, note] if v))
    if reducer:
        return "", "HOLD", "R25: reducer on bypass; size per section", cands
    if valves and len(set(valves)) == 1:
        other = "; ".join(x for x in (f"main {main}" if main and main != valves[0] else "", f"note {note}" if note and note != valves[0] else "") if x)
        return valves[0], "OK", f"R25: bypass valve size {valves[0]} wins" + (f" (differs: {other})" if other else ""), cands
    if valves:
        return "", "HOLD", f"R25: bypass valves printed with different sizes {'/'.join(valves)}", cands
    if note:
        return note, "OK", "R25: printed size note with leader to bypass (no valve size)", cands
    return "", "HOLD", f"R25: no bypass valve size or size note (main={main or '?'} does not set it)", cands


GENERIC_SIZE_BASES = {"parsed_from_line_no", "size pending review", "parsed_from_600dpi_line_no"}


def edge_sizes_for(p: dict, sz: str, n: int) -> list[dict]:
    """Per-edge sizes for a pipe with n edges. Keeps upstream per-edge sizes (reducer changes, HOLD beyond reducers)
    when the edge count is unchanged; otherwise one entry per edge from the run size. Never fills an unprinted size."""
    old = p.get("edge_sizes") or []
    # ponytail: edge-count match stands in for node alignment; an R24 trim that changes nodes but not the count would keep stale entries. Upgrade: carry sizes keyed by (from, to) node pair.
    if len(old) == n and any(e.get("basis") not in GENERIC_SIZE_BASES for e in old):
        return old
    return [{"size": sz, "status": "OK" if sz else "HOLD", "basis": "parsed_from_line_no" if sz else "size pending review"} for _ in range(n)]

def clean_tag(tag: str) -> str:
    t = re.sub(r"\s*\n\s*", "-", (tag or "").strip())
    t = re.sub(r"-{2,}", "-", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


FE_TAG_RE = re.compile(r"^(?:FE|FO|RO|FX?E)[-\s]?\d", re.I)


def fold_tag_bubbles(items: list[dict], dpi: int = 300) -> dict[str, str]:
    """A CV / PSV / FE tag bubble drawn beside its inline body is the body's tag, not a second item. Fold each bubble
    (near-square, >= 70 px at 300 dpi) into the nearest body of the matching kind (control valve / safety relief valve /
    orifice or flow element) within 200 px whose tag is empty or the same. Removes the bubbles from `items` in place and
    returns {bubble id: body id} for the caller's id remap. No matching body: the bubble stays as it is."""
    k = dpi / 300.0
    ctr = lambda b: ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
    def big(it):
        b = it.get("bbox_px") or [0, 0, 0, 0]
        w, h = b[2] - b[0], b[3] - b[1]
        return min(w, h) >= 70 * k and min(w, h) >= 0.75 * max(w, h)
    def kind(tag: str, typ: str) -> str:
        t = clean_tag(tag)
        if PSV_TAG_RE.match(t) or "relief" in typ or "safety" in typ: return "psv"
        if CV_TAG_RE.match(t) or "control" in typ: return "cv"
        if FE_TAG_RE.match(t) or "orifice" in typ or "flow element" in typ or "venturi" in typ: return "fe"
        return ""
    norm = lambda s: re.sub(r"[\s\-_]+", "", str(s or "").upper())
    remap, used = {}, set()
    for bub in [it for it in items if it.get("tag") and big(it) and it.get("category") in ("valve", "instrument", "special")]:
        kb = kind(bub["tag"], "")
        if not kb:
            continue
        c = ctr(bub["bbox_px"])
        bodies = [it for it in items if it is not bub and it["id"] not in used and it.get("bbox_px") and not big(it)
                  and it.get("category") in ("valve", "special") and kind("", str(it.get("type") or "").lower()) == kb
                  and (not it.get("tag") or norm(it["tag"]) == norm(bub["tag"]))]
        near = min(bodies, key=lambda it: math.dist(c, ctr(it["bbox_px"])), default=None)
        if near is None or math.dist(c, ctr(near["bbox_px"])) > 200 * k:
            continue
        near["tag"] = bub["tag"]
        a = near.setdefault("attributes", {})
        for key, v in (bub.get("attributes") or {}).items():
            a.setdefault(key, v)
        a["tag_bubble_bbox_px"] = bub["bbox_px"]
        used.add(near["id"])
        remap[bub["id"]] = near["id"]
    items[:] = [it for it in items if it["id"] not in remap]
    return remap


def _sz(s: str) -> str:
    """'8"' / '8' / '3/4"' / '¾' -> one key ('8', '3/4')."""
    s = str(s or "").strip().rstrip('"\'”').strip().replace("¾", "3/4").replace("½", "1/2").replace("¼", "1/4")
    return re.sub(r"^(\d+)\s*(\d/\d)$", r"\1-\2", s)


def reducer_chain_sizes(items: list[dict], pipes: list[dict], tee_px: dict | None = None) -> list[str]:
    """R34 on one line: interior reducers cut a pipe into runs. A printed reducer callout AxB says the runs on its two
    sides are A and B (either way round); a reducer with no callout only says they differ, and a run bounded only by
    such reducers may be a size printed nowhere ('?', left HOLD). A printed valve / CV body size is its run's size; the
    line-number size is the size of at least one run. All assignments that meet these are found. When several fit,
    those that give the line-number size to the longest run are kept (the label is printed along the main run). A run
    takes a size only when every kept assignment agrees (INFERRED, basis says how); otherwise it is HOLD with the
    candidates. Only pipes whose edge sizes all came from the line number (nothing better known) are touched."""
    by_id, tee_px = {it["id"]: it for it in items}, tee_px or {}
    red = lambda n: "reducer" in str(by_id.get(n, {}).get("type") or "").lower()
    def ctr(n):
        b = by_id.get(n, {}).get("bbox_px")
        return tee_px.get(n) or ([(b[0] + b[2]) / 2, (b[1] + b[3]) / 2] if b else None)
    log = []
    for p in pipes:
        ns, es = p.get("nodes") or [], p.get("edge_sizes") or []
        if len(es) != len(ns) - 1 or not any(red(n) for n in ns[1:-1]) or any(e.get("basis") not in GENERIC_SIZE_BASES for e in es):
            continue
        run_of, r, cuts, fixed = [], 0, [], collections.defaultdict(set)
        for j in range(len(es)):  # edge j runs ns[j] -> ns[j + 1]; an interior reducer starts a new run
            if j and red(ns[j]):
                call = [_sz(x) for x in re.split(r"\s*[xX×]\s*", str((by_id[ns[j]].get("attributes") or {}).get("size_as_drawn") or "")) if x.strip()]
                cuts.append((r, r + 1, set(call) if len(call) == 2 else None))
                r += 1
            run_of.append(r)
        for i, n in enumerate(ns):  # a printed valve size is the size of the run the valve sits in
            it = by_id.get(n, {})
            v = _sz((it.get("attributes") or {}).get("size_as_drawn") or "")
            if it.get("category") == "valve" and re.fullmatch(r"\d+(?:-\d/\d)?|\d/\d", v):
                fixed[run_of[min(i, len(es) - 1)]].add(v)
        nrun, line_sz = r + 1, _sz(p.get("size") or "")
        length = [0.0] * nrun
        for j in range(len(es)):
            a, b = ctr(ns[j]), ctr(ns[j + 1])
            length[run_of[j]] += abs(a[0] - b[0]) + abs(a[1] - b[1]) if a and b else 0
        def cands(i):
            if len(fixed[i]) == 1:
                return list(fixed[i])
            if fixed[i]:
                return []  # valves in one run printed with different sizes: nothing fits
            near = [c for a, b, c in cuts if i in (a, b) and c]
            return sorted(set.intersection(*near)) if near else sorted({line_sz, "?"} - {""})
        ok_cut = lambda x, y, c: ({x, y} == c) if c else (x == "?" or y == "?" or x != y)
        sols = []
        def search(i, acc):
            if len(sols) > 256:
                return
            if i == nrun:
                if not line_sz or line_sz in acc:
                    sols.append(acc)
                return
            for v in cands(i):
                if all(ok_cut(acc[a], v, c) for a, b, c in cuts if b == i):
                    search(i + 1, acc + [v])
        search(0, [])
        how = "reducer callouts / valve sizes / line size"
        main = max(range(nrun), key=lambda i: length[i])
        if len({tuple(x) for x in sols}) > 1 and line_sz and any(x[main] == line_sz for x in sols):
            sols, how = [x for x in sols if x[main] == line_sz], how + f", line size taken for the longest run {main + 1}"
        for j in range(len(es)):
            k = run_of[j]
            vals = {x[k] for x in sols}
            if len(vals) == 1 and "?" not in vals:
                v = vals.pop()
                es[j] = {"size": v + '"', "status": "INFERRED", "basis": f"R34 reducer chain {p.get('line_id')}: run {k + 1}/{nrun} = {v}\" ({how}, line size {line_sz or '?'}\")"}
            else:
                why = ("size printed nowhere beyond a reducer with no callout" if vals == {"?"} else f"candidates {', '.join(sorted(vals))}") if sols else "no size assignment fits the reducer callouts and valve sizes"
                es[j] = {"size": "", "status": "HOLD", "basis": f"R34 reducer chain {p.get('line_id')}: run {k + 1}/{nrun} size not fixed ({why})"}
        log.append(f"{p.get('line_id')} {p.get('line_no') or ''}: {nrun} runs, {len(sols)} kept solution(s): " + " | ".join(es[run_of.index(k)]["size"] or "HOLD" for k in range(nrun)))
    return log


def check_pump_discharge(items: list[dict], pipes: list[dict]) -> list[str]:
    """A line from a pump with a check valve on it is the pump discharge: flow leaves the pump. A DRAWN or INFERRED
    flow into the pump on such a line is a conflict: flow goes to HOLD with the reason (never reversed here)."""
    by_id = {it["id"]: it for it in items}
    is_pump = lambda n: by_id.get(n, {}).get("category") == "equipment" and (
        "pump" in str(by_id[n].get("type") or "").lower() or re.match(r"P-?\d", str(by_id[n].get("tag") or "").upper()))
    log = []
    for p in pipes:
        ns = p.get("nodes") or []
        if (len(ns) < 2 or p.get("flow") != "forward" or p.get("flow_status") not in ("DRAWN", "INFERRED")
                or not is_pump(ns[-1]) or is_pump(ns[0])
                or not any("check" in str(by_id.get(n, {}).get("type") or "").lower() for n in ns)):
            continue
        why = f"pump discharge check: check valve on the line but flow runs into {by_id[ns[-1]].get('tag') or ns[-1]} ({p.get('flow_status')}: {p.get('direction_basis') or '-'})"
        p["flow"], p["flow_status"], p["direction_basis"] = "HOLD", "HOLD", why
        log.append(f"{p.get('line_id')}: {why}")
    return log


def ink_gate(run: Path, items: list[dict], conn: dict) -> list[str]:
    """Deterministic ink checks (scripts/ink_extract.py): every traced pipe segment >= 60 px @300 dpi must lie on drawn
    ink for >= half its length (symbol boxes count as covered), and every finding of ink_extract.missing (an uncovered
    instrument circle, bow-tie valve or spectacle blind; a check valve with no drawn Z) becomes a reader hold in
    conn["holds"]. A check valve whose box misses its drawn Z is snapped onto it, an instrument box read off its drawn
    bubble is moved onto the bubble, and a spectacle blind's box grows to its whole drawn extent (ring, disk, stem,
    flange bars); nothing else is moved or deleted.
    A finding the 600 DPI hold re-read (hold_reread.py) settled (not a symbol, or a check valve after all) is logged,
    not held."""
    import ink_extract
    segs = ink_extract.load(run)[0]
    k = int(segs.get("dpi") or 600) / 300.0
    grow = lambda b, d: [b[0] - d, b[1] - d, b[2] + d, b[3] + d]
    boxes = [grow(it["bbox_px"], 6 * k) for it in items if it.get("bbox_px") and it.get("category") not in ("note", "line_label")]
    conn["holds"] = [h for h in conn.get("holds", []) if not str(h.get("id", "")).startswith(("INK-", "CIRC-", "VALVE-", "BLIND-"))]  # re-run safe
    log, holds = [], conn["holds"]
    for p in conn.get("pipes", []):
        pts = p.get("path_px") or []
        cov = ink_extract.coverage(pts, segs, 4 * k, boxes)
        for j, ((a, b), c) in enumerate(zip(zip(pts, pts[1:]), cov)):
            if c is not None and c < 0.5 and math.dist(a, b) >= 60 * k:  # ink runs shorter than 60*k are not extracted
                mid = [round((a[0] + b[0]) / 2), round((a[1] + b[1]) / 2)]
                holds.append({"id": f"INK-{p['line_id']}-{j + 1}", "px": mid, "reason": f"pipe_geometry: {p['line_id']} traced segment {a}->{b} lies on drawn ink for {c:.0%} of its length (< 50%): the path or its inline items may be wrong"})
                log.append(holds[-1]["reason"])
    rr = run / "audit/hold_reread/applied.json"
    settled = {tuple(e["px"]): e["why"] for e in (json.loads(rr.read_text()).get("settled", []) if rr.is_file() else [])}
    by_id = {it["id"]: it for it in items}
    for f in ink_extract.missing(run, items):
        (cx, cy), kind = f["px"], f["kind"]
        if tuple(f["px"]) in settled:
            log.append(f"reread: {kind} finding at ({cx},{cy}) settled: {settled[tuple(f['px'])]} (audit/hold_reread/applied.json)")
            continue
        if kind == "circle":
            h = {"id": f"CIRC-{cx}-{cy}", "reason": f"item_missing: instrument-sized circle (r {f['r']} px) at ({cx},{cy}) matches no read item; possible missed instrument"}
        elif kind == "valve":
            h = {"id": f"VALVE-{cx}-{cy}", "reason": f"item_missing: bow-tie valve body ({'pipe horizontal' if f['ori'] == 'H' else 'pipe vertical'}, match {f['score']}) at ({cx},{cy}) matches no read valve; possible missed valve (LO / LC / bleed)"}
        elif kind == "blind":
            h = {"id": f"BLIND-{cx}-{cy}", "reason": f"item_missing: spectacle blind (ring and {'horizontal' if f['ori'] == 'H' else 'vertical'} stem) at ({cx},{cy}) matches no read blind; possible missed spectacle blind"}
        elif kind == "check_type":
            h = {"id": f"VALVE-TYPE-{f['item_id']}", "reason": f"item_type: {f['item_id']} read as check valve, but no Z stroke joins its end bars (a check valve's diagonal does); possibly a butterfly valve"}
        else:  # check_box / blind_box / inst_box: the read box misses part of the drawn symbol: snap it, keep the read one
            it = by_id[f["item_id"]]
            it.setdefault("attributes", {})["bbox_read_px"] = it["bbox_px"]
            what = {"check_box": "check valve box", "blind_box": "spectacle blind box", "inst_box": "instrument bubble box"}[kind]
            log.append(f"bbox: {it['id']} {what} {it['bbox_px']} snapped to its drawn extent {f['box']}")
            it["bbox_px"] = f["box"]
            continue
        holds.append(dict(h, px=[cx, cy]))
        log.append(h["reason"])
    return log


def is_sample_point(it: dict) -> bool:
    """SN = sampling point (R27)."""
    return bool(re.match(r"SN\b", str(it.get("tag") or "").strip())) or "sample point" in str(it.get("type") or "").lower()


def is_instrument_node(it: dict) -> bool:
    if it.get("category") == "instrument":
        return True
    return bool(INST_PREFIX_RE.match(clean_tag(it.get("tag") or "")))


def draw_dashed_polyline(draw: ImageDraw.ImageDraw, pts: list[list[int]], color: tuple[int, int, int], width: int = 5, dash: int = 18, gap: int = 12) -> None:
    if len(pts) < 2:
        return
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        dx, dy = x2 - x1, y2 - y1
        dist = math.hypot(dx, dy)
        if dist < 1:
            continue
        ux, uy = dx / dist, dy / dist
        pos = 0.0
        while pos < dist:
            end = min(pos + dash, dist)
            sx, sy = x1 + ux * pos, y1 + uy * pos
            ex, ey = x1 + ux * end, y1 + uy * end
            draw.line([(sx, sy), (ex, ey)], fill=color, width=width)
            pos += dash + gap


def draw_tag_bubble(dr, it: dict, box, col) -> None:
    """A tag bubble folded into its body (PSV / CV / FE): its box in the body's colour and a tie line to the body,
    so the overlay shows the two as one item. box maps a sheet bbox to overlay px."""
    tb = (it.get("attributes") or {}).get("tag_bubble_bbox_px")
    if not tb or not it.get("bbox_px"):
        return
    a, b = box(tb), box(it["bbox_px"])
    dr.rectangle(a, outline=col, width=1)
    ca, cb = ((a[0] + a[2]) / 2, (a[1] + a[3]) / 2), ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
    dr.line([ca, cb], fill=col, width=1)


def render_audit_overlays(run: Path, items: list[dict], conn: dict) -> list[str]:
    """Always save audit/ with per-tile overlays (both combined symbols+lines AND line-only) and merged overlays
    (process lines solid 2px, ALL instrument connections & signals thin solid 1px, thin 1-2px boxes)."""
    audit_dir = run / "audit"
    tiles_dir = audit_dir / "tiles"
    tiles_dir.mkdir(parents=True, exist_ok=True)
    created: list[str] = []

    color_by_core: dict[str, tuple[int, int, int]] = {}
    for p in conn.get("pipes", []):
        lno = p.get("line_no") or p.get("line_id") or ""
        core = re.sub(r"-(?:NI|PP|HC|CC|ET|ST|PC)$", "", lno.strip(), flags=re.I)
        if core not in color_by_core:
            color_by_core[core] = LINE_PALETTE[len(color_by_core) % len(LINE_PALETTE)]

    seg_px = {it["id"]: _ctr(it["bbox_px"]) for it in items if len(it.get("bbox_px") or []) == 4}
    seg_px.update({t["tee_id"]: tuple(t["px"]) for t in conn.get("tees", []) if t.get("px")})
    seg_px.update({o["id"]: tuple(o["px"]) for o in conn.get("open_ends", []) if o.get("px")})
    seg_px.update({it["id"]: tuple(it["attributes"]["r28_break"]["at_px"]) for it in items if (it.get("attributes") or {}).get("r28_break")})

    def draw_lines_on(dr: ImageDraw.ImageDraw, ox: int = 0, oy: int = 0, scale: float = 1.0, tw: int = 0, th: int = 0) -> None:
        def tx(pt):
            return [int(round((pt[0] - ox) * scale)), int(round((pt[1] - oy) * scale))]

        for p in conn.get("pipes", []):
            raw_pts = p.get("path_px", [])
            if len(raw_pts) < 2:
                continue
            if tw > 0 and th > 0:
                xs, ys = [q[0] for q in raw_pts], [q[1] for q in raw_pts]
                if max(xs) < ox or min(xs) > ox + tw or max(ys) < oy or min(ys) > oy + th:
                    continue
            pts = [tx(q) for q in raw_pts]
            lno = p.get("line_no") or p.get("line_id") or ""
            core = re.sub(r"-(?:NI|PP|HC|CC|ET|ST|PC)$", "", lno.strip(), flags=re.I)
            col = color_by_core.get(core, (31, 111, 209))
            for a, bpt in zip(pts, pts[1:]):
                dr.line([tuple(a), tuple(bpt)], fill=col, width=2)
            segs = p.get("segments") or []
            marks = [(tx([(seg_px[g["from"]][0] + seg_px[g["to"]][0]) / 2, (seg_px[g["from"]][1] + seg_px[g["to"]][1]) / 2]), g["line_no"])
                     for g in segs if g["from"] in seg_px and g["to"] in seg_px] if len(segs) > 1 else []
            whole = segs[0]["line_no"] if len(segs) == 1 else lno  # one stretch that changed as a whole (CV bypass in B2A1)
            for mid, txt in marks or [(pts[len(pts) // 2], whole or p.get("line_id", ""))]:  # one label per stretch
                if str(p.get("line_no_basis") or "").startswith("R39"):  # R39 valve stub: no number, no label
                    break
                if tw == 0 or (0 <= mid[0] <= tw and 0 <= mid[1] <= th):
                    dr.text((mid[0] + 4, mid[1] - 12), txt, fill=col)

        # ALL instrument connections (LG/LT/PI/PT/PDT/etc.) AND signals drawn as THIN SOLID lines (width=1)
        for sg in conn.get("signals", []):
            raw_pts = sg.get("path_px", [])
            if len(raw_pts) < 2:
                continue
            if tw > 0 and th > 0:
                xs, ys = [q[0] for q in raw_pts], [q[1] for q in raw_pts]
                if max(xs) < ox or min(xs) > ox + tw or max(ys) < oy or min(ys) > oy + th:
                    continue
            pts = [tx(q) for q in raw_pts]
            st = (sg.get("signal_type") or "").lower()
            col = (0, 150, 136) if "impulse" in st or "tube" in st or "capillary" in st else (22, 163, 74)
            for a, bpt in zip(pts, pts[1:]):
                dr.line([tuple(a), tuple(bpt)], fill=col, width=1)

        for t in conn.get("tees", []):
            tp = t.get("px")
            if not tp:
                continue
            if tw > 0 and th > 0 and not (ox <= tp[0] <= ox + tw and oy <= tp[1] <= oy + th):
                continue
            p = tx(tp)
            dr.ellipse([p[0] - 4, p[1] - 4, p[0] + 4, p[1] + 4], outline=(219, 39, 119), width=2)

    # 1. Per-tile overlays: BOTH line-only (<tile>_lines_overlay.png) AND combined symbols+lines (<tile>_overlay.png)
    tiles_json = run / "pages" / "tiles.json"
    if tiles_json.is_file():
        tiles = json.loads(tiles_json.read_text(encoding="utf-8"))
        for t in tiles:
            tf = run / t["file"]
            if not tf.is_file():
                continue
            ox, oy = t["origin_px"]
            tw, th = t["size_px"]
            im_line = Image.open(tf).convert("RGB")
            dr_line = ImageDraw.Draw(im_line)
            draw_lines_on(dr_line, ox=ox, oy=oy, scale=1.0, tw=tw, th=th)
            out_tl = tiles_dir / f"{Path(t['file']).stem}_lines_overlay.png"
            im_line.save(out_tl)
            created.append(out_tl.relative_to(run).as_posix())

            im = im_line.copy()
            dr = ImageDraw.Draw(im)
            for it in items:
                if it.get("category") in ("note", "other", "line_label"):
                    continue
                b = it.get("bbox_px")
                if not b or len(b) != 4:
                    continue
                if b[2] < ox or b[0] > ox + tw or b[3] < oy or b[1] > oy + th:
                    continue
                lb = [b[0] - ox, b[1] - oy, b[2] - ox, b[3] - oy]
                col = (220, 38, 38) if it.get("status") == "HOLD" else CAT_COLORS.get(it.get("category", ""), (71, 85, 105))
                draw_body(dr, it, lambda q: [q[0] - ox, q[1] - oy, q[2] - ox, q[3] - oy], col, 2 if it.get("category") == "equipment" else 1)
                draw_tag_bubble(dr, it, lambda q: [q[0] - ox, q[1] - oy, q[2] - ox, q[3] - oy], col)
                lbl = it.get("tag") or it.get("type") or it.get("id", "")
                dr.text((max(2, lb[0]), max(2, lb[1] - 12)), lbl[:24], fill=col)
            out_t = tiles_dir / f"{Path(t['file']).stem}_overlay.png"
            im.save(out_t)
            created.append(out_t.relative_to(run).as_posix())

    # 2. Merged full-sheet overlays (rendered at 50% scale of s01.png for crisp, fast viewing)
    s01 = run / "pages" / "s01.png"
    if not s01.is_file():
        return created
    base_full = Image.open(s01).convert("RGB")
    fw, fh = base_full.size
    scale = 0.5 if fw > 3000 else 1.0
    bw, bh = int(round(fw * scale)), int(round(fh * scale))
    base = base_full.resize((bw, bh), Image.Resampling.LANCZOS) if scale != 1.0 else base_full

    def sc_pt(pt):
        return [int(round(pt[0] * scale)), int(round(pt[1] * scale))]

    def sc_box(b):
        return [int(round(v * scale)) for v in b]

    # 2a. Merged equipment overlay
    im_eq = base.copy()
    dr_eq = ImageDraw.Draw(im_eq)
    for it in items:
        if it.get("category") != "equipment":
            continue
        b = sc_box(it["bbox_px"])
        draw_body(dr_eq, it, sc_box, (29, 78, 216), 2)
        dr_eq.text((b[0], max(2, b[1] - 16)), f"{it.get('tag', '')} ({it.get('type', '')})", fill=(29, 78, 216))
        for pt in it.get("ports", []):
            px = sc_pt(pt["px"])
            dr_eq.ellipse([px[0] - 4, px[1] - 4, px[0] + 4, px[1] + 4], fill=(220, 38, 38), outline=(255, 255, 255), width=1)
            dr_eq.text((px[0] + 6, px[1] - 6), str(pt.get("port", "")), fill=(220, 38, 38))
    p_eq = audit_dir / "merged_equipment_overlay.png"
    im_eq.save(p_eq)
    created.append(p_eq.relative_to(run).as_posix())

    # 2b. Merged symbols overlay
    im_sym = base.copy()
    dr_sym = ImageDraw.Draw(im_sym)
    for it in items:
        if it.get("category") in ("note", "other", "line_label"):
            continue
        b = sc_box(it["bbox_px"])
        col = (220, 38, 38) if it.get("status") == "HOLD" else CAT_COLORS.get(it.get("category", ""), (71, 85, 105))
        dr_sym.rectangle(b, outline=col, width=1)
        draw_tag_bubble(dr_sym, it, sc_box, col)
        lbl = it.get("tag") or it.get("type") or ""
        if lbl:
            dr_sym.text((b[0], max(2, b[1] - 12)), lbl[:24], fill=col)
    for t in conn.get("tees", []):
        px = sc_pt(t["px"])
        dr_sym.ellipse([px[0] - 4, px[1] - 4, px[0] + 4, px[1] + 4], fill=(109, 40, 217))
    p_sym = audit_dir / "merged_symbols_overlay.png"
    im_sym.save(p_sym)
    created.append(p_sym.relative_to(run).as_posix())

    # 2c. Merged lines overlay (solid 2px process/bypass lines, THIN SOLID 1px instrument connections & signals)
    im_ln = base.copy()
    dr_ln = ImageDraw.Draw(im_ln)
    draw_lines_on(dr_ln, ox=0, oy=0, scale=scale)
    p_ln = audit_dir / "merged_lines_overlay.png"
    im_ln.save(p_ln)
    created.append(p_ln.relative_to(run).as_posix())

    # 2d. Merged full overlay (lines + thin solid instrument tubes/signals + symbols + equipment)
    im_full = im_ln.copy()
    dr_full = ImageDraw.Draw(im_full)
    for it in items:
        if it.get("category") in ("note", "other", "line_label"):
            continue
        b = sc_box(it["bbox_px"])
        col = CAT_COLORS.get(it.get("category", ""), (71, 85, 105))
        draw_body(dr_full, it, sc_box, col, 2 if it.get("category") == "equipment" else 1)
        draw_tag_bubble(dr_full, it, sc_box, col)
        lbl = it.get("tag") or ""
        if lbl:
            dr_full.text((b[0], max(2, b[1] - 12)), lbl[:24], fill=col)
    p_full = audit_dir / "merged_full_overlay.png"
    im_full.save(p_full)
    created.append(p_full.relative_to(run).as_posix())

    deliver = run / "deliver"
    deliver.mkdir(exist_ok=True)
    # Use the EXACT SAME unified overlay drawing format (thickness, colors) in deliver/ as in audit/
    im_full.save(deliver / "overlay_s01.png")
    im_full.save(deliver / "overlay_s01_preview.png")
    im_ln.save(deliver / "lineno_overlay_s01.png")
    return created


def build_kg_viewer_html(run: Path, bundle: Path, model: dict, job: dict) -> str:
    tpl_path = bundle / "assets" / "knowledge-graph-template.html"
    tpl = tpl_path.read_text(encoding="utf-8")
    kg_json_path = run / "kg" / "graph.json"
    kg = json.loads(kg_json_path.read_text(encoding="utf-8")) if kg_json_path.is_file() else {}

    kg_nodes = [n for n in kg.get("nodes", []) if n.get("type") != "Sheet"]
    sheet_node = next((n for n in kg.get("nodes", []) if n.get("type") == "Sheet"), {})
    kept_ids = {n.get("id") for n in kg_nodes}
    kg_edges = [e for e in kg.get("edges", []) if e.get("source") in kept_ids and e.get("target") in kept_ids]  # Sheet node is dropped above; its edges would abort the graph render
    issues = kg.get("issues", [])

    nodes_out = []
    loops_out = []
    for n in kg_nodes:
        attrs = dict(n.get("attributes") or {})
        hold = attrs.get("hold_reason") or (n.get("hold") or "")
        if n.get("type") == "ControlLoop":
            loops_out.append({
                "id": n["id"],
                "kind": attrs.get("loop_type") or "control_loop",
                "attributes": attrs,
                "members": attrs.get("members") or [],
            })
        nodes_out.append({
            "id": n["id"],
            "type": n.get("type", "Component"),
            "label": n.get("label") or n["id"],
            "tag": attrs.get("tag") or n.get("label") or "",
            "kind": attrs.get("kind") or attrs.get("subtype") or n.get("type", ""),
            "name": attrs.get("name") or attrs.get("service") or "",
            "dexpi_class": attrs.get("dexpi_class") or "",
            "confidence": n.get("confidence", 0.85),
            "hold": hold,
            "attributes": attrs,
            "provenance": n.get("provenance") or [],
        })

    flow_counts = collections.Counter()
    edges_out = []
    for e in kg_edges:
        attrs = dict(e.get("attributes") or {})
        fdir = str(attrs.get("flow_direction") or "hold").lower()
        if e.get("type") == "FLOWS_TO":
            if fdir in ("shown", "drawn", "arrow_confirmed"):
                fcat = "shown"
            elif fdir == "inferred":
                fcat = "inferred"
            else:
                fcat = "hold"
            flow_counts[fcat] += 1
        else:
            fcat = ""
        edges_out.append({
            "id": e.get("id", ""),
            "source": e["source"],
            "target": e["target"],
            "type": e.get("type", "FLOWS_TO"),
            "derived": bool(e.get("derived", False)),
            "confidence": e.get("confidence", 0.85),
            "flow": fcat,
            "attributes": attrs,
        })

    model_md5 = hashlib.md5((run / "model/model.json").read_bytes()).hexdigest() if (run / "model/model.json").is_file() else ""
    sheet = {}
    prev = run / "pages/01_150dpi_preview.png"
    if prev.is_file():   # faded sheet under the graph; nodes sit at their drawing positions
        import base64, io
        im = Image.open(prev).convert("L")
        im.thumbnail((2400, 2400))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=55)
        sheet = {"img": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode(), "w": im.width, "h": im.height}
    unreadable = (sheet_node.get("attributes") or {}).get("unreadable") or []
    G = {
        "meta": {
            "drawing": job.get("drawing_no") or run.name,
            "revision": job.get("revision") or "",
            "title": job.get("title") or f"P&ID Knowledge Graph — {job.get('drawing_no') or run.name}",
            "client": job.get("client") or "",
            "generator": kg.get("generator") or "pid-digitization-full + pid-to-kg",
            "model_md5": model_md5,
            "source": [f"model/model.json (md5 {model_md5})", "kg/graph.json (pid-to-kg)"],
            "sheet": sheet,
        },
        "summary": {
            "nodes_by_type": dict(collections.Counter(n["type"] for n in nodes_out)),
            "edges_by_type": dict(collections.Counter(e["type"] for e in edges_out)),
            "flow": {"hold": flow_counts["hold"], "shown": flow_counts["shown"], "inferred": flow_counts["inferred"]},
            "flow_total": sum(flow_counts.values()),
            "hold_nodes": sum(1 for n in nodes_out if n["hold"]),
            "unreadable": len(unreadable),
        },
        "loops": loops_out,
        "issues": issues,
        "nodes": nodes_out,
        "edges": edges_out,
    }

    marker_re = re.compile(r"<script>const G=\{.*?\};</script>", re.S)
    payload = "<script>const G=" + json.dumps(G, ensure_ascii=False, separators=(",", ":")) + ";</script>"
    if marker_re.search(tpl):
        return marker_re.sub(lambda _: payload, tpl, count=1)
    return tpl.replace("const G={};", "const G=" + json.dumps(G, ensure_ascii=False, separators=(",", ":")) + ";", 1)


def _pt_seg_dist_and_ori(px: float, py: float, a: list[int], b: list[int]) -> tuple[float, str]:
    dx, dy = b[0] - a[0], b[1] - a[1]
    l2 = dx * dx + dy * dy
    if l2 == 0:
        return math.hypot(px - a[0], py - a[1]), "any"
    t = max(0.0, min(1.0, ((px - a[0]) * dx + (py - a[1]) * dy) / l2))
    d = math.hypot(px - (a[0] + t * dx), py - (a[1] + t * dy))
    ori = "h" if abs(dx) >= abs(dy) else "v"
    return d, ori


def arrow_tip_sign(px, b: list[int], ori: str, thr: int = 128, pad: int = 4, ratio: float = 0.93) -> int:
    """Filled arrowhead: the base half carries more ink than the tip half along the pipe axis.
    Returns +1 if the tip points toward +x/+y, -1 toward -x/-y, 0 if the halves do not separate (undetermined)."""
    x0, y0, x1, y1 = b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad
    if ori == "h":
        prof = [sum(px[x, y] < thr for y in range(y0, y1)) for x in range(x0, x1)]
    else:
        prof = [sum(px[x, y] < thr for x in range(x0, x1)) for y in range(y0, y1)]
    n = len(prof) // 2
    lo, hi = sum(prof[:n]), sum(prof[-n:])
    if min(lo, hi) >= ratio * max(lo, hi):
        return 0
    return 1 if lo > hi else -1


MATH_SIGNS = {"√", "Σ", "×", "÷", "+", "-", "Δ", "∫", "d/dt", "f(x)", ">", "<", "±", "K", "X", "%"}


def _gap(a: list[int], b: list[int]) -> float:
    return math.hypot(max(0, a[0] - b[2], b[0] - a[2]), max(0, a[1] - b[3], b[1] - a[3]))


def _ctr(b: list[int]) -> tuple[float, float]:
    return (b[0] + b[2]) * 0.5, (b[1] + b[3]) * 0.5


def is_function_sign(it: dict) -> bool:
    """R29: a mathematical sign drawn next to an instrument tag (function block)."""
    typ = str(it.get("type") or "").lower()
    txt = str((it.get("attributes") or {}).get("text") or it.get("tag") or "").strip()
    return ("function" in typ and "block" in typ) or (it.get("category") in ("special", "note") and txt in MATH_SIGNS and "sign" in typ)


def is_line_break(it: dict) -> bool:
    """R28: spec / pipe class / insulation break callout."""
    typ = str(it.get("type") or "").lower()
    return "break" in typ and any(w in typ for w in ("spec", "insulation", "class")) and "signal" not in typ


def is_line_jump(it: dict) -> bool:
    """R30: line jump (tunnel) squiggle."""
    typ = str(it.get("type") or "").lower()
    return "jump" in typ or "squiggle" in typ


def blind_state(px, b: list[int], dist, thr: int = 128, pad: int = 12) -> tuple[str | None, str]:
    """R31 spectacle blind: the circle nearer the line gives the normal position. Filled (black) circle nearer = NC
    (line blinded), open (white) circle nearer = NO. `dist(x, y)` is the distance to the line the blind sits on."""
    dark = lambda x, y: px[int(x), int(y)] < thr
    core = [(x, y) for x in range(b[0] - pad, b[2] + pad) for y in range(b[1] - pad, b[3] + pad)
            if all(dark(x + dx, y + dy) for dx in (-5, 0, 5) for dy in (-5, 0, 5))]
    if not core:
        return None, "no filled circle found"
    fx, fy = sum(c[0] for c in core) / len(core), sum(c[1] for c in core) / len(core)

    def ext(dx, dy):
        k = 0
        while k < 40 and dark(fx + dx * (k + 1), fy + dy * (k + 1)):
            k += 1
        return k
    r = min(ext(1, 0), ext(-1, 0), ext(0, 1), ext(0, -1)) + 0.5
    if max(c[0] for c in core) - min(c[0] for c in core) > 2 * r or max(c[1] for c in core) - min(c[1] for c in core) > 2 * r:
        return None, "solid ink is not a filled circle"
    best = None
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        for d in range(int(1.6 * r), int(3.2 * r) + 1):
            ox, oy = fx + dx * d, fy + dy * d
            if dark(ox, oy) or dark(ox + dy * r * 0.4, oy + dx * r * 0.4):
                continue
            ring = sum(dark(ox + math.cos(k * math.pi / 8) * rr, oy + math.sin(k * math.pi / 8) * rr) for k in range(16) for rr in (r - 2, r - 1, r, r + 1, r + 2))
            if ring >= 40 and (best is None or ring > best[0]):
                best = (ring, ox, oy)
    if not best:
        return None, f"filled circle at ({fx:.0f},{fy:.0f}) has no open circle beside it"
    _, ox, oy = best
    d_f, d_o = dist(fx, fy), dist(ox, oy)
    if abs(d_f - d_o) < r:
        return None, "filled and open circles equidistant from the line"
    return ("NC" if d_f < d_o else "NO"), f"filled circle d={d_f:.0f} px, open circle d={d_o:.0f} px from the line"


def _place_blind_on_stem(it: dict, pipes: list[dict], node_px: dict, dpi: int) -> list[dict]:
    """Spectacle blind whose box sits off the line on its stem: insert it at the foot of the perpendicular on the
    nearest traced line, if the box edge is within one stem length (60 px = 5 mm at 300 dpi). Returns [pipe] or []."""
    b = it["bbox_px"]; cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    best = None
    for p in pipes:
        for a, c in zip(p.get("path_px") or [], (p.get("path_px") or [])[1:]):
            dx, dy = c[0] - a[0], c[1] - a[1]; l2 = dx * dx + dy * dy or 1.0
            t = max(0.0, min(1.0, ((cx - a[0]) * dx + (cy - a[1]) * dy) / l2))
            q = (a[0] + t * dx, a[1] + t * dy)
            edge = math.hypot(max(b[0] - q[0], 0, q[0] - b[2]), max(b[1] - q[1], 0, q[1] - b[3]))
            if best is None or edge < best[0]:
                best = (edge, p, q)
    if best and best[0] <= 60 * dpi / 300 and _insert_inline(best[1], it["id"], best[2], node_px):
        return [best[1]]
    return []


def _insert_inline(p: dict, nid: str, pt: tuple[float, float], node_px: dict) -> bool:
    """Insert node nid into pipe p at point pt (on its path), splitting one edge; per-edge sizes are kept."""
    pts = p.get("path_px") or []
    if len(pts) < 2 or nid in (p.get("nodes") or []):
        return False
    def s_of(x, y):
        best, acc = (1e18, 0.0), 0.0
        for a, b in zip(pts, pts[1:]):
            dx, dy = b[0] - a[0], b[1] - a[1]; l = math.hypot(dx, dy) or 1.0
            t = max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / (l * l)))
            d = math.hypot(x - a[0] - t * dx, y - a[1] - t * dy)
            if d < best[0]:
                best = (d, acc + t * l)
            acc += l
        return best[1]
    nodes = p["nodes"]
    if any(n not in node_px for n in nodes):
        return False
    ss = [s_of(*node_px[n]) for n in nodes]
    s_new = s_of(*pt)
    if ss != sorted(ss) or not (ss[0] < s_new < ss[-1]):
        return False
    k = next(i for i in range(len(ss) - 1) if ss[i] <= s_new <= ss[i + 1])
    p["nodes"] = nodes[:k + 1] + [nid] + nodes[k + 1:]
    es = p.get("edge_sizes") or []
    if len(es) == len(nodes) - 1:
        p["edge_sizes"] = es[:k + 1] + [dict(es[k])] + es[k + 1:]
    return True


def _break_item_for(rec: dict, pts: list, cleaned: list[dict], dpi: int) -> dict | None:
    """The break mark a trace record describes: same class tokens, else the nearest break mark, within 400 px @300 dpi
    of its first leader end. None when no break mark is near (the record stays unplaced)."""
    at = next((q for q in pts if q), None)
    if not at:
        return None
    toks = lambda t: sorted(re.findall(r"[A-Za-z0-9#]+", str(t or "").upper()))
    cands = [it for it in cleaned if is_line_break(it) and it.get("bbox_px")]
    d = lambda it: math.hypot(_ctr(it["bbox_px"])[0] - at[0], _ctr(it["bbox_px"])[1] - at[1])
    same = [it for it in cands if toks(it.get("tag")) == toks(rec.get("text"))]
    best = min(same or cands, key=d, default=None)
    return best if best and d(best) <= 400 * dpi / 300 else None


def _break_kind_sides(it: dict, pipes: list[dict]) -> tuple[str, dict, str]:
    """R28 break -> (field it changes: spec / insulation / rating / '', {side: class}, where the sides came from).
    Sides from the traced `classes_by_side` (above/below/left/right); without it, from the mark's text order (top/left
    first; stacked text = horizontal leader). Field from the trace's `kind`, else the line-number part its classes match
    on this sheet; `#` ratings change no line field."""
    rb = (it.get("attributes") or {}).get("r28_break") or {}
    toks = re.findall(r"[A-Za-z0-9#]+", str(it.get("tag") or ""))
    sides = {str(k).lower(): v for k, v in (rb.get("classes_by_side") or {}).items() if v}
    src = "classes_by_side"
    if not sides and len(toks) == 2:
        b = it["bbox_px"]
        sides = dict(zip(("above", "below") if b[3] - b[1] >= b[2] - b[0] else ("left", "right"), toks))
        src = "text order of the mark"
    kind = str(rb.get("kind") or "").lower()
    if not kind:
        specs = {str(q.get("spec") or "").upper() for q in pipes} - {""}
        ins = {str(q.get("insulation") or "").upper() for q in pipes} - {""}
        vals = {str(v).upper() for v in sides.values()}
        kind = "spec" if vals & specs else "insulation" if vals & ins else "rating" if vals and all("#" in v for v in vals) else ""
    return kind, sides, src


def apply_break_classes(cleaned: list[dict], conn: dict) -> list[str]:
    """R28 class carry, run after every pass that rebuilds edge_sizes: on each line, the class printed on each side of a
    placed break applies along that side up to the next break of the same field or the line's end; the valve beside
    the break takes its own side's class. Written per edge into edge_sizes (spec / insulation, *_status, *_basis):
    OK when it equals the line number's class, else INFERRED (merge_pipes adds a confirm row)."""
    pipes = conn.get("pipes", [])
    by_id = {it["id"]: it for it in cleaned}
    node_px = {it["id"]: _ctr(it["bbox_px"]) for it in cleaned if it.get("bbox_px") and len(it["bbox_px"]) == 4}
    node_px.update({t["tee_id"]: tuple(t["px"]) for t in conn.get("tees", []) if t.get("px")})
    node_px.update({o["id"]: tuple(o["px"]) for o in conn.get("open_ends", []) if o.get("px")})
    brk = {i: _break_kind_sides(it, pipes) for i, it in by_id.items() if (it.get("attributes") or {}).get("r28_break")}
    for i in brk:
        node_px[i] = tuple(by_id[i]["attributes"]["r28_break"]["at_px"])
    log = []
    for p in pipes:
        nodes, es = p.get("nodes") or [], p.get("edge_sizes") or []
        for k, n in enumerate(nodes):
            if n not in brk:
                continue
            kind, sides, src = brk[n]
            it, at = by_id[n], node_px[n]
            if kind not in ("spec", "insulation") or len(sides) != 2 or len(es) != len(nodes) - 1:
                log.append(f"R28 {n}: class not carried on {p['line_id']} ({kind or 'field unknown'}, sides {sides or 'unknown'})")
                continue
            for step, nb in ((-1, k - 1), (1, k + 1)):
                q = node_px.get(nodes[nb]) if 0 <= nb < len(nodes) else None
                if not q:
                    continue
                side = ("above" if q[1] < at[1] else "below") if "above" in sides else ("left" if q[0] < at[0] else "right")
                cls = sides.get(side)
                if not cls:
                    continue
                j = k
                while 0 <= j + step < len(nodes):
                    e = j - 1 if step < 0 else j
                    own = str(p.get(kind) or "").upper() == str(cls).upper()
                    es[e].update({kind: cls, f"{kind}_status": "OK" if own else "INFERRED",
                                  f"{kind}_basis": f"R28 break {n} '{it.get('tag') or ''}' at {list(at)}: {cls} printed on this side ({src})"})
                    j += step
                    if nodes[j] in brk and brk[nodes[j]][0] == kind:
                        break
                log.append(f"R28 {n}: {kind} {cls} carried {'before' if step < 0 else 'after'} it on {p['line_id']}")
    # a line with no class of its own between two tees (a bypass, R40) takes the class both tees carry on the other lines
    for kind in ("spec", "insulation"):
        at_node = collections.defaultdict(set)
        for q in pipes:
            for e, z in enumerate(q.get("edge_sizes") or []):
                if z.get(kind) and e + 1 < len(q.get("nodes") or []):
                    at_node[q["nodes"][e]].add((q["line_id"], z[kind])); at_node[q["nodes"][e + 1]].add((q["line_id"], z[kind]))
        for p in pipes:
            nodes, es = p.get("nodes") or [], p.get("edge_sizes") or []
            if p.get(kind) or len(nodes) < 2 or len(es) != len(nodes) - 1 or any(z.get(kind) for z in es):
                continue
            ends = [{c for lid, c in at_node.get(nodes[i], ()) if lid != p["line_id"]} for i in (0, -1)]
            if len(ends[0]) == 1 and ends[0] == ends[1]:
                cls = next(iter(ends[0]))
                for z in es:
                    z.update({kind: cls, f"{kind}_status": "INFERRED",
                              f"{kind}_basis": f"R28/R40: no class of its own; both end tees {nodes[0]}, {nodes[-1]} carry {cls}"})
                log.append(f"R28 {p['line_id']}: {kind} {cls} from both end tees {nodes[0]}, {nodes[-1]}")
    return log


_LN_RE = re.compile(r'(?P<size>\d+(?:\s*\d+/\d+|/\d+|[½¼¾])?|[½¼¾])(?P<q>["\'”]?)\s*[-–]\s*[A-Z][A-Z0-9.]{0,5}\s*[-–]\s*\d{2,4}'
                    r'\s*[-–]\s*\d{4,6}[A-Z]?(?:\s*[-–]\s*(?P<spec>[A-Z0-9]{2,6}))?(?:\s*[-–]\s*(?P<ins>[A-Z0-9]{1,4}))?')


def segment_line_no(line_no: str, size: str = "", spec: str = "", insulation: str = "") -> str:
    """The line number as printed for one stretch: the line's own number with its size / class / insulation part
    replaced by the stretch's value (R28/R34: a class, insulation or size break changes the printed number). Service,
    unit and sequence are kept; a part the number does not carry, or an empty value, is left as is."""
    m = _LN_RE.search(line_no or "")
    if not m:
        return line_no or ""
    out = line_no
    for g, v in sorted((("ins", insulation), ("spec", spec), ("size", size)), key=lambda gv: -m.start(gv[0])):
        v = str(v or "").strip().rstrip("\"'”")
        if v and m.group(g) is not None and v.upper() != m.group(g).upper():
            out = out[:m.start(g)] + v + out[m.end(g):]
    return out


def apply_segment_line_numbers(conn: dict, equipment_ids: set | frozenset = frozenset()) -> list[str]:
    """Per edge `line_no`: the number printed for that stretch after size, class and insulation breaks; per pipe
    `segments`: runs of edges sharing one number (from/to node, edge range). A part that comes from an INFERRED or
    R28 value makes the stretch's number INFERRED; a size HOLD leaves the printed size. A size change on the stretch
    between an equipment nozzle and its reducer (pump suction/discharge spool) keeps the line's number."""
    log = []
    for p in conn.get("pipes", []):
        nodes, es, base = p.get("nodes") or [], p.get("edge_sizes") or [], str(p.get("line_no") or "")
        if not base or len(es) != len(nodes) - 1:
            p["segments"] = []
            continue
        segs, nozzle = [], set()
        for k0, step in ((0, 1), (len(es) - 1, -1)):  # nozzle spool: edges off an equipment end until the size is the line's own
            if nodes[0 if step > 0 else -1] not in equipment_ids:
                continue
            k, walk = k0, set()
            while 0 <= k < len(es) and segment_line_no(base, es[k].get("size") or "") != base:
                walk.add(k); k += step
            if 0 <= k < len(es):  # the line's own size comes back on this pipe: a reducer spool at the nozzle
                nozzle |= walk
        for k, z in enumerate(es):
            size = z.get("size") if z.get("status") in ("OK", "INFERRED") and k not in nozzle else ""
            parts = {"size": (size, z.get("status")), "class": (z.get("spec"), z.get("spec_status")),
                     "insulation": (z.get("insulation"), z.get("insulation_status"))}
            moved = {f: (v, st) for f, (v, st) in parts.items()
                     if v and segment_line_no(base, **{{"class": "spec"}.get(f, f): v}) != base}
            ln = segment_line_no(base, size, z.get("spec", ""), z.get("insulation", ""))
            z["line_no"] = ln
            if moved:
                z["line_no_status"] = "INFERRED" if any(st == "INFERRED" for _, st in moved.values()) else "OK"
                z["line_no_basis"] = f"{base} with this stretch's " + ", ".join(f"{f} {v}" for f, (v, _) in moved.items())
            else:
                z["line_no_status"] = p.get("line_no_status", "")
            if segs and segs[-1]["line_no"] == ln:
                segs[-1].update(to=nodes[k + 1], last_edge=k)
            else:
                segs.append({"line_no": ln, "status": z["line_no_status"], "from": nodes[k], "to": nodes[k + 1], "first_edge": k, "last_edge": k})
        p["segments"] = segs
        if len(segs) > 1:
            log.append(f"{p['line_id']}: " + " | ".join(f"{g['line_no']} ({g['from']}->{g['to']})" for g in segs))
    return log


def apply_line_symbol_rules(run: Path, cleaned: list[dict], pipes: list[dict], conn: dict, signals: list[dict]) -> list[str]:
    """R28 breaks inline, R31 blind position, R32 CV between reducers, R33 stacked analyzers, R30 line-jump tunnels. Returns an audit log."""
    log = []
    node_px = {it["id"]: _ctr(it["bbox_px"]) for it in cleaned if it.get("bbox_px") and len(it["bbox_px"]) == 4}
    node_px.update({t["tee_id"]: tuple(t["px"]) for t in conn.get("tees", []) if t.get("px")})
    node_px.update({o["id"]: tuple(o["px"]) for o in conn.get("open_ends", []) if o.get("px")})
    on_pipe = {n for p in pipes for n in p.get("nodes", [])}

    # R28: spec / insulation / pipe-class breaks (and unconnected blinds) become inline nodes, like reducers.
    #      Placed ONLY from a traced point on the line (`at_px` in conn["spec_breaks"] / conn["inline_marks"]), never
    #      from the callout box position. At a junction, `line_no` names the line the break ends.
    by_id = {it["id"]: it for it in cleaned}
    core = lambda t: re.sub(r"\s+", "", str(t or ""))
    dpi = (conn.get("conventions") or {}).get("dpi") or 600
    recs, uses = [], collections.Counter()
    for rec in conn.get("spec_breaks", []):  # one placement per leader end, in one record or several; extra ends get a copy
        pts = rec.get("at_px") or [None]
        pts = [pts] if len(pts) == 2 and all(isinstance(v, (int, float)) for v in pts) else pts
        it = by_id.get(rec.get("id")) or _break_item_for(rec, pts, cleaned, dpi)
        for at in pts:
            nid = None
            if it:
                uses[it["id"]] += 1
                nid = it["id"] if uses[it["id"]] == 1 else f"{it['id']}-{uses[it['id']]}"
                if nid not in by_id:
                    dup = {**copy.deepcopy(it), "id": nid}
                    cleaned.append(dup); by_id[nid] = dup
            recs.append({**rec, "id": nid, "at_px": at})
    for rec in recs + list(conn.get("inline_marks", [])):
        it = by_id.get(rec.get("id"))
        if not it or it["id"] in on_pipe:
            continue
        at = rec.get("at_px")
        if not at:
            it["status"], it["hold_reason"] = "HOLD", it.get("hold_reason") or "R28: break position on the line not traced (no at_px)"
            log.append(f"R28 {it['id']}: no at_px, HOLD")
            continue
        hit = []
        for p in pipes:
            pts = p.get("path_px") or []
            if len(pts) >= 2 and min(_pt_seg_dist_and_ori(at[0], at[1], a, c)[0] for a, c in zip(pts, pts[1:])) <= 12:
                hit.append(p)
        if len(hit) > 1 and rec.get("line_no"):
            hit = [p for p in hit if core(p.get("line_no")) == core(rec["line_no"])] or hit
        if len(hit) != 1:
            it["status"], it["hold_reason"] = "HOLD", f"R28: {len(hit)} traced lines through the break point {at}"
            log.append(f"R28 {it['id']}: {len(hit)} lines through {at}, HOLD")
            continue
        p = hit[0]
        ends = [(0, p["nodes"][0]), (len(p["nodes"]) - 1, p["nodes"][-1])]
        end = next((k for k, n in ends if n in node_px and math.hypot(node_px[n][0] - at[0], node_px[n][1] - at[1]) <= 15), None)
        if end is not None:  # break at the junction where this line ends: first node after that end
            k = 1 if end == 0 else len(p["nodes"]) - 1
            p["nodes"].insert(k, it["id"])
            es = p.get("edge_sizes") or []
            if len(es) == len(p["nodes"]) - 2:
                es.insert(k - 1 if end == 0 else k - 1, dict(es[0 if end == 0 else -1]))
            ok = True
        else:
            ok = _insert_inline(p, it["id"], tuple(at), node_px)
        if ok:
            on_pipe.add(it["id"])
            node_px[it["id"]] = tuple(at)  # the break sits where its leader meets the line, not at its callout text
            log.append(f"R28 {it['id']} {it['type']} inline on {p['line_id']} {p.get('line_no') or ''} at {at}")
            if rec in recs:  # class carry runs last (apply_break_classes): later passes rebuild edge_sizes
                it.setdefault("attributes", {})["r28_break"] = {"at_px": [int(at[0]), int(at[1])], "kind": rec.get("kind") or "",
                                                                "classes_by_side": rec.get("classes_by_side") or {}}
        else:
            it["status"], it["hold_reason"] = "HOLD", f"R28: break point {at} not between nodes of {p['line_id']}"
            log.append(f"R28 {it['id']}: not placed on {p['line_id']}, HOLD")

    for it in cleaned:  # a break mark on no line says nothing about where the class changes
        if is_line_break(it) and it["id"] not in on_pipe and it.get("status") != "HOLD":
            it["status"], it["hold_reason"] = "HOLD", "R28: break mark not placed on any line (no traced leader end)"
            log.append(f"R28 {it['id']}: not placed on any line, HOLD")

    # R31: spectacle blind normal position from which circle is nearer the line
    s01 = run / "pages" / "s01.png" if run else None
    ink = Image.open(s01).convert("L").load() if s01 and s01.is_file() else None
    for it in cleaned:
        typ = str(it.get("type") or "").lower()
        if "blind" not in typ or not it.get("bbox_px"):
            continue
        own = [p for p in pipes if it["id"] in p.get("nodes", [])]
        if not own:  # a blind drawn on a short stem beside the flange: place it at the nearest point of the nearest line
            own = _place_blind_on_stem(it, pipes, node_px, (conn.get("conventions") or {}).get("dpi") or 600)
            if own:
                on_pipe.add(it["id"])
                log.append(f"R31 {it['id']}: placed inline on {own[0]['line_id']} from its stem")
        if ink is None or not own:
            st, why = None, "no raster" if ink is None else "blind not on a traced line"
        else:
            segs = [(a, c) for p in own for a, c in zip(p["path_px"], p["path_px"][1:])]
            st, why = blind_state(ink, it["bbox_px"], lambda x, y: min(_pt_seg_dist_and_ori(x, y, a, c)[0] for a, c in segs))
            if st is None and "equidistant" not in why:
                # paddle blind (spade / slip blind): one solid plate with a handle between flanges, no circle pair
                st, why = "NC", f"paddle blind, no spectacle circle pair ({why}); a paddle blind blocks flow"
                it.setdefault("attributes", {})["blind_type"] = "paddle blind"
        a = it.setdefault("attributes", {})
        if st:
            a["normal_position"], a["normal_position_basis"] = st, f"R31: {why}"
            it["status"], it["hold_reason"] = "OK", ""
        else:
            it["status"], it["hold_reason"] = "HOLD", f"R31 spectacle blind position not determined: {why}"
        log.append(f"R31 {it['id']}: {st or 'HOLD'} ({why})")

    # R32: a control valve between two reducers may differ from the line size. Its printed body size sizes the
    #      reducer-CV-reducer edges. Station exception to R25: pipe from those inner reducers out to the next reducer
    #      takes the station block-valve size when every printed valve size in that span agrees (reducer size unprinted).
    is_red = lambda n: "reducer" in str(by_id.get(n, {}).get("type") or "").lower()
    def fill(es, j, size, basis, status="OK"):
        if es[j].get("status") == "HOLD" or not es[j].get("size"):
            es[j] = dict(es[j], size=size, status=status, basis=basis)
    def drop_reader_holds(r1, r2):
        if r1 and r2:
            # ponytail: reader hold px is a section start; a px AT a reducer could be the section leaving the station,
            # so only px strictly between the reducers (>12 px from both) is dropped. Upgrade: key reader holds by node pair.
            near = lambda q: _pt_seg_dist_and_ori(q[0], q[1], r1, r2)[0] <= 12 and min(math.dist(q, r1), math.dist(q, r2)) > 12
            conn["holds"] = [h for h in conn.get("holds", []) if not ("size" in str(h.get("reason", "")).lower() and h.get("px") and near(h["px"]))]
    for it in cleaned:
        if "control valve" not in str(it.get("type") or "").lower():
            continue
        body, tag = printed_size(it), it.get("tag") or it["id"]
        for p in pipes:
            ns, es = p.get("nodes") or [], p.get("edge_sizes") or []
            k = ns.index(it["id"]) if it["id"] in ns else -1
            if not (0 < k < len(ns) - 1 and is_red(ns[k - 1]) and is_red(ns[k + 1])) or len(es) != len(ns) - 1:
                continue
            it.setdefault("attributes", {})["between_reducers"] = [ns[k - 1], ns[k + 1]]
            if body:
                for j in (k - 1, k):
                    fill(es, j, body, f"R32: {tag} body {body} between reducers {ns[k - 1]}/{ns[k + 1]}; may differ from line size {p.get('size') or '?'}")
            span = (k - 1, k + 1)
            lo = next((j for j in range(k - 2, -1, -1) if is_red(ns[j])), None)
            hi = next((j for j in range(k + 2, len(ns)) if is_red(ns[j])), None)
            vs = {printed_size(by_id[n]) for n in ns[lo:hi + 1] if n != it["id"] and by_id.get(n, {}).get("category") == "valve"} if lo is not None and hi is not None else set()
            if len(vs) == 1 and "" not in vs:
                v = vs.pop()
                for j in list(range(lo, k - 1)) + list(range(k + 1, hi)):
                    fill(es, j, v, f"R32 station exception (inferred): block valves {v} between reducers {ns[lo]}/{ns[hi]} around {tag}; reducer size not printed", "INFERRED")
                span = (lo, hi)
                log.append(f"R32 {it['id']}: station pipe {v} from block valves between {ns[lo]}/{ns[hi]}")
            else:
                log.append(f"R32 {it['id']}: station pipe not sized (outer reducers {ns[lo] if lo is not None else '-'}/{ns[hi] if hi is not None else '-'}, valve sizes {sorted(vs) or 'none'})")
            drop_reader_holds(node_px.get(ns[span[0]]), node_px.get(ns[span[1]]))
            log.append(f"R32 {it['id']}: CV body {body or 'not printed'} between {ns[k - 1]}/{ns[k + 1]} on {p.get('line_id')}")

    # R33: stacked analyzer bubbles with the same tag plus a letter (AI 0901A, AI 0901B, ...) are ONE analyzer measuring
    #      several components. Each unconnected member links to the connected member of its stack.
    linked = on_pipe | {x for sg in signals for x in (sg.get("from_item"), sg.get("to_item"))}
    groups: dict[str, list[dict]] = {}
    for it in cleaned:
        m = re.fullmatch(r"(A[A-Z]*\s*-?\s*\d+)([A-Z])", str(it.get("tag") or "").strip())
        if m and it.get("category") == "instrument" and it.get("bbox_px"):
            groups.setdefault(re.sub(r"\s+", " ", m.group(1)), []).append(it)
    for base, mem in groups.items():
        mem.sort(key=lambda i: i["tag"])
        def chain(axis):  # bubbles touching one after another along one axis
            o = sorted(mem, key=lambda i: _ctr(i["bbox_px"])[axis])
            return all(_gap(x["bbox_px"], y["bbox_px"]) <= 20 for x, y in zip(o, o[1:]))
        stacked = len(mem) > 1 and (chain(1) or chain(0))
        anchors = [i for i in mem if i["id"] in linked]
        if not stacked or not anchors:
            if len(mem) > 1:
                log.append(f"R33 {base}: {'not stacked' if not stacked else 'no connected member'}, unchanged")
            continue
        a0 = anchors[0]
        for it in mem:
            it.setdefault("attributes", {})["analyzer_group"] = base
            if it["id"] in linked:
                continue
            it["attributes"]["same_analyzer_as"] = a0["id"]
            signals.append({"id": f"s01-STACK-{it['id']}", "signal_type": "", "meaning": f"R33 stacked analyzer {base}: same analyzer as {a0.get('tag')}, another measured component",
                            "from_item": a0["id"], "to_item": it["id"], "path_px": [], "stack": True, "status": "OK", "hold_reason": ""})
            if str(it.get("hold_reason") or "").startswith("R23"):
                it["status"], it["hold_reason"] = "OK", ""
            log.append(f"R33 {it['id']} {it.get('tag')}: same analyzer as {a0['id']} {a0.get('tag')}")

    # R30: paired line-jump squiggles are a tunnel: the line continues from one to the other
    jumps = [it for it in cleaned if is_line_jump(it) and it.get("bbox_px")]
    def partners(j):
        jx, jy = _ctr(j["bbox_px"])
        return [k for k in jumps if k is not j and (abs(_ctr(k["bbox_px"])[1] - jy) <= 20 or abs(_ctr(k["bbox_px"])[0] - jx) <= 20)]
    done = set()
    for j in jumps:
        pj = partners(j)
        if j["id"] in done or len(pj) != 1 or len(partners(pj[0])) != 1:
            continue
        k = pj[0]
        att = {x["id"]: [s for s in signals if x["id"] in (s.get("from_item"), s.get("to_item"))] for x in (j, k)}
        if any(len(v) != 1 for v in att.values()):
            log.append(f"R30 {j['id']}/{k['id']}: each squiggle needs exactly one attached line, left HOLD")
            continue
        sj, sk = att[j["id"]][0], att[k["id"]][0]
        src, dst = (j, k) if sj.get("to_item") == j["id"] else (k, j)
        signals.append({"id": f"s01-JUMP-{src['id']}", "signal_type": sj.get("signal_type") or sk.get("signal_type") or "",
                        "meaning": "R30 line jump (tunnel) between paired squiggles", "from_item": src["id"], "to_item": dst["id"],
                        "path_px": [], "jump": True, "status": "OK", "hold_reason": ""})
        for x in (j, k):
            x["status"], x["hold_reason"] = "OK", ""
        for sg in (sj, sk):
            if sg.get("status") == "HOLD" and re.search(r"squiggle|jump", str(sg.get("hold_reason") or ""), re.I):
                sg["status"], sg["hold_reason"] = "OK", ""
        done |= {j["id"], k["id"]}
        log.append(f"R30 jump {src['id']} -> {dst['id']} paired (aligned squiggles)")
    return log


def _reverse_pipe(p: dict) -> None:
    p["nodes"] = list(reversed(p.get("nodes") or []))
    p["path_px"] = list(reversed(p.get("path_px") or []))
    if p.get("edge_sizes"):
        p["edge_sizes"] = list(reversed(p["edge_sizes"]))


def orient_by_offpage(p: dict, opc_dir: dict) -> str | None:
    """R19: flow from an 'in' connector / toward an 'out' connector. Reverses p when its node order runs against that.
    Returns the connector id used, or None when the ends give no (or conflicting) direction."""
    nodes = p.get("nodes") or []
    if not nodes:
        return None
    s_dir, e_dir = opc_dir.get(nodes[0]), opc_dir.get(nodes[-1])
    fwd, rev = s_dir == "in" or e_dir == "out", e_dir == "in" or s_dir == "out"
    if fwd == rev:
        return None
    if rev:
        _reverse_pipe(p)
    return nodes[0] if s_dir in ("in", "out") else nodes[-1]


def psv_port_side(p: dict, psv: str) -> str | None:
    """'inlet' | 'outlet' when the pipe names the PSV port it meets (verified port, R21); else None."""
    t = str((p.get("ports") or {}).get(psv) or "").lower()
    return "outlet" if re.search(r"\b(outlet|discharge|out)\b", t) else "inlet" if re.search(r"\b(inlet|in)\b", t) else None


def _poly_len(pts: list[list[int]]) -> float:
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))


def _seg_axis(a: list[int], b: list[int]) -> tuple[str | None, float, float, float]:
    """Return ('h', y, x_min, x_max) or ('v', x, y_min, y_max) or (None, ...)."""
    dx, dy = abs(b[0] - a[0]), abs(b[1] - a[1])
    if dx >= 8 and dy <= max(14, dx * 0.15):
        return "h", (a[1] + b[1]) * 0.5, min(a[0], b[0]), max(a[0], b[0])
    if dy >= 8 and dx <= max(14, dy * 0.15):
        return "v", (a[0] + b[0]) * 0.5, min(a[1], b[1]), max(a[1], b[1])
    return None, 0.0, 0.0, 0.0


def _subtract_intervals(lo: float, hi: float, cuts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    segs = [(lo, hi)]
    for clo, chi in cuts:
        nxt = []
        for a, b in segs:
            if chi <= a or clo >= b:
                nxt.append((a, b))
            else:
                if clo > a:
                    nxt.append((a, clo))
                if chi < b:
                    nxt.append((chi, b))
        segs = nxt
    return [(a, b) for a, b in segs if (b - a) >= 18.0]


def _find_pairwise_overlaps(pipes: list[dict], offset_tol: float = 22.0, min_span: float = 25.0) -> list[dict]:
    overlaps = []
    for i in range(len(pipes)):
        pi = pipes[i]
        ptsi = pi.get("path_px", [])
        for j in range(i + 1, len(pipes)):
            pj = pipes[j]
            ptsj = pj.get("path_px", [])
            max_ov = 0.0
            for a1, a2 in zip(ptsi, ptsi[1:]):
                ax1, c1, lo1, hi1 = _seg_axis(a1, a2)
                if not ax1:
                    continue
                for b1, b2 in zip(ptsj, ptsj[1:]):
                    ax2, c2, lo2, hi2 = _seg_axis(b1, b2)
                    if ax1 == ax2 and abs(c1 - c2) <= offset_tol:
                        ov = min(hi1, hi2) - max(lo1, lo2)
                        if ov >= min_span and ov > max_ov:
                            max_ov = ov
            if max_ov >= min_span:
                overlaps.append({
                    "pipe_a": pi["line_id"], "line_no_a": pi.get("line_no", ""),
                    "pipe_b": pj["line_id"], "line_no_b": pj.get("line_no", ""),
                    "overlap_px": round(max_ov, 1),
                })
    return overlaps


def apply_crossing_jump_r13_r20(run: Path, accepted: list[dict], conn: dict) -> list[dict]:
    """Rules R13 & R20: At any tee where one pipe passes straight through horizontally/vertically
    and two collinear pipes arrive from opposite sides on the perpendicular axis with NO filled
    junction dot on s01.png (max 9x9 dark count < 68/81), merge the two collinear pipes straight
    across the crossing and remove the false tee from the crossing pipe."""
    s01 = run / "pages" / "s01.png"
    if not s01.is_file():
        return []
    im = Image.open(s01).convert("L")
    pix = im.load()
    w, h = im.size
    tee_px = {t["tee_id"]: t["px"] for t in conn.get("tees", []) if t.get("px")}
    sig_nodes = {s.get("from_item") for s in conn.get("signals", [])} | {s.get("to_item") for s in conn.get("signals", [])}

    def has_filled_dot(px: list[int]) -> tuple[bool, int]:
        cx, cy = int(round(px[0])), int(round(px[1]))
        best = 0
        for ox in range(-6, 7):
            for oy in range(-6, 7):
                bx, by = cx + ox, cy + oy
                if bx - 4 < 0 or bx + 4 >= w or by - 4 < 0 or by + 4 >= h:
                    continue
                cnt = sum(1 for dx in range(-4, 5) for dy in range(-4, 5) if pix[bx + dx, by + dy] < 128)
                if cnt > best:
                    best = cnt
        return best >= 68, best

    def end_approach_dir(p: dict, tid: str, tpx: list[int]) -> tuple[str | None, int]:
        """Return ('h' or 'v', sign +1/-1 away from tee) for the end of pipe p at tee tid."""
        pts = p.get("path_px", [])
        nodes = p.get("nodes", [])
        if len(pts) < 2 or not nodes:
            return None, 0
        if nodes[0] == tid:
            a, b = pts[0], pts[1]
        elif nodes[-1] == tid:
            a, b = pts[-1], pts[-2]
        else:
            return None, 0
        dx, dy = b[0] - a[0], b[1] - a[1]
        if abs(dx) >= abs(dy) and abs(dx) >= 15:
            return "h", (1 if dx > 0 else -1)
        if abs(dy) > abs(dx) and abs(dy) >= 15:
            return "v", (1 if dy > 0 else -1)
        return None, 0

    def interior_axis(p: dict, tpx: list[int]) -> str | None:
        pts = p.get("path_px", [])
        best_d, best_ax = 1e9, None
        for a, b in zip(pts, pts[1:]):
            d, ori = _pt_seg_dist_and_ori(tpx[0], tpx[1], a, b)
            if d < best_d:
                best_d, best_ax = d, ori
        return best_ax if best_d <= 45.0 else None

    jumps_log = []
    changed = True
    while changed:
        changed = False
        for tid, tpx in list(tee_px.items()):
            if tid in sig_nodes:
                continue
            touching = [p for p in accepted if tid in p.get("nodes", [])]
            if len(touching) != 3:
                continue
            interior = [p for p in touching if tid not in (p["nodes"][0], p["nodes"][-1])]
            endpoints = [p for p in touching if tid in (p["nodes"][0], p["nodes"][-1])]
            if len(interior) != 1 or len(endpoints) != 2:
                continue
            p_cross = interior[0]
            p1, p2 = endpoints
            c_ax = interior_axis(p_cross, tpx)
            ax1, sgn1 = end_approach_dir(p1, tid, tpx)
            ax2, sgn2 = end_approach_dir(p2, tid, tpx)
            # Opposite collinear legs perpendicular to crossing pipe
            if not c_ax or ax1 != ax2 or ax1 == c_ax or sgn1 != -sgn2:
                continue
            # Compatible line numbers (same core or at least one unnumbered)
            l1, l2 = (p1.get("line_no") or "").strip(), (p2.get("line_no") or "").strip()
            c1 = re.sub(r"-(?:NI|PP|HC|CC|ET|ST|PC)$", "", l1, flags=re.I)
            c2 = re.sub(r"-(?:NI|PP|HC|CC|ET|ST|PC)$", "", l2, flags=re.I)
            if l1 and l2 and c1 != c2:
                continue
            # A size change at a dummy tee is a line boundary (reducer / spec break): never carry a number across it.
            # ponytail: size-only check, a spec break with no size change still merges; upgrade = wire 6a spec_breaks into R28
            sz1, sz2 = (re.sub(r'["\s]', "", str(p.get("size") or "")) for p in (p1, p2))
            if bool(l1) != bool(l2) and sz1 and sz2 and sz1 != sz2:
                print(f"  6f no merge at {tid}: {p1.get('line_id')} {sz1} / {p2.get('line_id')} {sz2}, {l1 or l2} not carried")
                continue
            is_dot, dark_cnt = has_filled_dot(tpx)
            if is_dot:
                continue

            # Merge p1 and p2 straight across the undotted crossing!
            # Prefer keeping the numbered pipe as survivor
            if not l1 and l2:
                p1, p2 = p2, p1
                l1, l2 = l2, l1
            n1, pts1 = list(p1["nodes"]), list(p1["path_px"])
            n2, pts2 = list(p2["nodes"]), list(p2["path_px"])
            if n1[0] == tid:
                n1.reverse(); pts1.reverse()
            if n2[-1] == tid:
                n2.reverse(); pts2.reverse()
            p1["nodes"] = n1[:-1] + n2[1:]
            p1["path_px"] = pts1 + (pts2[1:] if pts1 and pts2 and math.hypot(pts1[-1][0] - pts2[0][0], pts1[-1][1] - pts2[0][1]) <= 35.0 else pts2)
            sz = p1.get("size") or p2.get("size") or ""
            p1["size"] = sz
            p1["edge_sizes"] = edge_sizes_for(p1, sz, max(0, len(p1["nodes"]) - 1))
            if p1.get("flow_status") == "HOLD" and p2.get("flow_status") != "HOLD":
                p1["flow_status"] = p2["flow_status"]
                p1["flow"] = p2.get("flow", "forward")
                p1["direction_basis"] = p2.get("direction_basis", "")

            # Remove fake tee from crossing pipe & tees list
            p_cross["nodes"] = [x for x in p_cross["nodes"] if x != tid]
            csz = p_cross.get("size") or ""
            p_cross["edge_sizes"] = edge_sizes_for(p_cross, csz, max(0, len(p_cross["nodes"]) - 1))
            accepted.remove(p2)
            conn["tees"] = [t for t in conn.get("tees", []) if t["tee_id"] != tid]
            tee_px.pop(tid, None)
            jumps_log.append({
                "rule": "R13_R20_crossing_jump", "removed_fake_tee": tid, "px": tpx,
                "dark_9x9": dark_cnt, "crossing_pipe": p_cross["line_id"],
                "merged_into": p1["line_id"], "merged_line_no": p1.get("line_no", ""),
                "absorbed_pipe": p2["line_id"],
            })
            changed = True
            break

    if jumps_log:
        (run / "audit").mkdir(exist_ok=True)
        (run / "audit/crossing_jumps.json").write_text(json.dumps(jumps_log, indent=2) + "\n")
        print(f"R13/R20 Crossing-Jump merges: {len(jumps_log)} ({[(j['removed_fake_tee'], j['absorbed_pipe'] + '->' + j['merged_into'], j['merged_line_no']) for j in jumps_log]})")
    return jumps_log


def resolve_pipe_overlaps_and_qa(run: Path, cleaned: list[dict], kept_pipes: list[dict], conn: dict) -> tuple[list[dict], dict]:
    """Step 6f / Rule R24: Deduplicate overlapping pipe sections, trim partial overlaps at junctions,
    merge degree-2 collinear continuations, archive removed segments, and verify remaining_overlaps == 0."""
    item_px = {}
    for it in cleaned:
        b = it.get("bbox_px")
        if b and len(b) == 4:
            item_px[it["id"]] = [(b[0] + b[2]) * 0.5, (b[1] + b[3]) * 0.5]
    for t in conn.get("tees", []):
        if t.get("px"):
            item_px[t["tee_id"]] = t["px"]
    for oe in conn.get("open_ends", []):
        if oe.get("px"):
            item_px[oe["id"]] = oe["px"]

    # Step 6f-0: Rules R13 & R20 — merge collinear runs jumping straight across undotted crossings BEFORE overlap trimming
    crossing_jumps = apply_crossing_jump_r13_r20(run, kept_pipes, conn)

    # Sort by priority: printed line number first, then longest polyline
    ordered = sorted(
        kept_pipes,
        key=lambda p: (1 if p.get("line_no") else 0, _poly_len(p.get("path_px", []))),
        reverse=True,
    )

    accepted: list[dict] = []
    accepted_segs: list[tuple[str, float, float, float, dict]] = []
    removed_log: list[dict] = []
    tees = conn.setdefault("tees", [])

    def _index_pipe_segs(p: dict) -> None:
        pts = p.get("path_px", [])
        for a, b in zip(pts, pts[1:]):
            ax, c, lo, hi = _seg_axis(a, b)
            if ax:
                accepted_segs.append((ax, c, lo, hi, p))

    def _proj_s(px: float, py: float, pts: list[list[int]]) -> tuple[float, float]:
        best_d, best_s, acc = 1e9, 0.0, 0.0
        for a, b in zip(pts, pts[1:]):
            sl = math.hypot(b[0] - a[0], b[1] - a[1])
            d, _ = _pt_seg_dist_and_ori(px, py, a, b)
            if d < best_d:
                dx, dy = b[0] - a[0], b[1] - a[1]
                t = max(0.0, min(1.0, ((px - a[0]) * dx + (py - a[1]) * dy) / (sl * sl))) if sl > 0 else 0.0
                best_d, best_s = d, acc + t * sl
            acc += sl
        return best_d, best_s

    def _insert_node_on_pipe(target_p: dict, nid: str) -> None:
        if nid in target_p.get("nodes", []) or nid not in item_px:
            return
        pts = target_p.get("path_px", [])
        if len(pts) < 2:
            return
        px, py = item_px[nid]
        d, s_new = _proj_s(px, py, pts)
        if d > 55.0:
            return
        nodes = list(target_p.get("nodes", []))
        scored = []
        for idx_n, existing in enumerate(nodes):
            if existing in item_px:
                _, es = _proj_s(item_px[existing][0], item_px[existing][1], pts)
            else:
                es = 0.0 if idx_n == 0 else (1e9 if idx_n == len(nodes) - 1 else idx_n * 100.0)
            scored.append((es, existing))
        scored.append((s_new, nid))
        scored.sort(key=lambda x: x[0])
        new_nodes = []
        for _, x in scored:
            if not new_nodes or new_nodes[-1] != x:
                new_nodes.append(x)
        target_p["nodes"] = new_nodes
        sz = target_p.get("size") or ""
        target_p["edge_sizes"] = edge_sizes_for(target_p, sz, max(0, len(new_nodes) - 1))

    for p in ordered:
        pts = p.get("path_px", [])
        if len(pts) < 2:
            continue
        tot_len = _poly_len(pts)
        if tot_len < 15.0:
            continue

        # Subtract any collinear sub-segments overlapping already-accepted pipes (offset_tol=22px)
        remaining_pieces: list[list[list[int]]] = []
        ov_len_total = 0.0
        overlapping_parents: list[dict] = []

        for a, b in zip(pts, pts[1:]):
            ax, c, lo, hi = _seg_axis(a, b)
            if not ax:
                remaining_pieces.append([a, b])
                continue
            cuts = []
            for a_ax, a_c, a_lo, a_hi, a_p in accepted_segs:
                if a_ax == ax and abs(a_c - c) <= 22.0:
                    ov_lo, ov_hi = max(lo, a_lo), min(hi, a_hi)
                    if ov_hi - ov_lo >= 18.0:
                        cuts.append((ov_lo - 4.0, ov_hi + 4.0))
                        if a_p not in overlapping_parents:
                            overlapping_parents.append(a_p)
            if not cuts:
                remaining_pieces.append([a, b])
                continue
            kept_iv = _subtract_intervals(lo, hi, cuts)
            kept_span = sum(u - l for l, u in kept_iv)
            ov_len_total += max(0.0, (hi - lo) - kept_span)
            forward = (b[0] >= a[0]) if ax == "h" else (b[1] >= a[1])
            if not forward:
                kept_iv = list(reversed(kept_iv))
            for ilo, ihi in kept_iv:
                p1 = [int(round(ilo if forward else ihi)), int(round(c))] if ax == "h" else [int(round(c)), int(round(ilo if forward else ihi))]
                p2 = [int(round(ihi if forward else ilo)), int(round(c))] if ax == "h" else [int(round(c)), int(round(ihi if forward else ilo))]
                remaining_pieces.append([p1, p2])

        # Chain contiguous remaining pieces into polylines
        chains: list[list[list[int]]] = []
        for seg in remaining_pieces:
            if chains and math.hypot(chains[-1][-1][0] - seg[0][0], chains[-1][-1][1] - seg[0][1]) <= 28.0:
                chains[-1].append(seg[1])
            else:
                chains.append([seg[0], seg[1]])

        best_chain = max(chains, key=_poly_len) if chains else []
        rem_len = _poly_len(best_chain) if len(best_chain) >= 2 else 0.0

        # Case 1: Redundant duplicate (no significant non-overlapping span remains). Only a pipe that overlaps another
        #         can be a duplicate: a short pipe with no overlap (e.g. a 3/4" drain stub to a valve edge) is kept.
        if overlapping_parents and (rem_len < 30.0 or (ov_len_total > 0 and rem_len < 0.15 * tot_len and rem_len < 80.0)):
            for par in overlapping_parents:
                for nid in p.get("nodes", []):
                    _insert_node_on_pipe(par, nid)
                if not par.get("line_no") and p.get("line_no"):
                    par["line_no"] = p["line_no"]
                    par["line_no_status"] = p.get("line_no_status", "OK")
                    par["status"] = "OK"
            removed_log.append({
                "action": "removed_duplicate_overlap", "line_id": p["line_id"],
                "line_no": p.get("line_no", ""), "overlapping_with": [x["line_id"] for x in overlapping_parents],
                "overlap_px": round(ov_len_total, 1), "total_px": round(tot_len, 1),
            })
            continue

        # Case 2: Partial overlap trimmed -> update polyline & splice endpoints cleanly onto overlapping parent
        if ov_len_total >= 18.0:
            p = dict(p)
            p["path_px"] = best_chain
            # Re-filter nodes to those actually lying near best_chain (<= 55px) + anchor trimmed end(s) to parent tee
            kept_nodes = []
            for nid in p.get("nodes", []):
                if nid in item_px:
                    d, _ = _proj_s(item_px[nid][0], item_px[nid][1], best_chain)
                    if d <= 55.0:
                        kept_nodes.append(nid)
                    elif overlapping_parents:
                        _insert_node_on_pipe(overlapping_parents[0], nid)
            # Ensure both ends of trimmed chain attach cleanly to a junction on overlapping parent if near
            for end_idx in (0, -1):
                ep = best_chain[end_idx]
                for par in overlapping_parents:
                    d_par, _ = _proj_s(ep[0], ep[1], par.get("path_px", []))
                    if d_par <= 55.0:
                        # Reuse existing tee within 45px or create new tee
                        near_t = next((t["tee_id"] for t in tees if math.hypot(ep[0] - t["px"][0], ep[1] - t["px"][1]) <= 45.0), None)
                        if not near_t:
                            near_t = f"T{len(tees) + 1:02d}"
                            tees.append({"tee_id": near_t, "px": ep, "run_line": par["line_id"], "branch_lines": [p["line_id"]], "status": "OK", "hold_reason": ""})
                            item_px[near_t] = ep
                        _insert_node_on_pipe(par, near_t)
                        if end_idx == 0 and (not kept_nodes or kept_nodes[0] != near_t):
                            kept_nodes.insert(0, near_t)
                        elif end_idx == -1 and (not kept_nodes or kept_nodes[-1] != near_t):
                            kept_nodes.append(near_t)
                        break
            dedup_n = []
            for nid in kept_nodes:
                if not dedup_n or dedup_n[-1] != nid:
                    dedup_n.append(nid)
            if len(dedup_n) < 2:
                oe_id = f"OE-{p['line_id']}-T"
                conn.setdefault("open_ends", []).append({"id": oe_id, "px": best_chain[-1], "description": "trimmed end", "status": "HOLD", "hold_reason": "endpoint pending review"})
                dedup_n = (dedup_n + [oe_id]) if len(dedup_n) == 1 else [f"OE-{p['line_id']}-A", oe_id]
            p["nodes"] = dedup_n
            sz = p.get("size") or ""
            p["edge_sizes"] = edge_sizes_for(p, sz, max(0, len(dedup_n) - 1))
            removed_log.append({
                "action": "trimmed_partial_overlap", "line_id": p["line_id"],
                "line_no": p.get("line_no", ""), "overlapping_with": [x["line_id"] for x in overlapping_parents],
                "trimmed_px": round(ov_len_total, 1), "remaining_px": round(rem_len, 1),
            })

        accepted.append(p)
        _index_pipe_segs(p)

    # Step 6f-2: Merge degree-2 collinear continuations meeting at a dummy tee (e.g. PWHT halves, SN-2507 halves)
    sig_nodes = {s.get("from_item") for s in conn.get("signals", [])} | {s.get("to_item") for s in conn.get("signals", [])}
    merged_deg2 = 0
    changed = True
    while changed:
        changed = False
        tee_touch: dict[str, list[int]] = {}
        for idx_p, p in enumerate(accepted):
            for nid in set(p.get("nodes", [])):
                if str(nid).startswith("T"):
                    tee_touch.setdefault(nid, []).append(idx_p)
        for tid, pidxs in tee_touch.items():
            if len(pidxs) != 2 or tid in sig_nodes:
                continue
            i1, i2 = pidxs
            p1, p2 = accepted[i1], accepted[i2]
            n1, n2 = p1.get("nodes", []), p2.get("nodes", [])
            if tid not in (n1[0], n1[-1]) or tid not in (n2[0], n2[-1]):
                continue
            # Compatible line numbers (same core or at least one unnumbered)
            l1, l2 = (p1.get("line_no") or "").strip(), (p2.get("line_no") or "").strip()
            c1 = re.sub(r"-(?:NI|PP|HC|CC|ET|ST|PC)$", "", l1, flags=re.I)
            c2 = re.sub(r"-(?:NI|PP|HC|CC|ET|ST|PC)$", "", l2, flags=re.I)
            if l1 and l2 and c1 != c2:
                continue
            # A size change at a dummy tee is a line boundary (reducer / spec break): never carry a number across it.
            # ponytail: size-only check, a spec break with no size change still merges; upgrade = wire 6a spec_breaks into R28
            sz1, sz2 = (re.sub(r'["\s]', "", str(p.get("size") or "")) for p in (p1, p2))
            if bool(l1) != bool(l2) and sz1 and sz2 and sz1 != sz2:
                print(f"  6f no merge at {tid}: {p1.get('line_id')} {sz1} / {p2.get('line_id')} {sz2}, {l1 or l2} not carried")
                continue
            # Orient so p1 ends at tid and p2 starts at tid
            pts1, pts2 = list(p1.get("path_px", [])), list(p2.get("path_px", []))
            if n1[0] == tid:
                n1 = list(reversed(n1)); pts1 = list(reversed(pts1))
            if n2[-1] == tid:
                n2 = list(reversed(n2)); pts2 = list(reversed(pts2))
            merged_nodes = [x for x in (n1[:-1] + n2[1:]) if x != tid]
            dedup_m = []
            for x in merged_nodes:
                if not dedup_m or dedup_m[-1] != x:
                    dedup_m.append(x)
            if len(dedup_m) < 2:
                continue
            merged_nodes = dedup_m
            merged_pts = pts1 + (pts2[1:] if pts1 and pts2 and math.hypot(pts1[-1][0] - pts2[0][0], pts1[-1][1] - pts2[0][1]) <= 35.0 else pts2)
            p1["nodes"] = merged_nodes
            p1["path_px"] = merged_pts
            if not l1 and l2:
                p1["line_no"] = l2
                p1["line_no_status"] = p2.get("line_no_status", "OK")
                p1["size"] = p2.get("size") or p1.get("size") or ""
                p1["service_code"] = p2.get("service_code") or p1.get("service_code") or ""
                p1["fluid"] = p1["service_code"]
                p1["spec"] = p2.get("spec") or p1.get("spec") or ""
                p1["insulation"] = p2.get("insulation") or p1.get("insulation") or ""
                p1["status"] = "OK"
                p1["hold_reason"] = ""
            sz = p1.get("size") or ""
            p1["edge_sizes"] = edge_sizes_for(p1, sz, max(0, len(merged_nodes) - 1))
            accepted.pop(i2)
            conn["tees"] = [t for t in conn.get("tees", []) if t["tee_id"] != tid]
            merged_deg2 += 1
            changed = True
            break

    # Step 6f-3: Hard independent Pairwise Overlap QA Gate
    remaining_overlaps = _find_pairwise_overlaps(accepted, offset_tol=22.0, min_span=25.0)
    audit_dir = run / "audit"
    audit_dir.mkdir(exist_ok=True)
    (audit_dir / "removed_overlapping_pipes.json").write_text(json.dumps(removed_log, indent=2) + "\n")
    qa_report = {
        "rule": "R24_zero_pipe_overlap",
        "status": "PASS" if len(remaining_overlaps) == 0 else "FAIL",
        "pipes_before": len(kept_pipes),
        "pipes_after": len(accepted),
        "removed_or_trimmed_count": len(removed_log),
        "merged_degree2_count": merged_deg2,
        "crossing_jumps_r13_r20_count": len(crossing_jumps),
        "remaining_overlaps": remaining_overlaps,
    }
    (audit_dir / "overlap_qa_report.json").write_text(json.dumps(qa_report, indent=2) + "\n")
    print(f"Step 6f / R24 Overlap QA Gate: {qa_report['status']} | pipes {len(kept_pipes)} -> {len(accepted)} (removed/trimmed={len(removed_log)}, merged_deg2={merged_deg2}, remaining_overlaps={len(remaining_overlaps)})")
    return accepted, qa_report


def _label_text(it: dict) -> str:
    """Printed text of a line_label item: its tag, or attributes.text when the reader left the tag empty."""
    return str(it.get("tag") or (it.get("attributes") or {}).get("text") or "")


def _ln_key(t: str) -> str:
    m = LINE_NUM_RE.search(str(t or "").replace("”", '"').replace("''", '"'))
    return m.group(0).strip() if m else ""


def apply_reread_inputs(run: Path | None, cleaned: list[dict]) -> list[dict]:
    """Tier 2 reads (lines/reread.json, from 600 DPI crops made by reread_crops.py): leader ends of printed line labels and
    printed valve sizes the first read missed. A label read whose text differs from the label as first read, or a size
    that is not a printed size, is not used (logged). Never overwrites a value the first read recorded."""
    f = run / "lines/reread.json" if run else None
    if not f or not f.is_file():
        return []
    rr, by, log = json.loads(f.read_text()), {it["id"]: it for it in cleaned}, []
    for e in rr.get("label_leaders", []):
        it = by.get(e.get("id")) or {}
        ok = it.get("category") == "line_label" and e.get("leader_end_px") and _ln_key(_label_text(it)) and _ln_key(_label_text(it)) == _ln_key(e.get("text"))
        if ok and not (it.get("attributes") or {}).get("leader_end_px"):
            it.setdefault("attributes", {}).update(leader_end_px=e["leader_end_px"], leader_source=f"600 DPI re-read {e.get('crop', '')}")
        log.append({"kind": "label_leader", "id": e.get("id"), "used": bool(ok), "read": e.get("text"), "first_read": _label_text(it), "leader_end_px": e.get("leader_end_px")})
    for e in rr.get("valve_sizes", []):
        it, sz = by.get(e.get("id")) or {}, str(e.get("size_as_drawn") or "").strip()
        ok = it.get("category") == "valve" and bool(SIZE_TXT.match(sz)) and not printed_size(it)
        if ok:
            it.setdefault("attributes", {}).update(size_as_drawn=sz, size_source=f"600 DPI re-read {e.get('crop', '')}")
        log.append({"kind": "valve_size", "id": e.get("id"), "used": ok, "read": sz})
    (run / "audit").mkdir(parents=True, exist_ok=True)
    (run / "audit/reread_applied.json").write_text(json.dumps(log, indent=2, ensure_ascii=False) + "\n")
    used = collections.Counter(x["kind"] for x in log if x["used"])
    print(f"Tier 2 re-read inputs: {dict(used)} used of {len(log)} (audit/reread_applied.json)", flush=True)
    return log


def assign_line_numbers_and_flow(cleaned: list[dict], kept_pipes: list[dict], conn: dict, run: Path | None = None) -> tuple[int, int]:
    """Step 6d (600 DPI line-label assignment + unnumbered stub handling) & Step 6e (R19/R21/flow-arrow propagation)."""
    # --- Step 6d: printed line-number label -> pipe ONLY through its traced leader endpoint ---
    #     `attributes.leader_end_px` on the label item, within 12 px of exactly one pipe. Never by distance from the
    #     label text to a pipe (a label sits beside several lines; bypasses and drains picked up wrong numbers that way).
    assigned_ln, unplaced = 0, []
    # Tier 2: 600 DPI crop re-reads (scripts/reread_crops.py) are labels like any other, placed by their leader end.
    # A re-read is accepted only when the same string is already printed elsewhere on the sheet; otherwise it is
    # recorded as a candidate on the line it points to and the line number stays HOLD (no text layer to check against).
    rr_path = run / "lines/reread.json" if run else None
    reread = json.loads(rr_path.read_text()).get("new_labels", []) if rr_path and rr_path.is_file() else []
    is_red6 = {it["id"] for it in cleaned if "reducer" in str(it.get("type") or "").lower()}
    printed = {_ln_key(_label_text(it)) for it in cleaned if it.get("category") == "line_label"} - {""}
    for it in cleaned + [dict(r, tag=r.get("text", ""), attributes={"leader_end_px": r.get("leader_end_px")}, reread=True) for r in reread]:
        m = LINE_NUM_RE.search((_label_text(it) if it.get("category") == "line_label" else it.get("tag") or "").strip())
        if not m:
            continue
        end = (it.get("attributes") or {}).get("leader_end_px")
        hit = [p for p in kept_pipes if end and len(p.get("path_px") or []) >= 2
               and min(_pt_seg_dist_and_ori(end[0], end[1], a_, b_)[0] for a_, b_ in zip(p["path_px"], p["path_px"][1:])) <= 12]
        if len(hit) != 1:
            unplaced.append(f"{it['id']} {m.group(0).strip()}: " + ("no traced leader_end_px" if not end else f"leader end touches {len(hit)} pipes"))
            continue
        winner = hit[0]
        if winner.get("line_no") and winner.get("line_no_status") == "OK":
            continue
        if it.get("reread") and m.group(0).strip() not in printed:
            winner["line_no_candidate"] = m.group(0).strip()
            winner["line_no_basis"] = f"{winner.get('line_no_basis') or ''}; 600 DPI re-read {it['id']} reads '{m.group(0).strip()}', not printed elsewhere on the sheet: candidate only".lstrip("; ")
            continue
        printed_size = m.string[m.start("size"):m.end("size") + 1] if m.group("size") else ""  # size with its printed inch mark
        winner.update(line_no=m.group(0).strip(), line_no_status="OK", line_no_basis=f"label {it['id']} leader end {end}" + (f" (600 DPI re-read {it.get('crop', '')}, repeats a printed label)" if it.get("reread") else ""),
                      size=printed_size or winner.get("size") or "", fluid=m.group("service") or "", service_code=m.group("service") or "",
                      spec=m.group("spec") or "", insulation=m.group("ins") or "", status="OK", hold_reason="")
        sz, n_e = winner["size"], max(0, len(winner.get("nodes", [])) - 1)
        if any(n in is_red6 for n in winner.get("nodes", [])):  # the label sizes only the segment its leader touches; R35/R34 carry it on
            old = (winner.get("edge_sizes") or [])[:n_e]; old += [{}] * (n_e - len(old))
            winner["edge_sizes"] = [o if o.get("size") and o.get("status") in ("OK", "INFERRED") else
                                    {"size": "", "status": "HOLD", "basis": f"reducer on the line: line-number size {sz} sizes only the labelled segment (R35/R34)"} for o in old]
        else:
            winner["edge_sizes"] = [{"size": sz, "status": "OK" if sz else "HOLD", "basis": "parsed_from_600dpi_line_no" if sz else "size pending review"} for _ in range(n_e)]
        assigned_ln += 1
    if unplaced:
        print(f"Step 6d: {len(unplaced)} line labels not placed by leader (pipe numbers from the trace stand): " + "; ".join(unplaced[:8]), flush=True)

    # Classify genuinely short unnumbered drain/vent/blankoff stubs cleanly (matches Gold L20..L24). A line from equipment
    # or carrying a check valve, reducer, CV or instrument is process piping, not a stub, however short (0011 P-2106A
    # discharge, 220 px): R37 numbers it.
    _cat = {it["id"]: (it.get("category"), str(it.get("type") or "").lower()) for it in cleaned}
    _process = lambda n: _cat.get(n, ("", ""))[0] in ("equipment", "instrument") or any(
        k in _cat.get(n, ("", ""))[1] for k in ("check", "reducer", "control"))
    for p in kept_pipes:
        if p.get("line_no") or any(_process(n) for n in p.get("nodes") or []):
            continue
        plen = _poly_len(p.get("path_px", []))
        sz = (p.get("size") or "").strip()
        if plen <= 340.0 or sz in ("3/4", "1/2", "¾", "½"):
            p["line_no_status"] = "UNNUMBERED"
            p["line_no_basis"] = "short_unnumbered_stub"
            p["status"] = "OK"
            p["hold_reason"] = ""

    # --- Step 6e: Deterministic Flow Direction Propagation (600 DPI arrows, R19 off-page, R21 PSV) ---
    flow_arrows = [
        it for it in cleaned
        if "arrow" in (it.get("type") or "").lower() and it.get("bbox_px")
    ]
    opc_dir = {}
    for o in conn.get("off_page_connectors", []):
        oid = o.get("id") or o.get("item_id")
        d = str(o.get("direction") or "").lower()
        if oid and d in ("in", "from", "incoming"):
            opc_dir[oid] = "in"
        elif oid and d in ("out", "to", "outgoing"):
            opc_dir[oid] = "out"
    for it in cleaned:
        if it.get("category") == "offpage":
            ad = str((it.get("attributes") or {}).get("arrow") or "").lower()
            if ad in ("in", "out"):
                opc_dir.setdefault(it["id"], ad)
    psv_ids = {it["id"] for it in cleaned if it.get("category") == "valve" and ("safety" in (it.get("type") or "").lower() or "relief" in (it.get("type") or "").lower())}

    s01 = run / "pages" / "s01.png" if run else None
    ink = Image.open(s01).convert("L").load() if s01 and s01.is_file() else None  # no raster -> arrow direction undetermined -> no DRAWN

    propagated_flow = 0
    for p in kept_pipes:
        pts = p.get("path_px", [])
        nodes = p.get("nodes", [])
        if not nodes:
            continue
        # 1) 600 DPI flow arrows on the pipe: DRAWN only when every arrow's tip direction (from ink) agrees.
        #    Arrows on the same line pointing opposite ways -> R26 bi-directional line (DRAWN). Never overrides a direction
        #    conflict already recorded upstream.
        if p.get("flow_status") != "DRAWN" and "conflict" not in str(p.get("direction_basis") or "") and len(pts) >= 2:
            votes = {}
            for fa in flow_arrows:
                b = fa["bbox_px"]
                fx, fy = (b[0] + b[2]) * 0.5, (b[1] + b[3]) * 0.5
                dmin, k = min((_pt_seg_dist_and_ori(fx, fy, a, bpt)[0], i) for i, (a, bpt) in enumerate(zip(pts, pts[1:])))
                if dmin > 45.0:
                    continue
                a, bpt = pts[k], pts[k + 1]
                ori = "h" if abs(bpt[0] - a[0]) >= abs(bpt[1] - a[1]) else "v"
                bw, bh = b[2] - b[0], b[3] - b[1]
                if (ori == "h" and bh > 1.2 * bw) or (ori == "v" and bw > 1.2 * bh):
                    continue  # arrow drawn across this segment: it belongs to a crossing/branch line
                seg = (bpt[0] - a[0]) if ori == "h" else (bpt[1] - a[1])
                tip = arrow_tip_sign(ink, b, ori) if ink else 0
                if tip and seg:
                    votes[fa["id"]] = 1 if (tip > 0) == (seg > 0) else -1
            if len(set(votes.values())) > 1:
                p["flow_status"] = "DRAWN"
                p["flow"] = "bidirectional"
                p["direction_basis"] = "R26 bi-directional line, 600dpi flow arrows both ways: " + ", ".join(f"{i} {'with' if v > 0 else 'against'} node order" for i, v in sorted(votes.items()))
                propagated_flow += 1
            elif votes:
                if next(iter(votes.values())) < 0:
                    _reverse_pipe(p)
                    pts, nodes = p["path_px"], p["nodes"]
                p["flow_status"] = "DRAWN"
                p["flow"] = "forward"
                p["direction_basis"] = "600dpi_flow_arrow:" + ",".join(sorted(votes)) + " (tip direction from ink)"
                propagated_flow += 1
        # 2) Rule R19: Off-page connector attachment direction (pointed-tip = in, flat-end = out)
        if p.get("flow_status") == "HOLD":
            s_dir = opc_dir.get(nodes[0])
            e_dir = opc_dir.get(nodes[-1])
            if s_dir == "in" or e_dir == "out":
                p["flow_status"] = "INFERRED"
                p["flow"] = "forward"
                p["direction_basis"] = "R19 off-page connector direction"
                propagated_flow += 1
            elif e_dir == "in" or s_dir == "out":
                _reverse_pipe(p)
                p["flow_status"] = "INFERRED"
                p["flow"] = "forward"
                p["direction_basis"] = "R19 off-page connector direction (oriented)"
                propagated_flow += 1
        # 3) Rule R21: PSV inlet/discharge flow consistency
        #    Only at a verified inlet/outlet port: a pipe ending at a PSV can be either side of it.
        if p.get("flow_status") == "HOLD" and any(n in psv_ids for n in nodes):
            end = nodes[-1] if nodes[-1] in psv_ids else nodes[0] if nodes[0] in psv_ids else None
            side = psv_port_side(p, end) if end else None
            if side:
                into_psv = side == "inlet"
                if (end == nodes[-1]) != into_psv:  # inlet: PSV is the downstream end; outlet: the upstream end
                    _reverse_pipe(p)
                    nodes = p["nodes"]
                p["flow_status"] = "INFERRED"
                p["flow"] = "forward"
                p["direction_basis"] = f"R21 PSV {end} {side} port"
                propagated_flow += 1
            elif "R21" not in str(p.get("direction_basis") or ""):
                p["direction_basis"] = "; ".join(x for x in (p.get("direction_basis"), "R21: PSV inlet/outlet port not verified, flow HOLD") if x)

    return assigned_ln, propagated_flow


ALARM_NOTE_TAGS = {"PAH", "PAL", "TAH", "TAL", "LAH", "LAL", "FAH", "FAL", "CRIT", "FF", "GWR", "COR", "PWHT", "LO", "LC"}
UTILITY_CODES = {"F", "CW", "CWS", "CWR", "MPS", "HPS", "LPS", "CD", "PWD", "WW", "FD", "N2", "IA", "PA"}


def _load_typesafe_key() -> str:
    if os.environ.get("PID_MANUAL_DIR"):  # manual provider: the agent answers every model step, no external calls
        return ""
    val = os.environ.get("TYPESAFE_API_KEY", "").strip()
    if val:
        return val
    env_file = Path.home() / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("TYPESAFE_API_KEY="):
                return line.split("=", 1)[1].strip().strip("'\"")
    return ""


def _call_jev(api_key: str, state: str, questions: dict) -> dict:
    import urllib.request
    payload = {"model": "jev-latest", "state": state, "questions": questions}
    req = urllib.request.Request(
        "https://api.typesafe.ai/v1/systemone",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        res = json.loads(resp.read().decode("utf-8"))
    u = res.get("usage") or {}
    print(f"[USAGE] in={int(u.get('input_tokens') or 0)} out={int(u.get('output_tokens') or 0)}", flush=True)
    return res


CLIP_HINT_RE = re.compile(r"\b(clipp?ed|outside the|beyond the|tile edge|edge of tile|partially visible|cut off)\b", re.I)
LINE_SIZE_RE = re.compile(r'^(\d+(?:\s+\d+/\d+|/\d+|[½¼¾])?)["\'”]?')


def _size_key(s: str) -> str:
    """Comparison key only (never written back): 3" == 3'' == 3”."""
    return re.sub(r'["”\'\s]', "", str(s)).lower()


def _no_number_hold(p: dict) -> bool:
    """The pipe's only HOLD is its missing line number (trace: "Unlabeled pipe run"; reader: "... line number ...")."""
    r = str(p.get("hold_reason") or "").lower()
    return p.get("status") == "HOLD" and ("line number" in r or r.strip() == "unlabeled pipe run")


def _r37_candidates(allp: list[dict], tees: set, tee_px: dict, known) -> list[tuple]:
    """R37 (see apply_deduction_rules). Returns [(U pipe, (C pipe | None, accepted, basis))]."""
    unnum = lambda p: not str(p.get("line_no") or "").strip() and p.get("line_no_status") == "HOLD" and not (
        p.get("bypass") or p.get("stub") or str(p.get("line_no_basis") or "").startswith("bypass_of:") or str(p.get("size_basis") or "").startswith("R27"))
    def arm(p, t):  # (unit vector leaving the tee along the traced path, 'in' | 'out' | None)
        ns, path = p["nodes"], p.get("path_px") or []
        if len(path) < 2 or t not in (ns[0], ns[-1]) or ns[0] == ns[-1]:
            return None
        a, b = (path[0], path[1]) if ns[0] == t else (path[-1], path[-2])
        L = math.dist(a, b) or 1.0
        d = None
        if known(p):
            fwd = p.get("flow") == "forward"
            d = ("out" if fwd else "in") if ns[0] == t else ("in" if fwd else "out")
        return ((b[0] - a[0]) / L, (b[1] - a[1]) / L), d
    out = []
    for t in tees:
        A = [(p, arm(p, t)) for p in allp if t in (p["nodes"][0], p["nodes"][-1])]
        if len(A) != 3 or any(a is None for _, a in A) or len({id(p) for p, _ in A}) != 3:
            continue
        U = [x for x in A if unnum(x[0])]
        N = [x for x in A if not unnum(x[0]) and str(x[0].get("line_no") or "").strip() and x[0].get("line_no_status") in ("OK", "INFERRED")
             and not str(x[0].get("line_no")).startswith("BY-PASS")]
        if len(U) != 1 or len(N) != 2 or N[0][0]["line_no"] == N[1][0]["line_no"]:
            continue
        u = U[0]
        # geometry: the numbered arm at right angles, the other numbered arm opposite U
        geo = [c for c, b in (N, N[::-1]) if abs(c[1][0][0] * u[1][0][0] + c[1][0][1] * u[1][0][1]) < 0.2
               and b[1][0][0] * u[1][0][0] + b[1][0][1] * u[1][0][1] < -0.9]
        # flow: the one known arm whose direction opposes all other known arms (needs >= 2 known arms)
        kd = [(x, x[1][1]) for x in A if x[1][1]]
        fl = [x for x, d in kd if len(kd) >= 2 and all(d2 != d for y, d2 in kd if y is not x)]
        straight = [x for x in N if x[1][0][0] * u[1][0][0] + x[1][0][1] * u[1][0][1] < -0.9]
        if len(fl) == 1 and fl[0] is u and u[1][1] == "in" and len(straight) == 1:
            # split: U feeds the tee and runs straight on into one numbered arm; the other leaves at right angles. The
            # straight-through arm is U's own continuation (R18), so U takes its number (0011 T01: riser -> 011003 header).
            c = straight[0][0]
            m_ = SIZE_TXT.match(str(c["line_no"])); csz = m_.group(0).strip().rstrip('"') if m_ else ""
            last = str(u[0]["edge_sizes"][0 if u[0]["nodes"][0] == t else -1].get("size") or "").strip().rstrip("\"'”") if u[0].get("edge_sizes") else ""
            b = next(x[0] for x in N if x[0] is not c)
            basis = (f"R37: unnumbered common line at tee {t} splits into {c['line_no']} ({c.get('line_id')}, straight on) and "
                     f"{b['line_no']} ({b.get('line_id')}, at right angles); it continues straight into {c.get('line_id')} and takes its number")
            ok = not (csz and last and last != csz)
            out.append((u[0], (c, ok, basis + (f"; size at the tee {last or '?'} agrees" if ok else f"; HOLD: size at the tee {last} differs from {csz}"))))
            continue
        if len(fl) == 1 and fl[0] is u:  # both numbered arms flow into (or out of) U: U itself is the common line, unnumbered
            out.append((u[0], (None, False, f"R37 at {t}: flow shows the unnumbered arm is the common line (both numbered arms flow "
                                            f"{'in' if u[1][1] == 'out' else 'out'} at the tee) and no number is printed on it; "
                                            f"candidates {' | '.join(x[0]['line_no'] for x in N)}")))
            continue
        fl = [x for x in fl if x in N]
        tests = {"flow": fl[0][0] if len(fl) == 1 else None, "geometry": geo[0][0] if len(geo) == 1 else None}
        # Flow decides; geometry only when flow cannot. Geometry cannot tell two branches meeting head-on (common line at
        # right angles) from a branch joining a straight header (common line straight through), so it never overrides flow.
        c = tests["flow"] or tests["geometry"]
        note = "; ".join(f"{k}={v['line_no'] if v else '?'}" for k, v in tests.items())
        if c is None:
            out.append((u[0], (None, False, f"R37 at {t}: common line not determined ({note}); candidates {' | '.join(x[0]['line_no'] for x in N)}")))
            continue
        m_ = SIZE_TXT.match(str(c["line_no"]))
        csz = m_.group(0).strip() if m_ else ""
        usz = {z.get("size") for z in u[0].get("edge_sizes") or [] if z.get("size") and z.get("status") in ("OK", "INFERRED")}
        last = u[0]["edge_sizes"][0 if u[0]["nodes"][0] == t else -1].get("size") if u[0].get("edge_sizes") else ""
        by = " and ".join(k for k, v in tests.items() if v is c) + ("" if all(v in (None, c) for v in tests.values()) else f" (overrides {note})")
        b = next(x[0] for x in N if x[0] is not c)
        basis = (f"R37: unnumbered arm at tee {t} joins common line {c['line_no']} ({c.get('line_id')}) with {b['line_no']} ({b.get('line_id')}); "
                 f"common line by {by}")
        if csz and last and str(last).strip().rstrip("\"'”") != csz.rstrip("\"'”"):  # 8 and 8" are one size
            out.append((u[0], (c, False, basis + f"; HOLD: size at the tee {last} differs from {csz}")))
        else:
            out.append((u[0], (c, True, basis + (f"; size at the tee {last} agrees" if last else "; size at the tee not known"))))
    return out


MANUAL_ONLY = ("gate valve", "ball valve", "globe valve", "butterfly valve", "plug valve", "needle valve", "check valve", "spectacle blind", "blind")


def _valve_only(p: dict, by_id: dict, tees: set) -> bool:
    """R38: an unnumbered pipe between two junctions whose inline items are only manual valves, blinds and spec breaks
    (no equipment, control valve, PSV, strainer/filter, instrument element, reducer)."""
    ns = p.get("nodes") or []
    if str(p.get("line_no") or "").strip() or len(ns) < 2 or ns[0] not in tees or ns[-1] not in tees or p.get("stub"):
        return False
    for n in ns[1:-1]:
        if n in tees:
            continue
        it = by_id.get(n, {}); c, t = str(it.get("category") or ""), str(it.get("type") or "").lower()
        if c == "spec_break" or (c in ("valve", "special") and t in MANUAL_ONLY):
            continue
        return False
    # a bypass has a valve on it: a bare tee-to-tee pipe is a line, not a bypass (0011 riser, 0014 steam header)
    return any(by_id.get(n, {}).get("category") == "valve" for n in ns[1:-1])


def _r38_candidates(allp: list[dict], tees: set, by_id: dict, known) -> list[tuple]:
    """R38 (see apply_deduction_rules). Returns [(U pipe, (N pipe, accepted, basis))]."""
    out = []
    for t in tees:
        A = [p for p in allp if t in (p["nodes"][0], p["nodes"][-1]) and p["nodes"][0] != p["nodes"][-1]]
        if len(A) < 3:
            continue
        byp = [p for p in A if p.get("bypass") or _valve_only(p, by_id, tees)]
        rest = [p for p in A if p not in byp and not p.get("stub")]
        U = [p for p in rest if not str(p.get("line_no") or "").strip() and p.get("line_no_status") in ("HOLD", "UNNUMBERED")]
        N = [p for p in rest if str(p.get("line_no") or "").strip() and p.get("line_no_status") == "OK"]
        if not byp or len(U) != 1 or len(N) != 1 or len(rest) != 2:
            continue
        u, n = U[0], N[0]
        far = u["nodes"][-1] if u["nodes"][0] == t else u["nodes"][0]
        if str(by_id.get(far, {}).get("category") or "") not in ("equipment", "valve", "special") or far in tees:
            continue  # U must run from a PSV / equipment / inline device, not be another line segment
        d = lambda p: None if not known(p) else (("out" if p.get("flow") == "forward" else "in") if p["nodes"][0] == t else ("in" if p.get("flow") == "forward" else "out"))
        basis = (f"R38: {u.get('line_id')} from {by_id.get(far, {}).get('tag') or far} joins {n['line_no']} ({n.get('line_id')}) at tee {t}; "
                 f"the other arm(s) {', '.join(str(p.get('line_id')) for p in byp)} are valve-only bypasses and carry no number")
        if d(u) and d(n) and d(u) == d(n):
            out.append((u, (n, False, basis + f"; HOLD: both arms flow {d(u)} at the tee"))); continue
        m_ = SIZE_TXT.match(str(n["line_no"])); nsz = m_.group(0).strip() if m_ else ""
        last = u["edge_sizes"][0 if u["nodes"][0] == t else -1].get("size") if u.get("edge_sizes") else ""
        if nsz and last and last != nsz:
            out.append((u, (n, False, basis + f"; HOLD: size at the tee {last} differs from {nsz}"))); continue
        out.append((u, (n, True, basis + (f"; size at the tee {last} agrees" if last else "; size at the tee not known"))))
    return out


def apply_deduction_rules(run: Path | None, cleaned: list[dict], conn: dict) -> list[dict]:
    """R34 reducer callout, R35 size continuity, R36 flow continuity / tee balance, R37 common-line number. Deterministic and order-independent
    (fixpoint). Every value set here is INFERRED with its basis; any disagreement between sources stays HOLD.
    Bypasses (R25) and sample-point lines (R27) are left to their own rules. Returns the audit log."""
    log: list[dict] = []
    by_id = {it["id"]: it for it in cleaned}
    tees = {t["tee_id"] for t in conn.get("tees", [])}
    cat = lambda n: "junction" if n in tees else str(by_id.get(n, {}).get("category") or "")
    is_red = lambda n: "reducer" in str(by_id.get(n, {}).get("type") or "").lower()
    allp = [p for p in conn.get("pipes", []) if len(p.get("nodes") or []) >= 2]
    deg = collections.Counter(n for p in allp for a, b in zip(p["nodes"], p["nodes"][1:]) for n in (a, b))
    own = lambda p: not (p.get("bypass") or str(p.get("line_no_basis") or "").startswith("bypass_of:")
                         or str(p.get("size_basis") or "").startswith("R27")) and len(p.get("edge_sizes") or []) == len(p["nodes"]) - 1

    # ---- R35 runs: edges joined through degree-2 inline valves / fittings / inline instruments. Tees, reducers,
    #      equipment, off-page connectors and line ends bound a run: size may change there.
    E = [(p, j) for p in allp if own(p) for j in range(len(p["nodes"]) - 1)]
    at = collections.defaultdict(list)
    for i, (p, j) in enumerate(E):
        at[p["nodes"][j]].append(i); at[p["nodes"][j + 1]].append(i)
    root = list(range(len(E)))
    def find(i):
        while root[i] != i:
            root[i] = root[root[i]]; i = root[i]
        return i
    is_psv = lambda n: re.search(r"safety|relief|psv|prv", str(by_id.get(n, {}).get("type") or ""), re.I)  # inlet and outlet sizes differ
    passable = lambda n: deg[n] == 2 and len(at[n]) == 2 and cat(n) in ("valve", "special", "instrument") and not is_red(n) and not is_psv(n)
    # a tee whose only other arm is an instrument tap (no pipe) or a minor branch (dead-end valve stub, sample line) does
    # not bound a run: the line and its size run on through it (R41; 0014 steam header through the FE / TE tap tees)
    arms_at = collections.defaultdict(list)
    for q in allp:
        for n in {q["nodes"][0], q["nodes"][-1]} & tees:
            arms_at[n].append(q)
    def minor_arm(q, t):
        far = q["nodes"][-1] if q["nodes"][0] == t else q["nodes"][0]
        f = by_id.get(far, {})
        return (f.get("category") == "valve" and deg[far] == 1) or "sample" in (str(f.get("tag") or "") + " " + str(f.get("type") or "")).lower()
    def tee_through(n):
        if n not in tees or len(at[n]) != 2:
            return False
        mine = {id(E[i][0]) for i in at[n]}
        return all(minor_arm(q, n) for q in arms_at[n] if id(q) not in mine)
    for n, ii in at.items():
        if passable(n) or tee_through(n):
            root[find(ii[0])] = find(ii[1])
    runs = collections.defaultdict(list)
    for i in range(len(E)):
        runs[find(i)].append(i)
    run_of = {i: find(i) for i in range(len(E))}
    es = lambda i: E[i][0]["edge_sizes"][E[i][1]]
    # Label leader seeds: a printed line label whose leader end touches exactly one final pipe sizes the edge it touches
    # (edge located by projecting node centres and the leader end onto the traced path). A label whose number differs
    # from that pipe's number seeds nothing.
    tee_px = {t["tee_id"]: t.get("px") for t in conn.get("tees", [])}
    def ctr(n):
        b = by_id.get(n, {}).get("bbox_px")
        return tee_px.get(n) or ([(b[0] + b[2]) / 2, (b[1] + b[3]) / 2] if b else None)
    def arc(path, q):  # (distance to polyline, arc length of the projection)
        best, s0 = (1e9, 0.0), 0.0
        for a, b in zip(path, path[1:]):
            L = math.dist(a, b)
            t = 0 if not L else max(0.0, min(1.0, ((q[0] - a[0]) * (b[0] - a[0]) + (q[1] - a[1]) * (b[1] - a[1])) / L ** 2))
            d = math.dist(q, (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
            if d < best[0]:
                best = (d, s0 + t * L)
            s0 += L
        return best
    eidx = {(id(p), j): i for i, (p, j) in enumerate(E)}
    seeds = collections.defaultdict(dict)
    rr = run / "lines/reread.json" if run else None
    callouts = json.loads(rr.read_text()).get("size_callouts", []) if rr and rr.is_file() else []
    for it in cleaned + [{"id": e.get("id"), "category": "size_callout", "tag": e.get("text", ""), "attributes": {"leader_end_px": e.get("leader_end_px")}} for e in callouts]:
        if it["category"] == "size_callout":  # bare printed pipe size with a leader (tier 2 re-read); reducer callouts (AxB) excluded
            m_ = SIZE_TXT.match(str(it.get("tag") or ""))
            if not m_ or re.search(r"[xX×]", it["tag"]) or not it["attributes"]["leader_end_px"]:
                log.append({"rule": "R35", "action": "size callout not used", "id": it["id"], "text": it.get("tag")}); continue
            it = dict(it, category="line_label", tag=m_.group(0).strip(), callout=True)
        end, lk = (it.get("attributes") or {}).get("leader_end_px"), (it["tag"] if it.get("callout") else _ln_key(_label_text(it)))
        if it.get("category") != "line_label" or not end or not lk:
            continue
        hits = [p for p in allp if len(p.get("path_px") or []) >= 2 and arc(p["path_px"], end)[0] <= 12]
        if len(hits) != 1 or not own(hits[0]):
            continue
        p = hits[0]
        if not it.get("callout") and _ln_key(p.get("line_no")) and _ln_key(p.get("line_no")) != lk:
            log.append({"rule": "R35", "action": "HOLD (label leader on a line with another number)", "label": it["id"], "line": p.get("line_id"), "label_no": lk, "line_no": p.get("line_no")})
            continue
        s, ss = arc(p["path_px"], end)[1], [arc(p["path_px"], c)[1] if c else None for c in map(ctr, p["nodes"])]
        j = None if None in ss or any(b < a for a, b in zip(ss, ss[1:])) else next((k for k in range(len(ss) - 1) if ss[k] <= s <= ss[k + 1]), None)
        if j is None:
            continue
        if it.get("callout"):
            size, what = lk, f"printed size callout {it['id']} {lk}"
        else:
            m = LINE_NUM_RE.search(lk); size, what = m.string[m.start("size"):m.end("size") + 1], f"label {it['id']} {lk}"
        seeds[run_of[eidx[(id(p), j)]]].setdefault(_size_key(size), (size, f"{what} (leader end {end} on {p.get('line_id')} {p['nodes'][j]}->{p['nodes'][j + 1]})"))
    label = lambda i: f"{E[i][0].get('line_id')} {E[i][0]['nodes'][E[i][1]]}->{E[i][0]['nodes'][E[i][1] + 1]}"

    def cands(r):  # {size key: (printed text, source)} from every size source on the run
        c = dict(seeds.get(r, {}))
        for i in runs[r]:
            z = es(i)
            if z.get("size") and z.get("status") in ("OK", "INFERRED"):
                c.setdefault(_size_key(z["size"]), (z["size"], f"edge {label(i)} ({z['status']}: {z.get('basis', '')})"))
        nodes = {n for i in runs[r] for n in E[i][0]["nodes"][E[i][1]:E[i][1] + 2] if cat(n) == "valve" and (passable(n) or deg[n] == 1)}  # inline or stub-end valve
        for n in sorted(nodes):
            s = printed_size(by_id[n])
            if s:
                c.setdefault(_size_key(s), (s, f"valve {by_id[n].get('tag') or n} printed {s}"))
        for p in {id(E[i][0]): E[i][0] for i in runs[r]}.values():  # line-number size, only on a pipe with no reducer in it
            m = LINE_NUM_RE.search(str(p.get("line_no") or ""))
            if m and p.get("line_no_status") == "OK" and not any(is_red(n) for n in p["nodes"]):
                s = m.string[m.start("size"):m.end("size") + 1]
                c.setdefault(_size_key(s), (s, f"line number {p['line_no']}"))
        return c

    def fill(r, size, why, rule):
        n = 0
        for i in runs[r]:
            z = es(i)
            if z.get("status") == "HOLD":
                E[i][0]["edge_sizes"][E[i][1]] = dict(z, size=size, status="INFERRED", basis=f"{rule}: {why} (was HOLD: {z.get('basis', '')})")
                log.append({"rule": rule, "edge": label(i), "size": size, "basis": why}); n += 1
        return n

    # Through-tee continuation: at a tee with three arms, the two arms whose traced paths leave the tee in opposite
    # directions are the run; the third (perpendicular) arm is the branch. A run with no size source of its own takes
    # the single size of the collinear run across the tee. Never into or out of the branch.
    def point_at(path, s):
        for a, b in zip(path, path[1:]):
            L = math.dist(a, b)
            if s <= L:
                return (a[0] + (b[0] - a[0]) * s / max(L, 1e-9), a[1] + (b[1] - a[1]) * s / max(L, 1e-9))
            s -= L
        return tuple(path[-1])
    def arm_dir(i, t):  # unit direction of edge i leaving tee t, from the traced path
        p, j = E[i]
        st, other = arc(p["path_px"], tee_px[t])[1], arc(p["path_px"], ctr(p["nodes"][j + 1 if p["nodes"][j] == t else j]) or tee_px[t])[1]
        q = point_at(p["path_px"], st + (20 if other > st else -20)); v = (q[0] - tee_px[t][0], q[1] - tee_px[t][1]); n = math.hypot(*v)
        return (v[0] / n, v[1] / n) if n > 5 else None
    through = []  # (run a, run b, tee)
    for t in tees:
        ii = at.get(t, [])
        if len(ii) != 3 or deg[t] != 3 or not tee_px.get(t):
            continue
        dv = [arm_dir(i, t) for i in ii]
        if None in dv:
            continue
        cos = lambda a, b: dv[a][0] * dv[b][0] + dv[a][1] * dv[b][1]
        pairs = [(a, b) for a, b in ((0, 1), (0, 2), (1, 2)) if cos(a, b) < -0.95]
        if len(pairs) == 1:
            a, b = pairs[0]; c = 3 - a - b
            if abs(cos(a, c)) < 0.3 and abs(cos(b, c)) < 0.3 and run_of[ii[a]] != run_of[ii[b]]:
                through.append((run_of[ii[a]], run_of[ii[b]], t))

    conflicts: set = set()
    changed = True
    while changed:
        changed = False
        for ra, rb, t in through:
            for a, b in ((ra, rb), (rb, ra)):
                if a in conflicts or cands(a) or not any(es(i).get("status") == "HOLD" for i in runs[a]):
                    continue
                cb = cands(b)
                if len(cb) == 1:
                    (size, src), = cb.values()
                    changed |= fill(a, size, f"straight through tee {t} from the collinear run: {src}", "R35") > 0
        for r in runs:
            if r in conflicts or not any(es(i).get("status") == "HOLD" for i in runs[r]):
                continue
            c = cands(r)
            if len(c) == 1:
                (size, src), = c.values()
                changed |= fill(r, size, f"same run as {src}", "R35") > 0
            elif len(c) > 1:
                conflicts.add(r)
                for i in runs[r]:
                    if es(i).get("status") == "HOLD":
                        E[i][0].setdefault("size_candidate", [])
                        E[i][0]["size_candidate"] = sorted(set(E[i][0]["size_candidate"]) | {v[0] for v in c.values()})
                log.append({"rule": "R35", "action": "HOLD (sources disagree)", "edges": [label(i) for i in runs[r]], "sources": [v[1] for v in c.values()]})
        # R34: a reducer callout names both sizes; the side whose run size is known fixes the other side
        for n in sorted(x for x in at if is_red(x) and len(at[x]) == 2 and deg[x] == 2):
            call = re.split(r"\s*[xX×]\s*", str((by_id[n].get("attributes") or {}).get("size_as_drawn") or "").strip())
            if len(call) != 2 or not all(SIZE_TXT.match(s if s.endswith(('"', "”", "'")) else s + '"') for s in call) or _size_key(call[0]) == _size_key(call[1]):
                continue
            r1, r2 = run_of[at[n][0]], run_of[at[n][1]]
            if r1 == r2:
                continue
            for a, b in ((r1, r2), (r2, r1)):
                ca, cb = cands(a), cands(b)
                if len(ca) == 1 and not cb and b not in conflicts and any(es(i).get("status") == "HOLD" for i in runs[b]):
                    ka = next(iter(ca)); keys = [_size_key(s) for s in call]
                    if ka not in keys:
                        conflicts.add(b)
                        log.append({"rule": "R34", "action": "HOLD (known side matches neither callout size)", "reducer": n, "callout": "x".join(call), "known": ca[ka][0]})
                        continue
                    other = call[1 - keys.index(ka)]
                    changed |= fill(b, other, f"reducer {by_id[n].get('tag') or n} callout {by_id[n]['attributes']['size_as_drawn']}, other side {ca[ka][0]} ({ca[ka][1]})", "R34") > 0

    # R34 check: a reducer joins two different sizes, and its printed callout names both. If the sizes the pass left on
    # its two sides are equal, or one is not in the callout, the INFERRED edges on both sides go back to HOLD.
    # ponytail: reverts the two adjacent runs only; a fill made further on from a reverted run stands. Upgrade: carry provenance per edge.
    for n in sorted(x for x in at if is_red(x) and len(at[x]) == 2 and deg[x] == 2):
        r1, r2 = run_of[at[n][0]], run_of[at[n][1]]
        k1, k2 = (_size_key(es(at[n][0]).get("size") or ""), _size_key(es(at[n][1]).get("size") or ""))
        call = [_size_key(x) for x in re.split(r"\s*[xX×]\s*", str((by_id[n].get("attributes") or {}).get("size_as_drawn") or "").strip()) if x]
        bad = (k1 and k1 == k2) or (len(call) == 2 and any(k and k not in call for k in (k1, k2)))
        inf = [i for r in (r1, r2) for i in runs[r] if es(i).get("status") == "INFERRED" and str(es(i).get("basis", "")).startswith(("R34", "R35"))]
        if bad and inf:
            for i in inf:
                z = es(i)
                E[i][0]["edge_sizes"][E[i][1]] = {"size": "", "status": "HOLD", "basis": f"R34 check: reducer {by_id[n].get('tag') or n} {(by_id[n].get('attributes') or {}).get('size_as_drawn') or '(no callout)'} contradicts sizes {k1 or '?'} / {k2 or '?'}; inference {z['size']} reverted ({z['basis'][:160]})"}
                E[i][0]["size_candidate"] = sorted(set(E[i][0].get("size_candidate") or []) | {z["size"]})
            log.append({"rule": "R34", "action": "HOLD (reducer contradicts inferred sizes, reverted)", "reducer": n, "sides": [k1, k2], "reverted": [label(i) for i in inf]})

    # ---- R36: flow by continuity and balance. At a node that is not equipment / off-page / line end, if every arm but
    #      one has a known direction and those all flow the same way (all in, or all out), the last arm flows the other
    #      way. One in + one out says nothing about a third arm. Bi-directional and N/A lines block the node.
    known = lambda p: p.get("flow") in ("forward", "reverse") and str(p.get("flow_status") or "").upper() in ("DRAWN", "INFERRED", "OK")
    unknown = lambda p: str(p.get("flow_status") or "").upper() == "HOLD"
    blocked: set = set()
    changed = True
    while changed:
        changed = False
        arms = collections.defaultdict(list)  # node -> [(pipe, 'in' | 'out' | None (unknown) | 'x' (blocks), end_index)]
        for p in allp:
            ns, rev = p["nodes"], p.get("flow") == "reverse"
            for j in range(len(ns) - 1):
                for n, d, end in ((ns[j], "out", j), (ns[j + 1], "in", j + 1)):
                    if known(p):
                        arms[n].append((p, {"out": "in", "in": "out"}[d] if rev else d, end))
                    else:
                        arms[n].append((p, None if unknown(p) and id(p) not in blocked else "x", end))
        props = collections.defaultdict(set)
        why = {}
        for n, A in arms.items():
            if n not in tees and cat(n) not in ("valve", "special", "instrument"):
                continue
            if any(d == "x" for _, d, _ in A):
                continue
            unk = [a for a in A if a[1] is None]
            kd = {d for _, d, _ in A if d}
            if len(unk) != 1 or len(kd) != 1 or len(A) < 2:
                continue
            p, _, end = unk[0]
            need = "out" if kd == {"in"} else "in"
            ns = p["nodes"]
            if 0 < end < len(ns) - 1:
                continue
            fwd = (end == 0) == (need == "out")
            props[id(p)].add(fwd)
            src = [f"{q.get('line_id')} {d}" for q, d, _ in A if d]
            why.setdefault(id(p), []).append(f"at {n}: {', '.join(src)} -> this line flows {need}")
        for p in allp:
            v = props.get(id(p))
            if not v:
                continue
            if len(v) > 1:
                blocked.add(id(p))
                log.append({"rule": "R36", "action": "HOLD (ends disagree)", "line": p.get("line_id"), "basis": why[id(p)]})
                changed = True
                continue
            if not next(iter(v)):
                _reverse_pipe(p)
            p.update(flow="forward", flow_status="INFERRED", direction_basis="R36 " + "; ".join(why[id(p)]))
            log.append({"rule": "R36", "line": p.get("line_id"), "basis": why[id(p)], "reversed": not next(iter(v))})
            changed = True
    # ---- R37: unnumbered arm of a common line. At a tee where three different pipes end, one with no printed line number
    #      (U) and two with different printed numbers, the common line C is the arm the other two join into (or split
    #      from). C is found by flow (the one known arm whose direction opposes every other known arm) and by geometry
    #      (U and the other numbered arm B leave the tee in opposite directions, C at right angles). U takes C's number
    #      (INFERRED, basis R37) when every available test names the same C and U's known sizes agree with C's printed
    #      size; otherwise HOLD with line_no_candidate.
    r37_rows = []
    for _pass in range(3):  # a line numbered here can be the numbered arm at its other tee (0011: riser T01, then T04)
        rows = _r37_candidates(allp, tees, tee_px, known)
        newly = [(p, w) for p, w in rows if w[1]]
        for p, (c, ok, basis) in newly:
            p.update(line_no=c["line_no"], line_no_status="INFERRED", line_no_basis=basis)
        done = {id(p) for p, _ in newly}
        r37_rows = [x for x in r37_rows if id(x[0]) not in done] + rows
        if not newly:
            break
    seen = set()
    for p, why37 in reversed(r37_rows):  # last verdict per line
        if id(p) in seen:
            continue
        seen.add(id(p))
        c, ok, basis = why37
        if ok:
            p.update(line_no=c["line_no"], line_no_status="INFERRED", line_no_basis=basis)
            if _no_number_hold(p):
                p.update(status="OK", hold_reason="")  # the only HOLD was the missing number; the R37 row asks for confirmation
            log.append({"rule": "R37", "line": p.get("line_id"), "line_no": c["line_no"], "basis": basis})
        else:
            p["line_no_candidate"] = c["line_no"] if c else basis.rsplit("candidates ", 1)[-1]
            log.append({"rule": "R37", "action": "HOLD", "line": p.get("line_id"), "candidate": p["line_no_candidate"], "basis": basis})
    # ---- R38: valve-only bypass and the line it bypasses into. A pipe between two junctions with only manual valves,
    #      blinds and spec breaks inline (no equipment, CV, PSV, filter) needs no line number (UNNUMBERED, not HOLD).
    #      At a tee where an unnumbered line from a PSV / equipment joins exactly one numbered line and every other arm
    #      is such a bypass, the unnumbered line takes that number (INFERRED, basis R38); flow or size disagreement -> HOLD.
    for p in allp:
        if not p.get("stub") and _valve_only(p, by_id, tees) and p.get("line_no_status") == "HOLD":
            p.update(line_no_status="UNNUMBERED", line_no_basis="R38: valve-only bypass (no equipment, CV, PSV or filter): no line number required")
            if _no_number_hold(p):
                p.update(status="OK", hold_reason="")
            log.append({"rule": "R38", "line": p.get("line_id"), "line_no_status": "UNNUMBERED", "basis": p["line_no_basis"]})
    for p, (n, ok, basis) in _r38_candidates(allp, tees, by_id, known):
        if ok:
            p.update(line_no=n["line_no"], line_no_status="INFERRED", line_no_basis=basis)
            if _no_number_hold(p):
                p.update(status="OK", hold_reason="")
            log.append({"rule": "R38", "line": p.get("line_id"), "line_no": n["line_no"], "basis": basis})
        else:
            p["line_no_candidate"] = n["line_no"]
            log.append({"rule": "R38", "action": "HOLD", "line": p.get("line_id"), "candidate": n["line_no"], "basis": basis})
    # ---- R39: dead-end valve stub. An unnumbered pipe from a tee or an equipment nozzle to a manual valve that ends
    #      there (the valve is on no other pipe: drain, vent, blankoff, or an LG / LT / PG root valve whose far side is an
    #      impulse tube) needs no line number and has no process flow: line_no_status OK, flow N/A, not HOLD. It stays in
    #      the connectivity and knowledge graphs and is left off the line-number overlay.
    on = collections.Counter(n for p in allp for n in set(p["nodes"]))
    imp = {n for s in conn.get("signals", []) if "impulse" in str(s.get("signal_type") or "").lower() for n in (s.get("from_item"), s.get("to_item"))}
    for p in allp:
        if str(p.get("line_no") or "").strip() or p.get("bypass") or str(p.get("line_no_basis") or "").startswith(("bypass_of:", "R27")):
            continue
        ns = p["nodes"]
        for end, root in ((ns[-1], ns[0]), (ns[0], ns[-1])):
            v = by_id.get(end, {}); vt = str(v.get("type") or "").lower()
            if v.get("category") != "valve" or vt not in MANUAL_ONLY or "check" in vt or on[end] != 1:
                continue
            if not (root in tees or cat(root) == "equipment"):
                continue
            if any(n not in tees and (cat(n) not in ("valve", "reducer", "spec_break", "special") or
                                      (cat(n) == "valve" and str(by_id[n].get("type") or "").lower() not in MANUAL_ONLY)) for n in ns[1:-1]):
                continue
            kind = "instrument connection (root valve, impulse tube beyond)" if end in imp else "drain / vent / blankoff valve stub"
            basis = f"R39: {kind} to {v.get('tag') or end}: dead end, no line number required"
            p.update(line_no_status="OK", line_no_basis=basis, flow="N/A (dead end)", flow_status="N/A", direction_basis=basis, dead_end=kind)
            if p.get("status") == "HOLD" and re.search(r"line number|flow|stub", str(p.get("hold_reason") or ""), re.I):
                p.update(status="OK", hold_reason="")
            log.append({"rule": "R39", "line": p.get("line_id"), "valve": end, "kind": kind})
            break
    # ---- R41: minor-branch continuity. A valve stub (R39) or a sample line (to a sample cooler / sample point, R27) is
    #      not a line of its own: at a tee whose third arm is such a minor branch, the line runs on through. Of the two
    #      other arms, an unnumbered one takes the numbered one's number (INFERRED, basis R41); repeated along the line
    #      (0014: 16"-S3-21-014001 runs up past the 1"P vent tee and the steam-sample tee to E-2108; the size per stretch
    #      comes from the segment rule). Both numbered, or both unnumbered: unchanged.
    minor = lambda p: bool(p.get("dead_end")) or str(p.get("line_no_basis") or "").startswith("R27") or (
        not str(p.get("line_no") or "").strip() and any("sample" in (str(by_id.get(n, {}).get("tag") or "") + " " + str(by_id.get(n, {}).get("type") or "")).lower()
                                                     for n in (p["nodes"][0], p["nodes"][-1])))
    numbered = lambda p: str(p.get("line_no") or "").strip() and not str(p["line_no"]).startswith("BY-PASS") and p.get("line_no_status") in ("OK", "INFERRED")
    for _pass in range(len(tees)):
        changed = False
        for t in sorted(tees):
            arms = [q for q in allp if t in (q["nodes"][0], q["nodes"][-1]) and q["nodes"][0] != q["nodes"][-1]]
            mins = [q for q in arms if minor(q)]
            main = [q for q in arms if not minor(q)]
            if len(arms) != 3 or len(mins) != 1 or len(main) != 2:
                continue
            n_ = [q for q in main if numbered(q)]
            u_ = [q for q in main if not str(q.get("line_no") or "").strip() and q.get("line_no_status") == "HOLD"]
            if len(n_) != 1 or len(u_) != 1:
                continue
            c, u = n_[0], u_[0]
            basis = (f"R41: at tee {t} the third arm {mins[0].get('line_id')} is a minor branch "
                     f"({mins[0].get('dead_end') or 'sample line'}); the line runs on from {c.get('line_id')} {c['line_no']}")
            u.update(line_no=c["line_no"], line_no_status="INFERRED", line_no_basis=basis)
            if _no_number_hold(u):
                u.update(status="OK", hold_reason="")
            log.append({"rule": "R41", "line": u.get("line_id"), "line_no": c["line_no"], "basis": basis})
            changed = True
        if not changed:
            break
    # ---- R40: a bypass (R25 parallel bypass, R38 valve-only bypass) has no number of its own: it is labelled with the
    #      main line's number prefixed "BY-PASS ". Both end tees on one numbered line -> that number (OK). Ends on two
    #      different numbers (e.g. PSV inlet / outlet) -> the number on the inlet (upstream) side, found by following the
    #      bypassed path's known flow (INFERRED). Size never decides: the bypass size is its inline valve size (R25), and
    #      a PSV bypass normally differs from both PSV inlet and outlet sizes. Inlet side not determined -> HOLD.
    BYP = "BY-PASS "
    isbyp = lambda p: p.get("bypass") or str(p.get("line_no") or "").startswith(BYP) or str(p.get("line_no_basis") or "").startswith(("bypass_of:", "R38: valve-only"))
    nxt = collections.defaultdict(set)
    for p in allp:
        if isbyp(p) or not known(p):
            continue
        ns = p["nodes"] if p.get("flow") == "forward" else p["nodes"][::-1]
        for u, v in zip(ns, ns[1:]):
            nxt[u].add(v)
    def reach(s, g, lim=40):
        seen, q = {s}, [s]
        while q and len(seen) < 4 * lim:
            u = q.pop()
            for v in nxt[u] - seen:
                if v == g:
                    return True
                seen.add(v); q.append(v)
        return False
    nums_at = collections.defaultdict(set)
    for p in allp:
        ln = str(p.get("line_no") or "").strip()
        if ln and not ln.startswith(BYP) and not p.get("bypass"):
            for n in p["nodes"]:
                if n in tees:
                    nums_at[n].add(ln)
    for p in allp:
        b = str(p.get("line_no_basis") or "")
        if str(p.get("line_no") or "").strip() or not (p.get("bypass") or b.startswith(("bypass_of:", "R38: valve-only"))):
            continue
        a, z = p["nodes"][0], p["nodes"][-1]
        both = nums_at[a] & nums_at[z]
        if len(both) == 1:
            m = next(iter(both)); st, basis = "OK", f"R40: bypass between tees {a} / {z} of {m}"
        else:
            cands = sorted(nums_at[a] | nums_at[z])
            bsz = next((e.get("size") for e in p.get("edge_sizes") or [] if e.get("size")), "") or str(p.get("size") or "")
            fw, bw = reach(a, z), reach(z, a)
            inl, out = (a, z) if fw and not bw else (z, a) if bw and not fw else (None, None)
            up = sorted(nums_at[inl] - nums_at[out]) if inl else []
            if len(up) != 1:
                p["line_no_candidate"] = [BYP + c for c in cands]
                log.append({"rule": "R40", "action": "HOLD", "line": p.get("line_id"), "candidates": cands, "bypass_size": bsz,
                            "reason": "inlet side of the bypassed path not determined" if not inl else "inlet tee carries no single number"})
                continue
            m = up[0]; st = "INFERRED"
            basis = f"R40: bypass from {a} to {z} joins {', '.join(cands)}; takes the inlet-side number {m} (bypass size {bsz} = inline valve size, R25)"
        p.update(line_no=BYP + m, line_no_status=st, line_no_basis=basis)
        if _no_number_hold(p):
            p.update(status="OK", hold_reason="")  # the only HOLD was the missing number
        log.append({"rule": "R40", "line": p.get("line_id"), "line_no": p["line_no"], "status": st, "basis": basis})
    # ---- R40 flow: a bypass around equipment / a valve / a PSV flows from the inlet side to the outlet side of what it
    #      bypasses. The bypassed path is followed through the known-flow, non-bypass pipes: reachable a -> z only (or
    #      z -> a only) sets the bypass direction (INFERRED); both, neither, or a known flow that disagrees -> unchanged.
    for p in allp:
        if not isbyp(p) or str(p.get("flow_status") or "").upper() != "HOLD":
            continue
        a, z = p["nodes"][0], p["nodes"][-1]
        fw, bw = reach(a, z), reach(z, a)
        if fw == bw:
            log.append({"rule": "R40", "action": "HOLD", "line": p.get("line_id"), "flow": "bypassed path direction not determined" if not fw else "bypassed path loops both ways"})
            continue
        if bw:
            _reverse_pipe(p)
        basis = f"R40: bypass flows from the inlet side to the outlet side of the bypassed path ({p['nodes'][0]} -> {p['nodes'][-1]})"
        p.update(flow="forward", flow_status="INFERRED", direction_basis=basis)
        if p.get("status") == "HOLD" and "flow" in str(p.get("hold_reason") or "").lower():
            p.update(status="OK", hold_reason="")
        log.append({"rule": "R40", "line": p.get("line_id"), "flow": basis})
    if run:
        (run / "audit").mkdir(parents=True, exist_ok=True)
        (run / "audit/deduction_rules.json").write_text(json.dumps(log, indent=2, ensure_ascii=False) + "\n")
    cnt = collections.Counter(e["rule"] + (" HOLD" if "action" in e else "") for e in log)
    print(f"R34-R41 deduction: {dict(cnt)} (audit/deduction_rules.json)", flush=True)
    return log


def nozzle_tick(pts: list, end_idx: int, eb: list, dark, k: float) -> list | None:
    """The nozzle mark (-|): walking along the pipe's end segment outward from equipment box eb, the first point (up to
    60*k px outside the box) where a short bar crosses the line, dark 3..6*k px out on both sides.
    dark(x, y) -> bool. Returns that point, or None (no tick drawn: the end stays where it is)."""
    (ex, ey), (ox, oy) = pts[end_idx], pts[1 if end_idx == 0 else -2]
    L = math.hypot(ox - ex, oy - ey)
    if L < 1:
        return None
    ux, uy = (ox - ex) / L, (oy - ey) / L
    box_out = lambda x, y: max(eb[0] - x, 0, x - eb[2], eb[1] - y, y - eb[3])
    t0 = -round(box_out(ex, ey))  # scan from the box edge outward: the mark nearest the equipment, not a flange beyond it
    for t in range(t0, int(min(L, 100 * k)) + 1):
        x, y = ex + ux * t, ey + uy * t
        out = box_out(x, y)
        if out <= 0:
            continue
        if out > 60 * k:
            return None
        if all(dark(round(x - uy * s * d), round(y + ux * s * d)) for s in (1, -1) for d in range(round(3 * k), round(6 * k) + 1)):
            return [round(x), round(y)]
    return None


def resolve_holds_with_jev(run: Path, cleaned: list[dict], conn: dict) -> None:
    """Step 6g: Post-stitch deterministic + Jev HOLD triage across notes, off-page boxes, alarm tags, PSVs, and line size/flow."""
    cleared_det = 0
    # 1. Clear tile-edge clipping HOLDs on text/note items (resolved by full-sheet stitching)
    for it in cleaned:
        if it.get("status") == "HOLD" and str(it.get("category") or "") == "note":
            hr = str(it.get("hold_reason") or "")
            if CLIP_HINT_RE.search(hr):
                it["status"] = "OK"
                it["hold_reason"] = ""
                it.setdefault("attributes", {})["qa_note"] = "cleared: tile-edge clipped note"
                cleared_det += 1

    # 2. Deterministic line size (from printed line_no), equipment-flange endpoint clipping, & off-page flow propagation
    equip_bboxes = [it["bbox_px"] for it in cleaned if it.get("category") == "equipment" and it.get("bbox_px")]
    equip_box = {it["id"]: it["bbox_px"] for it in cleaned if it.get("category") == "equipment" and it.get("bbox_px")}
    s01 = run / "pages/s01.png"
    gray = Image.open(s01).convert("L") if s01.is_file() else None
    k_dpi = int(json.loads((run / "job.json").read_text()).get("dpi") or 600) / 300.0 if (run / "job.json").is_file() else 2.0
    dark = lambda x, y: 0 <= x < gray.width and 0 <= y < gray.height and gray.getpixel((x, y)) < 160
    for p in conn.get("pipes", []):  # a pipe that ends on equipment ends at the nozzle mark (-|), not at the box edge
        pts, ns = p.get("path_px") or [], p.get("nodes") or []
        for end_idx in (0, -1):
            eb = equip_box.get(ns[end_idx]) if gray and len(pts) >= 2 and ns else None
            q = nozzle_tick(pts, end_idx, eb, dark, k_dpi) if eb else None
            if q and q != pts[end_idx]:
                pts[end_idx] = q
                p.setdefault("nozzle_px", {})["start" if end_idx == 0 else "end"] = q
    for p in conn.get("pipes", []):
        pts = p.get("path_px") or []
        if len(pts) < 2:
            continue
        for eb in equip_bboxes:
            x1, y1, x2, y2 = eb
            # If an endpoint penetrates inside the equipment shell, clamp it back to the nearest outer shell/nozzle edge
            for end_idx, prev_idx in ((0, 1), (-1, -2)):
                px, py = pts[end_idx]
                if x1 < px < x2 and y1 < py < y2:
                    ox, oy = pts[prev_idx]
                    d_left, d_right, d_top, d_bot = abs(px - x1), abs(x2 - px), abs(py - y1), abs(y2 - py)
                    best = min((d_left, [x1, py]), (d_right, [x2, py]), (d_top, [px, y1]), (d_bot, [px, y2]), key=lambda t: t[0])[1]
                    pts[end_idx] = best
    opc_dir = {o.get("item_id") or o.get("id"): str(o.get("direction") or "").lower() for o in conn.get("off_page_connectors", [])}
    line_by_node: dict[str, list[str]] = collections.defaultdict(list)
    for p in conn.get("pipes", []):
        lno = str(p.get("line_no") or "").strip()
        if lno and not p.get("size"):
            m_sz = LINE_SIZE_RE.match(lno)
            if m_sz:
                p["size"] = m_sz.group(1) + '"'
                cleared_det += 1
        if str(p.get("flow_status") or "").upper() == "HOLD":
            used = orient_by_offpage(p, opc_dir)  # reverses the pipe when its node order runs against the connector
            if used:
                p["flow_status"], p["flow"] = "INFERRED", "forward"
                p["direction_basis"] = f"offpage_{opc_dir[used]}:{used}"
                cleared_det += 1
        for nid in p.get("nodes") or []:
            if lno:
                line_by_node[nid].append(lno)

    # 2b. Parallel bypass lines (both ends on tees of the same main line): no line number required, inherit size & flow from main line
    pipes_by_tee: dict[str, list[dict]] = collections.defaultdict(list)
    for p in conn.get("pipes", []):
        for nid in p.get("nodes") or []:
            if str(nid).startswith("T"):
                pipes_by_tee[nid].append(p)
    bypass_cleared_lids = set()
    item_by_id_2b = {it["id"]: it for it in cleaned}
    for p in conn.get("pipes", []):
        if str(p.get("line_no") or "").strip():
            continue
        nodes = [n for n in (p.get("nodes") or []) if not str(n).startswith("OPEN@")]
        if len(nodes) < 2 or not (str(nodes[0]).startswith("T") and str(nodes[-1]).startswith("T")):
            continue
        shared_mains = [
            m for m in pipes_by_tee.get(nodes[0], [])
            if m is not p and m in pipes_by_tee.get(nodes[-1], []) and str(m.get("line_no") or "").strip()
        ]
        if shared_mains:
            main = shared_mains[0]
            if not p.get("size"):  # R25: unprinted bypass size from main line, bypass valve and size-note leader
                inline = [item_by_id_2b[n] for n in nodes if n in item_by_id_2b]
                valves = [s for s in (printed_size(i) for i in inline if i.get("category") == "valve") if s]
                note = str((p.get("size_note") or {}).get("text") or "").strip()
                sz, sst, sbasis, cands = bypass_size(str(main.get("size") or ""), valves, note,
                                                     any("reducer" in str(i.get("type") or "").lower() for i in inline))
                p["size_basis"] = f"{sbasis} (main {main.get('line_id', '')})"
                if sz:
                    p["size"], p["size_status"] = sz, sst
                    p["edge_sizes"] = [{"size": sz, "status": sst, "basis": p["size_basis"]} for _ in range(max(0, len(p.get("nodes") or []) - 1))]
                else:
                    p["size_candidate"] = cands
            mn = main.get("nodes") or []
            if str(p.get("flow_status") or "").upper() == "HOLD" and main.get("flow") in ("forward", "bidirectional") \
                    and str(main.get("flow_status") or "").upper() != "HOLD" and nodes[0] in mn and nodes[-1] in mn:
                if main["flow"] == "forward" and mn.index(nodes[0]) > mn.index(nodes[-1]):
                    _reverse_pipe(p)  # the bypass runs the same way as the main line between its two tees
                p["flow"] = main["flow"]
                p["flow_status"] = "INFERRED"
                p["direction_basis"] = f"bypass_from_main:{main.get('line_id', '')}"
            p["line_no_status"] = "OK"
            p["line_no_basis"] = f"bypass_of:{main.get('line_no', '')}"
            p["status"] = "OK" if p.get("size") else "HOLD"
            p["hold_reason"] = "" if p.get("size") else f"bypass size not established ({p.get('size_basis', 'R25')})"
            bypass_cleared_lids.add(p.get("line_id", ""))
            cleared_det += 1
    # R27: a line connected to an SN sample point is treated like a bypass: no line number and no size are required
    for p in conn.get("pipes", []):
        sn = next((item_by_id_2b[n] for n in p.get("nodes") or [] if is_sample_point(item_by_id_2b.get(n, {}))), None)
        if not sn:
            continue
        basis = f"R27 sample point line ({sn.get('tag') or sn['id']})"
        if not str(p.get("line_no") or "").strip():
            p["line_no_status"] = "OK"
            if not str(p.get("line_no_basis") or "").startswith("bypass_of:"):
                p["line_no_basis"] = basis
        if not p.get("size"):
            p["size_status"], p["size_basis"] = "N/A", f"{basis}: size not required"
            p.pop("size_candidate", None)
            n_e = max(0, len(p.get("nodes") or []) - 1)
            old = (p.get("edge_sizes") or [])[:n_e] + [{}] * max(0, n_e - len(p.get("edge_sizes") or []))
            p["edge_sizes"] = [e if e.get("size") and e.get("status") != "HOLD" else {"size": "", "status": "N/A", "basis": p["size_basis"]} for e in old]  # printed edge sizes kept
        if p.get("status") == "HOLD" and re.search(r"line number|size|bypass", str(p.get("hold_reason") or ""), re.I):
            p["status"], p["hold_reason"] = "OK", ""
        bypass_cleared_lids.add(p.get("line_id", ""))
        cleared_det += 1
    if bypass_cleared_lids:
        conn["holds"] = [h for h in conn.get("holds", []) if not any(h.get("id") == f"H-{lid}" or h.get("ref") == lid for lid in bypass_cleared_lids)]

    apply_deduction_rules(run, cleaned, conn)  # R34-R36 before Jev: deterministic values first

    api_key = _load_typesafe_key()
    if not api_key:
        print(f"Step 6g HOLD triage: deterministic_cleared={cleared_det}, Jev skipped (TYPESAFE_API_KEY not set)", flush=True)
        return

    item_by_id = {it["id"]: it for it in cleaned}
    candidates = []
    for it in cleaned:
        if it.get("status") != "HOLD":
            continue
        tag = str(it.get("tag") or "").strip().upper()
        cat = str(it.get("category") or "")
        hr = str(it.get("hold_reason") or "").lower()
        if cat == "instrument" and any(tok in ALARM_NOTE_TAGS for tok in re.split(r"[\s/\-,]+", tag)):
            candidates.append(("alarm", it))
        elif cat == "offpage" and (any(tok in UTILITY_CODES for tok in re.split(r"[\s/\-,]+", tag)) or "destination" in hr or "square" in hr or "legend" in hr):
            candidates.append(("utility", it))
        elif cat == "valve" and ("PSV" in tag or "relief" in str(it.get("type") or "").lower()) and "floating" not in hr:
            candidates.append(("psv", it))

    # Tapped valve stubs: short pipe runs connected only to a valve (+ tee/open end), no equipment/offpage
    for p in conn.get("pipes", []):
        if p.get("status") != "HOLD" and str(p.get("flow_status") or "").upper() != "HOLD":
            continue
        nodes = [n for n in (p.get("nodes") or []) if not str(n).startswith("OPEN@")]
        cats = [item_by_id.get(n, {}).get("category", "tee" if str(n).startswith("T") else "") for n in nodes]
        valves = [item_by_id[n] for n in nodes if item_by_id.get(n, {}).get("category") == "valve"]
        through = p.get("bypass") or (len(cats) >= 2 and cats[0] == "tee" and cats[-1] == "tee")  # tee-valve-tee is a bypass, not a stub: no open end
        if len(valves) >= 1 and len(nodes) <= 3 and all(c in ("valve", "tee", "") for c in cats) and not through:
            candidates.append(("tapped_valve", (p, valves[0])))

    if not candidates:
        print(f"Step 6g HOLD triage: deterministic_cleared={cleared_det}, Jev checked=0", flush=True)
        return

    def triage_one(pair: tuple[str, object]) -> dict:
        kind, obj = pair
        if kind == "tapped_valve":
            p, v = obj
            lid = p.get("line_id", "")
            vsz = (v.get("attributes") or {}).get("size_as_drawn") or (v.get("attributes") or {}).get("size") or ""
            try:
                res = _call_jev(api_key, f"Short pipe stub {lid}: nodes={p.get('nodes')}, connected_valve={v['id']} (type='{v.get('type','')}', size='{vsz}'), no equipment or off-page endpoint.", {
                    "is_tapped_valve_stub": {"type": "noul", "instructions": "Is this short pipe stub (connecting only a tee/header to a single valve with an open/capped end) a tapped valve stub (drain/vent/sample tap) that needs no flow direction and takes the connected valve's size?"}
                })
                score = float((res.get("answers", {}).get("is_tapped_valve_stub") or {}).get("noul") or 0.0)
                if score >= 0.60:
                    p["flow"] = "N/A (tapped valve)"
                    p["flow_status"] = "N/A"  # no process flow (as R39 dead ends); never shown as a drawn direction
                    p["direction_basis"] = f"jev_tapped_valve_stub (noul={score:.2f})"
                    if vsz and not p.get("size"):
                        p["size"], p["size_status"], p["size_basis"] = vsz, "INFERRED", f"jev tapped valve stub: valve {v['id']} size"
                        p["edge_sizes"] = [{"size": vsz, "status": "INFERRED", "basis": p["size_basis"]} for _ in range(max(0, len(p.get("nodes") or []) - 1))]
                    p["status"] = "OK"
                    p["hold_reason"] = ""
                    return {"id": lid, "kind": kind, "action": "cleared", "score": score, "size": p.get("size", "")}
                return {"id": lid, "kind": kind, "action": "kept", "score": score}
            except Exception as e:
                return {"id": lid, "kind": kind, "action": "error", "error": str(e)[:200]}
        it = obj
        tag = str(it.get("tag") or "").strip()
        ctx_lines = ", ".join(sorted(set(line_by_node.get(it["id"], []))))
        try:
            if kind == "alarm":
                res = _call_jev(api_key, f"Unconnected floating text {it['id']}: tag='{tag}', category='instrument', hold='{it.get('hold_reason','')}', not inside a process pipe.", {
                    "is_alarm_or_note": {"type": "noul", "instructions": "Is this floating text (PAH, PAL, TAH, TAL, LAH, LAL, CRIT, FF, GWR, COR, PWHT) an alarm or note annotation rather than a standalone physical instrument?"}
                })
                score = float((res.get("answers", {}).get("is_alarm_or_note") or {}).get("noul") or 0.0)
                if score >= 0.65:
                    it["category"] = "note"
                    it["status"] = "OK"
                    it["hold_reason"] = ""
                    it.setdefault("attributes", {})["jev_note"] = f"reclassified alarm/note (noul={score:.2f})"
                    return {"id": it["id"], "kind": kind, "action": "cleared", "score": score}
                return {"id": it["id"], "kind": kind, "action": "kept", "score": score}
            if kind == "utility":
                res = _call_jev(api_key, f"Off-page destination box {it['id']}: tag='{tag}', connected_lines='{ctx_lines}', hold='{it.get('hold_reason','')}'", {
                    "utility_service": {
                        "type": "choice",
                        "criteria": {"Flare": "Flare (F or -F- line)", "Cooling_Water": "Cooling Water (CW/CWS/CWR)", "Steam": "Steam (HPS/MPS/LPS)", "Condensate": "Condensate (CD)", "Drain": "Drain (PWD/WW/FD)", "Utility_Gas": "Nitrogen/Air (N2/IA/PA)", "Process": "Process off-page connector", "Other": "Other"},
                        "instructions": "Infer the utility or process service for this square/rectangular off-page destination box from its tag and connected line service code."
                    }
                })
                ans = res.get("answers", {}).get("utility_service") or {}
                conf = float(ans.get("confidence") or 0.0)
                ch = ans.get("choice") or "Other"
                if ch != "Other" and conf >= 0.65:
                    it["status"] = "OK"
                    it["hold_reason"] = ""
                    it.setdefault("attributes", {})["utility_service"] = ch
                    return {"id": it["id"], "kind": kind, "action": "cleared", "choice": ch, "confidence": conf}
                return {"id": it["id"], "kind": kind, "action": "kept", "choice": ch, "confidence": conf}
            res = _call_jev(api_key, f"Valve {it['id']} tag='{tag}' type='{it.get('type','')}' connected_lines='{ctx_lines}' hold='{it.get('hold_reason','')}'", {
                "is_psv": {"type": "noul", "instructions": "Is this PSV / pressure relief valve confirmed by its tag and relief symbol?"}
            })
            score = float((res.get("answers", {}).get("is_psv") or {}).get("noul") or 0.0)
            if score >= 0.75:
                it["type"] = "safety relief valve"
                it["status"] = "OK"
                it["hold_reason"] = ""
                return {"id": it["id"], "kind": kind, "action": "cleared", "score": score}
            return {"id": it["id"], "kind": kind, "action": "kept", "score": score}
        except Exception as e:
            return {"id": it["id"], "kind": kind, "action": "error", "error": str(e)[:200]}

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        results = list(ex.map(triage_one, candidates))
    cleared_lids = {r["id"] for r in results if r["kind"] == "tapped_valve" and r["action"] == "cleared"}
    if cleared_lids:
        conn["holds"] = [h for h in conn.get("holds", []) if not any(h.get("id") == f"H-{lid}" or h.get("ref") == lid for lid in cleared_lids)]
    cleared = sum(1 for r in results if r["action"] == "cleared")
    (run / "audit").mkdir(parents=True, exist_ok=True)
    (run / "audit/jev_hold_resolution.json").write_text(json.dumps({"deterministic_cleared": cleared_det, "jev_checked": len(results), "jev_cleared": cleared, "results": results}, indent=2) + "\n")
    print(f"Step 6g HOLD triage: deterministic_cleared={cleared_det}, Jev checked={len(results)} cleared={cleared} kept={len(results)-cleared}", flush=True)


def draw_body(dr, it: dict, box, col, width: int) -> None:
    """An item's drawn outline polygon (a drum with its boot) when it has one, else its box. box maps a sheet box to the
    canvas ([x0, y0, x1, y1] -> same); the polygon goes through the same mapping point by point."""
    poly = it.get("outline_px") or []
    if len(poly) > 4:
        pts = [tuple(box([q[0], q[1], q[0], q[1]])[:2]) for q in poly]
        dr.line(pts + pts[:1], fill=col, width=width)
    else:
        dr.rectangle(box(it["bbox_px"]), outline=col, width=width)


def item_px(it: dict) -> list[float]:
    b = it["bbox_px"]
    return [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2]


def outline_dist(q, it: dict) -> float:
    """Distance from point q to an item's drawn outline polygon (0 inside); its bbox when no outline."""
    b = it.get("bbox_px") or [0, 0, 0, 0]
    poly = it.get("outline_px") or [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]]]
    inside = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > q[1]) != (y2 > q[1]) and q[0] < x1 + (q[1] - y1) * (x2 - x1) / ((y2 - y1) or 1e-9):
            inside = not inside
    if inside:
        return 0.0
    def seg(a, c):
        dx, dy = c[0] - a[0], c[1] - a[1]
        t = max(0.0, min(1.0, ((q[0] - a[0]) * dx + (q[1] - a[1]) * dy) / ((dx * dx + dy * dy) or 1e-9)))
        return math.hypot(q[0] - a[0] - t * dx, q[1] - a[1] - t * dy)
    return min(seg(a, c) for a, c in zip(poly, poly[1:] + poly[:1]))


def is_valve_body(cat: str, typ: str) -> bool:
    """A drawn valve, not a position label read as one (the reader often returns an LO / LC valve with 'LO' as tag)."""
    return cat == "valve" and "valve" in typ and "label" not in typ


def clean_items_and_bind_nozzles(run: Path, scripts: Path) -> None:
    bundle = scripts.parent
    items = json.loads((run / "symbols/items.json").read_text())
    conn = json.loads((run / "lines/connections.json").read_text())

    # 1. Clean items: move data-block text out of equipment/valve/instrument into note,
    #    separate standalone lock-state labels (LO/LC/NC/NO/FC/FO) to merge onto nearest valve,
    #    normalize reducer/spec_break -> special, deduplicate real equipment by canonical tag.
    cleaned = []
    equip_by_tag: dict[str, dict] = {}
    id_remap: dict[str, str] = {}
    nozzle_nodes: dict[str, dict] = {}
    lock_label_nodes: list[dict] = []

    for it in items:
        it = dict(it)
        tag_raw = clean_tag(it.get("tag") or "")
        it["tag"] = tag_raw
        tag_up = tag_raw.upper()
        cat = it.get("category", "other")
        typ = (it.get("type") or "").lower()

        if any(w in tag_up for w in DATA_BLOCK_WORDS) or (len(tag_raw) > 28 and cat in ("equipment", "valve", "instrument")):
            it["category"] = "note"
            cleaned.append(it)
            continue

        if typ == "nozzle":
            nozzle_nodes[it["id"]] = it
            continue

        if cat in ("reducer", "spec_break"):
            it["category"] = "special"
            it["type"] = "reducer" if cat == "reducer" else "spec break"
            cat = "special"

        # Strip connection-size callouts (e.g. '3/4"P', '2"', '3"X2"') from component tags (fixes duplicate IDs in build_kg.py)
        if cat in ("valve", "special") and SIZE_CALLOUT_RE.match(tag_raw):
            it.setdefault("attributes", {})["size_callout"] = tag_raw
            it["attributes"].setdefault("size_as_drawn", tag_raw)  # read by printed_size / R32 / R34
            it["tag"] = ""
            tag_raw, tag_up = "", ""

        if tag_up in LOCK_POS_STATES or tag_up in FAIL_POS_STATES:
            if is_valve_body(cat, typ):  # a valve body read with its LO / LC as tag: keep the valve
                it.setdefault("attributes", {})["position_text" if tag_up in LOCK_POS_STATES else "fail_position"] = tag_up
                it["tag"], tag_raw, tag_up = "", "", ""
            else:  # a bare position label: merged onto the nearest valve in 1b
                lock_label_nodes.append(it)
                continue

        if cat == "valve" or PSV_TAG_RE.match(tag_up) or CV_TAG_RE.match(tag_up):
            it["category"] = "valve"
            cat = "valve"
            if PSV_TAG_RE.match(tag_up) or "safety" in typ or "relief" in typ:
                it["type"] = "safety relief valve"
            elif CV_TAG_RE.match(tag_up) or "control" in typ:
                it["type"] = "control valve"
            elif "check" in typ:
                it["type"] = "check valve"
            elif typ in ("", "valve", "valve position label", "valve_position_label", "valve uncertain", "valve_uncertain"):
                it["type"] = "gate valve"

        if cat == "equipment":
            m = EQUIP_TAG_RE.search(tag_up)
            if not m:
                it["category"] = "note"
                cleaned.append(it)
                continue
            etag = m.group(1)
            it["tag"] = etag
            if etag in equip_by_tag:
                parent = equip_by_tag[etag]
                if (it.get("attributes") or {}).get("full_body") and not (parent.get("attributes") or {}).get("full_body"):
                    parent["bbox_px"] = it["bbox_px"]
                    parent["outline_px"] = it["outline_px"]
                    parent["attributes"] = dict(it.get("attributes") or {})
                    parent["type"] = it.get("type") or parent["type"]
                id_remap[it["id"]] = parent["id"]
                continue
            equip_by_tag[etag] = it
            cleaned.append(it)
            continue

        # Instruments: drop blank or bare numeric-only fragments (e.g. '1801') into note
        if cat == "instrument" and (not tag_raw or not re.search(r"[A-Za-z]", tag_raw)):
            it["category"] = "note"
            cleaned.append(it)
            continue

        cleaned.append(it)

    # 1b. Merge standalone lock/fail labels onto nearest real valve within 90px
    real_valves = [it for it in cleaned if it["category"] == "valve"]
    for lbl in lock_label_nodes:
        ltag = lbl["tag"].upper()
        lx = (lbl["bbox_px"][0] + lbl["bbox_px"][2]) * 0.5
        ly = (lbl["bbox_px"][1] + lbl["bbox_px"][3]) * 0.5
        if real_valves:
            near = min(real_valves, key=lambda v: math.hypot(lx - (v["bbox_px"][0] + v["bbox_px"][2]) * 0.5, ly - (v["bbox_px"][1] + v["bbox_px"][3]) * 0.5))
            dist = math.hypot(lx - (near["bbox_px"][0] + near["bbox_px"][2]) * 0.5, ly - (near["bbox_px"][1] + near["bbox_px"][3]) * 0.5)
            if dist <= 90.0:
                if ltag in LOCK_POS_STATES:
                    near.setdefault("attributes", {})["position_text"] = ltag
                else:
                    near.setdefault("attributes", {})["fail_position"] = ltag
                id_remap[lbl["id"]] = near["id"]
                continue
        lbl["category"] = "note"
        cleaned.append(lbl)

    # 1c. R29: a mathematical sign next to an instrument tag defines that instrument's function
    insts = [it for it in cleaned if it["category"] == "instrument" and it.get("bbox_px")]
    for sg in [it for it in cleaned if is_function_sign(it) and it.get("bbox_px")]:
        near = [i for i in insts if _gap(sg["bbox_px"], i["bbox_px"]) <= 20]
        if len(near) != 1:
            continue
        sign = str((sg.get("attributes") or {}).get("text") or sg.get("tag") or "").strip() or sg.get("type", "")
        a = near[0].setdefault("attributes", {})
        a["computing_function"], a["computing_function_basis"] = sign, f"R29: sign {sg['id']} drawn next to the tag"
        id_remap[sg["id"]] = near[0]["id"]
        cleaned.remove(sg)

    # 1d. CV / PSV / FE tag bubbles fold into their inline body (one item per device, tag on the body)
    job = json.loads((run / "job.json").read_text()) if (run / "job.json").is_file() else {}
    id_remap.update(fold_tag_bubbles(cleaned, int(job.get("dpi") or 600)))

    # 2. Bind every nozzle to its parent equipment node
    next_id = len(cleaned) + 100
    nozzle_port_name: dict[str, str] = {}
    for nid, nz in nozzle_nodes.items():
        attrs = nz.get("attributes") or {}
        etag = (attrs.get("equipment_tag") or "").strip().upper()
        ntag = (attrs.get("nozzle_tag") or nz.get("tag") or "N").strip()
        m = EQUIP_TAG_RE.search(etag)
        if not m and not etag and equip_by_tag:  # no parent tag read: the equipment whose outline is nearest the nozzle
            etag = min(equip_by_tag, key=lambda t: outline_dist(item_px(nz), equip_by_tag[t]))
        etag = m.group(1) if m else (etag or "EQUIP-1")
        if etag not in equip_by_tag:
            b = nz["bbox_px"]
            eq = {
                "id": f"s01-I{next_id:03d}", "sheet": "01", "category": "equipment",
                "tag": etag, "type": "vessel", "attributes": {}, "bbox_px": b,
                "outline_px": [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]]],
                "ports": [], "status": "OK", "hold_reason": "", "type_basis": "nozzle_parent",
                "confidence": "high", "source_tile": "01_150dpi_preview.png",
            }
            next_id += 1
            equip_by_tag[etag] = eq
            cleaned.append(eq)
        parent = equip_by_tag[etag]
        px = (nz.get("ports") or [{"px": [(nz["bbox_px"][0] + nz["bbox_px"][2]) // 2, (nz["bbox_px"][1] + nz["bbox_px"][3]) // 2]}])[0]["px"]
        if not any(q["port"] == ntag for q in parent.setdefault("ports", [])):  # the trace and the reader both list most nozzles: one port per name
            parent["ports"].append({"port": ntag, "px": px})
        id_remap[nid] = parent["id"]
        nozzle_port_name[nid] = f"{etag}@{ntag}"

    # 3. Remap pipe nodes; reclassify LG/LT/instrument-only runs as non-pipe impulse_tube (excluded from process line list,
    #    kept in connectivity graph as sense/non-pipe tube and drawn dashed in overlays); keep bypass lines in pipes!
    item_by_id = {it["id"]: it for it in cleaned}
    kept_pipes = []
    signals = list(conn.get("signals", []))
    for sg in signals:
        sg["from_item"] = id_remap.get(sg["from_item"], sg["from_item"])
        sg["to_item"] = id_remap.get(sg["to_item"], sg["to_item"])
    signals = [s for s in signals if s["from_item"] != s["to_item"]]

    sig_pairs = {(s["from_item"], s["to_item"]) for s in signals} | {(s["to_item"], s["from_item"]) for s in signals}
    tube_idx = len(signals) + 1

    for p in conn.get("pipes", []):
        new_nodes = []
        ports = dict(p.get("ports") or {})
        for nid in p.get("nodes", []):
            mapped = id_remap.get(nid, nid)
            if nid in nozzle_port_name:
                ports[mapped] = nozzle_port_name[nid]
            if not new_nodes or new_nodes[-1] != mapped:
                new_nodes.append(mapped)
        if len(new_nodes) < 2 and len(p.get("path_px", [])) >= 2:
            lid = p["line_id"]
            oe_id = f"OE-{lid}-END"
            conn.setdefault("open_ends", []).append({"id": oe_id, "px": p["path_px"][-1], "description": "pipe end", "status": "HOLD", "hold_reason": "endpoint pending review"})
            new_nodes.append(oe_id)

        # R0: Check if this run terminates at an LG / LT / instrument node (and has no process line number)
        end_items = [item_by_id.get(new_nodes[0]), item_by_id.get(new_nodes[-1])]
        touches_inst = any(ei and is_instrument_node(ei) for ei in end_items)
        has_process_lno = bool((p.get("line_no") or "").strip())
        if touches_inst and not has_process_lno:
            src_id, dst_id = new_nodes[0], new_nodes[-1]
            if src_id != dst_id and (src_id, dst_id) not in sig_pairs:
                signals.append({
                    "id": f"s01-TUBE{tube_idx:02d}",
                    "signal_type": "impulse_tube",
                    "meaning": "non-pipe instrument tube (R0)",
                    "from_item": src_id,
                    "to_item": dst_id,
                    "path_px": p.get("path_px", []),
                    "status": "OK",
                    "hold_reason": "",
                })
                sig_pairs.add((src_id, dst_id))
                tube_idx += 1
            continue

        p["nodes"] = new_nodes
        p["ports"] = ports
        sz = p.get("size") or ""
        p["edge_sizes"] = edge_sizes_for(p, sz, max(0, len(new_nodes) - 1))
        kept_pipes.append(p)

    # Anchor pipe endpoints cleanly onto off-page connector bbox edges (wide 200px boxes miss center-distance checks!)
    opc_boxes = [(it["id"], it["bbox_px"]) for it in cleaned if it.get("category") == "offpage" and it.get("bbox_px") and len(it["bbox_px"]) == 4]
    def _bbox_dist(pt, b):
        dx = max(b[0] - pt[0], 0, pt[0] - b[2])
        dy = max(b[1] - pt[1], 0, pt[1] - b[3])
        return math.hypot(dx, dy)
    for p in kept_pipes:
        pts = p.get("path_px", [])
        nodes = list(p.get("nodes", []))
        if len(pts) < 2 or not nodes or not opc_boxes:
            continue
        for end_idx in (0, -1):
            ep = pts[end_idx]
            best_d, best_oid = min((_bbox_dist(ep, b), oid) for oid, b in opc_boxes)
            if best_d <= 45.0 and best_oid not in nodes:
                if str(nodes[end_idx]).startswith("OE-"):
                    nodes[end_idx] = best_oid
                elif end_idx == 0:
                    nodes.insert(0, best_oid)
                else:
                    nodes.append(best_oid)
        p["nodes"] = nodes
        sz = p.get("size") or ""
        p["edge_sizes"] = edge_sizes_for(p, sz, max(0, len(nodes) - 1))

    # Step 6d & 6e: Deterministic 600 DPI line-number assignment & R19/R21/arrow flow propagation
    apply_reread_inputs(run, cleaned)  # tier 2: label leader ends, valve sizes
    assigned_ln, propagated_flow = assign_line_numbers_and_flow(cleaned, kept_pipes, conn, run)
    print(f"Step 6d/6e deterministic pass: assigned_line_numbers={assigned_ln}, propagated_flow={propagated_flow}")

    # Step 6f / Rule R24: Eliminate all overlapping pipe sections, merge degree-2 continuations, and run hard Overlap QA Gate
    kept_pipes, overlap_qa = resolve_pipe_overlaps_and_qa(run, cleaned, kept_pipes, conn)

    # R34 reducer chains: printed reducer callouts + valve sizes size each run between reducers
    chain_log = reducer_chain_sizes(cleaned, kept_pipes, {t["tee_id"]: t.get("px") for t in conn.get("tees", [])})
    (run / "audit").mkdir(parents=True, exist_ok=True)
    (run / "audit/reducer_chains.json").write_text(json.dumps(chain_log, indent=2) + "\n")
    print(f"R34 reducer chains: {len(chain_log)} lines sized (audit/reducer_chains.json)")

    # R28 breaks inline, R31 spectacle blind position, R30 line-jump tunnels
    rule_log = apply_line_symbol_rules(run, cleaned, kept_pipes, conn, signals)
    (run / "audit").mkdir(parents=True, exist_ok=True)
    (run / "audit/line_symbol_rules.json").write_text(json.dumps(rule_log, indent=2, ensure_ascii=False) + "\n")
    print(f"R28-R33 line symbol rules: {len(rule_log)} actions (audit/line_symbol_rules.json)")

    # Never invent instrument links by proximity (all instrument tubes & signals must come from actual traced lines!)
    # Rule R23 QA Gate: flag any remaining floating valve, field measurement instrument, or off-page connector as HOLD
    pipe_linked = {nid for p in kept_pipes for nid in p.get("nodes", [])}
    sig_nbrs: dict[str, set[str]] = {}
    for s in signals:
        u, v = s.get("from_item", ""), s.get("to_item", "")
        if u and v:
            sig_nbrs.setdefault(u, set()).add(v)
            sig_nbrs.setdefault(v, set()).add(u)
    r23_holds = 0
    for it in cleaned:
        iid = it["id"]
        cat = it.get("category", "")
        if cat == "valve" and iid not in pipe_linked and iid not in sig_nbrs:
            it["status"] = "HOLD"
            it["hold_reason"] = it.get("hold_reason") or "R23: floating valve must connect to pipe or equipment"
            r23_holds += 1
        elif cat == "offpage" and iid not in pipe_linked and iid not in sig_nbrs:
            it["status"] = "HOLD"
            it["hold_reason"] = it.get("hold_reason") or "R23: floating off-page connector must connect to a pipe or signal line"
            r23_holds += 1
        elif cat == "instrument" and iid not in pipe_linked and iid not in sig_nbrs:
            it["status"] = "HOLD"
            it["hold_reason"] = it.get("hold_reason") or "R23: floating measurement instrument must connect to pipe or equipment"
            r23_holds += 1
    # Guarantee unique sequential IDs & valid node references on pipes and signals before merge_pipes.py
    valid_node_ids = (
        {it["id"] for it in cleaned}
        | {t["tee_id"] for t in conn.get("tees", [])}
        | {oe["id"] for oe in conn.get("open_ends", [])}
    )
    final_pipes = []
    for p in kept_pipes:
        p["nodes"] = [nid for nid in p.get("nodes", []) if nid in valid_node_ids]
        if len(p["nodes"]) >= 2:
            sz = p.get("size") or ""
            p["edge_sizes"] = edge_sizes_for(p, sz, len(p["nodes"]) - 1)
            final_pipes.append(p)
    kept_pipes = final_pipes
    from run_pipeline import renumber_pipes
    renumber_pipes(conn, kept_pipes)  # tees, off-page rows and H-<line_id> holds follow the new ids
    signals = [s for s in signals if s.get("from_item") in valid_node_ids and s.get("to_item") in valid_node_ids and s.get("from_item") != s.get("to_item")]
    for idx_s, s in enumerate(signals, start=1):
        s["id"] = f"s01-SIG{idx_s:03d}"
    conn["pipes"] = kept_pipes
    conn["signals"] = signals

    # Save cleaned items & connections & process line list (bypass lines retained, non-pipe tubes excluded)
    # 3b. Step 6g: Jev zero-LLM-API-call HOLD triage (when TYPESAFE_API_KEY is available)
    resolve_holds_with_jev(run, cleaned, conn)
    for msg in check_pump_discharge(cleaned, conn["pipes"]):
        print("HOLD", msg)
    ink_log = ink_gate(run, cleaned, conn)
    (run / "audit/ink_gate.json").write_text(json.dumps(ink_log, indent=2) + "\n")
    n_snap = sum(1 for m in ink_log if m.startswith("bbox:"))
    print(f"Ink gate: {len(ink_log) - n_snap} holds, {n_snap} symbol boxes snapped to drawn ink (audit/ink_gate.json)")

    (run / "symbols/items.json").write_text(json.dumps(cleaned, indent=2) + "\n")
    with (run / "symbols/items.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "sheet", "category", "tag", "type", "status"])
        for it in cleaned:
            w.writerow([it["id"], it["sheet"], it["category"], it["tag"], it["type"], it["status"]])
    r28_log = apply_break_classes(cleaned, conn)  # last: earlier passes rebuild edge_sizes
    r28_log += apply_segment_line_numbers(conn, {it["id"] for it in cleaned if it.get("category") == "equipment"})
    (run / "audit").mkdir(parents=True, exist_ok=True)
    (run / "audit/break_classes.json").write_text(json.dumps(r28_log, indent=2, ensure_ascii=False) + "\n")
    (run / "lines/connections.json").write_text(json.dumps(conn, indent=2) + "\n")
    with (run / "lines/lines.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["line_id", "line_no", "size", "flow_status", "status"])
        for p in kept_pipes:
            w.writerow([p["line_id"], p["line_no"], p["size"], p["flow_status"], p["status"]])

    # 4. Re-run merge_pipes, normalize model.json, freeze, build_pipes, connectivity.py, kg_export.py, build_kg.py
    subprocess.check_call(["python3", str(scripts / "merge_pipes.py")], cwd=run)
    m = json.loads((run / "model/model.json").read_text())
    for o in m.get("off_page_connectors", []):
        if "id" not in o and "item_id" in o:
            o["id"] = o["item_id"]
        d = str(o.get("direction") or "").lower()
        if d in ("from", "incoming"):
            o["direction"] = "in"
        elif d in ("to", "outgoing"):
            o["direction"] = "out"
    (run / "model/model.json").write_text(json.dumps(m, indent=2) + "\n")

    freeze_paths = ["model/model.json", "symbols/items.json", "lines/connections.json", "lines/lines.csv", __import__("run_pipeline").dexpi_rel(run)]
    md5s = {rel: hashlib.md5((run / rel).read_bytes()).hexdigest() for rel in freeze_paths if (run / rel).is_file()}
    verdict = "FAIL (DEXPI export failed: dexpi/export_failed.md)" if (run / "dexpi/export_failed.md").is_file() else "PASS WITH HOLDS"
    (run / "model/freeze.json").write_text(json.dumps({"job": run.name, "verdict": verdict, "md5": md5s}, indent=2) + "\n")

    subprocess.run(["python3", str(scripts / "build_pipes.py")], cwd=run, check=False)
    deliver = run / "deliver"
    src_cm = deliver / f"{run.name}_connectivity_model.json"
    if src_cm.is_file():
        shutil.copy2(src_cm, deliver / "connectivity_model.json")
        src_cm.unlink()

    subprocess.run(["python3", str(scripts / "connectivity.py"), str(run), "--out", str(deliver / "connectivity_viewer.html")], check=False)
    subprocess.run(["python3", str(scripts / "kg_export.py"), str(run)], check=False)
    pidkg_py = Path.home() / ".venvs/pidkg/bin/python"
    if not pidkg_py.is_file():
        pidkg_py = Path(sys.executable)   # no venv: try this Python; build_kg fails soft without its deps
    subprocess.run([str(pidkg_py), str(scripts / "vendor/pid-to-kg/scripts/build_kg.py"), str(run), "--out", str(run / "kg"), "--plant-name", run.name], check=False)

    # 5. Render official KnowledgeGraph HTML from assets/knowledge-graph-template.html + copy kg/graph.json
    job = json.loads((run / "job.json").read_text()) if (run / "job.json").is_file() else {}
    kg_html = build_kg_viewer_html(run, bundle, m, job)
    (deliver / "knowledge_graph_viewer.html").write_text(kg_html, encoding="utf-8")
    if (run / "kg/graph.json").is_file():
        shutil.copy2(run / "kg/graph.json", deliver / "knowledge_graph.json")
    else:
        (deliver / "knowledge_graph.json").write_text(json.dumps({"nodes": m.get("nodes", []), "edges": m.get("edges", []), "lines": m.get("lines", [])}, indent=2) + "\n")

    # 6. Always save audit/ per-tile & merged overlays (lines + dashed non-pipe tubes, symbols, equipment, full)
    audit_files = render_audit_overlays(run, cleaned, conn)

    # 7. Finalize deliver/manifest.json AFTER all deliver files (including overlay_s01_preview.png) are written
    dfiles = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(deliver.iterdir()) if p.is_file() and p.name != "manifest.json"}
    (deliver / "manifest.json").write_text(json.dumps({"files": dfiles}, indent=2) + "\n")
    tube_count = sum(1 for s in signals if "impulse" in (s.get("signal_type") or "").lower())
    print(f"Cleaned & rebuilt {run.name}: equipment={len(equip_by_tag)} ({list(equip_by_tag.keys())}), pipes={len(kept_pipes)}, non_pipe_tubes={tube_count}, audit_overlays={len(audit_files)}, deliver_files={len(dfiles)}")


if __name__ == "__main__":
    import sys
    run_dir = Path(sys.argv[1]).resolve()
    scripts_dir = Path(__file__).resolve().parent
    clean_items_and_bind_nozzles(run_dir, scripts_dir)
