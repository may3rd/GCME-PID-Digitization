"""Self-check of a raw pipe trace against the sheet's ink (the pipe-tracing prompt's self-check, run as code).

All coordinates are in the trace's own 150 dpi preview px; `img` is the rendered sheet (grayscale PIL image)
and sx, sy scale preview px to it. Returns plain-language problems Pass 2 is asked to fix.
"""
from __future__ import annotations

import math


def _dark(img, x: float, y: float, r: int) -> bool:
    x, y = int(x), int(y)
    box = (max(0, x - r), max(0, y - r), min(img.width, x + r + 1), min(img.height, y + r + 1))
    return box[2] > box[0] and box[3] > box[1] and img.crop(box).getextrema()[0] < 128


def seg_ink(img, a, b, sx: float, sy: float, r: int) -> tuple[float, float]:
    """(share of samples on ink, longest run off ink in preview px) along a->b."""
    n = max(2, int(math.dist(a, b) / 1.5))
    ok = [_dark(img, (a[0] + (b[0] - a[0]) * i / n) * sx, (a[1] + (b[1] - a[1]) * i / n) * sy, r) for i in range(n + 1)]
    gap = run = 0
    for o in ok:
        run = 0 if o else run + 1
        gap = max(gap, run)
    return sum(ok) / len(ok), gap * math.dist(a, b) / n


def _poly_dist(p, pts) -> float:
    best = math.inf
    for a, b in zip(pts, pts[1:]):
        L = math.dist(a, b) ** 2 or 1e-9
        t = max(0.0, min(1.0, ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / L))
        best = min(best, math.dist(p, (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))))
    return best


def check_trace(trace: dict, img, sx: float, sy: float, item_boxes_preview: list[list[float]], limit: int = 60) -> list[str]:
    """item_boxes_preview: symbol boxes in preview px (an end on one is a real end)."""
    r = max(2, round(5.0 * sx))            # 5 preview px of slack: Step 6 snaps small offsets, this catches the wrong line
    tol = 8.0                              # preview px (Step 6b merges tees within 8 px): an end this close is attached
    pipes = {p.get("id"): [q for q in p.get("polyline_150dpi_px") or [] if len(q) == 2] for p in trace.get("pipes", [])}
    boxes = list(item_boxes_preview) + [e["bbox_150dpi_px"] for e in trace.get("equipment", []) if len(e.get("bbox_150dpi_px") or []) == 4]
    tees = [t for t in trace.get("tees", []) if len(t.get("px") or []) == 2]
    anchors = [t["px"] for t in tees] + [o["px"] for o in trace.get("off_page_connectors", []) if len(o.get("px") or []) == 2]
    out = []
    for pid, pts in pipes.items():
        for a, b in zip(pts, pts[1:]):
            share, gap = seg_ink(img, a, b, sx, sy, r)
            if share < 0.85 or gap > 40:  # 40 px at 150 dpi: longer than a valve body (seen up to 36)
                out.append(f"pipe {pid}: segment {a}->{b} is {share:.0%} on drawn ink with a {gap:.0f} px blank stretch; move it onto its line")
        for e in (pts[:1] + pts[-1:]) if len(pts) > 1 else []:
            on_box = any(b[0] - tol <= e[0] <= b[2] + tol and b[1] - tol <= e[1] <= b[3] + tol for b in boxes)
            if not (on_box or any(math.dist(e, q) <= tol + 2 for q in anchors)
                    or any(_poly_dist(e, q) <= tol for k, q in pipes.items() if k != pid and len(q) > 1)):
                out.append(f"pipe {pid}: end {e} lands on nothing (no nozzle, equipment, item, tee, off-page box or other pipe)")
    for t in tees:
        run = pipes.get(t.get("run_line"))
        if run and len(run) > 1 and _poly_dist(t["px"], run) > tol:
            out.append(f"tee {t.get('id')}: {t['px']} is not on its run line {t.get('run_line')}")
        for bl in t.get("branch_lines") or []:
            q = pipes.get(bl)
            if q and len(q) > 1 and min(math.dist(t["px"], q[0]), math.dist(t["px"], q[-1])) > tol:
                out.append(f"tee {t.get('id')}: branch {bl} does not end at the tee {t['px']}")
    for s in trace.get("signals", []):
        pts = [q for q in s.get("path_px") or [] if len(q) == 2]
        for a, b in zip(pts, pts[1:]):
            share, _ = seg_ink(img, a, b, sx, sy, r)
            if share < 0.4:  # dashed lines are about half ink
                out.append(f"signal {s.get('from_tag')}->{s.get('to_tag')}: segment {a}->{b} is not on a drawn line ({share:.0%})")
    return out[:limit]


if __name__ == "__main__":
    from PIL import Image, ImageDraw
    im = Image.new("L", (400, 200), 255)
    d = ImageDraw.Draw(im)
    d.line([(20, 100), (380, 100)], fill=0, width=3)   # header y=50 preview (sx=2)
    d.line([(200, 100), (200, 180)], fill=0, width=3)  # branch x=100 down to y=90
    tr = {"pipes": [{"id": "P01", "polyline_150dpi_px": [[10, 50], [190, 50]]},
                    {"id": "P02", "polyline_150dpi_px": [[100, 50], [100, 90]]},
                    {"id": "P03", "polyline_150dpi_px": [[40, 70], [160, 70]]}],  # drawn nowhere
          "tees": [{"id": "T01", "px": [100, 50], "run_line": "P01", "branch_lines": ["P02"]},
                   {"id": "T02", "px": [100, 60], "run_line": "P01", "branch_lines": ["P02"]}],
          "equipment": [{"bbox_150dpi_px": [0, 40, 10, 60]}, {"bbox_150dpi_px": [180, 40, 200, 60]}, {"bbox_150dpi_px": [90, 88, 110, 99]}]}
    got = check_trace(tr, im, 2.0, 2.0, [])
    assert not any(g.startswith(("pipe P01", "pipe P02", "tee T01")) for g in got), got
    assert any(g.startswith("pipe P03: segment") for g in got) and any(g.startswith("pipe P03: end") for g in got), got
    assert any(g.startswith("tee T02") for g in got), got
    print("trace_check OK")
