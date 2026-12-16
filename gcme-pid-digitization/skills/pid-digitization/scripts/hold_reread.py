#!/usr/bin/env python3
"""Step 6c hold re-read (after the tile check and R23 recovery): 600 DPI re-read of what the ink shows but no reader record covers.

ink_extract.missing() lists uncovered instrument circles, bow-tie valve bodies and spectacle blinds, and check valves
whose drawn shape is not a Z. Each gets its own small crop rendered from input/source.pdf at 600 DPI (pdftoppm), with
red corner marks round the finding, and one `reread` model call that says what the symbol is (type, tag, LO/LC,
printed size) or that nothing is there. Applied:
  new symbol      added to symbols/items.json (type_basis 600dpi_hold_reread); a valve or blind is put into the
                  traced pipe within 10 px @300 dpi at its place along the path (a blind at its stem's foot)
  check_type      the item's type becomes what the re-read says (e.g. butterfly valve)
  not a symbol    listed in audit/hold_reread/applied.json "settled"; the ink gate logs it instead of holding it
A finding whose call fails stays a HOLD in the ink gate. Raw replies: audit/hold_reread/raw.json.

  python3 hold_reread.py RUN_DIR --provider P [--model M]
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

import ink_extract
from recover_floating import apply_crop_results, insert_tee, item_center
from run_pipeline import PROVIDER_ENV_VARS, call_vision_provider, load_provider_key, pt_poly_proj

Image.MAX_IMAGE_PIXELS = None
HINT = {"valve": "a bow-tie valve body", "blind": "a spectacle blind (ring on a short stem, or the filled-and-open pair)",
        "circle": "an instrument bubble", "check_type": "a valve read as a check valve whose drawn shape is not a Z"}
PROMPT = """This is a {w} x {h} px crop of a P&ID sheet rendered at 600 DPI. A deterministic ink check found {hint} inside
the red corner marks at the centre, which no reader record covers. Identify ONLY the symbol inside the red marks.

Symbols: gate valve = plain bow-tie; globe valve = bow-tie with a solid centre dot; ball valve = bow-tie with an open
centre circle; check valve = two bars joined by a diagonal with an arrowhead (Z); butterfly valve = a short slash with a
solid dot at its middle between flange marks; spectacle blind = a filled and an open circle, or one open circle, on a
short stem off the pipe; instrument = a circle (or circle in a square) with a tag inside. LO / LC / CSO / CSC / NO / NC
printed beside a valve is its position. A size printed on or touching the symbol (3/4"P, 2") is its size.

Return JSON only:
{{"present": true, "category": "valve" | "special" | "instrument", "type": "<gate valve | globe valve | ball valve |
check valve | butterfly valve | plug valve | needle valve | spectacle blind | ...>", "tag": "<printed tag or null>",
"position_text": "<LO | LC | ... or null>", "size_text": "<printed size or null>", "bbox_crop_px": [x1, y1, x2, y2]}}
or {{"present": false}} when the marks hold only text, a tee dot, a pipe bend, hatching, a logo or nothing.
Never guess a tag, position or size: use null."""


def render_600(run: Path, box: list[int], dpi: int, out: Path) -> float:
    """Crop `box` (sheet px at `dpi`) rendered at 600 DPI from input/source.pdf; a raster source is cropped and scaled.
    Returns the scale crop px -> sheet px."""
    s = 600 / dpi
    pdf = run / "input/source.pdf"
    x, y, w, h = (round(v * s) for v in (box[0], box[1], box[2] - box[0], box[3] - box[1]))
    if pdf.is_file():
        subprocess.run(["pdftoppm", "-r", "600", "-thinlinemode", "solid", "-aaVector", "no", "-f", "1", "-l", "1", "-x", str(x), "-y", str(y), "-W", str(w), "-H", str(h),
                        "-png", "-singlefile", str(pdf), str(out.with_suffix(""))], check=True)
    else:
        Image.open(run / "pages/s01.png").crop(box).resize((w, h), Image.Resampling.LANCZOS).save(out)
    return 1 / s


def mark(path: Path, half: int) -> None:
    """Red corner marks round the centre (half = mark box half-size, crop px); the symbol's own ink is left clear."""
    im = Image.open(path).convert("RGB")
    d = ImageDraw.Draw(im)
    cx, cy, L = im.width // 2, im.height // 2, max(6, half // 3)
    for sx in (-1, 1):
        for sy in (-1, 1):
            x, y = cx + sx * half, cy + sy * half
            d.line([(x, y), (x - sx * L, y)], fill=(230, 0, 0), width=3)
            d.line([(x, y), (x, y - sy * L)], fill=(230, 0, 0), width=3)
    im.save(path)


def default_box(f: dict, k: float) -> list[int]:
    """The detector's own extent when the model gives no usable box."""
    (cx, cy), kind = f["px"], f["kind"]
    if kind == "valve":
        a, b = (15 * k, 8 * k) if f.get("ori") == "H" else (8 * k, 15 * k)
    elif kind == "circle":
        a = b = f.get("r", 45 * k)
    else:
        a = b = 10 * k
    return [round(cx - a), round(cy - b), round(cx + a), round(cy + b)]


