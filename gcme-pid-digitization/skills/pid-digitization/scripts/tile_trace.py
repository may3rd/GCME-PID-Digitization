#!/usr/bin/env python3
"""Step 6c (before R23 recovery): tile trace check at the detection tiles' resolution (300 DPI), after the full-sheet trace on the 150 DPI
preview. One model call per tile. The model sees the tile, the traced pipes crossing it and the inline items it owns,
and returns:
  pipe_checks   per listed pipe, the listed inline items it really passes through in this tile, in order. The pipe's
                interior inline nodes in this tile are made to match: an item it does not pass is taken off (R23
                re-attaches it later), a missing one is put in at its place along the path. Tees and ends are untouched.
  pipes / instrument_connections / signals   lines the full-sheet trace missed (merged like R23 recovery; a pipe
                that repeats an existing one is skipped)
  size_callouts printed sizes with the point their leader touches: a reducer callout (AxB) at a reducer and a size at a
                valve body become that item's size_as_drawn; any other size goes to lines/reread.json size_callouts
                (R35 seed). Never overwrites a size read before.
A tile whose call fails is skipped (logged); the rest still apply. Raw replies: audit/tile_trace/raw.json.

  python3 tile_trace.py RUN_DIR --provider P [--model M]
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import re
from pathlib import Path

from PIL import Image

from recover_floating import apply_crop_results, insert_tee, item_center
from run_pipeline import PROVIDER_ENV_VARS, call_vision_provider, load_provider_key, pt_poly_proj

Image.MAX_IMAGE_PIXELS = None
INLINE = ("valve", "special")
AXB = re.compile(r"[xX×]")


def clip_to_tile(pts: list[list[int]], ox: int, oy: int, w: int, h: int) -> list[list[int]]:
    """Tile-local polyline vertices of the part of a sheet polyline inside the tile (segments clipped to the box)."""
    out = []
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        t0, t1 = 0.0, 1.0
        dx, dy = x2 - x1, y2 - y1
        ok = True
        for p, q in ((-dx, x1 - ox), (dx, ox + w - x1), (-dy, y1 - oy), (dy, oy + h - y1)):
            if p == 0:
                if q < 0: ok = False; break
                continue
            r = q / p
            if p < 0: t0 = max(t0, r)
            else: t1 = min(t1, r)
        if not ok or t0 > t1:
            continue
        a = [round(x1 + t0 * dx - ox), round(y1 + t0 * dy - oy)]
        b = [round(x1 + t1 * dx - ox), round(y1 + t1 * dy - oy)]
        if not out or out[-1] != a:
            out.append(a)
        out.append(b)
    return out


def owner_tile(c, tiles) -> int:
    """Index of the tile whose centre is nearest c among tiles containing c (every item has one owner)."""
    inn = [i for i, t in enumerate(tiles) if t["origin_px"][0] <= c[0] < t["origin_px"][0] + t["size_px"][0]
           and t["origin_px"][1] <= c[1] < t["origin_px"][1] + t["size_px"][1]]
    ctr = lambda t: (t["origin_px"][0] + t["size_px"][0] / 2, t["origin_px"][1] + t["size_px"][1] / 2)
    return min(inn, key=lambda i: math.dist(c, ctr(tiles[i])), default=-1)


def build_prompt(w: int, h: int, dpi: int, pipes: list[dict], inline: list[dict]) -> str:
    return f"""You are checking a pipe trace on one **{dpi} DPI** tile ({w}x{h} px) of a P&ID. A full-sheet trace was
