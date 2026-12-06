#!/usr/bin/env python3
"""Deterministic offline symbol consolidation (S1-S5) and non-pipe filtering (Step 5)."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import numpy as np
from PIL import Image

Image.MAX_IMAGE_PIXELS = None
REDUCER_RE = re.compile(r'(\d+(?:[½¼¾]|/\d+)?\s*["”]?)\s*[xX×]\s*(\d+(?:[½¼¾]|/\d+)?\s*["”]?)')


def _box_area(b: list[float]) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _containment(inner: list[float], outer: list[float]) -> float:
    area = _box_area(inner)
    if area <= 0.0:
        return 0.0
    ix1, iy1 = max(inner[0], outer[0]), max(inner[1], outer[1])
    ix2, iy2 = min(inner[2], outer[2]), min(inner[3], outer[3])
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    return inter / area


def consolidate_symbols(symbols: list[dict], gray: np.ndarray | None) -> tuple[list[dict], list[dict]]:
    kept, ghosts = [], []
    h, w = gray.shape if gray is not None else (0, 0)

    # Rule S1: drop zero-ink ghost boxes
    for sym in symbols:
        b = sym["bbox_sheet_px"]
        if gray is not None:
            x1, y1 = max(0, int(b[0])), max(0, int(b[1]))
            x2, y2 = min(w, int(b[2])), min(h, int(b[3]))
            if x2 <= x1 or y2 <= y1 or not np.any(gray[y1:y2, x1:x2] < 200):
                ghosts.append({**sym, "removal_reason": "S1_zero_ink_ghost"})
                continue
        kept.append(dict(sym))

    # Rule S2: merge >=85% contained fragments into larger parent
    drop_idx = set()
    for i in range(len(kept)):
        if i in drop_idx:
            continue
        bi = kept[i]["bbox_sheet_px"]
        ai = _box_area(bi)
        for j in range(len(kept)):
            if i == j or j in drop_idx:
                continue
            bj = kept[j]["bbox_sheet_px"]
            if _box_area(bj) >= ai and _containment(bi, bj) >= 0.85:
                kept[j].setdefault("source_records", []).extend(kept[i].get("source_records", []))
                ti, tj = kept[i].get("raw_text") or "", kept[j].get("raw_text") or ""
                if len(ti) > len(tj):
                    kept[j]["raw_text"] = ti
                drop_idx.add(i)
                break
    consolidated = [s for idx, s in enumerate(kept) if idx not in drop_idx]

    # Rule S4: parse reducer callouts verbatim
    for sym in consolidated:
        if sym.get("class_candidate") == "reducer" and sym.get("raw_text"):
            m = REDUCER_RE.search(sym["raw_text"])
            if m:
                sym["reducer_ends"] = [m.group(1).strip(), m.group(2).strip()]

    return consolidated, ghosts


def filter_non_pipe(lines: list[dict]) -> tuple[list[dict], list[dict]]:
    pipes, removed = [], []
    for line in lines:
        kind = line.get("kind_candidate", "uncertain")
        style = line.get("stroke_style", "solid")
        if kind in ("leader", "signal", "impulse", "arrow", "other") or style in ("dashed", "dotted"):
            removed.append({**line, "removal_reason": f"Step5_non_pipe:{kind}/{style}"})
        else:
            pipes.append(line)
    return pipes, removed


def main() -> None:
    parser = argparse.ArgumentParser(description="Offline symbol consolidation (S1-S5) and non-pipe filtering (Step 5).")
    parser.add_argument("run_dir", type=Path)
    args = parser.parse_args()

    run_dir = args.run_dir
    audit = run_dir / "audit"
    symbols = json.loads((audit / "merged_symbols.json").read_text())
    lines = json.loads((audit / "merged_lines.json").read_text())

    crop_candidates = sorted((run_dir / "render").glob("*crop*.png"))
    gray = np.asarray(Image.open(crop_candidates[0]).convert("L")) if crop_candidates else None

    consolidated, ghosts = consolidate_symbols(symbols, gray)
    pipes, non_pipes = filter_non_pipe(lines)

    (audit / "consolidated_symbols.json").write_text(json.dumps(consolidated, indent=2) + "\n")
    (audit / "removed_ghost_symbols.json").write_text(json.dumps(ghosts, indent=2) + "\n")
    (audit / "pipe_candidates.json").write_text(json.dumps(pipes, indent=2) + "\n")
    (audit / "removed_non_pipe.json").write_text(json.dumps(non_pipes, indent=2) + "\n")
    print(f"Symbols: {len(symbols)} -> {len(consolidated)} ({len(ghosts)} ghosts); Lines: {len(lines)} -> {len(pipes)} pipes ({len(non_pipes)} non-pipe)")


if __name__ == "__main__":
    main()
