#!/usr/bin/env python3
"""Tier 2 re-read crops (600 DPI, from pages/s01.png) for the step-model reader, who writes RUN_DIR/lines/reread.json.

  python3 reread_crops.py RUN_DIR [--valves]   -> audit/reread/{labels,lines,valves}/*.png + audit/reread/requests.json

labels/<id>.png  every line_label without attributes.leader_end_px: label +-350 px, 50 px PAGE-coordinate grid.
lines/<id>.png   every line whose line number or any edge size is still HOLD: the line in translucent red, 100 px grid.
valves/sheet_NN.png (--valves) valves with no printed size: 400 px tiles captioned with the item id.

reread.json (omit anything not legible; never guess):
  {"reader": {"model": "<model id>", "tokens_in": null, "tokens_out": null, "note": "in-session, cost unknown"},
   "label_leaders": [{"id": "<line_label id>", "text": "<label as printed>", "leader_end_px": [x, y], "crop": "..."}],
   "new_labels":    [{"id": "RR01", "text": "<label as printed>", "leader_end_px": [x, y], "crop": "..."}],
   "valve_sizes":   [{"id": "<valve id>", "size_as_drawn": "<size as printed, e.g. 2\\">", "crop": "..."}],
   "size_callouts": [{"id": "SC01", "line_id": "...", "text": "<bare pipe size as printed, e.g. 1½\\">", "leader_end_px": [x, y], "crop": "..."}]}
leader_end_px is where the leader's arrowhead / end touches the pipe, in PAGE px; read it on a native-resolution zoom.
clean_and_finalize.py uses a leader end only when it lies within 12 px of exactly one pipe and the text matches the label
as first read; a new label only when the same string is printed elsewhere on the sheet (scans have no text layer)."""
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

Image.MAX_IMAGE_PIXELS = None
F = ImageFont.load_default()


def grid(im, box, step):
    d = ImageDraw.Draw(im, "RGBA")
    for gx in range((box[0] // step + 1) * step, box[2], step):
        d.line([(gx - box[0], 0), (gx - box[0], im.height)], fill=(0, 120, 255, 50))
        d.text((gx - box[0] + 2, 2), str(gx), fill=(0, 90, 220, 255), font=F)
    for gy in range((box[1] // step + 1) * step, box[3], step):
        d.line([(0, gy - box[1]), (im.width, gy - box[1])], fill=(0, 120, 255, 50))
        d.text((2, gy - box[1] + 2), str(gy), fill=(0, 90, 220, 255), font=F)
    return im


if __name__ == "__main__":
    run = Path(sys.argv[1]).resolve()
    page = Image.open(run / "pages/s01.png").convert("RGB")
    W, H = page.size
    clip = lambda b: [max(0, int(b[0])), max(0, int(b[1])), min(W, int(b[2])), min(H, int(b[3]))]
    items = json.loads((run / "symbols/items.json").read_text())
    out = run / "audit/reread"
    for sub in ("labels", "lines", "valves"):
        (out / sub).mkdir(parents=True, exist_ok=True)
    req = {"labels": [], "lines": [], "valves": []}
    rr = run / "lines/reread.json"
    done = {e.get("id") for e in (json.loads(rr.read_text()).get("label_leaders", []) if rr.is_file() else [])}  # already re-read
    for it in items:
        if it.get("category") != "line_label" or (it.get("attributes") or {}).get("leader_end_px") or it["id"] in done:
            continue
        b = it["bbox_px"]; box = clip([b[0] - 350, b[1] - 350, b[2] + 350, b[3] + 350])
        f = out / "labels" / f"{it['id']}.png"; grid(page.crop(box), box, 50).save(f)
        req["labels"].append({"id": it["id"], "first_read": it.get("tag") or (it.get("attributes") or {}).get("text", ""), "label_bbox_px": b, "crop": str(f.relative_to(run)), "crop_box_px": box})
    for p in json.loads((run / "lines/connections.json").read_text())["pipes"]:
        if not (p.get("line_no_status") == "HOLD" or any(z.get("status") == "HOLD" for z in p.get("edge_sizes") or [])) or len(p.get("path_px") or []) < 2:
            continue
        xs, ys = [q[0] for q in p["path_px"]], [q[1] for q in p["path_px"]]
        box = clip([min(xs) - 350, min(ys) - 350, max(xs) + 350, max(ys) + 350])
        im = page.crop(box); ImageDraw.Draw(im, "RGBA").line([(x - box[0], y - box[1]) for x, y in p["path_px"]], fill=(230, 30, 30, 90), width=14)
        f = out / "lines" / f"{p['line_id']}.png"; grid(im, box, 100).save(f)
        req["lines"].append({"line_id": p["line_id"], "ends": [p["nodes"][0], p["nodes"][-1]], "line_no": p.get("line_no", ""), "crop": str(f.relative_to(run)), "crop_box_px": box,
                             "hold_edges": [f"{p['nodes'][k]}->{p['nodes'][k + 1]}" for k, z in enumerate(p.get("edge_sizes") or []) if z.get("status") == "HOLD"]})
    if "--valves" in sys.argv:
        import clean_and_finalize as C  # printed_size: same test the rules use
        vs = [it for it in items if it.get("category") == "valve" and not C.printed_size(it)]
        T, N = 400, 4
        for k in range(0, len(vs), N * N):
            sheet = Image.new("RGB", (N * T, N * (T + 14)), "white"); d = ImageDraw.Draw(sheet)
            for i, it in enumerate(vs[k:k + N * N]):
                b = it["bbox_px"]; cx, cy = (b[0] + b[2]) // 2, (b[1] + b[3]) // 2
                box = clip([cx - T // 2, cy - T // 2, cx + T // 2, cy + T // 2])
                x0, y0 = (i % N) * T, (i // N) * (T + 14)
                sheet.paste(page.crop(box), (x0, y0 + 14)); d.text((x0 + 3, y0 + 1), f"{it['id']} {it.get('type', '')}"[:44], fill=(200, 0, 0), font=F)
                d.rectangle([x0, y0, x0 + T - 1, y0 + T + 13], outline=(150, 150, 150))
                req["valves"].append({"id": it["id"], "type": it.get("type", ""), "sheet": f"valves/sheet_{k // (N * N):02d}.png", "slot": i})
            sheet.save(out / "valves" / f"sheet_{k // (N * N):02d}.png")
    (out / "requests.json").write_text(json.dumps(req, indent=2) + "\n")
    print(f"crops: labels={len(req['labels'])} lines={len(req['lines'])} valves={len(req['valves'])} -> {out.relative_to(run)}")
