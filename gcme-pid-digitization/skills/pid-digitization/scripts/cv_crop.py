#!/usr/bin/env python3
"""Deterministic drawing-area crop + detection window + white-out mask (OpenCV only, no model call).

  propose(img, dpi) -> {"crop": [x1,y1,x2,y2], "detect": [x1,y1,x2,y2] (crop px), "mask": [[x1,y1,x2,y2], ...] (crop px), "method": ...}

crop    = the largest area enclosed by long ruled lines (border, notes-panel divider, title-block frame).
detect  = bbox of every ink blob in the crop that holds a straight run >= 150 px at 300 DPI (a pipe); text-only data
          blocks / notes and the revision table in the crop's bottom-right corner are left out.
mask    = those left-out blobs (title block, revision table, data blocks) lying in the window: paint them white before
          tiling so tiles that only cover them come out blank and are dropped (a title block inside the frame on the
          GC/GCME layout cannot be cut off by one rectangle).
Works on a 150 DPI copy (about 0.3 s a sheet); results are scaled back to `dpi`.
Tested on 58 sheets (PPCL2 PRU/Q-MAX, SH-20-21511). ponytail: tuned on two drawing styles; a new style still needs
the visual crop check before PASS, and the model prompt (references/drawing-crop-prompt.md) remains the fallback.
"""
import cv2
import numpy as np
from PIL import Image


def propose(img: Image.Image, dpi: int = 300) -> dict:
    k = dpi / 150
    g = np.asarray(img.convert("L"))
    f = max(1, round(k))
    if f > 1:  # min-pool, not averaging: a 1 px hairline at 300 DPI must stay dark at 150 (box-averaging greys it out)
        hh, ww = g.shape[0] // f * f, g.shape[1] // f * f
        g = g[:hh, :ww].reshape(hh // f, f, ww // f, f).min(axis=(1, 3))
    k = f
    h, w = g.shape
    ink = (g < 225).astype(np.uint8) * 255  # 225: thin vector lines render light grey (SH-20 sheets)
    hl = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(1, w // 8), 1)))
    vl = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(1, h // 8))))
    grid = cv2.dilate(hl | vl, np.ones((3, 3), np.uint8))
    n, _, st, _ = cv2.connectedComponentsWithStats(255 - grid, 4)
    cells = sorted((s for s in st[1:] if s[0] > 0 and s[1] > 0 and s[0] + s[2] < w and s[1] + s[3] < h), key=lambda s: -s[4])
    if cells and cells[0][4] >= 0.3 * w * h:
        x, y, cw, ch, _ = cells[0]
        crop, method = [int(x), int(y), int(x + cw), int(y + ch)], "opencv_ruled_cell"
    else:
        crop, method = [0, 0, w, h], "opencv_fallback_full_sheet"

    sub = ink[crop[1]:crop[3], crop[0]:crop[2]]
    ch_, cw_ = sub.shape
    n, lab, st, _ = cv2.connectedComponentsWithStats(cv2.morphologyEx(sub, cv2.MORPH_CLOSE, np.ones((60, 60), np.uint8)), 8)
    L = 75  # 150 px at 300 DPI
    lines = cv2.morphologyEx(sub, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (L, 1))) | \
        cv2.morphologyEx(sub, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, L)))
    has_line = set(np.unique(lab[lines > 0]).tolist()) - {0}
    keep, other, keep_ids = [], [], set()
    for i in range(1, n):
        x, y, bw, bh, a = (int(v) for v in st[i])
        b = [x, y, x + bw, y + bh]
        corner_table = b[2] >= cw_ - 3 and b[3] >= ch_ - 3 and bw * bh < 0.12 * cw_ * ch_
        if i in has_line and not corner_table:  # any blob with a pipe-length run is drawing, however small
            keep.append(b); keep_ids.add(i)
        elif a > 2000:
            other.append(b)
    keep = keep or [[0, 0, cw_, ch_]]
    det = [min(b[0] for b in keep), min(b[1] for b in keep), max(b[2] for b in keep), max(b[3] for b in keep)]
    inside = lambda b: b[0] < det[2] and b[2] > det[0] and b[1] < det[3] and b[3] > det[1]
    # a masked box must hold no pixel of a drawing blob, or white-out would erase drawing
    clear = lambda b: not (set(np.unique(lab[b[1]:b[3], b[0]:b[2]]).tolist()) & keep_ids)
    mask = [b for b in other if inside(b) and clear(b)]
    up = lambda b: [round(v * k) for v in b]
    return {"crop": up(crop), "detect": up(det), "mask": [up(b) for b in mask], "method": method}


