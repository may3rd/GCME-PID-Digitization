#!/usr/bin/env python3
"""Deterministic ink geometry from the rendered sheet (no model call):
  audit/ink_segments.json  {"dpi", "H": [[y, x0, x1, thick]], "V": [[x, y0, y1, thick]]}  straight ink runs >= 60 px @300 dpi
                           (thick = stroke width in px; text strokes are shorter and drop out)
  audit/circles.json       [[cx, cy, r, ink_fraction]]  instrument-bubble-sized circles (HoughCircles, ring ink verified)
  audit/bowties.json       [[cx, cy, "H"|"V", score]]  bow-tie valve bodies (template match), H = pipe runs horizontally
  audit/spectacles.json    [[cx, cy, "H"|"V", run, [fx, fy]]]  spectacle blinds (open ring + stem, or the ○● pair; foot = stem end)
Coordinates are sheet px at the render dpi (job.json "dpi"). Used by clean_and_finalize.py for the per-segment ink
coverage gate and the missed-instrument / missed-valve checks.

  python3 ink_extract.py RUN_DIR      writes the four files
  python3 ink_extract.py --selfcheck
"""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image

Image.MAX_IMAGE_PIXELS = None
DARK = 160


def _runs_1d(row: np.ndarray, min_len: int) -> list[tuple[int, int]]:
    """[start, end) of dark runs >= min_len in one boolean row."""
    d = np.diff(np.concatenate(([0], row.view(np.int8), [0])))
    s, e = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
    keep = (e - s) >= min_len
    return list(zip(s[keep].tolist(), e[keep].tolist()))


def axis_runs(ink: np.ndarray, min_len: int, max_thick: int) -> list[list]:
    """Horizontal runs of `ink` (rows), stacked rows merged into one segment: [axis, start, end, thick].
    Transpose the array for vertical runs. Blobs thicker than max_thick (filled symbols, solid areas) are dropped."""
    out, active = [], []  # active: [y0, y1, s, e]
    for y in range(ink.shape[0]):
        nxt = []
        for s, e in _runs_1d(ink[y], min_len):
            hit = next((a for a in active if a[1] == y - 1 and min(e, a[3]) - max(s, a[2]) >= 0.5 * min(e - s, a[3] - a[2])), None)
            if hit:
                active.remove(hit)
                nxt.append([hit[0], y, min(s, hit[2]), max(e, hit[3])])
            else:
                nxt.append([y, y, s, e])
        out += active
        active = nxt
    out += active
    return [[(a[0] + a[1]) / 2, a[2], a[3] - 1, a[1] - a[0] + 1] for a in out if a[1] - a[0] + 1 <= max_thick]


def segments(gray: np.ndarray, dpi: int) -> dict:
    k = dpi / 300.0
    ink = gray < DARK
    min_len, max_thick = round(60 * k), round(10 * k)
    H = sorted(axis_runs(ink, min_len, max_thick))
    V = sorted(axis_runs(ink.T, min_len, max_thick))
    return {"dpi": dpi, "H": H, "V": V}


def circles(gray: np.ndarray, dpi: int) -> list[list]:
    """Instrument bubbles: r 35..60 px at 300 dpi, kept when >= 60 % of the ring is ink."""
    import cv2
    k = dpi / 300.0
    found = cv2.HoughCircles(cv2.medianBlur(gray, 3), cv2.HOUGH_GRADIENT, dp=1, minDist=round(70 * k),
                             param1=120, param2=32, minRadius=round(35 * k), maxRadius=round(60 * k))
    out = []
    h, w = gray.shape
    for cx, cy, r in ([] if found is None else found[0].tolist()):
        hits = n = 0
        for t in range(72):
            a = t * math.pi / 36
            x, y = cx + r * math.cos(a), cy + r * math.sin(a)
            n += 1
            xs, ys = slice(max(0, int(x) - 2), min(w, int(x) + 3)), slice(max(0, int(y) - 2), min(h, int(y) + 3))
            hits += bool((gray[ys, xs] < DARK).any())
        if n and hits / n >= 0.6:
            out.append([round(cx), round(cy), round(r), round(hits / n, 2)])
    return out


