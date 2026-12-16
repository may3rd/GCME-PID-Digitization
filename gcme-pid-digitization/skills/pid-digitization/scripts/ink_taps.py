#!/usr/bin/env python3
"""Step 6c ink taps (deterministic, after the hold re-read): connect each field instrument that nothing connects yet
(PI, PT, LG, LT, TI...) by following its drawn tap line on the 300 DPI sheet.

From the bubble, every solid line leaving it (ink on a ring just outside the bubble) is walked pixel by pixel; at a corner it turns; through a
valve or other inline body (bridle isolation valves) it jumps across the body's box and goes on. It stops where it meets
  a traced pipe          -> a tee is spliced into that pipe there and the tube runs tee -> valves -> instrument
  an equipment outline   -> the tube runs equipment -> valves -> instrument
Anything else (another bubble, a dashed signal, paper, text) connects nothing. Tubes are added to
lines/connections.json signals as impulse_tube with basis "ink tap"; audit/ink_taps.json logs every instrument tried.

  python3 ink_taps.py RUN_DIR
  python3 ink_taps.py --selfcheck
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from clean_and_finalize import outline_dist  # noqa: E402
from recover_floating import insert_tee  # noqa: E402
import ink_extract  # noqa: E402
from run_pipeline import pt_poly_proj  # noqa: E402

DARK = 160


def walk(ink: np.ndarray, p: tuple[float, float], d: tuple[int, int], gap: int) -> tuple[tuple[int, int], int]:
    """Follow a straight run of ink from p along d, re-centring by 1 px across it and bridging gaps up to `gap` px.
    Returns (last ink point, length)."""
    h, w = ink.shape
    x, y = int(round(p[0])), int(round(p[1]))
    last, n, miss = (x, y), 0, 0
    while 0 <= x < w and 0 <= y < h and n < 4000:
        x, y = x + d[0], y + d[1]
        hit = None
        for o in (0, 1, -1):
            qx, qy = x + o * abs(d[1]), y + o * abs(d[0])
            if 0 <= qx < w and 0 <= qy < h and ink[qy, qx]:
                hit = (qx, qy)
                break
        if hit:
            x, y = hit
            last, miss = hit, 0
        else:
            miss += 1
            if miss > gap:
                break
        n += 1
    return last, abs(last[0] - p[0]) + abs(last[1] - p[1])


def trace_tap(ink, inst: dict, pipes: list[dict], bodies: list[dict], equips: list[dict], others: list[dict], k: float,
              circles: list | None = None):
    """(target, chain of body ids, path) for one instrument, or None. target = ("pipe", pipe, point) | ("equip", item).
    circles: drawn bubbles [[cx, cy, r, ...]] (ink_extract); the one nearest the read box is the ring's centre."""
    b = inst["bbox_px"]
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    rr = max(b[2] - b[0], b[3] - b[1]) / 2
    c = min(circles or [], key=lambda c: math.dist(c[:2], (cx, cy)), default=None)
    if c and math.dist(c[:2], (cx, cy)) <= 0.6 * c[2]:  # a read box can sit off its bubble
        cx, cy, rr = c[0], c[1], c[2]
    grow = lambda bb, t: [bb[0] - t, bb[1] - t, bb[2] + t, bb[3] + t]
    inside = lambda q, bb: bb[0] <= q[0] <= bb[2] and bb[1] <= q[1] <= bb[3]
    r = rr + 3 * k
    hits = []  # every line leaving the bubble: ink on a ring just outside it, one per run of hits
    n = int(2 * math.pi * r / 0.7)  # ring points 0.7 px apart: a 1 px line is never stepped over
    h, w = ink.shape
    dark = lambda x, y: ink[max(0, y - 1):min(h, y + 2), max(0, x - 1):min(w, x + 2)].any()
    for i in range(n):
        a = 360.0 * i / n
        q = (cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a)))
        if 0 <= int(q[1]) < h and 0 <= int(q[0]) < w and dark(int(round(q[0])), int(round(q[1]))):
            if hits and a - hits[-1][-1][0] <= 3:
                hits[-1].append((a, q))
            else:
                hits.append([(a, q)])
    if len(hits) > 1 and hits[0][0][0] == 0 and hits[-1][-1][0] >= 357:  # a run across 0 degrees
        hits[0] = hits.pop() + hits[0]
    axis = lambda a: ((1 if math.cos(math.radians(a)) > 0 else -1, 0) if abs(math.cos(math.radians(a))) > abs(math.sin(math.radians(a)))
                      else (0, 1 if math.sin(math.radians(a)) > 0 else -1))
    for run_ in hits:  # the run's point whose straight walk outward is longest: the line itself, not ink beside it
        ln0, start, d = max(((walk(ink, q, axis(a), 0)[1], q, axis(a)) for a, q in run_), key=lambda t: t[0])
        if ln0 < 4 * k:
            continue
        pos, dd, path, chain, total = start, d, [list(map(round, start))], [], 0.0
        for _ in range(10):
            end, ln = walk(ink, pos, dd, round(2 * k))
            total += ln
            if total > 700 * k:
                break
            for s_ in range(0, int(ln) + 1):  # the first point of this leg on a traced pipe (a thick pipe is walked through)
                q = (pos[0] + dd[0] * s_, pos[1] + dd[1] * s_)
                near_pipe = [(pt_poly_proj(q[0], q[1], p["path_px"]), p) for p in pipes]
                near_pipe = [(r_, p) for r_, p in near_pipe if r_[0] <= 3 * k]
                if near_pipe:
                    r_, p = min(near_pipe, key=lambda t: t[0][0])
                    path.append([round(q[0]), round(q[1])])
                    return ("pipe", p, r_), chain, path
            path.append(list(end))
            eq = [e for e in equips if outline_dist(end, e) <= 4 * k]
            if eq:
                return ("equip", eq[0]), chain, path
            ahead = (end[0] + dd[0] * 3 * k, end[1] + dd[1] * 3 * k)
            body = next((v for v in bodies if v["id"] not in chain and inside(ahead, grow(v["bbox_px"], 3 * k))), None)
            if body:  # a bridle / root valve: across its box and on
                chain.append(body["id"])
                vb = body["bbox_px"]
                far = (vb[2] if dd[0] > 0 else vb[0] if dd[0] < 0 else end[0], vb[3] if dd[1] > 0 else vb[1] if dd[1] < 0 else end[1])
                pos = (far[0] + dd[0] * 2 * k, far[1] + dd[1] * 2 * k)
                for s in range(round(6 * k)):  # the line resumes just past the body
                    q = (int(pos[0] + dd[0] * s), int(pos[1] + dd[1] * s))
                    if 0 <= q[1] < ink.shape[0] and 0 <= q[0] < ink.shape[1] and ink[q[1], q[0]]:
                        pos = q
                        break
                else:
                    break
                continue
            if any(inside(ahead, grow(o["bbox_px"], 2 * k)) for o in others):
                break  # into another bubble: not a process tap
            turns = [(walk(ink, end, t, 0)[1], t) for t in ((dd[1], dd[0]), (-dd[1], -dd[0]))]
            ln, t = max(turns)
            if ln < 6 * k:
                break
            pos, dd = end, t
    return None


