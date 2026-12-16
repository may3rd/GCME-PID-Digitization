#!/usr/bin/env python3
"""Rule R23 Pass 3 Recovery: cluster any floating valves or measurement instruments,
crop each cluster at crisp 300 DPI from s01.png, trace missing pipes/bypasses/stubs/bridles/signals
with high-reasoning vision, ink-snap & ink-verify, splice tees into the main network, and rebuild."""
from __future__ import annotations

import argparse
import concurrent.futures
import csv
import json
import math
import re
import time
from pathlib import Path

from PIL import Image

from run_pipeline import (
    PROVIDER_ENV_VARS,
    call_vision_provider,
    clip_end_at_bbox,
    load_provider_key,
    norm_tag,
    parse_line_fields,
    renumber_pipes,
    end_body_hits,
    is_tag_bubble,
    pt_poly_proj,
    snap_polyline_to_ink,
    verify_polyline_ink,
)

Image.MAX_IMAGE_PIXELS = None

# Field measurement instruments that MUST connect to a pipe, valve, or equipment (not only to a panel indicator/controller)
FIELD_MEAS_RE = re.compile(r"^(?:LG|LT|PI|PT|PDT|FI|FT|FIF|FE|TI|TT|TE|AI|AT|AE|PG|TG|FG|SG)[-\s]?", re.I)


def edge_dist(pt, b) -> float:
    """Distance from pt to the outline of box b. A point deep inside a package or area box
    is far from it: a pipe end meets a box at its edge, never in its middle."""
    dx = max(b[0] - pt[0], 0, pt[0] - b[2])
    dy = max(b[1] - pt[1], 0, pt[1] - b[3])
    if dx or dy:
        return math.hypot(dx, dy)
    return min(pt[0] - b[0], b[2] - pt[0], pt[1] - b[1], b[3] - pt[1])


def item_center(it: dict) -> list[float]:
    b = it["bbox_px"]
    return [(b[0] + b[2]) * 0.5, (b[1] + b[3]) * 0.5]


def find_floating_targets(items: list[dict], conn: dict, dpi: int = 300) -> list[dict]:
    """Find valves, off-page connectors, and field measurement instruments with 0 process/equipment connections (Rule R23).
    Not floating, so no model call: a DCS / panel / PLC / computer bubble with no signal at all (a function drawn with
    no line, e.g. a common alarm), a CV / PSV / RO tag bubble that the finalize fold puts onto its body, and an instrument joined by
    drawn signals to one that is on the process (TT between a tapped TE and a TI)."""
    import copy
    from clean_and_finalize import fold_tag_bubbles  # deferred: clean_and_finalize imports this module's neighbours
    folded = set(fold_tag_bubbles(copy.deepcopy(items), dpi))
    item_by_id = {it["id"]: it for it in items}
    pipe_ids = {nid for p in conn.get("pipes", []) for nid in p.get("nodes", [])}
    sig_neighbors: dict[str, set[str]] = {}
    for s in conn.get("signals", []):
        u, v = s.get("from_item", ""), s.get("to_item", "")
        if u and v:
            sig_neighbors.setdefault(u, set()).add(v)
            sig_neighbors.setdefault(v, set()).add(u)

    # seeds: on a pipe or tapped (tee / equipment); a control signal to a valve actuator is not a process tap
    grounded = {iid for iid, x in item_by_id.items() if x.get("category") == "instrument" and (iid in pipe_ids or any(
        item_by_id.get(nb, {}).get("category") == "equipment" or str(nb).startswith("T") for nb in sig_neighbors.get(iid, ())))}
    todo = list(grounded)
    while todo:  # through instrument-to-instrument signals (TE tapped -> TT -> TI)
        for nb in sig_neighbors.get(todo.pop(), ()):
            if nb not in grounded and item_by_id.get(nb, {}).get("category") == "instrument":
                grounded.add(nb)
                todo.append(nb)

    floating = []
    for it in items:
        cat = it.get("category", "")
        iid = it["id"]
        if iid in folded or (not sig_neighbors.get(iid) and (it.get("attributes") or {}).get("location") in ("dcs", "panel", "plc", "computer")):
            continue
        if cat == "valve":
            if iid not in pipe_ids and iid not in sig_neighbors:
                floating.append(it)
        elif cat == "offpage":
            if iid not in pipe_ids:
                floating.append(it)
        elif cat == "instrument":
            tag = (it.get("tag") or "").strip()
            nbrs = sig_neighbors.get(iid, set())
            has_process = iid in grounded or any(item_by_id.get(nb, {}).get("category") in ("valve", "special") for nb in nbrs)
            # a TI/PI/AI in a DCS square or on a panel is a display, not a gauge on the line
            if FIELD_MEAS_RE.match(tag) and (it.get("attributes") or {}).get("location") not in ("dcs", "panel", "plc", "computer"):
                if not has_process:
                    floating.append(it)
            elif not nbrs and iid not in pipe_ids:
                floating.append(it)
    return floating


