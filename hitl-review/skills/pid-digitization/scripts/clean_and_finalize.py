#!/usr/bin/env python3
"""Post-process canonical items & connections: clean equipment/valve/instrument lists, merge lock labels,
reclassify LG/LT & instrument connections as non-pipe impulse tubes (kept in connectivity graph, dashed in overlays,
excluded from process line list), retain bypass lines in line list, bind all nozzles to parent equipment,
render mandatory audit/ per-tile & merged overlays, run merge/build/connectivity/KG, and render
KnowledgeGraph HTML using assets/knowledge-graph-template.html."""
from __future__ import annotations

import collections
import concurrent.futures
import csv
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path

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
CV_TAG_RE = re.compile(r"^(?:PV|FV|LV|TV|XV|PCV|FCV|LCV|TCV|SDV|BDV|MOV|HV)[-\s]?\d", re.I)
SIZE_CALLOUT_RE = re.compile(r'^(?:\d+(?:\s*\d+/\d+|/\d+)?|[¼½¾])\s*["\'”]\s*(?:[Xx×]\s*(?:\d+(?:/\d+)?|[¼½¾])\s*["\'”]?|[A-Z]{0,2})$')
LINE_NUM_RE = re.compile(
    r'(?P<size>\d+(?:\s*\d+/\d+|/\d+|[½¼¾])?)["\'”]\s*[-–]\s*'
    r'(?P<service>[A-Z]{1,4})\s*[-–]\s*(?P<unit>\d{2,4})\s*[-–]\s*(?P<seq>\d{4,6}[A-Z]?)'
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


def clean_tag(tag: str) -> str:
    t = re.sub(r"\s*\n\s*", "-", (tag or "").strip())
    t = re.sub(r"-{2,}", "-", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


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
            mid = pts[len(pts) // 2]
            if tw == 0 or (0 <= mid[0] <= tw and 0 <= mid[1] <= th):
                dr.text((mid[0] + 4, mid[1] - 12), lno or p.get("line_id", ""), fill=col)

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
                dr.rectangle(lb, outline=col, width=2 if it.get("category") == "equipment" else 1)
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
        dr_eq.rectangle(b, outline=(29, 78, 216), width=2)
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
        dr_full.rectangle(b, outline=col, width=2 if it.get("category") == "equipment" else 1)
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
    kg_edges = kg.get("edges", [])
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
            p1["edge_sizes"] = [{"size": sz, "status": "OK" if sz else "HOLD", "basis": "parsed_from_line_no" if sz else "size pending review"} for _ in range(max(0, len(p1["nodes"]) - 1))]
            if p1.get("flow_status") == "HOLD" and p2.get("flow_status") != "HOLD":
                p1["flow_status"] = p2["flow_status"]
                p1["flow"] = p2.get("flow", "forward")
                p1["direction_basis"] = p2.get("direction_basis", "")

            # Remove fake tee from crossing pipe & tees list
            p_cross["nodes"] = [x for x in p_cross["nodes"] if x != tid]
            csz = p_cross.get("size") or ""
            p_cross["edge_sizes"] = [{"size": csz, "status": "OK" if csz else "HOLD", "basis": "parsed_from_line_no" if csz else "size pending review"} for _ in range(max(0, len(p_cross["nodes"]) - 1))]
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
        target_p["edge_sizes"] = [{"size": sz, "status": "OK" if sz else "HOLD", "basis": "parsed_from_line_no" if sz else "size pending review"} for _ in range(max(0, len(new_nodes) - 1))]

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

        # Case 1: Redundant duplicate (no significant non-overlapping span remains)
        if rem_len < 30.0 or (ov_len_total > 0 and rem_len < 0.15 * tot_len and rem_len < 80.0):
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
            p["edge_sizes"] = [{"size": sz, "status": "OK" if sz else "HOLD", "basis": "parsed_from_line_no" if sz else "size pending review"} for _ in range(max(0, len(dedup_n) - 1))]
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
            p1["edge_sizes"] = [{"size": sz, "status": "OK" if sz else "HOLD", "basis": "parsed_from_line_no" if sz else "size pending review"} for _ in range(max(0, len(merged_nodes) - 1))]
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


def assign_line_numbers_and_flow(cleaned: list[dict], kept_pipes: list[dict], conn: dict) -> tuple[int, int]:
    """Step 6d (600 DPI line-label assignment + unnumbered stub handling) & Step 6e (R19/R21/flow-arrow propagation)."""
    # --- Step 6d: Match 600 DPI printed line-number labels from items.json onto pipes ---
    label_candidates = []
    for it in cleaned:
        tag = (it.get("tag") or "").strip()
        m = LINE_NUM_RE.search(tag)
        if not m:
            continue
        b = it.get("bbox_px")
        if not b or len(b) != 4:
            continue
        bw, bh = b[2] - b[0], b[3] - b[1]
        ori = "h" if bw >= bh else "v"
        label_candidates.append({
            "id": it["id"], "line_no": m.group(0).strip(), "match": m,
            "cx": (b[0] + b[2]) * 0.5, "cy": (b[1] + b[3]) * 0.5, "ori": ori,
        })

    assigned_ln = 0
    for lbl in label_candidates:
        scored = []
        for p in kept_pipes:
            pts = p.get("path_px", [])
            if len(pts) < 2:
                continue
            best_d_same, best_d_any = 1e9, 1e9
            for a, bpt in zip(pts, pts[1:]):
                d, sori = _pt_seg_dist_and_ori(lbl["cx"], lbl["cy"], a, bpt)
                if d < best_d_any:
                    best_d_any = d
                if sori == lbl["ori"] and d < best_d_same:
                    best_d_same = d
            eff_d = best_d_same if best_d_same <= 180.0 else (best_d_any + 40.0)
            scored.append((eff_d, best_d_any, p))
        scored.sort(key=lambda x: x[0])
        if not scored or scored[0][1] > 210.0:
            continue
        winner = scored[0][2]
        # Skip if already assigned a different valid line number (avoid overwriting confirmed Pass 3 label)
        if winner.get("line_no") and winner.get("line_no_status") == "OK":
            continue
        m = lbl["match"]
        winner["line_no"] = lbl["line_no"]
        winner["line_no_status"] = "OK"
        winner["line_no_basis"] = f"matched_600dpi_line_label:{lbl['id']}"
        winner["size"] = m.group("size") or winner.get("size") or ""
        winner["fluid"] = m.group("service") or ""
        winner["service_code"] = m.group("service") or ""
        winner["spec"] = m.group("spec") or ""
        winner["insulation"] = m.group("ins") or ""
        winner["status"] = "OK"
        winner["hold_reason"] = ""
        sz = winner["size"]
        winner["edge_sizes"] = [
            {"size": sz, "status": "OK" if sz else "HOLD", "basis": "parsed_from_600dpi_line_no" if sz else "size pending review"}
            for _ in range(max(0, len(winner.get("nodes", [])) - 1))
        ]
        assigned_ln += 1

    # Classify genuinely short unnumbered drain/vent/blankoff stubs cleanly (matches Gold L20..L24)
    for p in kept_pipes:
        if p.get("line_no"):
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

    propagated_flow = 0
    for p in kept_pipes:
        pts = p.get("path_px", [])
        nodes = p.get("nodes", [])
        if not nodes:
            continue
        # 1) 600 DPI flow_arrow hit on pipe confirms DRAWN
        if p.get("flow_status") != "DRAWN" and len(pts) >= 2:
            for fa in flow_arrows:
                b = fa["bbox_px"]
                fx, fy = (b[0] + b[2]) * 0.5, (b[1] + b[3]) * 0.5
                dmin = min(_pt_seg_dist_and_ori(fx, fy, a, bpt)[0] for a, bpt in zip(pts, pts[1:]))
                if dmin <= 45.0:
                    p["flow_status"] = "DRAWN"
                    p["flow"] = "forward"
                    p["direction_basis"] = f"600dpi_flow_arrow:{fa['id']}"
                    propagated_flow += 1
                    break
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
                p["nodes"] = list(reversed(nodes))
                p["path_px"] = list(reversed(pts))
                p["flow_status"] = "INFERRED"
                p["flow"] = "forward"
                p["direction_basis"] = "R19 off-page connector direction (oriented)"
                propagated_flow += 1
        # 3) Rule R21: PSV inlet/discharge flow consistency
        if p.get("flow_status") == "HOLD" and any(n in psv_ids for n in nodes):
            p["flow_status"] = "INFERRED"
            p["flow"] = "forward"
            p["direction_basis"] = "R21 PSV inlet/discharge consistency"
            propagated_flow += 1

    return assigned_ln, propagated_flow


ALARM_NOTE_TAGS = {"PAH", "PAL", "TAH", "TAL", "LAH", "LAL", "FAH", "FAL", "CRIT", "FF", "GWR", "COR", "PWHT", "LO", "LC"}
UTILITY_CODES = {"F", "CW", "CWS", "CWR", "MPS", "HPS", "LPS", "CD", "PWD", "WW", "FD", "N2", "IA", "PA"}


def _load_typesafe_key() -> str:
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
            nodes = p.get("nodes") or []
            for nid in (nodes[:1] + nodes[-1:]):
                d = opc_dir.get(nid, "")
                if d in ("in", "out"):
                    p["flow_status"] = "INFERRED"
                    p["direction_basis"] = f"offpage_{d}:{nid}"
                    cleared_det += 1
                    break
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
            if not p.get("size") and main.get("size"):
                p["size"] = main["size"]
                p["size_basis"] = f"bypass_from_main:{main.get('line_id', '')}"
            if str(p.get("flow_status") or "").upper() == "HOLD" and main.get("flow"):
                p["flow"] = main["flow"]
                p["flow_status"] = "INFERRED"
                p["direction_basis"] = f"bypass_from_main:{main.get('line_id', '')}"
            p["line_no_status"] = "OK"
            p["line_no_basis"] = f"bypass_of:{main.get('line_no', '')}"
            p["status"] = "OK"
            p["hold_reason"] = ""
            bypass_cleared_lids.add(p.get("line_id", ""))
            cleared_det += 1
    if bypass_cleared_lids:
        conn["holds"] = [h for h in conn.get("holds", []) if not any(h.get("id") == f"H-{lid}" or h.get("ref") == lid for lid in bypass_cleared_lids)]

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
        if len(valves) >= 1 and len(nodes) <= 3 and all(c in ("valve", "tee", "") for c in cats):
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
                    p["flow_status"] = "OK"
                    p["direction_basis"] = f"jev_tapped_valve_stub (noul={score:.2f})"
                    if vsz and not p.get("size"):
                        p["size"] = vsz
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
            it["tag"] = ""
            tag_raw, tag_up = "", ""

        if tag_up in LOCK_POS_STATES or tag_up in FAIL_POS_STATES:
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

    # 2. Bind every nozzle to its parent equipment node
    next_id = len(cleaned) + 100
    nozzle_port_name: dict[str, str] = {}
    for nid, nz in nozzle_nodes.items():
        attrs = nz.get("attributes") or {}
        etag = (attrs.get("equipment_tag") or "").strip().upper()
        ntag = (attrs.get("nozzle_tag") or nz.get("tag") or "N").strip()
        m = EQUIP_TAG_RE.search(etag)
        etag = m.group(1) if m else (etag or (next(iter(equip_by_tag.keys())) if equip_by_tag else "EQUIP-1"))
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
        parent.setdefault("ports", []).append({"port": ntag, "px": px})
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
        p["edge_sizes"] = [{"size": sz, "status": "OK" if sz else "HOLD", "basis": "parsed_from_line_no" if sz else "size pending review"} for _ in range(max(0, len(new_nodes) - 1))]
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
        p["edge_sizes"] = [{"size": sz, "status": "OK" if sz else "HOLD", "basis": "parsed_from_line_no" if sz else "size pending review"} for _ in range(max(0, len(nodes) - 1))]

    # Step 6d & 6e: Deterministic 600 DPI line-number assignment & R19/R21/arrow flow propagation
    assigned_ln, propagated_flow = assign_line_numbers_and_flow(cleaned, kept_pipes, conn)
    print(f"Step 6d/6e deterministic pass: assigned_line_numbers={assigned_ln}, propagated_flow={propagated_flow}")

    # Step 6f / Rule R24: Eliminate all overlapping pipe sections, merge degree-2 continuations, and run hard Overlap QA Gate
    kept_pipes, overlap_qa = resolve_pipe_overlaps_and_qa(run, cleaned, kept_pipes, conn)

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
        elif cat == "offpage" and iid not in pipe_linked:
            it["status"] = "HOLD"
            it["hold_reason"] = it.get("hold_reason") or "R23: floating off-page connector must connect to a pipe"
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
            p["edge_sizes"] = [{"size": sz, "status": "OK" if sz else "HOLD", "basis": "parsed_from_line_no" if sz else "size pending review"} for _ in range(len(p["nodes"]) - 1)]
            final_pipes.append(p)
    kept_pipes = final_pipes
    for idx_p, p in enumerate(kept_pipes, start=1):
        p["line_id"] = f"s01-L{idx_p:03d}"
    signals = [s for s in signals if s.get("from_item") in valid_node_ids and s.get("to_item") in valid_node_ids and s.get("from_item") != s.get("to_item")]
    for idx_s, s in enumerate(signals, start=1):
        s["id"] = f"s01-SIG{idx_s:03d}"
    conn["pipes"] = kept_pipes
    conn["signals"] = signals

    # Save cleaned items & connections & process line list (bypass lines retained, non-pipe tubes excluded)
    # 3b. Step 6g: Jev zero-LLM-API-call HOLD triage (when TYPESAFE_API_KEY is available)
    resolve_holds_with_jev(run, cleaned, conn)

    (run / "symbols/items.json").write_text(json.dumps(cleaned, indent=2) + "\n")
    with (run / "symbols/items.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "sheet", "category", "tag", "type", "status"])
        for it in cleaned:
            w.writerow([it["id"], it["sheet"], it["category"], it["tag"], it["type"], it["status"]])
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

    freeze_paths = ["model/model.json", "symbols/items.json", "lines/connections.json", "lines/lines.csv", f"dexpi/{run.name}.xml"]
    md5s = {rel: hashlib.md5((run / rel).read_bytes()).hexdigest() for rel in freeze_paths if (run / rel).is_file()}
    (run / "model/freeze.json").write_text(json.dumps({"job": run.name, "verdict": "PASS WITH HOLDS", "md5": md5s}, indent=2) + "\n")

    subprocess.run(["python3", str(scripts / "build_pipes.py")], cwd=run, check=False)
    deliver = run / "deliver"
    src_cm = deliver / f"{run.name}_connectivity_model.json"
    if src_cm.is_file():
        shutil.copy2(src_cm, deliver / "connectivity_model.json")
        src_cm.unlink()

    subprocess.run(["python3", str(scripts / "connectivity.py"), str(run), "--out", str(deliver / "connectivity_viewer.html")], check=False)
    subprocess.run(["python3", str(scripts / "kg_export.py"), str(run)], check=False)
    pidkg_py = Path.home() / ".venvs/pidkg/bin/python"
    if pidkg_py.is_file():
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
