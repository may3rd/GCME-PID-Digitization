# Drawing-area crop prompt · v1 (150 DPI)

**Fallback only.** `scripts/prepare_tiles.py` proposes the crop, detection window and white-out boxes with OpenCV (`scripts/cv_crop.py`, no model call). Use this prompt only when that crop fails the visual check.

Send a **150 DPI** overview image of the P&ID sheet to the chosen `crop` model to propose the active drawing-area crop box, then scale the returned coordinates to 300 DPI (`× 2`) before passing `--crop-bbox` to `scripts/prepare_tiles.py`.

## Input block

- Overview image (150 DPI): `{{overview_150dpi}}`
- Image width and height in pixels (150 DPI): `{{width}}`, `{{height}}`
- Target render DPI: `300`

## Task

Inspect the full 150 DPI P&ID sheet. Propose `[x1, y1, x2, y2]` in **150 DPI pixel coordinates** for the active process drawing area:
- **Include:** all process lines, equipment, valves, instruments, tags, and off-page connectors inside the main drawing area.
- **Exclude:** the outer sheet frame/border, the right-hand General Notes panel, the bottom/right title block, and the revision table.

Also propose `detect_bbox_150dpi`, the part of the crop holding process drawing (lines, symbols, tags, labels, off-page connectors). Leave out equipment data blocks (ITEM No. / SERVICE / DESIGN CAPACITY ...) and free notes only when a blank band separates them from the drawing; otherwise set it equal to `crop_bbox_150dpi`. Convert it to crop 300 DPI px (`× 2`, minus the crop origin) for `--detect-bbox`.

Return only valid JSON:

```json
{
  "prompt_version": "crop-v1",
  "dpi": 150,
  "crop_bbox_150dpi": [0, 0, 1, 1],
  "detect_bbox_150dpi": [0, 0, 1, 1],
  "data_blocks_150dpi": [[0, 0, 1, 1]],
  "excluded_regions": ["outer_border", "title_block", "general_notes"],
  "note": "short reason"
}
```