def cluster_items(items: list[dict], dist_thresh: float = 540.0, max_clusters: int = 6) -> list[list[dict]]:
    if not items:
        return []
    clusters = [[it] for it in items]

    def cdist(c1: list[dict], c2: list[dict]) -> float:
        return min(
            math.hypot(item_center(a)[0] - item_center(b)[0], item_center(a)[1] - item_center(b)[1])
            for a in c1 for b in c2
        )

    while len(clusters) > 1:
        best_pair, best_d = None, 1e9
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                d = cdist(clusters[i], clusters[j])
                if d < best_d:
                    best_d, best_pair = d, (i, j)
        if best_d <= dist_thresh or len(clusters) > max_clusters:
            i, j = best_pair
            clusters[i].extend(clusters[j])
            clusters.pop(j)
        else:
            break
    return clusters


def insert_tee(p: dict, tid: str, s_tee: float, node_px) -> None:
    """Put tid into p['nodes'] where it lies along the path (arc length), splitting that one edge: its size entry
    is copied to both halves, every other per-edge size is kept."""
    pnodes, ppts = p.get("nodes", []), p.get("path_px", [])
    if tid in pnodes or len(pnodes) < 2:
        return
    idx = len(pnodes) - 1  # default: last edge
    for i in range(1, len(pnodes) - 1):
        q = node_px(pnodes[i])
        if q is not None and pt_poly_proj(q[0], q[1], ppts)[1] > s_tee:
            idx = i
            break
    es = list(p.get("edge_sizes") or [])
    if len(es) == len(pnodes) - 1:
        es[idx - 1:idx] = [dict(es[idx - 1]), dict(es[idx - 1])]
    else:
        sz = p.get("size") or ""
        es = [{"size": sz, "status": "OK" if sz else "HOLD", "basis": "parsed_from_line_no" if sz else "size pending review"} for _ in range(len(pnodes))]
    pnodes.insert(idx, tid)
    p["nodes"], p["edge_sizes"] = pnodes, es