def apply(run: Path, items: list[dict], conn: dict, results: list[dict], dpi: int) -> dict:
    """Merge the replies into items / conn (see the module doc). Returns the applied log."""
    k = dpi / 300.0
    by_id = {it["id"]: it for it in items}
    tees = {t["tee_id"]: t for t in conn.get("tees", [])}
    node_px = lambda n: item_center(by_id[n]) if n in by_id else (tees[n]["px"] if n in tees else None)
    nxt = max((int(i["id"].split("-I")[1]) for i in items if "-I" in i["id"] and i["id"].split("-I")[1].isdigit()), default=0)
    log = {"added": [], "retyped": [], "settled": [], "unread": []}
    for r in results:
        f, a = r["finding"], r["parsed"]
        if r.get("hold") or not isinstance(a.get("present"), bool):
            log["unread"].append({"kind": f["kind"], "px": f["px"], "why": r.get("hold") or "no present flag in the reply"})
            continue
        if not a["present"]:
            log["settled"].append({"kind": f["kind"], "px": f["px"], "why": "re-read at 600 DPI: not a symbol"})
            continue
        typ = str(a.get("type") or "").strip()
        if f["kind"] == "check_type":
            it = by_id[f["item_id"]]
            if typ and "check" not in typ.lower():
                log["retyped"].append({"id": it["id"], "from": it.get("type"), "to": typ})
                it["type"], it["type_basis"] = typ, "600dpi_hold_reread"
            else:
                log["settled"].append({"kind": f["kind"], "px": f["px"], "why": "re-read at 600 DPI: a check valve after all"})
            continue
        bb = a.get("bbox_crop_px")
        o, sc = r["origin"], r["scale"]
        box = [round(o[0] + bb[0] * sc), round(o[1] + bb[1] * sc), round(o[0] + bb[2] * sc), round(o[1] + bb[3] * sc)] \
            if isinstance(bb, list) and len(bb) == 4 else None
        cx, cy = f["px"]
        if not box or not (box[0] - 8 * k <= cx <= box[2] + 8 * k and box[1] - 8 * k <= cy <= box[3] + 8 * k):
            box = default_box(f, k)  # the box must hold the finding
        cat = a.get("category") if a.get("category") in ("valve", "special", "instrument") else \
            {"valve": "valve", "blind": "special", "circle": "instrument"}[f["kind"]]
        nxt += 1
        it = {"id": f"s01-I{nxt:03d}", "sheet": "01", "category": cat, "type": typ or {"valve": "valve", "blind": "spectacle blind", "circle": "instrument"}[f["kind"]],
              "tag": a.get("tag") or None, "bbox_px": box, "status": "OK", "hold_reason": "", "confidence": "medium",
              "type_basis": "600dpi_hold_reread", "source_tile": r["crop"],
              "attributes": {k_: v for k_, v in (("position_text", a.get("position_text")), ("size_as_drawn", a.get("size_text"))) if v}}
        items.append(it)
        by_id[it["id"]] = it
        on = None
        if cat in ("valve", "special"):  # into the nearest traced pipe; a blind joins it where its stem ends (its foot)
            tol = 10 * k
            c = f.get("foot") or item_center(it)
            best = min(((pt_poly_proj(c[0], c[1], p["path_px"]), p) for p in conn.get("pipes", []) if len(p.get("path_px") or []) >= 2),
                       key=lambda t: t[0][0], default=None)
            if best and best[0][0] <= tol:
                insert_tee(best[1], it["id"], best[0][1], node_px)
                on = best[1]["line_id"]
        log["added"].append({"id": it["id"], "kind": f["kind"], "type": it["type"], "tag": it["tag"], "attributes": it["attributes"], "pipe": on})
    return log