def bowties(gray: np.ndarray, dpi: int, min_score: float = 0.6) -> list[list]:
    """Bow-tie valve bodies (gate / LO / LC / bleed valves): two bars joined by crossing diagonals, 26..34 px long and
    ~0.53 as wide at 300 dpi, both orientations. Normalised template match on the ink mask, one hit per 12*k px.
    ponytail: fixed bow-tie proportions; a drawing with fatter valve symbols needs another width ratio here."""
    import cv2
    from PIL import ImageDraw
    k = dpi / 300.0
    ink = (gray < DARK).astype(np.float32)
    hits = []
    for L in (round(n * k) for n in (26, 28, 30, 32, 34)):
        w = round(L * 0.53)
        for t in (1, max(2, round(2 * k))):
            im = Image.new("L", (w + 5, L + 5), 0)
            d = ImageDraw.Draw(im)
            x0, y0, x1, y1 = 2, 2, 2 + w, 2 + L
            for seg in ((x0, y0, x1, y0), (x0, y1, x1, y1), (x0, y0, x1, y1), (x1, y0, x0, y1)):
                d.line(seg, 255, t)
            tv = (np.asarray(im) > 0).astype(np.float32)
            for tm, ori in ((tv, "V"), (np.ascontiguousarray(tv.T), "H")):
                r = cv2.matchTemplate(ink, tm, cv2.TM_CCOEFF_NORMED)
                for y, x in zip(*np.where(r > min_score)):
                    hits.append((float(r[y, x]), x + tm.shape[1] / 2, y + tm.shape[0] / 2, ori))
    keep = []
    for sc, x, y, o in sorted(hits, reverse=True):
        if all(abs(x - q[0]) > 12 * k or abs(y - q[1]) > 12 * k for q in keep):
            keep.append([round(x), round(y), o, round(sc, 2)])
    return keep


def spectacles(gray: np.ndarray, dpi: int) -> list[list]:
    """Spectacle blinds: a small round open ring (hole 2..9 px @300 dpi) standing clear of other ink, with a straight run
    >= 12*k px leaving it along an axis: the stem, or the filled disk and stem of the ○● pair. Text holes have no such
    run; hatching fails the clearance. Returns [[cx, cy, "H"|"V", run_px]]; H = the stem runs horizontally."""
    import cv2
    k = dpi / 300.0
    ink = gray < DARK
    h, w = ink.shape
    n, _, st, cen = cv2.connectedComponentsWithStats((~ink).astype(np.uint8), connectivity=4)
    dark = lambda x, y: 0 <= x < w and 0 <= y < h and ink[int(round(y)), int(round(x))]
    out = []
    for i in range(1, n):
        _, _, bw, bh, area = st[i]
        if not (2 * k <= bw <= 9 * k and 2 * k <= bh <= 9 * k and 0.7 <= bw / bh <= 1.4 and area >= 0.5 * bw * bh):
            continue
        cx, cy = cen[i]
        score = lambda r: sum(dark(cx + r * math.cos(t * math.pi / 12), cy + r * math.sin(t * math.pi / 12)) for t in range(24))
        r = max(((bw + bh) / 4 + d * k for d in (0.5, 1, 1.5)), key=score)
        if score(r) < 20 or score(r + 2.5 * k) > 9:  # a drawn ring standing clear, not a hole in hatching or text
            continue
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            s0, run = r + 1.5 * k, 0
            while run < 60 * k and any(dark(cx + dx * (s0 + run) + dy * o, cy + dy * (s0 + run) + dx * o) for o in (-1, 0, 1)):
                run += 1
            if run >= 12 * k:  # foot: where the stem ends, on the pipe the blind sits in
                out.append([round(cx), round(cy), "H" if dx else "V", run, [round(cx + dx * (s0 + run)), round(cy + dy * (s0 + run))]])
                break
    return out


