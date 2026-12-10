# Line detection prompt · v1

Use this prompt unchanged for every line detection call. Supply the verified source tile and replace only the input block. Save the rendered prompt, its SHA-256, raw model response, exact provider/model, and returned usage/cost (or unknown) with the tile record. Detection is a proposal; the exact-tile overlay review decides whether it can progress.

## Input block

- Tile ID: {{tile_id}}
- Tile image: {{tile_image}}
- Tile origin in verified crop pixels: {{origin_x}}, {{origin_y}}
- Tile width and height in pixels: {{width}}, {{height}}
- Render DPI: {{dpi}}
- Verified crop/source hash: {{source_sha256}}

## Task

Sweep the entire tile, including all edges and overlap margins. Trace every visible linear path as an ordered polyline **through its actual bends**, splitting at visible endpoints, junctions, inline devices, equipment boundaries, and designation breaks. Include process/utility pipes, signal lines, instrument impulse/connection lines, leaders, arrows, and other linear marks as separate candidates so later filtering can retain exclusion reasons. Record dashed or dotted style and visible junction dots. Exclude text glyph strokes and symbol outlines as line paths. If a path exits the tile, end it at the tile boundary and mark it clipped.

Return only valid JSON in the shape below. Coordinates are **tile-local pixels** in `[0..width, 0..height]` (do not add tile origin; `scripts/merge_tiles.py` shifts and snaps to ink deterministically). Each polyline has at least two ordered [x,y] vertices; retain every visible bend. Do not infer a hidden continuation through text, equipment, crossings or gaps. A crossing is not a junction without visible connection evidence. Do not assign a final line number, direction, size, class, insulation, or merged pipe identity. Mark uncertain path class, endpoint or crossing HOLD and state the visible issue. Empty detections are valid only after inspecting the whole tile; invalid JSON is never an empty detection.

## JSON output

{
  "prompt_version": "line-v2",
  "tile_id": "{{tile_id}}",
  "origin_px": [{{origin_x}}, {{origin_y}}],
  "dpi": {{dpi}},
  "detections": [
    {
      "local_id": "L001",
      "kind_candidate": "pipe",
      "polyline_tile_px": [[0, 0], [1, 0]],
      "stroke_style": "solid",
      "start": "visible_endpoint",
      "end": "tile_edge",
      "junction_marks_tile_px": [],
      "status": "CANDIDATE",
      "hold_reason": null,
      "edge_clipped": true,
      "visual_evidence": "short description of visible path"
    }
  ],
  "coverage_note": "Describe regions too dense, faint or obscured to inspect; empty string if none."
}

Use sequential local IDs unique within this tile. Allowed kind_candidate values: pipe, signal, impulse, leader, arrow, other, uncertain. Allowed status values: CANDIDATE, HOLD. CANDIDATE does not mean confirmed.