def hold_reread_for_run(run: Path, provider: str, model: str = "") -> dict:
    items = json.loads((run / "symbols/items.json").read_text())
    conn = json.loads((run / "lines/connections.json").read_text())
    dpi = int(json.loads((run / "job.json").read_text()).get("dpi") or 600)
    k = dpi / 300.0
    findings = [f for f in ink_extract.missing(run, items) if f["kind"] not in ("check_box", "blind_box", "inst_box")]  # the ink gate snaps boxes itself
    out = run / "audit/hold_reread"
    out.mkdir(parents=True, exist_ok=True)
    api_key = load_provider_key(provider) if provider in PROVIDER_ENV_VARS else ""
    W, H = Image.open(run / "pages/s01.png").size
    half, mk = round(80 * k), round(26 * k)  # crop half-size and mark half-size, sheet px

    def run_one(f):
        cx, cy = f["px"]
        box = [max(0, cx - half), max(0, cy - half), min(W, cx + half), min(H, cy + half)]
        path = out / f"{f['kind']}_{cx}_{cy}.png"
        res = {"finding": f, "origin": box[:2], "scale": 1.0, "crop": path.name, "parsed": {}}
        try:
            res["scale"] = render_600(run, box, dpi, path)
            mark(path, round(mk / res["scale"]))
            im = Image.open(path)
            reply = call_vision_provider(provider, api_key, PROMPT.format(w=im.width, h=im.height, hint=HINT[f["kind"]]), path, high_reasoning=True, model=model)
            res["parsed"] = reply["parsed"] if isinstance(reply.get("parsed"), dict) else {}
            res["usage"] = reply.get("usage") or {}
        except SystemExit:
            raise
        except Exception as e:  # this finding stays a HOLD in the ink gate
            print(f"[6c hold re-read] {path.stem} not re-read: {e!r}", flush=True)
            res["hold"] = f"{type(e).__name__}: {e}"
        return res

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(6, len(findings)))) as ex:
        results = list(ex.map(run_one, findings))
    (out / "raw.json").write_text(json.dumps([{k_: r.get(k_) for k_ in ("finding", "crop", "origin", "scale", "parsed", "hold")} for r in results], indent=1) + "\n")
    log = apply(run, items, conn, results, dpi)
    (run / "symbols/items.json").write_text(json.dumps(items, indent=2) + "\n")
    apply_crop_results(run, items, conn, [], Image.open(run / "pages/s01.png").convert("L"), dpi / 600.0)  # writes connections + lines.csv
    summary = {"findings": len(findings), "added": len(log["added"]), "retyped": len(log["retyped"]), "settled": len(log["settled"]),
               "unread": len(log["unread"]), "cost": round(sum(((r.get("usage") or {}).get("cost") or 0.0) for r in results), 6)}
    (out / "applied.json").write_text(json.dumps(dict(summary=summary, **log), indent=1) + "\n")
    print("Step 6c hold re-read:", json.dumps(summary), flush=True)
    return summary


def _selfcheck() -> None:
    items = [{"id": "s01-I001", "category": "valve", "type": "check valve", "bbox_px": [50, 45, 60, 55]}]
    conn = {"tees": [{"tee_id": "T01", "px": [0, 50]}, {"tee_id": "T02", "px": [200, 50]}],
            "pipes": [{"line_id": "L1", "nodes": ["T01", "s01-I001", "T02"], "path_px": [[0, 50], [200, 50]],
                       "edge_sizes": [{"size": '4"'}] * 2}]}
    res = [{"finding": {"kind": "valve", "px": [120, 50], "ori": "H"}, "origin": [80, 10], "scale": 0.5, "crop": "v.png",
            "parsed": {"present": True, "category": "valve", "type": "gate valve", "position_text": "LO", "bbox_crop_px": [50, 70, 110, 90]}},
           {"finding": {"kind": "blind", "px": [150, 20], "ori": "V", "foot": [150, 48]}, "origin": [0, 0], "scale": 1.0, "crop": "b.png",
            "parsed": {"present": True, "category": "special", "type": "spectacle blind"}},
           {"finding": {"kind": "check_type", "px": [55, 50], "item_id": "s01-I001"}, "origin": [0, 0], "scale": 1.0, "crop": "c.png",
            "parsed": {"present": True, "type": "butterfly valve"}},
           {"finding": {"kind": "valve", "px": [10, 300], "ori": "V"}, "origin": [0, 0], "scale": 1.0, "crop": "n.png", "parsed": {"present": False}},
           {"finding": {"kind": "circle", "px": [400, 400], "r": 45}, "origin": [0, 0], "scale": 1.0, "crop": "x.png", "parsed": {}, "hold": "HTTP 500"}]
    log = apply(Path("."), items, conn, res, 300)
    assert [a["id"] for a in log["added"]] == ["s01-I002", "s01-I003"], log
    assert items[1]["bbox_px"] == [105, 45, 135, 55] and items[1]["attributes"] == {"position_text": "LO"}, items[1]
    assert items[2]["bbox_px"] == [140, 10, 160, 30], items[2]  # no model box: the detector's extent
    assert conn["pipes"][0]["nodes"] == ["T01", "s01-I001", "s01-I002", "s01-I003", "T02"], conn["pipes"][0]["nodes"]
    assert len(conn["pipes"][0]["edge_sizes"]) == 4
    assert items[0]["type"] == "butterfly valve" and log["retyped"][0]["to"] == "butterfly valve"
    assert log["settled"] == [{"kind": "valve", "px": [10, 300], "why": "re-read at 600 DPI: not a symbol"}]
    assert log["unread"][0]["why"] == "HTTP 500"
    print("hold_reread selfcheck OK")


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["--selfcheck"]:
        _selfcheck()
        raise SystemExit
    ap = argparse.ArgumentParser(description="Step 6c 600 DPI hold re-read of ink findings no record covers.")
    ap.add_argument("run_dir", type=Path)
    ap.add_argument("--provider", choices=("openrouter", "codex", "anthropic", "fableai", "openai", "gemini", "ollama_cloud", "opencode-go", "manual"), default="openrouter")
    ap.add_argument("--model", type=str, default="")
    a = ap.parse_args()
    hold_reread_for_run(a.run_dir.resolve(), a.provider, a.model)