def blind_box(gray: np.ndarray, cx: float, cy: float, foot: list, dpi: int) -> list[int]:
    """A spectacle blind's whole drawn extent: the ring at (cx, cy), the filled disk beyond it when drawn, the stem to its
    foot, and the flange bars (-| |-) across the pipe either side of the foot, within 16*k px along the pipe."""
    k = dpi / 300.0
    ink = gray < DARK
    h, w = ink.shape
    dark = lambda x, y: 0 <= x < w and 0 <= y < h and ink[int(round(y)), int(round(x))]
    fx, fy = foot
    n = max(1.0, abs(fx - cx) + abs(fy - cy))
    ux, uy = (fx - cx) / n, (fy - cy) / n  # toward the pipe
    r = 5 * k
    xs, ys = [cx - r, cx + r, fx], [cy - r, cy + r, fy]
    dx, dy = cx - ux * 1.8 * r, cy - uy * 1.8 * r  # the filled disk on the far side of the ring
    if dark(dx, dy):
        xs += [dx - r, dx + r]
        ys += [dy - r, dy + r]
    for t in range(-round(16 * k), round(16 * k) + 1):  # a bar crosses the pipe axis with ink on both sides
        bx, by = fx - uy * t, fy + ux * t
        side = lambda sg: sum(dark(bx + sg * ux * o, by + sg * uy * o) for o in range(round(2 * k), round(9 * k)))
        if side(1) >= 4 * k and side(-1) >= 4 * k:
            xs += [bx + ux * 9 * k, bx - ux * 9 * k]
            ys += [by + uy * 9 * k, by - uy * 9 * k]
    return [round(min(xs)), round(min(ys)), round(max(xs)), round(max(ys))]


def check_valve_z(gray: np.ndarray, bbox: list, dpi: int) -> tuple[bool | None, list | None]:
    """A check valve is drawn as a Z: two bars across the pipe joined by a diagonal (with its arrowhead). A butterfly
    valve's slash-and-dot sits between flange bars touching neither, and a flange pair has no diagonal. The window is
    the bbox grown 24*k px along the pipe (read boxes are often off and clip a bar), 4*k across. With the pipe ink that
    enters from the window's ends removed, each neighbouring pair of bars >= 8*k px apart is tested on its own:
    True = a stroke joins them and climbs from one to the other (a diagonal), False = bars but no such pair,
    None = fewer than two bars to judge by. The second value is that Z's sheet bbox (bar to bar, full bar height;
    the Z nearest the read box) when True, else None."""
    import cv2
    k = dpi / 300.0
    g, across = round(24 * k), round(4 * k)
    for axis_h in (True, False):
        (a0, a1), (l0, l1) = ((bbox[1], bbox[3]), (bbox[0], bbox[2])) if axis_h else ((bbox[0], bbox[2]), (bbox[1], bbox[3]))
        r0, c0 = max(0, round(a0 - across)), max(0, round(l0 - g))
        sub = gray[r0: round(a1 + across), c0: round(l1 + g)] if axis_h else gray[c0: round(l1 + g), r0: round(a1 + across)].T
        m = sub < DARK
        h, w = m.shape
        bar_h = a1 - a0
        tall = [c for c in range(w) if m[:, c].sum() >= 0.6 * bar_h]
        if len(tall) < 2 or tall[-1] - tall[0] < 8 * k:
            continue
        cut = m.copy()
        for r in range(h):  # the pipe enters from the window's ends: drop those runs, keep strokes between the bars
            for cols in (range(w), range(w - 1, -1, -1)):
                if not m[r, cols[0]]:
                    continue
                for c in cols:
                    if not m[r, c]:
                        break
                    cut[r, c] = False
        _, lab = cv2.connectedComponents(cut.astype(np.uint8), connectivity=8)
        bars = []  # contiguous tall columns are one bar
        for c in tall:
            if bars and c - bars[-1][1] <= 1:
                bars[-1][1] = c
            else:
                bars.append([c, c])
        zs = []
        for (_, p1), (q0, _) in zip(bars, bars[1:]):  # each neighbouring pair of bars on its own
            if q0 - p1 < 8 * k:
                continue
            for l in set(lab[:, p1].tolist()) & set(lab[:, q0].tolist()) - {0}:
                ys, xs = np.nonzero(lab[:, p1 + 2: q0 - 1] == l)
                third = (q0 - p1 - 3) / 3
                left, right = ys[xs < third], ys[xs >= 2 * third]
                if len(left) and len(right) and abs(left.mean() - right.mean()) >= 0.3 * bar_h:  # a diagonal, not a flange tie
                    zs.append((p1, q0))
        if not zs:
            return False, None
        mid = (l0 + l1) / 2 - c0
        z0, z1 = min(zs, key=lambda z: abs((z[0] + z[1]) / 2 - mid))
        rows = np.flatnonzero(m[:, z0] | m[:, z1])
        q0, q1 = (int(rows[0]), int(rows[-1])) if len(rows) else (0, h - 1)
        box = [c0 + z0, r0 + q0, c0 + z1, r0 + q1] if axis_h else [r0 + q0, c0 + z0, r0 + q1, c0 + z1]
        return True, [int(v) for v in box]
    return None, None