def build_cluster_prompt(cw: int, ch: int, targets_crop: list[dict], dpi: int = 300) -> str:
    return f"""You are running **Rule R23 Recovery** on a zoomed **{dpi} DPI** crop ({cw}x{ch} px) of a P&ID.
**Rule R23:** No valve, off-page connector, or measurement instrument may hang floating—EVERY valve and EVERY off-page connector MUST connect to a process pipe line, and every field measurement instrument MUST connect to a pipe line, equipment nozzle, or instrument loop along ACTUAL DRAWN black lines.

The following valves / off-page connectors / measurement instruments inside this crop are currently UNCONNECTED (coordinates in {dpi} DPI crop pixels):
{json.dumps(targets_crop, indent=2)}

Inspect this crisp {dpi} DPI crop carefully and trace EVERY drawn black line that connects these items:
1. **`pipes`**: Process pipes—especially ALL lines leaving or entering EVERY floating **off-page connector** across the bottom or side row all the way to its vertical riser, tee, valve, or equipment—plus PSV inlet/discharge headers, sight-flow/relief bypasses, **inner `2"` control-valve bypass loops**, `PWHT` loops, and **`3/4"P` drain/vent valve branches** drawn in this crop. Follow every orthogonal corner; stop at equipment nozzles, blankoff caps, and the **outer edge** of off-page connector boxes. NEVER bridge across empty whitespace to a line-number leader arrow.
2. **`instrument_connections`**: Actual drawn orthogonal black lines connecting a pipe or equipment nozzle (including through bridle isolation valves, e.g. vessel `Q02A`/`L02A`/`L02B`/`Q02B` → `2"` valves → `LG`/`LT`, or pipe → valve → `FIF`, or pipe → `PI`/`PT`/`PDT`) to each floating measurement instrument. Do NOT include these in `pipes` (R0).
3. **`signals`**: Dashed/dotted instrument signal lines (e.g. `PT-0401 → PIC-0401`, `PIC-0401 → PV-0401` all the way to the valve actuator diaphragm, `LT-0403 → LI-0403`). NEVER invent links where no dashed/solid line is drawn (e.g., NO link between `PSV` and `PDT`).
4. **Dense areas:** a crossing with no junction dot is not a joint; keep each line straight through it on its own x or y and never switch to a close parallel line. Revision clouds, borders, leaders and text underlines are not lines.

Return ONLY valid JSON:
{{
  "pipes": [
    {{"id": "RP01", "line_number": "exact printed tag or null", "size": "e.g. 4\" or 2\" or 3/4\" or null", "flow_status": "ARROW_CONFIRMED|INFERRED|HOLD", "flow_basis": "short", "polyline_crop_px": [[x, y], [x2, y2]]}}
  ],
  "instrument_connections": [
    {{"id": "RIC01", "from_hint": "equipment tag or pipe", "to_tag": "exact instrument tag e.g. LG-M-0402", "path_crop_px": [[x, y], [x2, y2]]}}
  ],
  "signals": [
    {{"id": "RS01", "from_tag": "PIC-0401", "to_tag": "PV-0401", "signal_type": "electrical", "path_crop_px": [[x, y], [x2, y2]]}}
  ]
}}"""


