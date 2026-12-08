#!/usr/bin/env python3
"""Deterministic PDF-to-300-DPI render, border/title-block crop, optional detection window, and smart overlapping tiling."""
import argparse
import json
import math
from pathlib import Path

import numpy as np
from pdf2image import convert_from_path
from PIL import Image

Image.MAX_IMAGE_PIXELS = None


def render_pdf(pdf_path: Path, out_png: Path, dpi: int = 300) -> Image.Image:
    pages = convert_from_path(str(pdf_path), dpi=dpi, first_page=1, last_page=1)
    if not pages:
        raise RuntimeError(f"No pages rendered from {pdf_path}")
    img = pages[0].convert("RGB")
    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png)
    return img


def detect_drawing_bbox(img: Image.Image) -> list[int]:
    """Detect the biggest outer rectangle border and crop just inside it."""
    gray = np.asarray(img.convert("L"))
    h, w = gray.shape
    ink = gray < 200

    row_density = ink.mean(axis=1)
    col_density = ink.mean(axis=0)

    top_candidates = np.where(row_density[: int(h * 0.15)] > 0.5)[0]
    bot_candidates = np.where(row_density[int(h * 0.85) :] > 0.5)[0] + int(h * 0.85)
    left_candidates = np.where(col_density[: int(w * 0.15)] > 0.5)[0]
    right_candidates = np.where(col_density[int(w * 0.85) :] > 0.5)[0] + int(w * 0.85)

    # Use outermost frame lines (biggest rectangle) + 4px inset
    y1 = int(top_candidates[0]) + 4 if len(top_candidates) else 0
    y2 = int(bot_candidates[-1]) - 4 if len(bot_candidates) else h
    x1 = int(left_candidates[0]) + 4 if len(left_candidates) else 0
    x2 = int(right_candidates[-1]) - 4 if len(right_candidates) else w

    if x2 - x1 < w * 0.5 or y2 - y1 < h * 0.5:
        return [0, 0, w, h]
    return [x1, y1, x2, y2]


def axis_origins(length: int, tile: int, min_overlap: float) -> list[int]:
    """Smart tiling: fewest tiles covering [0, length) with every neighbour overlap >= min_overlap * tile, origins
    spread evenly so the last row/column is never a near-duplicate of the one before (the old fixed-stride grid
    added a final tile shifted by only a few px when the length overran by a little)."""
    if length <= tile:
        return [0]
    max_stride = tile * (1.0 - min_overlap)
    n = math.ceil((length - tile) / max_stride) + 1
    return [round(i * (length - tile) / (n - 1)) for i in range(n)]


def slice_image_grid(
    img: Image.Image,
    tiles_dir: Path,
    dpi: int = 300,
    tile_size: int = 1500,
    min_overlap: float = 0.15,
    white_threshold: int = 250,
    window: list[int] | None = None,
) -> list[dict]:
    """Slice image into evenly spread overlapping tiles (smart tiling, see axis_origins) and drop blank white tiles.
    window = detection area [x1, y1, x2, y2] in crop px: only it is tiled; origins stay in crop px."""
    tiles_dir.mkdir(parents=True, exist_ok=True)
    wx1, wy1, w, h = window or [0, 0, *img.size]
    xs = [wx1 + o for o in axis_origins(w - wx1, tile_size, min_overlap)]
    ys = [wy1 + o for o in axis_origins(h - wy1, tile_size, min_overlap)]

    manifest_tiles = []
    for r_idx, y1 in enumerate(ys, start=1):
        y2 = min(h, y1 + tile_size)
        for c_idx, x1 in enumerate(xs, start=1):
            x2 = min(w, x1 + tile_size)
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
    parser.add_argument("--crop-bbox", type=str, default=None, help="Optional x1,y1,x2,y2 from small vision model")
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

    if args.crop_bbox:
        bbox = [int(v.strip()) for v in args.crop_bbox.split(",")]
        if len(bbox) != 4:
            raise ValueError("--crop-bbox must be x1,y1,x2,y2")
        crop_method = "small_vision_model_bbox"
    else:
        bbox = detect_drawing_bbox(overview)
        crop_method = "deterministic_python_projection"
    crop_img = overview.crop(tuple(bbox))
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
    window = [0, 0, *crop_img.size]
    if args.detect_bbox:
        window = [int(v.strip()) for v in args.detect_bbox.split(",")]
        cw, ch = crop_img.size
        if len(window) != 4 or not (0 <= window[0] < window[2] <= cw and 0 <= window[1] < window[3] <= ch):
            raise ValueError(f"--detect-bbox must be x1,y1,x2,y2 inside the crop (0,0,{cw},{ch})")
    outside = long_runs_outside(crop_img, window) if args.detect_bbox else []
    if args.detect_bbox:
        crop_review["detect_bbox_crop_px"] = window
        crop_review["detect_outside_long_runs"] = outside
        crop_review["note"] += (" Detection window set: confirm everything outside it is data block / notes text (read at metadata step)"
                                + (f"; {len(outside)} long ink runs lie outside it and must each be reviewed." if outside else "."))
        (run_dir / "crop_review.json").write_text(json.dumps(crop_review, indent=2) + "\n")
    tiles = slice_image_grid(
        crop_img,
        run_dir / "tiles",
        dpi=args.dpi,
        tile_size=args.tile_size,
        min_overlap=mo,
        window=window,
    )
    manifest = {
        "dpi": args.dpi,
        "tile_size": args.tile_size,
        "tiling": "smart (fewest tiles per axis with overlap >= min_overlap, origins spread evenly)",
        "min_overlap": mo,
        "origins_x": [window[0] + o for o in axis_origins(window[2] - window[0], args.tile_size, mo)],
        "origins_y": [window[1] + o for o in axis_origins(window[3] - window[1], args.tile_size, mo)],
        "crop_size": list(crop_img.size),
        "detect_bbox": window,
        "tiles": tiles,
    }
    (run_dir / "tiles/tile_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Rendered {overview.size}, cropped {bbox} -> {crop_img.size}, wrote {len(tiles)} non-blank tiles "
          f"(x origins {manifest['origins_x']}, y origins {manifest['origins_y']}, detection window {window})")
    if outside:
        print(f"WARNING: {len(outside)} long ink runs (>=150 px) lie outside the detection window: {outside[:10]}"
              f"{' ...' if len(outside) > 10 else ''} -> review in crop_review.json before PASS")


if __name__ == "__main__":
    main()