def coverage(pts: list[list[float]], segs: dict, tol: float, boxes: list[list[float]] = ()) -> list[float | None]:
    """Per polyline segment: fraction of its length lying on an extracted ink run of the same axis (within tol px of
    the axis); the stretch inside a symbol box in `boxes` counts as covered (a valve body breaks the run).
    None for a diagonal or very short segment."""
    out = []
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        if abs(y2 - y1) <= tol and abs(x2 - x1) > 2 * tol:
            axis, lo, hi, runs = (y1 + y2) / 2, min(x1, x2), max(x1, x2), segs["H"]
        elif abs(x2 - x1) <= tol and abs(y2 - y1) > 2 * tol:
            axis, lo, hi, runs = (x1 + x2) / 2, min(y1, y2), max(y1, y2), segs["V"]
        else:
            out.append(None)
            continue
        horiz = runs is segs["H"]
        iv = [(s, e) for a, s, e, _ in runs if abs(a - axis) <= tol]
        iv += [(b[0], b[2]) if horiz else (b[1], b[3]) for b in boxes
               if (b[1] <= axis <= b[3] if horiz else b[0] <= axis <= b[2])]
        iv = sorted((max(lo, s), min(hi, e)) for s, e in iv if s < hi and e > lo)
        got, cur = 0.0, lo
        for s, e in iv:
            if e > cur:
                got += e - max(s, cur)
                cur = e
        out.append(round(got / (hi - lo), 3))
    return out


def extract(run: Path) -> tuple[dict, list, list, list]:
    job = json.loads((run / "job.json").read_text()) if (run / "job.json").is_file() else {}
    dpi = int(job.get("dpi") or 600)
    gray = np.asarray(Image.open(run / "pages/s01.png").convert("L"))
    segs, circ, bt, sp = segments(gray, dpi), circles(gray, dpi), bowties(gray, dpi), spectacles(gray, dpi)
    (run / "audit").mkdir(exist_ok=True)
    for name, data in (("ink_segments", segs), ("circles", circ), ("bowties", bt), ("spectacles", sp)):
        (run / f"audit/{name}.json").write_text(json.dumps(data) + "\n")
    print(f"ink_extract: {len(segs['H'])} horizontal + {len(segs['V'])} vertical ink runs, {len(circ)} circles, {len(bt)} bow-ties, {len(sp)} spectacle blinds (dpi {dpi})")
    return segs, circ, bt, sp