def ink_taps_for_run(run: Path) -> dict:
    items = json.loads((run / "symbols/items.json").read_text())
    conn = json.loads((run / "lines/connections.json").read_text())
    dpi = int(json.loads((run / "job.json").read_text()).get("dpi") or 600)
    k = dpi / 300.0
    ink = np.asarray(Image.open(run / "pages/s01.png").convert("L")) < DARK
    circles = ink_extract.load(run)[1]
    pipes = [p for p in conn.get("pipes", []) if len(p.get("path_px") or []) >= 2]
    on_pipe = {n for p in pipes for n in p["nodes"]}
    sig = conn.setdefault("signals", [])
    tubed = {s.get(e) for s in sig if s.get("signal_type") == "impulse_tube" for e in ("from_item", "to_item")}
    insts = [it for it in items if it.get("category") == "instrument" and it.get("bbox_px") and it.get("tag")]
    bodies = [it for it in items if it.get("bbox_px") and (it.get("category") == "valve" or (it.get("category") == "special" and it.get("type") != "nozzle"))]
    equips = [it for it in items if it.get("category") == "equipment" and it.get("bbox_px")]
    tees = conn.setdefault("tees", [])
    by_id = {it["id"]: it for it in items}
    node_px = lambda n: ([(by_id[n]["bbox_px"][0] + by_id[n]["bbox_px"][2]) / 2, (by_id[n]["bbox_px"][1] + by_id[n]["bbox_px"][3]) / 2] if n in by_id
                         else next((t["px"] for t in tees if t["tee_id"] == n), None))
    log, added = [], 0
    for inst in insts:
        if inst["id"] in tubed or inst["id"] in on_pipe:
            continue
        got = trace_tap(ink, inst, pipes, bodies, equips, [o for o in insts if o is not inst], k, circles)
        if not got:
            log.append({"instrument": inst["id"], "tag": inst["tag"], "result": "no tap line to a pipe or equipment"})
            continue
        target, chain, path = got
        if target[0] == "pipe":
            p, (d, s_pos, q) = target[1], target[2]
            tid = f"T{max((int(t['tee_id'][1:]) for t in tees if t['tee_id'][1:].isdigit()), default=0) + 1:02d}"
            tees.append({"tee_id": tid, "px": [round(q[0]), round(q[1])], "run_line": p["line_id"], "branch_lines": [], "status": "OK",
                         "hold_reason": "", "basis": f"ink tap of {inst['tag']}"})
            insert_tee(p, tid, s_pos, node_px)
            start = tid
        else:
            start = target[1]["id"]
        hops = [start] + chain[::-1] + [inst["id"]]
        for u, v in zip(hops, hops[1:]):
            sig.append({"id": f"s01-TAP{len(sig) + 1:02d}", "signal_type": "impulse_tube", "meaning": "non-pipe instrument connection (ink tap)",
                        "from_item": u, "to_item": v, "path_px": path[::-1] if u == start else [], "status": "OK", "hold_reason": "", "basis": "ink tap"})
        added += 1
        log.append({"instrument": inst["id"], "tag": inst["tag"], "result": f"{target[0]} {start}", "via": chain})
    (run / "lines/connections.json").write_text(json.dumps(conn, indent=2) + "\n")
    (run / "audit").mkdir(exist_ok=True)
    f = run / "audit/ink_taps.json"  # run twice (before R23, after the hold re-read): keep the first pass's joins
    tried = {e["instrument"] for e in log}
    old = [e for e in (json.loads(f.read_text()) if f.is_file() else []) if e.get("instrument") not in tried]
    f.write_text(json.dumps(old + log, indent=1) + "\n")
    return {"tried": len(log), "connected": added}