def white_out(img: Image.Image, boxes: list) -> Image.Image:
    if not boxes:
        return img
    out = img.copy()
    from PIL import ImageDraw
    d = ImageDraw.Draw(out)
    for b in boxes:
        d.rectangle(b, fill=255 if out.mode in ("L", "1") else (255,) * len(out.getbands()))
    return out



def long_runs_outside(img: Image.Image, window: list[int], min_len: int = 150) -> list[list[int]]:
    """Straight H/V ink runs >= min_len px (pipes, connector boxes) lying wholly outside the detection window, as
    [x1, y1, x2, y2] crop px. Equipment data blocks and notes are text, so a non-empty result means the window may
    have cut drawing content (or a boxed table border): the crop review must check every one."""
    ink = np.asarray(img.convert("L")) < 160
    x1, y1, x2, y2 = window
    out = []
    for horiz, a in ((True, ink), (False, ink.T)):
        for i, line in enumerate(a):
            d = np.diff(np.r_[0, line.astype(np.int8), 0]); st, en = np.where(d == 1)[0], np.where(d == -1)[0]
            for s0, e0 in zip(st, en):
                if e0 - s0 < min_len: continue
                b = [int(s0), i, int(e0), i] if horiz else [i, int(s0), i, int(e0)]
                if b[2] <= x1 or b[0] >= x2 or b[3] <= y1 or b[1] >= y2: out.append(b)
    return out

if __name__ == "__main__":  # synthetic sheet at 300 DPI: frame, notes panel, drawing, text data block, corner title block
    from PIL import ImageDraw
    W, H = 4800, 3400
    im = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(im)
    d.rectangle([100, 100, W - 100, H - 100], outline=0, width=6)        # border
    d.line([3900, 100, 3900, H - 100], fill=0, width=6)                  # notes-panel divider
    for y in range(300, 1500, 60):
        d.text((4000, y), "NOTE TEXT LINE", fill=0)                      # notes panel (outside crop)
    for x in range(1500, 3400, 300):                                     # drawing: pipes
        d.line([x, 900, x, 2500], fill=0, width=4)
    d.line([1500, 900, 3300, 900], fill=0, width=4)
    d.line([1500, 2500, 3300, 2500], fill=0, width=4)
    for y in range(250, 500, 40):
        d.text((1800, y), "ITEM No. P-0001 SERVICE PUMP", fill=0)       # data block across a blank band
    d.rectangle([3300, 2900, 3895, H - 105], outline=0, width=3)         # revision table in the crop corner
    for y in range(2920, H - 120, 40):
        d.line([3300, y, 3895, y], fill=0, width=2)
    d.rectangle([3300, 2900, 3895, H - 105], fill=255)
    d.rectangle([3300, 2900, 3895, H - 105], outline=0, width=3)         # title block in the corner, drawing above it
    for y in range(2950, H - 120, 50):
        d.text((3350, y), "TITLE BLOCK TEXT", fill=0)
    d.line([3000, 2700, 3600, 2700], fill=0, width=4)                    # pipe running above the title block
    d.line([3000, 2700, 3000, H - 300], fill=0, width=4)                 # and down beside it, so the window covers it
    r = propose(im, 300)
    c, det = r["crop"], r["detect"]
    assert abs(c[0] - 106) < 12 and abs(c[2] - 3896) < 12 and abs(c[3] - (H - 106)) < 12, r     # border + notes panel out
    assert det[1] + c[1] > 600 and det[1] + c[1] < 920, r                                      # data block left out of window
    assert det[3] + c[1] >= 2500 and det[2] + c[0] >= 3300, r                                  # all drawing kept
    assert any(m[0] + c[0] >= 3250 and m[1] + c[1] >= 2850 for m in r["mask"]), r            # title block whited out
    assert all(m[1] + c[1] > 2750 for m in r["mask"]), r                                       # drawing never masked
    t = Image.new("L", (100, 100), 0)
    assert white_out(t, [[10, 10, 20, 20]]).getpixel((15, 15)) == 255 and white_out(t, []) is t
    print("cv_crop self-check OK", r)