def load(run: Path) -> tuple[dict, list, list, list]:
    """The four audit files, extracted once per run."""
    names = ("ink_segments", "circles", "bowties", "spectacles")
    if all((run / f"audit/{f}.json").is_file() for f in names):
        return tuple(json.loads((run / f"audit/{f}.json").read_text()) for f in names)
    return extract(run)


def bubble_snaps(items: list[dict], circ: list, k: float) -> list[tuple[str, list[int]]]:
    """(item id, circle box) for each read instrument whose box sits off its drawn bubble. Circles and instruments
    pair one to one, nearest centres first, within 1.5 radii; a box centred within 0.2 radii of its bubble is left alone."""
    insts = [it for it in items if it.get("category") == "instrument" and it.get("bbox_px")]
    ctr = lambda b: ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
    pairs = sorted((math.dist(ctr(it["bbox_px"]), c[:2]), i, j) for i, it in enumerate(insts) for j, c in enumerate(circ)
                   if math.dist(ctr(it["bbox_px"]), c[:2]) <= 1.5 * c[2] + 4 * k)
    used_i, used_j, out = set(), set(), []
    for dist, i, j in pairs:
        if i in used_i or j in used_j:
            continue
        used_i.add(i); used_j.add(j)
        cx, cy, r = circ[j][:3]
        box = [round(cx - r), round(cy - r), round(cx + r), round(cy + r)]
        if dist > 0.2 * r:  # 15-20 px off a 45 px bubble seen on real sheets; a few px is reading noise
            out.append((insts[i]["id"], box))
    return out


