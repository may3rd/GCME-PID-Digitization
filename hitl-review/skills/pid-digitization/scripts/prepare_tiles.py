#!/usr/bin/env python3
"""Deterministic PDF-to-300-DPI render, border/title-block crop, and SAHI-style 20%-overlap tiling."""
import argparse
import json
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


def slice_image_grid(
    img: Image.Image,
    tiles_dir: Path,
    dpi: int = 300,
    tile_size: int = 1500,
    overlap: float = 0.2,
    white_threshold: int = 250,
) -> list[dict]:
    """Slice image with SAHI-compatible sliding window and drop blank white tiles."""
    tiles_dir.mkdir(parents=True, exist_ok=True)
    w, h = img.size
    step = max(1, int(round(tile_size * (1.0 - overlap))))

    xs = list(range(0, max(1, w - tile_size + 1), step))
    if not xs or xs[-1] + tile_size < w:
        xs.append(max(0, w - tile_size))
    ys = list(range(0, max(1, h - tile_size + 1), step))
    if not ys or ys[-1] + tile_size < h:
        ys.append(max(0, h - tile_size))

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


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare 300 DPI crop and 20%-overlap tiles.")
    parser.add_argument("run_dir", type=Path, help="Initialized run directory containing input/source.pdf")
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--tile-size", type=int, default=1500)
    parser.add_argument("--overlap", type=float, default=0.2)
    parser.add_argument("--crop-bbox", type=str, default=None, help="Optional x1,y1,x2,y2 from small vision model")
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

    tiles = slice_image_grid(
        crop_img,
        run_dir / "tiles",
        dpi=args.dpi,
        tile_size=args.tile_size,
        overlap=args.overlap,
    )
    manifest = {
        "dpi": args.dpi,
        "tile_size": args.tile_size,
        "overlap": args.overlap,
        "crop_size": list(crop_img.size),
        "tiles": tiles,
    }
    (run_dir / "tiles/tile_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Rendered {overview.size}, cropped {bbox} -> {crop_img.size}, wrote {len(tiles)} non-blank tiles")


if __name__ == "__main__":
    main()
