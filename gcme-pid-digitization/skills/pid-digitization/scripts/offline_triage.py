#!/usr/bin/env python3
"""Deterministic offline tile triage (replaces AI triage in Step 1)."""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image


def triage_tiles(run_dir: Path, min_ink_ratio: float = 0.0005) -> list[dict]:
    manifest = json.loads((run_dir / "tiles/tile_manifest.json").read_text())
    results = []
    for tile in manifest.get("tiles", []):
        tid = tile["id"]
        tile_path = run_dir / tile["path"]
        gray = np.asarray(Image.open(tile_path).convert("L"))
        ink_ratio = float((gray < 200).mean())
        route = "skip" if ink_ratio < min_ink_ratio else "both"
        results.append(
            {
                "tile_id": tid,
                "route": route,
                "ink_ratio": round(ink_ratio, 6),
                "method": "deterministic_ink_triage",
            }
        )
    (run_dir / "tiles/tile_triage.json").write_text(json.dumps(results, indent=2) + "\n")
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Offline ink-density tile triage (no AI).")
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--min-ink-ratio", type=float, default=0.0005)
    args = parser.parse_args()
    rows = triage_tiles(args.run_dir, args.min_ink_ratio)
    routed = sum(1 for r in rows if r["route"] != "skip")
    print(f"Triaged {len(rows)} tiles: {routed} routed, {len(rows) - routed} skipped")


if __name__ == "__main__":
    main()