def missing(run: Path, items: list[dict]) -> list[dict]:
    """What the ink shows that the read items do not, inside the job's detection window (title block / logos lie
    outside it). Each finding: {"kind", "px", ...}
      circle      instrument-sized circle no item (or folded tag bubble) covers        + "r"
      valve       bow-tie valve body no valve / special item covers                    + "ori", "score"
      blind       spectacle blind no blind item covers                                 + "ori"
      check_type  item read as check valve with no drawn Z (possibly butterfly)        + "item_id"
      check_box   check valve whose read box misses its drawn Z (IoU < 0.4)            + "item_id", "box"
      blind_box   read spectacle blind whose box leaves out part of its drawn extent    + "item_id", "box" (the union)
      inst_box    read instrument whose box centre sits > 0.2 r off its drawn bubble    + "item_id", "box" (the circle's)
    """
    _, circ, bt, sp = load(run)
    job = json.loads((run / "job.json").read_text()) if (run / "job.json").is_file() else {}
    dpi = int(job.get("dpi") or 600)
    k = dpi / 300.0
    win = ((job.get("text_layer") or {}).get("s01") or {}).get("detect_window")
    grow = lambda b, d: [b[0] - d, b[1] - d, b[2] + d, b[3] + d]
    inside = lambda c, b: b[0] <= c[0] <= b[2] and b[1] <= c[1] <= b[3]
    in_win = lambda c: not win or inside(c, win)
    boxes = lambda keep, d: [grow(it["bbox_px"], d) for it in items if it.get("bbox_px") and keep(it)]
    owned = boxes(lambda it: True, 10 * k) + [grow(it["attributes"]["tag_bubble_bbox_px"], 10 * k) for it in items
                                              if (it.get("attributes") or {}).get("tag_bubble_bbox_px")]
    valves = boxes(lambda it: it.get("category") in ("valve", "special"), 6 * k)
    blinds = boxes(lambda it: re.search(r"blind|spectacle", str(it.get("type") or ""), re.I), 10 * k)
    snaps = bubble_snaps(items, circ, k)
    owned += [grow(b, 10 * k) for _, b in snaps]  # an offset box's own bubble is not a missed instrument
    out = [{"kind": "inst_box", "px": [(b[0] + b[2]) // 2, (b[1] + b[3]) // 2], "item_id": i, "box": b} for i, b in snaps]
    out += [{"kind": "circle", "px": [cx, cy], "r": r} for cx, cy, r, _ in circ if in_win((cx, cy)) and not any(inside((cx, cy), b) for b in owned)]
    out += [{"kind": "valve", "px": [cx, cy], "ori": o, "score": sc} for cx, cy, o, sc in bt if in_win((cx, cy)) and not any(inside((cx, cy), b) for b in valves)]
    out += [{"kind": "blind", "px": [cx, cy], "ori": o, "foot": foot} for cx, cy, o, _, foot in sp if in_win((cx, cy)) and not any(inside((cx, cy), b) for b in blinds)]
    if (run / "pages/s01.png").is_file():
        gray = np.asarray(Image.open(run / "pages/s01.png").convert("L"))
        blind_items = [it for it in items if it.get("bbox_px") and re.search(r"blind|spectacle", str(it.get("type") or ""), re.I)]
        for cx, cy, _, _, foot in sp:  # a read blind's box takes in the whole drawn blind, flange bars included
            it = next((it for it in blind_items if inside((cx, cy), grow(it["bbox_px"], 10 * k))), None)
            if it:
                full = blind_box(gray, cx, cy, foot, dpi)
                b = it["bbox_px"]
                box = [min(b[0], full[0]), min(b[1], full[1]), max(b[2], full[2]), max(b[3], full[3])]
                if box != b:
                    out.append({"kind": "blind_box", "px": [cx, cy], "item_id": it["id"], "box": box})
        for it in items:
            if "check" not in str(it.get("type") or "").lower() or not it.get("bbox_px"):
                continue
            b = it["bbox_px"]
            z, zb = check_valve_z(gray, b, dpi)
            c = [round((b[0] + b[2]) / 2), round((b[1] + b[3]) / 2)]
            if z is False:
                out.append({"kind": "check_type", "px": c, "item_id": it["id"]})
            elif z and _iou(b, zb) < 0.4:
                out.append({"kind": "check_box", "px": c, "item_id": it["id"], "box": zb})
    return out


def _iou(a: list, b: list) -> float:
    ix, iy = max(0, min(a[2], b[2]) - max(a[0], b[0])), max(0, min(a[3], b[3]) - max(a[1], b[1]))
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - ix * iy
    return ix * iy / u if u > 0 else 0.0


def _selfcheck() -> None:
    from PIL import ImageDraw
    im = Image.new("L", (900, 600), 255)
    d = ImageDraw.Draw(im)
    d.line([(50, 100), (800, 100)], fill=0, width=3)      # pipe, horizontal
    d.line([(400, 100), (400, 500)], fill=0, width=5)     # pipe, vertical, thicker
    d.text((100, 300), "8\"-PL-21-007003", fill=0)        # text: too short to be a run
    d.ellipse([600, 250, 690, 340], outline=0, width=3)   # bubble r 45
    g = np.asarray(im)
    s = segments(g, 300)
    assert len(s["H"]) == 1 and abs(s["H"][0][0] - 100) <= 1 and s["H"][0][3] == 3, s["H"]
    v = [r for r in s["V"] if r[2] - r[1] > 300]
    assert len(v) == 1 and abs(v[0][0] - 400) <= 1 and v[0][3] == 5, s["V"]
    c = circles(g, 300)
    assert len(c) == 1 and abs(c[0][0] - 645) <= 3 and abs(c[0][1] - 295) <= 3, c
    cov = coverage([[60, 100], [790, 100], [790, 400]], s, 4)
    assert cov[0] > 0.95 and cov[1] == 0.0, cov
    assert coverage([[790, 100], [790, 400]], s, 4, [[780, 90, 800, 400]]) == [1.0]  # inside a symbol box: covered
    bt = bowties(g, 300)
    assert bt == [], bt  # pipes, text and a bubble are not valves
    d.line([(200, 450), (200, 480)], fill=0); d.line([(200, 510), (200, 540)], fill=0)  # vertical pipe with a valve gap
    for seg in ((192, 480, 208, 480), (192, 510, 208, 510), (192, 480, 208, 510), (208, 480, 192, 510)):
        d.line(seg, fill=0, width=2)
    bt = bowties(np.asarray(im), 300)
    assert len(bt) == 1 and abs(bt[0][0] - 200) <= 3 and abs(bt[0][1] - 495) <= 3 and bt[0][2] == "V", bt
    z = Image.new("L", (200, 60), 255)
    d = ImageDraw.Draw(z)
    d.line([(0, 30), (60, 30)], fill=0, width=2); d.line([(90, 30), (199, 30)], fill=0, width=2)
    d.line([(60, 22), (60, 38)], fill=0, width=2); d.line([(90, 22), (90, 38)], fill=0, width=2)
    d.line([(60, 22), (90, 38)], fill=0, width=2)                   # Z: diagonal joins the two bars
    d.line([(140, 22), (140, 38)], fill=0, width=2); d.line([(170, 22), (170, 38)], fill=0, width=2)
    d.line([(149, 25), (161, 35)], fill=0, width=2); d.ellipse([152, 27, 158, 33], fill=0)  # butterfly between flanges
    zg = np.asarray(z)
    ok, zb = check_valve_z(zg, [50, 22, 80, 38], 300)  # box read off to the left: the Z's own box comes back
    assert ok is True and abs(zb[0] - 60) <= 2 and abs(zb[2] - 90) <= 2 and abs(zb[1] - 22) <= 2 and abs(zb[3] - 38) <= 2, zb
    assert check_valve_z(zg, [138, 22, 172, 38], 300) == (False, None)
    sb = Image.new("L", (200, 80), 255)
    d = ImageDraw.Draw(sb)
    d.ellipse([20, 10, 29, 19], fill=0); d.ellipse([20, 19, 29, 28], outline=0); d.line([(24, 28), (24, 60)], fill=0)  # ○● pair on a stem
    d.ellipse([80, 36, 88, 44], outline=0); d.line([(88, 40), (120, 40)], fill=0)                               # single ring + stem
    d.text((150, 30), "o O 0", fill=0)                                                                         # text: no stem
    found = sorted((x, y, o, foot) for x, y, o, _, foot in spectacles(np.asarray(sb), 300))
    assert len(found) == 2 and abs(found[0][0] - 24) <= 2 and found[0][2] == "V" and abs(found[1][0] - 84) <= 2 and found[1][2] == "H", found
    assert abs(found[0][3][1] - 61) <= 2 and abs(found[1][3][0] - 121) <= 2, found  # feet at the stems' ends
    fb = Image.new("L", (120, 120), 255)
    d = ImageDraw.Draw(fb)
    d.line([(60, 0), (60, 50)], fill=0); d.line([(60, 66), (60, 119)], fill=0)        # vertical pipe broken at 50..66
    d.line([(52, 50), (68, 50)], fill=0); d.line([(52, 66), (68, 66)], fill=0)        # flange bars -| |-
    d.ellipse([20, 54, 28, 62], outline=0); d.line([(28, 58), (60, 58)], fill=0)      # ring + stem into the gap
    bx = blind_box(np.asarray(fb), 24, 58, [60, 58], 300)
    assert bx[0] <= 20 and bx[1] <= 50 and bx[2] >= 68 and bx[3] >= 66, bx           # ring, stem and both bars
    tags = [{"id": "A", "category": "instrument", "bbox_px": [130, 40, 220, 130]},   # read 30 px right, 20 px low of its bubble
            {"id": "B", "category": "instrument", "bbox_px": [403, 2, 493, 92]}]      # 4 px off: reading noise
    assert bubble_snaps(tags, [[145, 65, 45, 1.0], [445, 45, 45, 1.0]], 1.0) == [("A", [100, 20, 190, 110])]
    print("ink_extract selfcheck OK")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selfcheck"]:
        _selfcheck()
    elif len(sys.argv) == 2:
        extract(Path(sys.argv[1]).resolve())
    else:
        sys.exit(__doc__)