def selfcheck() -> None:
    from PIL import ImageDraw
    im = Image.new("L", (200, 200), 255)
    d = ImageDraw.Draw(im)
    d.line([(0, 150), (199, 150)], fill=0, width=2)       # pipe
    d.ellipse([80, 20, 120, 60], outline=0)                # PI bubble
    d.line([(100, 60), (100, 90)], fill=0)                 # stem down
    d.line([(100, 106), (100, 150)], fill=0)               # stem on below the root valve
    ink = np.asarray(im) < DARK
    inst = {"id": "PI", "tag": "PI-1", "bbox_px": [80, 20, 120, 60]}
    valve = {"id": "V", "bbox_px": [94, 90, 106, 106]}
    pipe = {"line_id": "L1", "nodes": ["A", "B"], "path_px": [[0, 150], [199, 150]]}
    got = trace_tap(ink, inst, [pipe], [valve], [], [], 1.0)
    assert got and got[0][0] == "pipe" and got[1] == ["V"], got
    im2 = Image.new("L", (200, 200), 255)
    ImageDraw.Draw(im2).ellipse([80, 20, 120, 60], outline=0)  # a bubble with nothing drawn from it
    assert trace_tap(np.asarray(im2) < DARK, inst, [pipe], [valve], [], [], 1.0) is None
    print("ink_taps selfcheck OK")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Step 6c ink taps: connect instruments by their drawn tap lines.")
    ap.add_argument("run", nargs="?")
    ap.add_argument("--selfcheck", action="store_true")
    a = ap.parse_args()
    if a.selfcheck:
        selfcheck()
    else:
        print("Step 6c ink taps:", json.dumps(ink_taps_for_run(Path(a.run))))
