# Symbol detection prompt · v3

Use this prompt unchanged for every symbol detection call (use **high reasoning** for dense/detailed tiles). Supply the verified source tile and replace only the input block. Save the rendered prompt, its SHA-256, raw model response, exact provider/model, and returned usage/cost (or unknown) with the tile record. Detection is a proposal; the exact-tile overlay review decides whether it can progress.

## Input block

- Tile ID: {{tile_id}}
- Tile image: {{tile_image}}
- Tile origin in verified crop pixels: {{origin_x}}, {{origin_y}}
- Tile width and height in pixels: {{width}}, {{height}}
- Render DPI: {{dpi}}
- Verified crop/source hash: {{source_sha256}}

## Task

Inspect the entire tile systematically, including all four edges and overlap margins. Propose every visible P&ID symbol and printed symbol-related label. Include equipment, pumps/drivers, valves and actuators, inline devices, reducers, strainers, spectacle blinds, blankoffs, caps, vessel manholes/blind flanges, spec/insulation breaks, off-page connectors, flow arrows, instruments, line-number labels, and other drawing text. Use an uncertain class when the mark cannot be classified. A text label is a separate record; do not turn proximity into ownership. Preserve printed characters, case, numbers, units, punctuation and uncertainty exactly; do not complete clipped or unreadable text from context.

### Mandatory Geometry & Symbol Rules
1. **Instrument bubbles (`instrument`):** For EVERY circular, square-around-circle, hexagonal, or diamond instrument symbol (`PI`, `PT`, `PIC`, `PDT`, `PDI`, `LG`, `LT`, `LI`, `PV`, `PSV` tag bubble, etc.), `bbox_tile_px` MUST enclose the **ENTIRE outer boundary of the geometric symbol (the full circle/shape)**—NEVER just the inner text letters! Do NOT emit a second text-only box inside an instrument circle.
2. **Never merge adjacent valves:** Emit one separate, tight `bbox_tile_px` for EACH individual valve bow-tie symbol. NEVER draw one combined bounding box covering two adjacent or stacked valves (e.g., two parallel `2"` isolation valves on `L02B`/`Q02B` or `Q02A`/`L02A`).
3. **Spectacle blinds (`spectacle_blind`):** Detect EVERY spectacle blind on every pipe/nozzle. Visually, a spectacle blind is a short stem perpendicular to the pipe (at a flange/line) ending in **one or two small circles** (typically a pair of small circles—one filled black dot and one open circle, ●○ or ○●—or a single circle at the end of a stem). Enclose the flange bar, stem, and circle(s) tightly as `class_candidate: "spectacle_blind"`.
4. **Manholes & blind flanges (`manhole`):** Detect EVERY vessel manhole, handhole, or blind-flanged nozzle (e.g., `24" ID`, `M01`, `B02`—double parallel flange bars protruding from an equipment shell). Emit `class_candidate: "manhole"` with its tag/size text (e.g., `"B02 24\" ID"` or `"M01 24\" ID"`).
5. **Size callouts are NOT valve tags:** Connection/drain size callouts (`3/4"P`, `2"`, `3"X2"`) are `size_label` records, NEVER the `raw_text` of a valve.

Return only valid JSON in the shape below. Coordinates are **tile-local pixels** in `[0..width, 0..height]` (do not add tile origin; `scripts/merge_tiles.py` shifts deterministically). Boxes are [left, top, right, bottom], with left < right and top < bottom. Use null for unreadable text. Do not invent tags, hidden parts, connections, flow, or engineering meaning. Mark clipped, overlapping or ambiguous marks HOLD and explain why. Include partially visible edge objects so adjacent tiles can be reconciled. If nothing is visible, return an empty detections array with a coverage note; never return an empty response after a parse failure.

## JSON output

{
  "prompt_version": "symbol-v3",
  "tile_id": "{{tile_id}}",
  "origin_px": [{{origin_x}}, {{origin_y}}],
  "dpi": {{dpi}},
  "detections": [
    {
      "local_id": "S001",
      "class_candidate": "gate_valve",
      "bbox_tile_px": [0, 0, 1, 1],
      "raw_text": null,
      "status": "CANDIDATE",
      "hold_reason": null,
      "edge_clipped": false,
      "visual_evidence": "short description of visible mark"
    }
  ],
  "coverage_note": "Describe regions too dense, faint or obscured to inspect; empty string if none."
}

Use sequential local IDs unique within this tile. Allowed status values: CANDIDATE, HOLD. CANDIDATE does not mean confirmed.
