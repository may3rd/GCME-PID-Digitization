#!/usr/bin/env python3
"""Deterministic pipe tracing & assembly applying GARNET golden continuity rules (R0-R22)."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

Image.MAX_IMAGE_PIXELS = None
CORE_RE = re.compile(r"(\d{5,6}[A-Z]?)")
INLINE_CLASSES = {
    "gate_valve", "globe_valve", "check_valve", "control_valve", "valve",
    "reducer", "inline_strainer", "restriction_orifice", "spectacle_blind",
    "inline_flow_element", "flow_arrow",
}
PALETTE = [
    (220, 30, 30), (0, 140, 255), (0, 170, 70), (230, 120, 0),
    (160, 40, 220), (0, 170, 170), (220, 40, 140), (120, 160, 0),
    (60, 70, 220), (180, 90, 20), (0, 120, 100), (200, 0, 90),
]


def box_center(b: list[float]) -> tuple[float, float]:
    return ((b[0] + b[2]) * 0.5, (b[1] + b[3]) * 0.5)


def pt_to_seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    if dx == 0 and dy == 0:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def pt_to_polys_dist(px: float, py: float, polys: list[list[list[float]]]) -> float:
    best = 1e9
    for poly in polys:
        for a, b in zip(poly, poly[1:]):
            d = pt_to_seg_dist(px, py, a[0], a[1], b[0], b[1])
            if d < best:
                best = d
    return best


def poly_length(polys: list[list[list[float]]]) -> float:
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for poly in polys for a, b in zip(poly, poly[1:]))


def endpoints_of(polys: list[list[list[float]]]) -> list[tuple[float, float]]:
    eps = []
    for poly in polys:
        if len(poly) >= 2:
            eps.append((poly[0][0], poly[0][1]))
            eps.append((poly[-1][0], poly[-1][1]))
    return eps


class UnionFind:
    def __init__(self, n: int) -> None:
        self.p = list(range(n))

    def find(self, x: int) -> int:
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a: int, b: int) -> bool:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return False
        self.p[rb] = ra
        return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Apply GARNET R0-R22 continuity rules to assemble pipe runs.")
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--dpi", type=int, default=300)
    args = parser.parse_args()

    run = args.run_dir
    audit = run / "audit"
    deliver = run / "deliver"
    deliver.mkdir(parents=True, exist_ok=True)

    pipes_raw = json.loads((audit / "pipe_candidates.json").read_text())
    syms = json.loads((audit / "consolidated_symbols.json").read_text())
    gap_limit = 170.0 * (args.dpi / 600.0)  # R3: 170px @ 600 DPI -> 85px @ 300 DPI

    inst_boxes = [s["bbox_sheet_px"] for s in syms if s.get("class_candidate") == "instrument_tag"]
    equip_boxes = [s["bbox_sheet_px"] for s in syms if s.get("class_candidate") in ("centrifugal_pump", "motor_driver", "equipment_tag_label")]
    inline_syms = [s for s in syms if s.get("class_candidate") in INLINE_CLASSES]
    line_labels = [s for s in syms if s.get("class_candidate") == "line_number_label" and s.get("raw_text")]
    arrows = [s for s in syms if s.get("class_candidate") == "flow_arrow"]

    # R0 (Impulse tubes) & R11 (wholly contained inside instrument/equipment box)
    kept_pipes, removed_impulse, removed_contained = [], [], []
    for p in pipes_raw:
        polys = p.get("polylines_sheet_px", [])
        pts = [pt for poly in polys for pt in poly]
        if not pts:
            continue
        xs, ys = [pt[0] for pt in pts], [pt[1] for pt in pts]
        pbox = [min(xs), min(ys), max(xs), max(ys)]
        if any(pbox[0] >= b[0] - 2 and pbox[1] >= b[1] - 2 and pbox[2] <= b[2] + 2 and pbox[3] <= b[3] + 2 for b in inst_boxes + equip_boxes):
            removed_contained.append({**p, "removal_reason": "R11_box_contained"})
            continue
        eps = endpoints_of(polys)
        if poly_length(polys) <= 120.0 and any(math.hypot(e[0] - box_center(b)[0], e[1] - box_center(b)[1]) <= 25.0 for e in eps for b in inst_boxes):
            removed_impulse.append({**p, "removal_reason": "R0_impulse_tube"})
            continue
        kept_pipes.append(p)

    (audit / "removed_impulse_tubes.json").write_text(json.dumps(removed_impulse, indent=2) + "\n")
    (audit / "removed_box_contained.json").write_text(json.dumps(removed_contained, indent=2) + "\n")

    # Associate printed line labels & flow arrows per section
    sec_labels: dict[int, list[str]] = {}
    for lbl in line_labels:
        cx, cy = box_center(lbl["bbox_sheet_px"])
        dists = sorted((pt_to_polys_dist(cx, cy, p["polylines_sheet_px"]), idx) for idx, p in enumerate(kept_pipes))
        if dists and dists[0][0] <= 80.0 and (len(dists) == 1 or dists[1][0] >= dists[0][0] * 1.5):
            sec_labels.setdefault(dists[0][1], []).append(lbl["raw_text"])

    sec_arrows: dict[int, list[str]] = {}
    for arr in arrows:
        cx, cy = box_center(arr["bbox_sheet_px"])
        dists = sorted((pt_to_polys_dist(cx, cy, p["polylines_sheet_px"]), idx) for idx, p in enumerate(kept_pipes))
        if dists and dists[0][0] <= 30.0:
            sec_arrows.setdefault(dists[0][1], []).append(arr["id"])

    sections = []
    for idx, p in enumerate(kept_pipes):
        sid = f"SEC-{idx+1:04d}"
        lbls = sec_labels.get(idx, [])
        arr_ids = sec_arrows.get(idx, [])
        core = None
        if lbls:
            m = CORE_RE.search(lbls[0])
            core = m.group(1) if m else lbls[0]
        sections.append({
            "id": sid,
            "polyline_sheet_px": [pt for poly in p["polylines_sheet_px"] for pt in poly],
            "polylines": p["polylines_sheet_px"],
            "source_records": p.get("source_records", []),
            "printed_labels": lbls,
            "core_line_number": core,
            "flow_status": "ARROW_CONFIRMED" if arr_ids else "HOLD",
            "flow_basis": f"R19 projected {arr_ids[0]}" if arr_ids else "No explicit arrow within 30px.",
            "status": "OK" if core else "HOLD",
        })

    # Apply R2/R3/R14/R17 collinear inline-element bridging + R1 same-core-line merge
    uf = UnionFind(len(sections))
    joins = []

    # R2/R3/R14/R17: collinear endpoints within gap_limit occupied by an inline symbol/arrow
    eps_list = [endpoints_of(s["polylines"]) for s in sections]
    for i in range(len(sections)):
        for j in range(i + 1, len(sections)):
            ci, cj = sections[i]["core_line_number"], sections[j]["core_line_number"]
            if ci and cj and ci != cj:
                continue  # R5: never bridge across conflicting printed line numbers
            best_pair = None
            for ea in eps_list[i]:
                for eb in eps_list[j]:
                    d = math.hypot(ea[0] - eb[0], ea[1] - eb[1])
                    if d <= gap_limit and (abs(ea[0] - eb[0]) <= 12.0 or abs(ea[1] - eb[1]) <= 12.0):
                        mx, my = (ea[0] + eb[0]) * 0.5, (ea[1] + eb[1]) * 0.5
                        occ = next((s for s in inline_syms if math.hypot(mx - box_center(s["bbox_sheet_px"])[0], my - box_center(s["bbox_sheet_px"])[1]) <= max(30.0, d * 0.6)), None)
                        if occ is not None:
                            best_pair = (d, (round(mx, 1), round(my, 1)), occ)
                            break
                if best_pair:
                    break
            if best_pair and uf.union(i, j):
                d, loc, occ = best_pair
                rule = "R14_FLOW_ARROW" if occ.get("class_candidate") == "flow_arrow" else "R2_R3_R17_INLINE_DEVICE"
                joins.append({
                    "section_a": sections[i]["id"],
                    "section_b": sections[j]["id"],
                    "status": "ACCEPTED",
                    "rule_id": rule,
                    "evidence_location": f"{loc[0]},{loc[1]}",
                    "evidence": f"Collinear gap {d:.1f}px occupied by {occ['id']} ({occ.get('class_candidate')})",
                })

    # R1: merge sections sharing the same printed core line number
    by_core: dict[str, list[int]] = {}
    for idx, s in enumerate(sections):
        if s["core_line_number"]:
            by_core.setdefault(s["core_line_number"], []).append(idx)
    for core, idxs in by_core.items():
        for a, b in zip(idxs, idxs[1:]):
            if uf.union(a, b):
                joins.append({
                    "section_a": sections[a]["id"],
                    "section_b": sections[b]["id"],
                    "status": "ACCEPTED",
                    "rule_id": "R1_CORE_LINE_IDENTITY",
                    "evidence_location": f"core:{core}",
                    "evidence": f"Shared printed core line number {core}",
                })

    groups: dict[int, list[dict]] = {}
    for idx, s in enumerate(sections):
        groups.setdefault(uf.find(idx), []).append(s)

    runs, holds = [], []
    for k, grp in enumerate(sorted(groups.values(), key=lambda g: (g[0]["polyline_sheet_px"][0][1], g[0]["polyline_sheet_px"][0][0])), start=1):
        rid = f"RUN-{k:04d}"
        cores = sorted({s["core_line_number"] for s in grp if s["core_line_number"]})
        line_no = cores[0] if len(cores) == 1 else None
        status = "OK" if line_no else "HOLD"
        f_stat = "ARROW_CONFIRMED" if any(s["flow_status"] == "ARROW_CONFIRMED" for s in grp) else "HOLD"
        f_bas = next((s["flow_basis"] for s in grp if s["flow_status"] == "ARROW_CONFIRMED"), "No explicit arrow on run.")
        runs.append({
            "id": rid,
            "line_number": line_no,
            "printed_labels": sorted({l for s in grp for l in s["printed_labels"]}),
            "section_ids": [s["id"] for s in grp],
            "polylines": [poly for s in grp for poly in s["polylines"]],
            "flow_status": f_stat,
            "flow_basis": f_bas,
            "status": status,
        })
        if status == "HOLD":
            holds.append({"id": f"HOLD-PIPE-{rid}", "category": "pipe_identity", "reason": "Unlabeled or conflicting core line number.", "affected_id": rid})
        if f_stat == "HOLD":
            holds.append({"id": f"HOLD-FLOW-{rid}", "category": "pipe_flow", "reason": f_bas, "affected_id": rid})

    (deliver / "pipe_sections.json").write_text(json.dumps(sections, indent=2) + "\n")
    (deliver / "runs.json").write_text(json.dumps(runs, indent=2) + "\n")
    (audit / "pipe_joins.json").write_text(json.dumps(joins, indent=2) + "\n")
    (deliver / "hold_list.json").write_text(json.dumps(holds, indent=2) + "\n")

    # Multicolor overlay per run with labels, flow arrows, and symbol boxes
    crop_img = Image.open(run / "render/crop_300dpi.png").convert("RGB")
    draw = ImageDraw.Draw(crop_img)
    font = ImageFont.load_default()
    for s in syms:
        draw.rectangle(s["bbox_sheet_px"], outline=(0, 120, 255), width=2)
    for idx, r in enumerate(runs):
        col = PALETTE[idx % len(PALETTE)]
        best_seg, best_len = None, -1.0
        for poly in r["polylines"]:
            if len(poly) >= 2:
                draw.line([tuple(pt) for pt in poly], fill=col, width=4)
                for a, b in zip(poly, poly[1:]):
                    sl = math.hypot(b[0] - a[0], b[1] - a[1])
                    if sl > best_len:
                        best_len, best_seg = sl, (a, b)
        if best_seg:
            (x1, y1), (x2, y2) = best_seg
            mx, my = (x1 + x2) * 0.5, (y1 + y2) * 0.5
            if r["flow_status"] == "ARROW_CONFIRMED" and best_len > 0:
                ux, uy = (x2 - x1) / best_len, (y2 - y1) / best_len
                px, py = -uy, ux
                draw.polygon([(mx + ux * 12, my + uy * 12), (mx - ux * 8 + px * 7, my - uy * 8 + py * 7), (mx - ux * 8 - px * 7, my - uy * 8 - py * 7)], fill=col)
            tag = r["line_number"] or r["id"]
            lbl = f"{tag}"
            draw.rectangle([mx + 4, my - 12, mx + 4 + len(lbl) * 6 + 4, my + 2], fill=(255, 255, 255))
            draw.text((mx + 6, my - 11), lbl, fill=col, font=font)
    crop_img.save(audit / "traced_pipes_overlay.png")

    # Refresh manifest hashes
    files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(deliver.iterdir()) if p.is_file() and p.name != "manifest.json"}
    (deliver / "manifest.json").write_text(json.dumps({"files": files}, indent=2) + "\n")
    labeled = sum(1 for r in runs if r["status"] == "OK")
    flow_ok = sum(1 for r in runs if r["flow_status"] == "ARROW_CONFIRMED")
    print(f"R0 removed {len(removed_impulse)} impulse, R11 removed {len(removed_contained)} box-contained; {len(sections)} sections -> {len(runs)} runs ({labeled} labeled, {flow_ok} arrow-flow), {len(joins)} accepted joins")


if __name__ == "__main__":
    main()
