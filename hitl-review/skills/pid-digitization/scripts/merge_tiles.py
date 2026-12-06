#!/usr/bin/env python3
"""Deterministic SAHI-style merging script with tile-origin shifting and raster-ink snapping (no AI)."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image

Image.MAX_IMAGE_PIXELS = None


def iou(a: list[float], b: list[float]) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    denom = area_a + area_b - inter
    return inter / denom if denom > 0.0 else 0.0


def center(box: list[float]) -> tuple[float, float]:
    return ((box[0] + box[2]) * 0.5, (box[1] + box[3]) * 0.5)


def dist(p1: tuple[float, float], p2: tuple[float, float]) -> float:
    return math.hypot(p1[0] - p2[0], p1[1] - p2[1])


class UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def snap_and_score_polyline(pts: list[list[float]], ink: np.ndarray | None, search_px: int = 10) -> tuple[list[list[float]], float]:
    """Snap near-horizontal/vertical segments to nearest ink ridge and compute ink coverage."""
    if ink is None or len(pts) < 2:
        return pts, 1.0
    h, w = ink.shape
    snapped = [list(p) for p in pts]
    for idx in range(len(snapped) - 1):
        x1, y1 = snapped[idx]
        x2, y2 = snapped[idx + 1]
        if abs(y2 - y1) <= 6 and abs(x2 - x1) >= 12:
            ym = int(round((y1 + y2) * 0.5))
            xa, xb = max(0, int(min(x1, x2))), min(w - 1, int(max(x1, x2)))
            if xb > xa:
                lo, hi = max(0, ym - search_px), min(h - 1, ym + search_px)
                best_y = lo + int(np.argmax(ink[lo : hi + 1, xa : xb + 1].mean(axis=1)))
                if ink[best_y, xa : xb + 1].mean() > 0.15:
                    snapped[idx][1] = snapped[idx + 1][1] = float(best_y)
        elif abs(x2 - x1) <= 6 and abs(y2 - y1) >= 12:
            xm = int(round((x1 + x2) * 0.5))
            ya, yb = max(0, int(min(y1, y2))), min(h - 1, int(max(y1, y2)))
            if yb > ya:
                lo, hi = max(0, xm - search_px), min(w - 1, xm + search_px)
                best_x = lo + int(np.argmax(ink[ya : yb + 1, lo : hi + 1].mean(axis=0)))
                if ink[ya : yb + 1, best_x].mean() > 0.15:
                    snapped[idx][0] = snapped[idx + 1][0] = float(best_x)

    # Sample ink coverage along snapped polyline (within +/- 2px)
    hits, total = 0, 0
    for a, b in zip(snapped, snapped[1:]):
        steps = max(2, int(math.hypot(b[0] - a[0], b[1] - a[1]) / 3))
        for k in range(steps + 1):
            t = k / steps
            x = int(round(a[0] + t * (b[0] - a[0])))
            y = int(round(a[1] + t * (b[1] - a[1])))
            if 0 <= x < w and 0 <= y < h:
                total += 1
                if ink[max(0, y - 2) : min(h, y + 3), max(0, x - 2) : min(w, x + 3)].any():
                    hits += 1
    return snapped, (hits / total if total else 0.0)


def merge_symbols(records: list[dict], iou_thresh: float = 0.45, center_thresh: float = 25.0) -> list[dict]:
    n = len(records)
    if n == 0:
        return []
    uf = UnionFind(n)
    for i in range(n):
        bi, ci, cls_i = records[i]["bbox_sheet_px"], center(records[i]["bbox_sheet_px"]), records[i].get("class_candidate")
        for j in range(i + 1, n):
            if records[i]["tile_id"] == records[j]["tile_id"]:
                continue
            bj, cls_j = records[j]["bbox_sheet_px"], records[j].get("class_candidate")
            if cls_i != cls_j and "uncertain" not in (cls_i, cls_j):
                continue
            if iou(bi, bj) >= iou_thresh or dist(ci, center(bj)) <= center_thresh:
                uf.union(i, j)

    groups: dict[int, list[dict]] = {}
    for idx, rec in enumerate(records):
        groups.setdefault(uf.find(idx), []).append(rec)

    merged = []
    for k, grp in enumerate(sorted(groups.values(), key=lambda g: (g[0]["bbox_sheet_px"][1], g[0]["bbox_sheet_px"][0])), start=1):
        boxes = [r["bbox_sheet_px"] for r in grp]
        bbox = [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]
        texts = [r["raw_text"] for r in grp if r.get("raw_text")]
        classes = [r.get("class_candidate") for r in grp if r.get("class_candidate") != "uncertain"]
        hold_reasons = [r["hold_reason"] for r in grp if r.get("hold_reason")]
        merged.append({
            "id": f"SYM-{k:04d}",
            "class_candidate": classes[0] if classes else grp[0].get("class_candidate"),
            "bbox_sheet_px": bbox,
            "raw_text": max(texts, key=len) if texts else None,
            "status": "HOLD" if any(r.get("status") == "HOLD" for r in grp) else "CANDIDATE",
            "hold_reason": "; ".join(dict.fromkeys(hold_reasons)) if hold_reasons else None,
            "source_records": [{"tile_id": r["tile_id"], "local_id": r["local_id"]} for r in grp],
        })
    return merged


def _seg_angle(p1: list[float], p2: list[float]) -> float:
    return math.degrees(math.atan2(p2[1] - p1[1], p2[0] - p1[0])) % 180.0


def _angle_diff(a: float, b: float) -> float:
    d = abs(a - b) % 180.0
    return min(d, 180.0 - d)


def merge_lines(records: list[dict], end_thresh: float = 15.0, angle_thresh: float = 10.0) -> list[dict]:
    n = len(records)
    if n == 0:
        return []
    uf = UnionFind(n)
    for i in range(n):
        pi, ki = records[i]["polyline_sheet_px"], records[i].get("kind_candidate")
        if len(pi) < 2:
            continue
        for j in range(i + 1, n):
            if records[i]["tile_id"] == records[j]["tile_id"] or ki != records[j].get("kind_candidate"):
                continue
            pj = records[j]["polyline_sheet_px"]
            if len(pj) < 2:
                continue
            pairs = [
                (pi[-1], pj[0], _seg_angle(pi[-2], pi[-1]), _seg_angle(pj[0], pj[1])),
                (pi[0], pj[-1], _seg_angle(pi[0], pi[1]), _seg_angle(pj[-2], pj[-1])),
                (pi[0], pj[0], _seg_angle(pi[0], pi[1]), _seg_angle(pj[0], pj[1])),
                (pi[-1], pj[-1], _seg_angle(pi[-2], pi[-1]), _seg_angle(pj[-2], pj[-1])),
            ]
            for e1, e2, a1, a2 in pairs:
                if dist(tuple(e1), tuple(e2)) <= end_thresh and _angle_diff(a1, a2) <= angle_thresh:
                    uf.union(i, j)
                    break

    groups: dict[int, list[dict]] = {}
    for idx, rec in enumerate(records):
        groups.setdefault(uf.find(idx), []).append(rec)

    merged = []
    for k, grp in enumerate(sorted(groups.values(), key=lambda g: (g[0]["polyline_sheet_px"][0][1], g[0]["polyline_sheet_px"][0][0])), start=1):
        hold_reasons = [r["hold_reason"] for r in grp if r.get("hold_reason")]
        merged.append({
            "id": f"LINE-{k:04d}",
            "kind_candidate": grp[0].get("kind_candidate"),
            "polylines_sheet_px": [r["polyline_sheet_px"] for r in grp],
            "stroke_style": grp[0].get("stroke_style", "solid"),
            "junction_marks_sheet_px": [pt for r in grp for pt in r.get("junction_marks_sheet_px", [])],
            "status": "HOLD" if any(r.get("status") == "HOLD" for r in grp) else "CANDIDATE",
            "hold_reason": "; ".join(dict.fromkeys(hold_reasons)) if hold_reasons else None,
            "source_records": [{"tile_id": r["tile_id"], "local_id": r["local_id"]} for r in grp],
        })
    return merged


def main() -> None:
    parser = argparse.ArgumentParser(description="Deterministically merge per-tile symbol and line detections with ink snapping (no AI).")
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--min-ink-coverage", type=float, default=0.15)
    args = parser.parse_args()

    run_dir = args.run_dir
    manifest = json.loads((run_dir / "tiles/tile_manifest.json").read_text())
    crop_candidates = sorted((run_dir / "render").glob("*crop*.png"))
    ink = (np.asarray(Image.open(crop_candidates[0]).convert("L")) < 200) if crop_candidates else None

    raw_symbols, raw_lines, ghost_lines = [], [], []
    for t in manifest.get("tiles", []):
        tid = t["id"]
        ox, oy = t.get("origin", [0, 0])

        sym_path = run_dir / f"detect/symbol/{tid}.json"
        if sym_path.is_file():
            for det in json.loads(sym_path.read_text()).get("detections", []):
                det = dict(det)
                det["tile_id"] = tid
                if "bbox_tile_px" in det and "bbox_sheet_px" not in det:
                    b = det["bbox_tile_px"]
                    det["bbox_sheet_px"] = [b[0] + ox, b[1] + oy, b[2] + ox, b[3] + oy]
                if "bbox_sheet_px" in det:
                    raw_symbols.append(det)

        line_path = run_dir / f"detect/line/{tid}.json"
        if line_path.is_file():
            for det in json.loads(line_path.read_text()).get("detections", []):
                det = dict(det)
                det["tile_id"] = tid
                if "polyline_tile_px" in det and "polyline_sheet_px" not in det:
                    det["polyline_sheet_px"] = [[p[0] + ox, p[1] + oy] for p in det["polyline_tile_px"]]
                if "junction_marks_tile_px" in det and "junction_marks_sheet_px" not in det:
                    det["junction_marks_sheet_px"] = [[p[0] + ox, p[1] + oy] for p in det["junction_marks_tile_px"]]
                if "polyline_sheet_px" in det:
                    snapped, cov = snap_and_score_polyline(det["polyline_sheet_px"], ink)
                    det["polyline_sheet_px"] = snapped
                    det["ink_coverage"] = round(cov, 3)
                    if cov < args.min_ink_coverage:
                        ghost_lines.append({**det, "removal_reason": f"low_ink_coverage:{cov:.3f}"})
                    else:
                        raw_lines.append(det)

    merged_symbols = merge_symbols(raw_symbols)
    merged_lines = merge_lines(raw_lines)

    audit_dir = run_dir / "audit"
    audit_dir.mkdir(parents=True, exist_ok=True)
    (audit_dir / "merged_symbols.json").write_text(json.dumps(merged_symbols, indent=2) + "\n")
    (audit_dir / "merged_lines.json").write_text(json.dumps(merged_lines, indent=2) + "\n")
    (audit_dir / "removed_ghost_lines.json").write_text(json.dumps(ghost_lines, indent=2) + "\n")
    print(f"Merged {len(raw_symbols)} symbols -> {len(merged_symbols)}; {len(raw_lines)} ink-verified lines ({len(ghost_lines)} ghost dropped) -> {len(merged_lines)}")


if __name__ == "__main__":
    main()
