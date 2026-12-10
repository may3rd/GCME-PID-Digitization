#!/usr/bin/env python3
"""Deterministic PDF-to-300-DPI render, OpenCV drawing-area crop + detection window + title-block white-out (cv_crop.py), and smart overlapping tiling.
A model-proposed --crop-bbox / --detect-bbox (references/drawing-crop-prompt.md) overrides the OpenCV proposal."""
import argparse
import json
import math
from pathlib import Path

import numpy as np
from pdf2image import convert_from_path
from PIL import Image

from cv_crop import propose, white_out

Image.MAX_IMAGE_PIXELS = None


def render_pdf(pdf_path: Path, out_png: Path, dpi: int = 300) -> Image.Image:
    pages = convert_from_path(str(pdf_path), dpi=dpi, first_page=1, last_page=1)
    if not pages:
        raise RuntimeError(f"No pages rendered from {pdf_path}")
    img = pages[0].convert("RGB")
    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png)
    return img


def axis_tiles(length: int, tile: int, min_overlap: float) -> tuple[list[int], int]:
    """Smart tiling on one axis -> (origins, tile size). Fewest tiles of at most `tile` px whose neighbour overlap is
    >= min_overlap * tile (an absolute px floor: it must exceed the largest symbol, so it does not shrink with the tile),
    then the tile is shrunk to the smallest size that still covers `length` with that count: overlap lands exactly on
    the floor and each detection call carries fewer pixels (image tokens scale with area). Origins spread evenly."""
    if length <= tile:
        return [0], length
    o = math.ceil(tile * min_overlap)
    n = math.ceil((length - o) / (tile - o))
    size = min(tile, math.ceil((length + (n - 1) * o) / n))
    return [round(i * (length - size) / (n - 1)) for i in range(n)], size