def _duplicates(pts, pipes, tol) -> bool:
    """True when >= 80 % of a recovered polyline (sampled every ~10 px) lies within tol of one existing pipe path."""
    samp = []
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        n = max(1, int(math.hypot(x2 - x1, y2 - y1) // 10))
        samp += [(x1 + (x2 - x1) * i / n, y1 + (y2 - y1) * i / n) for i in range(n)]
    samp.append(tuple(pts[-1]))
    for p in pipes:
        pp = p.get("path_px") or []
        if len(pp) >= 2 and sum(pt_poly_proj(x, y, pp)[0] <= tol for x, y in samp) >= 0.8 * len(samp):
            return True
    return False


def apply_crop_results(run: Path, items: list[dict], conn: dict, results: list[dict], s01_gray, k: float) -> tuple[int, int, int]:
    """Merge model replies on sheet crops into conn: `pipes` (new process pipes; one that repeats an existing pipe is
    skipped), `instrument_connections` (impulse tubes) and `signals`. Each result is {"job": {"origin", "scale"},
    "parsed": {...}}; crop px -> sheet px = origin + p * scale. Renumbers pipes/signals and writes lines/connections.json
    and lines/lines.csv. Returns (pipes, tubes, signals) added."""
    # Helper lookup tables
    tees = conn.setdefault("tees", [])
    pipes = conn.setdefault("pipes", [])
    signals = conn.setdefault("signals", [])
    open_ends = conn.setdefault("open_ends", [])

    equip_items = [it for it in items if it["category"] == "equipment"]
    item_by_id = {it["id"]: it for it in items}
    opc_by_id = {it["id"]: it for it in items if it["category"] == "offpage"}
    inline_nodes = [
        {"id": it["id"], "px": item_center(it), "cat": it["category"]}
        for it in items if (it["category"] == "valve" or (it["category"] == "special" and it.get("type") != "nozzle")) and not is_tag_bubble(it, k)
    ]
    tag_items = [it for it in items if it["category"] in ("instrument", "valve", "equipment", "offpage")]
    by_norm_tag = {norm_tag(it["tag"]): it for it in tag_items if it.get("tag")}

    def tag_near(tag, pt):  # a tag printed on two items (FLOW COMPUTER in two details): the one at this end
        c = [it for it in tag_items if it.get("tag") and norm_tag(it["tag"]) == norm_tag(tag or "")]
        return min(c, key=lambda it: math.hypot(pt[0] - item_center(it)[0], pt[1] - item_center(it)[1])) if c else None

    def build_ep_nodes():
        ep = [{"id": it["id"], "px": item_center(it), "bbox": it["bbox_px"] if it["category"] == "offpage" else None, "tol": (65.0 if it["category"] == "offpage" else 80.0) * k} for it in items if it["category"] == "offpage" or it.get("type") == "nozzle"]
        for eq in equip_items:
            for pt in eq.get("ports", []):
                ep.append({"id": eq["id"], "px": pt["px"], "bbox": None, "tol": 80.0 * k})
        ep += [{"id": t["tee_id"], "px": t["px"], "bbox": None, "tol": 65.0 * k} for t in tees]
        return ep

    def _ep_dist(pt, n):
        b = n.get("bbox")
        if b and len(b) == 4:
            return edge_dist(pt, b)
        return math.hypot(pt[0] - n["px"][0], pt[1] - n["px"][1])

    def match_end(pt, ep_nodes):
        best = sorted((_ep_dist(pt, n), n["tol"], n["id"]) for n in ep_nodes)
        if best and best[0][0] <= best[0][1]:
            return best[0][2]
        # Check equipment shell boundary within 55px
        for eq in equip_items:
            if edge_dist(pt, eq["bbox_px"]) <= 55.0 * k:
                return eq["id"]
        return None

    def splice_onto_existing_pipe(pt) -> str | None:
        best = None
        for p in pipes:
            ppts = p.get("path_px", [])
            if len(ppts) < 2:
                continue
            d, s_pos, qpt = pt_poly_proj(pt[0], pt[1], ppts)
            if d <= 55.0 * k and (best is None or d < best[0]):
                best = (d, p, s_pos, qpt)
        if not best:
            return None
        _, parent_p, s_tee, qpt = best
        tid = f"T{max((int(t['tee_id'][1:]) for t in tees if str(t.get('tee_id', ''))[1:].isdigit()), default=0) + 1:02d}"
        tees.append({"tee_id": tid, "px": qpt, "run_line": parent_p["line_id"], "branch_lines": [], "status": "OK", "hold_reason": ""})
        insert_tee(parent_p, tid, s_tee, node_px)
        return tid

    def node_px(nid):
        it = item_by_id.get(nid)
        if it and it.get("bbox_px"):
            return item_center(it)
        return next((t["px"] for t in tees if t["tee_id"] == nid), None) or next((o["px"] for o in open_ends if o["id"] == nid), None)


    added_pipes, added_tubes, added_signals = 0, 0, 0
    rejected = []   # audit/recovery/rejected_r23.json: why a recovered pipe or tube was not added
    existing_sig_pairs = {(s["from_item"], s["to_item"]) for s in signals} | {(s["to_item"], s["from_item"]) for s in signals}

    for r in results:
        ox, oy = r["job"]["origin"]
        sc = r["job"]["scale"]
        parsed = r["parsed"]

        # 1. Recovered pipes
        for rp in parsed.get("pipes", []):
            raw_pts = rp.get("polyline_crop_px") or rp.get("polyline_px") or []
            if len(raw_pts) < 2:
                continue
            pts = [[int(round(ox + p[0] * sc)), int(round(oy + p[1] * sc))] for p in raw_pts]
            pts = snap_polyline_to_ink(pts, s01_gray, search_px=round(28 * k))
            ok_ink, _ = verify_polyline_ink(pts, s01_gray, min_ratio=0.20)
            if not ok_ink or _duplicates(pts, pipes, 10 * k):
                rejected.append({"cluster": r["job"]["idx"], "pipe": rp.get("id"), "why": "ink" if not ok_ink else "duplicate", "pts": pts})
                continue

            ep_nodes = build_ep_nodes()
            start_id = match_end(pts[0], ep_nodes) or splice_onto_existing_pipe(pts[0])
            end_id = match_end(pts[-1], ep_nodes) or splice_onto_existing_pipe(pts[-1])
            if start_id in opc_by_id:
                pts = clip_end_at_bbox(pts, opc_by_id[start_id]["bbox_px"], is_start=True)
            if end_id in opc_by_id:
                pts = clip_end_at_bbox(pts, opc_by_id[end_id]["bbox_px"], is_start=False)

            if start_id and start_id == end_id:  # both ends on one node: a re-trace of ink already in the model, not a pipe
                rejected.append({"cluster": r["job"]["idx"], "pipe": rp.get("id"), "why": f"both ends on {start_id}", "pts": pts})
                continue
            hits = []
            for ln in inline_nodes:
                d, s_pos, _ = pt_poly_proj(ln["px"][0], ln["px"][1], pts)
                if d <= 40.0 * k:
                    hits.append((s_pos, ln["id"]))
            hits += [h for h in end_body_hits(pts, [item_by_id[n["id"]] for n in inline_nodes], 12.0 * k, (not start_id, not end_id)) if h[1] not in {x[1] for x in hits}]
            for t in tees:
                if t["tee_id"] in (start_id, end_id):
                    continue
                d, s_pos, _ = pt_poly_proj(t["px"][0], t["px"][1], pts)
                if d <= 32.0 * k:
                    hits.append((s_pos, t["tee_id"]))
            hits.sort(key=lambda x: x[0])

            seq = []
            if start_id:
                seq.append(start_id)
            for _, iid in hits:
                if not seq or seq[-1] != iid:
                    seq.append(iid)
            if end_id and (not seq or seq[-1] != end_id):
                seq.append(end_id)
            if len(seq) < 2:
                if len(seq) == 1:
                    b_id = f"OE-R{len(pipes)+1:02d}-B"
                    open_ends.append({"id": b_id, "px": pts[-1], "description": "recovered pipe end", "status": "HOLD", "hold_reason": "endpoint pending review"})
                    seq.append(b_id)
                else:
                    rejected.append({"cluster": r["job"]["idx"], "pipe": rp.get("id"), "why": "no end node", "pts": pts})
                    continue

            body = {n for n in seq if not n.startswith(("T", "OE-"))}  # a tee may be one this pipe just spliced
            if len(body) >= 2 and any(body <= set(p["nodes"]) for p in pipes):  # its items already on one pipe: the same run again
                rejected.append({"cluster": r["job"]["idx"], "pipe": rp.get("id"), "why": f"nodes already on one pipe {sorted(body)}", "pts": pts})
                continue
            lid = f"s01-L{len(pipes) + 1:02d}"
            lno = (rp.get("line_number") or "").strip()
            lf = parse_line_fields(lno, rp.get("size"))
            fstat = "DRAWN" if rp.get("flow_status") == "ARROW_CONFIRMED" else ("INFERRED" if rp.get("flow_status") == "INFERRED" else "HOLD")
            pipes.append({
                "line_id": lid, "line_no": lno, "line_no_status": "OK" if lno else "HOLD",
                "line_no_basis": "pass3_r23_300dpi" if lno else "", "size": lf["size"],
                "fluid": lf["service_code"], "service_code": lf["service_code"],
                "spec": lf["spec"], "insulation": lf["insulation"],
                "thickness_class": "aux", "thickness_basis": "pass3_r23_300dpi", "service": "",
                "nodes": seq, "ports": {},
                "edge_sizes": [{"size": lf["size"], "status": lf["size_status"], "basis": lf["size_basis"]} for _ in range(len(seq) - 1)],
                "flow": "forward" if fstat != "HOLD" else "HOLD", "flow_status": fstat,
                "direction_basis": rp.get("flow_basis") or "", "path_px": pts,
                "status": "OK" if lno else "HOLD", "hold_reason": "" if lno else "Unlabeled recovered branch/bypass",
            })
            added_pipes += 1

        # 2. Recovered non-pipe instrument connections (LG/LT/PI/PT/PDT/FIF -> pipe/valve/equipment)
        for ic in parsed.get("instrument_connections", []):
            raw_pts = ic.get("path_crop_px") or ic.get("path_px") or []
            if len(raw_pts) < 2:
                continue
            pts = [[int(round(ox + p[0] * sc)), int(round(oy + p[1] * sc))] for p in raw_pts]
            pts = snap_polyline_to_ink(pts, s01_gray, search_px=round(24 * k))
            ok_ink, _ = verify_polyline_ink(pts, s01_gray, min_ratio=0.18)
            if not ok_ink:
                rejected.append({"cluster": r["job"]["idx"], "tube": ic.get("to_tag"), "why": "ink", "pts": pts})
                continue

            to_it = by_norm_tag.get(norm_tag(ic.get("to_tag", "")))
            if to_it is None:
                insts = [it for it in items if it["category"] == "instrument"]
                if insts:
                    cand = min(insts, key=lambda it: math.hypot(pts[-1][0] - item_center(it)[0], pts[-1][1] - item_center(it)[1]))
                    if math.hypot(pts[-1][0] - item_center(cand)[0], pts[-1][1] - item_center(cand)[1]) <= 110.0 * k:
                        to_it = cand
            if to_it is None:
                continue

            ep_nodes = build_ep_nodes()
            from_id = match_end(pts[0], ep_nodes) or splice_onto_existing_pipe(pts[0])
            if not from_id and ic.get("from_hint"):
                hint_it = by_norm_tag.get(norm_tag(ic["from_hint"]))
                if hint_it:
                    from_id = hint_it["id"]
            if not from_id:
                continue

            # Chain through any inline isolation valves along the bridle/tap tube (e.g. 2" LG/LT bridle valves!)
            inline_v = []
            for ln in inline_nodes:
                if ln["cat"] != "valve":
                    continue
                d, s_pos, _ = pt_poly_proj(ln["px"][0], ln["px"][1], pts)
                if d <= 38.0 * k and ln["id"] not in (from_id, to_it["id"]):
                    inline_v.append((s_pos, ln["id"]))
            inline_v.sort(key=lambda x: x[0])

            chain = [from_id] + [vid for _, vid in inline_v] + [to_it["id"]]
            for idx_e, (u, v) in enumerate(zip(chain, chain[1:])):
                if u == v or (u, v) in existing_sig_pairs:
                    continue
                signals.append({
                    "id": f"s01-TUBE{len(signals) + 1:02d}",
                    "signal_type": "impulse_tube",
                    "meaning": "non-pipe instrument connection (R0/R23)",
                    "from_item": u, "to_item": v,
                    "path_px": pts if idx_e == 0 else [],
                    "status": "OK", "hold_reason": "",
                })
                existing_sig_pairs.add((u, v))
                existing_sig_pairs.add((v, u))
                added_tubes += 1

        # 3. Recovered dashed/dotted control signals (e.g. PIC-0401 -> PV-0401)
        for sg in parsed.get("signals", []):
            raw_pts = sg.get("path_crop_px") or sg.get("path_px") or []
            if len(raw_pts) < 2:
                continue
            pts = [[int(round(ox + p[0] * sc)), int(round(oy + p[1] * sc))] for p in raw_pts]
            f_it = tag_near(sg.get("from_tag"), pts[0])
            t_it = tag_near(sg.get("to_tag"), pts[-1])
            if f_it and t_it and f_it["id"] != t_it["id"] and (f_it["id"], t_it["id"]) not in existing_sig_pairs:
                signals.append({
                    "id": f"s01-S{len(signals) + 1:02d}",
                    "signal_type": sg.get("signal_type") or "electrical",
                    "from_item": f_it["id"], "to_item": t_it["id"],
                    "path_px": pts, "status": "OK", "hold_reason": "",
                })
                existing_sig_pairs.add((f_it["id"], t_it["id"]))
                existing_sig_pairs.add((t_it["id"], f_it["id"]))
                added_signals += 1

    # Guarantee unique sequential IDs on pipes and signals so merge_pipes.py never collides on dense sheets
    rj = run / "audit/recovery/rejected_r23.json"   # tile_trace.py and R23 both land here
    rj.parent.mkdir(parents=True, exist_ok=True)
    rj.write_text(json.dumps((json.loads(rj.read_text()) if rj.is_file() else []) + rejected, indent=1) + "\n")
    renumber_pipes(conn, pipes)  # tees, off-page rows and holds follow the new ids
    for idx_s, s in enumerate(signals, start=1):
        s["id"] = f"s01-SIG{idx_s:03d}"
    (run / "lines/connections.json").write_text(json.dumps(conn, indent=2) + "\n")
    with (run / "lines/lines.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["line_id", "line_no", "size", "flow_status", "status"])
        for p in pipes:
            w.writerow([p["line_id"], p["line_no"], p["size"], p["flow_status"], p["status"]])

    return added_pipes, added_tubes, added_signals


def recover_floating_for_run(run: Path, provider: str = "openrouter", model: str = "") -> dict:
    items = json.loads((run / "symbols/items.json").read_text(encoding="utf-8"))
    conn = json.loads((run / "lines/connections.json").read_text(encoding="utf-8"))
    s01_path = run / "pages/s01.png"
    s01_rgb = Image.open(s01_path).convert("RGB")
    s01_gray = s01_rgb.convert("L")
    fw, fh = s01_rgb.size
    job = json.loads((run / "job.json").read_text()) if (run / "job.json").is_file() else {}
    dpi = int(job.get("dpi") or 600)  # s01.png render dpi (run_pipeline renders 300)
    k = dpi / 600.0                   # every px constant below was tuned on a 600 dpi sheet
    sc = max(1.0, dpi / 600.0)        # crop at the render dpi (300 or 600), never upscale
    crop_dpi = round(dpi / sc)

    floating = find_floating_targets(items, conn, dpi)
    print(f"R23 check: {len(floating)} floating valves/instruments/off-page connectors found before Pass 3")
    if not floating:
        return {"floating_before": 0, "clusters": 0, "added_pipes": 0, "added_tubes": 0, "added_signals": 0, "cost": 0.0}

    clusters = cluster_items(floating, dist_thresh=540.0 * k, max_clusters=6)
    rec_dir = run / "audit/recovery"
    rec_dir.mkdir(parents=True, exist_ok=True)
    api_key = load_provider_key(provider) if provider in PROVIDER_ENV_VARS else ""

    crop_jobs = []
    pad = round(300 * k)
    for idx, cl in enumerate(clusters, start=1):
        has_opc = any(it.get("category") == "offpage" for it in cl)
        x1 = max(0, min(it["bbox_px"][0] for it in cl) - pad)
        y1 = max(0, min(it["bbox_px"][1] for it in cl) - (round(520 * k) if has_opc else pad))
        x2 = min(fw, max(it["bbox_px"][2] for it in cl) + pad)
        y2 = min(fh, max(it["bbox_px"][3] for it in cl) + pad)
        # Expand horizontally across the row when a cluster includes a border off-page connector (catches long bottom/edge headers!)
        if has_opc:
            avg_x = sum(item_center(it)[0] for it in cl if it.get("category") == "offpage") / max(1, sum(1 for it in cl if it.get("category") == "offpage"))
            if avg_x < fw * 0.35:
                x2 = min(fw, max(x2, int(fw * 0.78)))
            elif avg_x > fw * 0.65:
                x1 = max(0, min(x1, int(fw * 0.22)))
        crop600 = s01_rgb.crop((x1, y1, x2, y2))
        cw, ch = max(1, round((x2 - x1) / sc)), max(1, round((y2 - y1) / sc))
        crop_out = crop600 if sc == 1.0 else crop600.resize((cw, ch), Image.Resampling.LANCZOS)
        cpath = rec_dir / f"cluster_{idx:02d}_{crop_dpi}dpi.png"
        crop_out.save(cpath)
        targets_crop = [
            {
                "id": it["id"], "category": it["category"], "type": it.get("type", ""),
                "tag": it.get("tag", ""),
                "px_crop": [int(round((item_center(it)[0] - x1) / sc)), int(round((item_center(it)[1] - y1) / sc))],
            }
            for it in cl
        ]
        crop_jobs.append({"idx": idx, "origin": (x1, y1), "scale": sc, "path": cpath, "size": (cw, ch), "targets": targets_crop})

    def run_cluster(cj: dict) -> dict:
        prompt = build_cluster_prompt(cj["size"][0], cj["size"][1], cj["targets"], crop_dpi)
        try:
            res = call_vision_provider(provider, api_key, prompt, cj["path"], high_reasoning=True, model=model)
        except SystemExit:
            raise
        except Exception as e:  # retries exhausted: cluster stays floating (HOLD), other clusters still apply
            print(f"[R23] cluster {cj['idx']} HOLD after retries: {e!r}", flush=True)
            return {"job": cj, "parsed": {}, "usage": {}, "elapsed_s": 0, "hold": f"{type(e).__name__}: {e}"}
        return {"job": cj, "parsed": res["parsed"], "usage": res["usage"], "elapsed_s": res["elapsed_s"]}

    t0 = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(crop_jobs))) as ex:
        results = list(ex.map(run_cluster, crop_jobs))
    total_cost = round(sum((r["usage"].get("cost") or 0.0) for r in results), 6)
    (rec_dir / "pass3_raw.json").write_text(json.dumps([{"cluster": r["job"]["idx"], "origin": r["job"]["origin"], "parsed": r["parsed"], "hold": r.get("hold")} for r in results], indent=2) + "\n")

    added_pipes, added_tubes, added_signals = apply_crop_results(run, items, conn, results, s01_gray, k)

    floating_after = find_floating_targets(items, conn)
    summary = {
        "floating_before": len(floating),
        "floating_after": len(floating_after),
        "clusters": len(crop_jobs),
        "added_pipes": added_pipes,
        "added_tubes": added_tubes,
        "added_signals": added_signals,
        "cost": total_cost,
        "elapsed_s": round(time.perf_counter() - t0, 2),
    }
    print("Pass 3 R23 recovery complete:", json.dumps(summary))
    return summary


if __name__ == "__main__":
    assert edge_dist([50, 50], [0, 0, 100, 100]) == 50 and edge_dist([2, 50], [0, 0, 100, 100]) == 2 and edge_dist([103, 104], [0, 0, 100, 100]) == 5
    _ti = lambda loc: [{"id": "A", "category": "instrument", "tag": "TI 1", "attributes": {"location": loc}}, {"id": "B", "category": "instrument", "tag": "TE 1"}]
    _sig = {"signals": [{"from_item": "B", "to_item": "A"}]}
    assert [f["id"] for f in find_floating_targets(_ti("dcs"), _sig)] == ["B"] and [f["id"] for f in find_floating_targets(_ti("field"), _sig)] == ["A", "B"]
    ap = argparse.ArgumentParser(description="Rule R23 Pass 3 zoomed 300 DPI recovery for floating valves & instruments.")
    ap.add_argument("run_dir", type=Path)
    ap.add_argument("--provider", choices=("openrouter", "codex", "anthropic", "fableai", "openai", "gemini", "ollama_cloud", "opencode-go", "manual"), default="openrouter")
    ap.add_argument("--model", type=str, default="")
    args = ap.parse_args()
    recover_floating_for_run(args.run_dir.resolve(), provider=args.provider, model=args.model)