made on a 150 DPI preview, so it can put a pipe on the wrong one of two close parallel lines (for example a control-valve
bypass beside its main line), miss small lines (3/4" drains and vents, small bypasses, PSV inlets and outlets), and put
valves on the wrong pipe. All coordinates below and in your reply are in this tile's pixels.

Traced pipes crossing this tile (id, printed line number, path inside the tile):
{json.dumps(pipes, indent=1)}

Inline items inside this tile (id, type, tag, centre):
{json.dumps(inline, indent=1)}

Return ONLY valid JSON:
{{
  "pipe_checks": [{{"pipe_id": "s01-L01", "items_in_order": ["s01-I012", "s01-I013"], "note": "short"}}],
  "pipes": [{{"id": "TP01", "line_number": "exact printed text or null", "size": "4\\" or null", "flow_status": "ARROW_CONFIRMED|INFERRED|HOLD", "flow_basis": "short", "polyline_crop_px": [[x, y], [x2, y2]]}}],
  "instrument_connections": [{{"id": "TIC01", "from_hint": "equipment tag or pipe", "to_tag": "exact instrument tag", "path_crop_px": [[x, y], [x2, y2]]}}],
  "signals": [{{"id": "TS01", "from_tag": "FIC 0702", "to_tag": "FV 0702", "signal_type": "electrical", "path_crop_px": [[x, y], [x2, y2]]}}],
  "size_callouts": [{{"text": "8\\"x10\\"", "at_crop_px": [x, y]}}]
}}
Rules:
1. `pipe_checks`: one entry for EVERY listed pipe. `items_in_order` = the listed inline items this pipe's drawn line
   really passes through inside this tile, in the order the path above runs, including an item where the pipe ends
   (a PSV body, a blind). Use only listed item ids. An item on a parallel line, a bypass or a branch is NOT on this pipe.
2. `pipes`: only drawn process lines that no listed pipe covers. Follow the line to its real ends inside the tile
   (or the tile edge). Never bridge empty paper. A pipe ends at a PSV body, an equipment nozzle, a blind, an off-page box.
3. `instrument_connections` / `signals`: only drawn lines; never link items by being near each other.
4. `size_callouts`: every printed size callout (`8"x10"`, `6"X4"`, `4"`, `3/4"`) that is not part of a line number,
   with `at_crop_px` = the point its leader arrow touches, or the item it is printed on.
5. Dense areas: a crossing with no junction dot is not a joint, so keep each line straight through it on its own x or y;
   never switch to a close parallel line. Dashed lines are signals, not pipes. Revision clouds, borders, leaders and
   text underlines are not lines.
Use empty lists when nothing applies."""


def apply_pipe_checks(conn: dict, items: list[dict], checks: list[tuple[dict, list[str], set[str]]], end_tol: float = 20.0) -> list[dict]:
    """checks: (pipe, items_in_order from the model, ids listed to the model for this tile). Returns the change log.
    end_tol: px; an item this close to either end of the pipe's path is never taken off."""
    by_id = {it["id"]: it for it in items}
    tees = {t["tee_id"]: t for t in conn.get("tees", [])}
    node_px = lambda n: item_center(by_id[n]) if n in by_id else (tees[n]["px"] if n in tees else None)
    log = []
    for p, said, listed in checks:
        ns = p.get("nodes") or []
        cur = {n for n in ns[1:-1] if n in listed}
        want = [n for n in said if n in listed and n not in (ns[0], ns[-1])]
        path = p.get("path_px") or []
        at_end = lambda n: path and node_px(n) and min(math.dist(node_px(n), path[0]), math.dist(node_px(n), path[-1])) <= end_tol
        drop = {n for n in cur - set(want) if not at_end(n)}  # an item at the path's end (PSV, blind) bounds the pipe: kept
        add = [n for n in want if n not in cur]
        if not drop and not add:
            continue
        p["nodes"] = [n for n in ns if n not in drop]
        for n in add:
            q = node_px(n)
            insert_tee(p, n, pt_poly_proj(q[0], q[1], p["path_px"])[1], node_px)
        sz = p.get("size") or ""
        p["edge_sizes"] = [{"size": sz, "status": "OK" if sz else "HOLD", "basis": "parsed_from_line_no" if sz else "size pending review"}
                           for _ in range(len(p["nodes"]) - 1)]
        log.append({"pipe": p["line_id"], "removed": sorted(drop), "added": add})
    return log


def apply_size_callouts(run: Path, items: list[dict], calls: list[tuple[str, list[float]]], dpi: int) -> list[dict]:
    k = dpi / 300.0
    grow = lambda b, d: [b[0] - d, b[1] - d, b[2] + d, b[3] + d]
    inside = lambda c, b: b[0] <= c[0] <= b[2] and b[1] <= c[1] <= b[3]
    log, rest = [], []
    for text, at in calls:
        text = str(text or "").strip()
        if not text or not at:
            continue
        if AXB.search(text):
            reds = [it for it in items if "reducer" in str(it.get("type") or "").lower() and it.get("bbox_px")]
            hit = [r for r in reds if inside(at, grow(r["bbox_px"], 15 * k))]
            if not hit:
                near = sorted(reds, key=lambda r: math.dist(at, item_center(r)))
                hit = near[:1] if near and math.dist(at, item_center(near[0])) <= 60 * k and (len(near) == 1 or math.dist(at, item_center(near[1])) > 2 * math.dist(at, item_center(near[0]))) else []
        else:
            hit = [it for it in items if it.get("category") in INLINE and it.get("bbox_px") and inside(at, grow(it["bbox_px"], 10 * k))]
        if len(hit) == 1:
            a = hit[0].setdefault("attributes", {})
            used = not a.get("size_as_drawn")
            if used:
                a["size_as_drawn"], a["size_source"] = text, "tile trace size callout"
            log.append({"text": text, "at": at, "item": hit[0]["id"], "used": used})
        elif not AXB.search(text):
            rest.append({"id": f"TC{len(rest) + 1:03d}", "text": text, "leader_end_px": at})
            log.append({"text": text, "at": at, "item": None, "used": "reread.json size_callouts"})
        else:
            log.append({"text": text, "at": at, "item": None, "used": False})
    if rest:
        rr = run / "lines/reread.json"
        d = json.loads(rr.read_text()) if rr.is_file() else {}
        d["size_callouts"] = [c for c in d.get("size_callouts", []) if not str(c.get("id", "")).startswith("TC")] + rest
        rr.write_text(json.dumps(d, indent=2) + "\n")
    return log


def tile_trace_for_run(run: Path, provider: str, model: str = "") -> dict:
    items = json.loads((run / "symbols/items.json").read_text())
    conn = json.loads((run / "lines/connections.json").read_text())
    tiles = json.loads((run / "pages/tiles.json").read_text())
    dpi = int(json.loads((run / "job.json").read_text()).get("dpi") or 600)
    gray = Image.open(run / "pages/s01.png").convert("L")
    api_key = load_provider_key(provider) if provider in PROVIDER_ENV_VARS else ""

    owner = {it["id"]: owner_tile(item_center(it), tiles) for it in items
             if it.get("category") in INLINE and it.get("type") != "nozzle" and it.get("bbox_px")}
    jobs = []
    for i, t in enumerate(tiles):
        (ox, oy), (w, h) = t["origin_px"], t["size_px"]
        inl = [it for it in items if owner.get(it["id"]) == i]
        pl = []
        for p in conn.get("pipes", []):
            loc = clip_to_tile(p.get("path_px") or [], ox, oy, w, h)
            if len(loc) >= 2:
                pl.append({"id": p["line_id"], "line_number": p.get("line_no") or None, "path": loc})
        if not inl:  # ponytail: a tile owning no inline item is not checked (21-0011: 2 such tiles came back empty); its missed stubs and size callouts go unchecked. Upgrade: keep tiles with ink_extract findings
            continue
        jobs.append({"idx": i, "origin": (ox, oy), "scale": 1.0, "path": run / t["file"], "pipes": pl,
                     "listed": {it["id"] for it in inl},
                     "prompt": build_prompt(w, h, dpi, pl, [{"id": it["id"], "type": it.get("type"), "tag": it.get("tag") or None,
                                                           "px": [round(item_center(it)[0] - ox), round(item_center(it)[1] - oy)]} for it in inl])})

    def run_job(j):
        try:
            res = call_vision_provider(provider, api_key, j["prompt"], j["path"], high_reasoning=True, model=model)
            parsed = res["parsed"] if isinstance(res.get("parsed"), dict) else {}
            return {"job": j, "parsed": parsed, "usage": res.get("usage") or {}}
        except SystemExit:
            raise
        except Exception as e:  # this tile is skipped; the full-sheet trace stands there
            print(f"[6c] tile {Path(j['path']).stem} skipped: {e!r}", flush=True)
            return {"job": j, "parsed": {}, "usage": {}, "hold": f"{type(e).__name__}: {e}"}

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(6, len(jobs)))) as ex:
        results = list(ex.map(run_job, jobs))
    out = run / "audit/tile_trace"
    out.mkdir(parents=True, exist_ok=True)
    (out / "raw.json").write_text(json.dumps([{"tile": Path(r["job"]["path"]).name, "origin": r["job"]["origin"], "parsed": r["parsed"], "hold": r.get("hold")} for r in results], indent=1) + "\n")

    by_lid = {p["line_id"]: p for p in conn.get("pipes", [])}
    checks = [(by_lid[c["pipe_id"]], c.get("items_in_order") or [], r["job"]["listed"])
              for r in results for c in r["parsed"].get("pipe_checks") or [] if c.get("pipe_id") in by_lid]
    check_log = apply_pipe_checks(conn, items, checks, 20 * dpi / 300)
    calls = [(c.get("text"), [r["job"]["origin"][0] + c["at_crop_px"][0], r["job"]["origin"][1] + c["at_crop_px"][1]])
             for r in results for c in r["parsed"].get("size_callouts") or [] if len(c.get("at_crop_px") or []) == 2]
    size_log = apply_size_callouts(run, items, calls, dpi)
    (run / "symbols/items.json").write_text(json.dumps(items, indent=2) + "\n")
    added = apply_crop_results(run, items, conn, results, gray, dpi / 600.0)  # writes lines/connections.json
    summary = {"tiles": len(jobs), "skipped": sum(1 for r in results if r.get("hold")), "pipes_changed": len(check_log),
               "added_pipes": added[0], "added_tubes": added[1], "added_signals": added[2],
               "size_callouts_used": sum(1 for s in size_log if s["used"]),
               "cost": round(sum((r["usage"].get("cost") or 0.0) for r in results), 6)}
    (out / "applied.json").write_text(json.dumps({"summary": summary, "pipe_checks": check_log, "size_callouts": size_log}, indent=1) + "\n")
    print("Step 6c tile trace:", json.dumps(summary), flush=True)
    return summary


def _selfcheck() -> None:
    assert clip_to_tile([[0, 50], [300, 50]], 100, 0, 100, 100) == [[0, 50], [100, 50]]
    assert clip_to_tile([[0, 500], [300, 500]], 100, 0, 100, 100) == []
    tiles = [{"origin_px": [0, 0], "size_px": [100, 100]}, {"origin_px": [80, 0], "size_px": [100, 100]}]
    assert owner_tile((95, 50), tiles) == 1 and owner_tile((10, 50), tiles) == 0
    items = [{"id": "V1", "category": "valve", "type": "gate valve", "bbox_px": [40, 45, 50, 55]},
             {"id": "V2", "category": "valve", "type": "gate valve", "bbox_px": [60, 45, 70, 55]},
             {"id": "R1", "category": "special", "type": "reducer", "bbox_px": [20, 45, 30, 55]}]
    p = {"line_id": "L1", "nodes": ["A", "V1", "B"], "size": '4"', "path_px": [[0, 50], [100, 50]],
         "edge_sizes": [{"size": '4"', "status": "OK", "basis": "x"}] * 2}
    log = apply_pipe_checks({"tees": [{"tee_id": "A", "px": [0, 50]}, {"tee_id": "B", "px": [100, 50]}]}, items,
                            [(p, ["V2"], {"V1", "V2"})])
    assert p["nodes"] == ["A", "V2", "B"] and len(p["edge_sizes"]) == 2 and log[0]["removed"] == ["V1"], (p, log)
    q = {"line_id": "L2", "nodes": ["A", "V1", "V2"], "size": "", "path_px": [[0, 50], [66, 50]], "edge_sizes": [{}] * 2}
    apply_pipe_checks({"tees": [{"tee_id": "A", "px": [0, 50]}]}, items, [(q, [], {"V1", "V2"})])
    assert q["nodes"] == ["A", "V2"] or q["nodes"] == ["A", "V1", "V2"], q  # V2 is the end node: never in play
    r = {"line_id": "L3", "nodes": ["A", "V2", "B"], "size": "", "path_px": [[0, 50], [64, 50]], "edge_sizes": [{}] * 2}
    apply_pipe_checks({"tees": [{"tee_id": "A", "px": [0, 50]}, {"tee_id": "B", "px": [100, 50]}]}, items, [(r, [], {"V2"})])
    assert r["nodes"] == ["A", "V2", "B"], r  # V2 sits at the path's end (64): kept
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "lines").mkdir()
        sl = apply_size_callouts(Path(d), items, [('8"x10"', [26, 58]), ('4"', [66, 50]), ('2"', [300, 300])], 300)
        assert items[2]["attributes"]["size_as_drawn"] == '8"x10"' and items[1]["attributes"]["size_as_drawn"] == '4"', items
        assert json.loads((Path(d) / "lines/reread.json").read_text())["size_callouts"][0]["text"] == '2"', sl
    print("tile_trace selfcheck OK")


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["--selfcheck"]:
        _selfcheck()
        raise SystemExit
    ap = argparse.ArgumentParser(description="Step 6c tile trace check at 300 DPI.")
    ap.add_argument("run_dir", type=Path)
    ap.add_argument("--provider", choices=("openrouter", "codex", "anthropic", "fableai", "openai", "gemini", "ollama_cloud", "opencode-go", "manual"), default="openrouter")
    ap.add_argument("--model", type=str, default="")
    a = ap.parse_args()
    tile_trace_for_run(a.run_dir.resolve(), a.provider, a.model)