def slice_image_grid(
    img: Image.Image,
    tiles_dir: Path,
    dpi: int = 300,
    tile_size: int = 1500,
    min_overlap: float = 0.15,
    white_threshold: int = 250,
    window: list[int] | None = None,
) -> list[dict]:
    """Slice image into evenly spread overlapping tiles (smart tiling, see axis_tiles) and drop blank white tiles.
    window = detection area [x1, y1, x2, y2] in crop px: only it is tiled; origins stay in crop px."""
    tiles_dir.mkdir(parents=True, exist_ok=True)
    wx1, wy1, w, h = window or [0, 0, *img.size]
    ox, tw = axis_tiles(w - wx1, tile_size, min_overlap)
    oy, th = axis_tiles(h - wy1, tile_size, min_overlap)
    xs, ys = [wx1 + o for o in ox], [wy1 + o for o in oy]

    manifest_tiles = []
    for r_idx, y1 in enumerate(ys, start=1):
        y2 = min(h, y1 + th)
        for c_idx, x1 in enumerate(xs, start=1):
            x2 = min(w, x1 + tw)
            tile = img.crop((x1, y1, x2, y2))
            arr = np.asarray(tile)
            if np.all(arr >= white_threshold):
                continue
            tid = f"T{r_idx:02d}C{c_idx:02d}"
            tile_path = tiles_dir / f"{tid}.png"
            tile.save(tile_path)
            manifest_tiles.append(
                {
                    "id": tid,
                    "origin": [x1, y1],
                    "bbox": [x1, y1, x2, y2],
                    "width": x2 - x1,
                    "height": y2 - y1,
                    "dpi": dpi,
                    "path": f"tiles/{tid}.png",
                }
            )
    return manifest_tiles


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


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare 300 DPI crop and smart-spread overlapping tiles.")
    parser.add_argument("run_dir", type=Path, help="Initialized run directory containing input/source.pdf")
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--tile-size", type=int, default=1500)
    parser.add_argument("--min-overlap", type=float, default=0.15,
                        help="minimum overlap between neighbouring tiles as a fraction of tile size (default 0.15 = 225 px at 1500 px, "
                             "> the largest symbol, ~90 px instrument bubble at 300 DPI); tiles are spread evenly above it")
    parser.add_argument("--overlap", type=float, default=None, help=argparse.SUPPRESS)  # legacy alias of --min-overlap
    parser.add_argument("--crop-bbox", type=str, default=None, help="x1,y1,x2,y2 (300 DPI) overriding the OpenCV crop, e.g. from the model fallback prompt")
    parser.add_argument("--detect-bbox", type=str, default=None,
                        help="x1,y1,x2,y2 in CROP 300 DPI px: drawing area to tile for detection, leaving out equipment data blocks / "
                             "notes separated from the drawing by blank space (read once at the metadata step). Default: whole crop")
    args = parser.parse_args()

    run_dir = args.run_dir
    pdf_path = run_dir / "input/source.pdf"
    if not pdf_path.is_file():
        raise FileNotFoundError(f"Missing {pdf_path}; run run_package.py init first")

    overview_path = run_dir / f"render/overview_{args.dpi}dpi.png"
    overview = render_pdf(pdf_path, overview_path, dpi=args.dpi)

    cv = propose(overview, args.dpi)
    if args.crop_bbox:
        bbox = [int(v.strip()) for v in args.crop_bbox.split(",")]
        if len(bbox) != 4:
            raise ValueError("--crop-bbox must be x1,y1,x2,y2")
        crop_method = "given_bbox"
    else:
        bbox, crop_method = cv["crop"], cv["method"]
    crop_img = overview.crop(tuple(bbox))
    if args.crop_bbox:  # window / mask are proposed inside the given crop
        cv = propose(crop_img, args.dpi)
        cv["detect"] = [cv["crop"][0] + cv["detect"][0], cv["crop"][1] + cv["detect"][1], cv["crop"][0] + cv["detect"][2], cv["crop"][1] + cv["detect"][3]]
        cv["mask"] = [[cv["crop"][0] + m[0], cv["crop"][1] + m[1], cv["crop"][0] + m[2], cv["crop"][1] + m[3]] for m in cv["mask"]]
    crop_path = run_dir / f"render/crop_{args.dpi}dpi.png"
    crop_img.save(crop_path)

    crop_review = {
        "status": "PENDING",
        "method": crop_method,
        "dpi": args.dpi,
        "overview_path": str(overview_path.relative_to(run_dir)),
        "crop_path": str(crop_path.relative_to(run_dir)),
        "crop_bbox_px": bbox,
        "note": "Verify visually against overview before setting status to PASS.",
    }
    (run_dir / "crop_review.json").write_text(json.dumps(crop_review, indent=2) + "\n")

    mo = args.overlap if args.overlap is not None else args.min_overlap
    cw, ch = crop_img.size
    if args.detect_bbox:
        window = [int(v.strip()) for v in args.detect_bbox.split(",")]
        if len(window) != 4 or not (0 <= window[0] < window[2] <= cw and 0 <= window[1] < window[3] <= ch):
            raise ValueError(f"--detect-bbox must be x1,y1,x2,y2 inside the crop (0,0,{cw},{ch})")
        mask = []
    else:
        window, mask = cv["detect"], cv["mask"]
    crop_review["detect_method"] = "given_bbox" if args.detect_bbox else "opencv"
    crop_review["whiteout_crop_px"] = mask  # title block / revision table / data blocks painted white before tiling
    outside = long_runs_outside(crop_img, window) if window != [0, 0, cw, ch] else []
    if window != [0, 0, cw, ch]:
        crop_review["detect_bbox_crop_px"] = window
        crop_review["detect_outside_long_runs"] = outside
        crop_review["note"] += (" Detection window set: confirm everything outside it is data block / notes text (read at metadata step)"
                                + (f"; {len(outside)} long ink runs lie outside it and must each be reviewed." if outside else "."))
        (run_dir / "crop_review.json").write_text(json.dumps(crop_review, indent=2) + "\n")
    (run_dir / "crop_review.json").write_text(json.dumps(crop_review, indent=2) + "\n")
    tiles = slice_image_grid(
        white_out(crop_img, mask),
        run_dir / "tiles",
        dpi=args.dpi,
        tile_size=args.tile_size,
        min_overlap=mo,
        window=window,
    )
    fx = axis_tiles(window[2] - window[0], args.tile_size, mo)
    fy = axis_tiles(window[3] - window[1], args.tile_size, mo)
    manifest = {
        "dpi": args.dpi,
        "tile_size": args.tile_size,
        "tiling": "smart (fewest tiles per axis with overlap >= min_overlap, tile shrunk to fit, origins spread evenly)",
        "min_overlap": mo,
        "origins_x": [window[0] + o for o in fx[0]],
        "tile_px": [fx[1], fy[1]],  # fitted tile width x height (<= tile_size)
        "origins_y": [window[1] + o for o in fy[0]],
        "crop_size": list(crop_img.size),
        "detect_bbox": window,
        "whiteout": mask,
        "tiles": tiles,
    }
    (run_dir / "tiles/tile_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Rendered {overview.size}, cropped {bbox} -> {crop_img.size}, wrote {len(tiles)} non-blank tiles "
          f"(tile {fx[1]}x{fy[1]} px, x origins {manifest['origins_x']}, y origins {manifest['origins_y']}, detection window {window})")
    if outside:
        print(f"WARNING: {len(outside)} long ink runs (>=150 px) lie outside the detection window: {outside[:10]}"
              f"{' ...' if len(outside) > 10 else ''} -> review in crop_review.json before PASS")


if __name__ == "__main__":
    main()
