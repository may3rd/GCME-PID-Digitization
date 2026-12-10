# GARNET Full-Sheet P&ID Digitization Approach Plan

**Status:** Active approach plan · Updated 2026-12-05 per Maetee's workflow and flow-direction instructions
**Standard Resolution:** **300 DPI** for standard full-sheet symbol and line detection (cuts tile count and OpenRouter/vision token usage by ~60–75%); **600 DPI** crops reserved only for dense crossings, unreadable tags, or unresolved `HOLD` regions.

---

## Model selection

No model is built into the skill. Every step runs on the model the user names; when they name none, suggest the model of the agent calling the skill (or the GCME-PID-Digitization AI settings `model`) and confirm before the first paid call. A per-step override beats the default. Step keys: `crop` (drawing-area bbox), `metadata` (title block), `symbols` (Step 2), `trace` (Steps 6 / 6a / 6b and the Step 6c tile check), `recover` (R23, after the tile check), `reread` (tier 2 and the Step 6c 600 DPI hold re-read).
- Record overrides in `RUN/model_config.json`: `{"default": "", "steps": {"trace": "<model id>"}}`. Treat it as a hashed run input; an empty file or empty values mean the default above.
- Scripts (`scripts/model_select.py`): `--model M` for all steps, `--step-model STEP=M` (repeatable) per step, or `model_config.json`; order is `--step-model`, config step, `--model`, config default, env `GARNET_MODEL`; nothing set = the script stops before any paid call. The pipeline prints the models it will use.
- In-session reads (`crop`, `metadata`, `reread`, or any step run by an agent): do them yourself on the default model; when a step names a different model, run that read in a sub-agent on that model.
- Record the exact model per tile, batch and step in the audit. Never switch a step's model silently.

## Pipeline Steps

| Step | Work | AI model to be used | Output / gate |
|---|---|---|---|
| 1 | Crop drawing area, prepare source, tile, and triage | `prepare_tiles.py` OpenCV crop/window/white-out (`cv_crop.py`) + `offline_triage.py` (no AI); `crop` model only as fallback | **Hard stop:** do not proceed until the drawing-area crop is verified. |
| 1.1 | Read P&ID metadata | OpenCode Go DeepSeek V4.1 Flash (small vision) | Record exact printed metadata and source evidence in `drawing_metadata.json` and the run output. |
| 2 | Detect symbols and lines | the **step model** | Log the exact provider/model for each tile or batch; preserve raw detections. |
| 2.1 | Create and review tile overlays | No AI model; deterministic renderer and visual review | Create one overlay per tile and review it before consolidation. |
| 3 | Deduplicate overlaps and combine detection tiles | Deterministic Python/SAHI-style merging script (no AI) | Combine tile detections into sheet coordinates; keep provenance; do not join unsupported paths. |
| 4 | Consolidate and classify symbols | `offline_consolidate.py` (no AI); DeepSeek V4.1 Flash only for unresolved `uncertain` classes | Apply S1–S5; ambiguous classifications remain HOLD. |
| 5 | Filter non-pipe detections | `offline_consolidate.py` (no AI) | Preserve removed records and reasons. |
| 6 | Trace continuous pipes and determine flow | `trace` model (`reasoning.effort = "high"`) on 150 DPI crop (scaled ×2) + deterministic QA overlay | Apply golden rules **R0–R22**; record direction and evidence for every line; unresolved or conflicting direction is HOLD. |
| 6.1 | Detect instrument text and trace signal connections | Permitted vision model for targeted reading; deterministic path tracing and visual review | Preserve exact printed text, source coordinates, raw detections, connection evidence, direction and medium status; unresolved paths stay HOLD. |
| 7 | Render, validate, and deliver | No AI model for rendering or checks; self-check and source review | One active `deliver/`, including connectivity and knowledge graphs; DEXPI only when gates permit. |


### Step 1 — Drawing-Area Crop, Preparation & Tile Triage (300 DPI Standard)
- Freeze and hash the source PDF. `prepare_tiles.py` proposes the crop, detection window and white-out boxes with OpenCV (`scripts/cv_crop.py`, no model). Only if the overlay check shows a wrong crop, use the `crop` model on a **150 DPI** overview with `references/drawing-crop-prompt.md` and pass `--crop-bbox x1,y1,x2,y2` (×2 to 300 DPI).
- Run `python3 scripts/prepare_tiles.py RUN_DIR [--crop-bbox x1,y1,x2,y2]` to apply the crop at 300 DPI and slice into overlapping patches (at most `1500 × 1500 px`, smart tiling: fewest tiles per axis with overlap ≥ `--min-overlap` 15% = 225 px, then the tile shrunk per axis to the smallest size keeping that count (manifest `tile_px`), origins spread evenly; the manifest records `origins_x`/`origins_y`), omitting exact-white interior/margin cells and writing `tiles/tile_manifest.json`. The OpenCV detection window (or a given `--detect-bbox x1,y1,x2,y2`, crop px) leaves out equipment data blocks or notes that lie apart from the drawing across a blank band: only that window is tiled (origins stay in crop px, `detect_bbox` in the manifest), the data blocks are transcribed once with the metadata (raw text + source region), and every straight ink run ≥ 150 px outside the window (`crop_review.json` `detect_outside_long_runs`) must be reviewed as data-block/table border, not drawing, before the crop gate is PASS.
- **Hard gate:** verify the crop visually against the source overview. It must exclude the outer frame border while retaining the complete drawing. Do not proceed to Step 1.1 or any later step until `crop_review.json` is verified `PASS`. If any drawing content is clipped, adjust `--crop-bbox` and re-slice; keep the run on HOLD meanwhile.
- **Hard gate:** verify the crop visually against the source overview. It must exclude the frame border and title block while retaining the complete drawing. Do not proceed to Step 1.1 or any later step until `crop_review.json` is verified `PASS`. If the frame is unclear or any drawing content is clipped, adjust the crop and re-slice; keep the run on HOLD meanwhile.
- Retain a 600 DPI reference only for targeted QA or unreadable small text (honor a different explicit per-run DPI choice, such as the 0003A run).
- Run **Jev** (`jev-1.14.0` or configured routing model) across non-blank tiles to classify each tile (`both`, `symbols-only`, `lines-only`, `skip`, or `unsure`) with a conservative confidence gate. Route uncertain tiles to detection so no drawing area is silently missed.

### Step 1.1 — P&ID Metadata Extraction
- Use **OpenCode Go DeepSeek V4.1 Flash** as a small vision model to read the title block and other printed P&ID metadata.
- Record exact printed values, including sheet number, drawing title, revision, project/unit, and any printed status/date fields, in `drawing_metadata.json` and the run output. Preserve raw transcription, source region, and confidence/status for each field. Unreadable or conflicting values stay `HOLD`; never infer missing metadata.

### Step 2 — Symbol & Line Detection (300 DPI Standard)
- Run symbol and line detection on routed tiles using the **step model**. Record the exact provider/model per tile or batch; do not silently change models or call other bots.
- Use the versioned symbol and line detection prompts in `references/` unchanged except for their input blocks. Save the rendered prompt and hash for each call; preserve raw response and provider/model provenance.
- Enforce compact structured JSON output in sheet coordinates with source tile IDs/origins, bounding boxes or polylines, raw printed text/tags, and explicit `HOLD` flags for uncertain items.
- Escalate individual crops to **600 DPI** only when 300 DPI leaves small text (reducer callouts, instrument tags, line numbers) ambiguous, unless the person explicitly selected another DPI for the run.

### Step 2.1 — Per-Tile Overlay Review
- Create a review overlay for **every tile**, showing the source tile with symbol boxes, line polylines (using distinct high-contrast colors per line for easy review), labels, tile ID/origin, and uncertainty/HOLD marks on separate readable layers.
- Use a deterministic renderer; no AI model is required to draw the overlay. Compare each overlay with its exact source tile and review it before consolidation. Missing overlays, coordinate shifts, clipped paths, or unresolved detections block progression; correct them or retain the affected area on HOLD.

### Step 3 — Consolidation, Deduplication & Tile Reassembly (No AI)
- Run a deterministic Python/SAHI-style merging script (no AI model) across `tiles/tile_manifest.json` and raw `detect/symbol/` + `detect/line/` outputs to combine tile detections back into verified-crop sheet coordinates:
  - **Symbols:** Deduplicate overlapping records across adjacent tiles using spatial IoU/NMM, center proximity, category family, and tag match (union-find), preserving full `source_records` provenance.
  - **Lines:** Stitch collinear/overlapping pipe segments across tile boundaries into consolidated runs, attach nearby line-number/size labels, and link symbols to intersecting/adjacent line runs (`OK` vs. `HOLD` distance thresholds).
  - **GARNET sizing discipline:** Printed sizes win; any inferred size must carry `HOLD`, `size_inferred`, and `size_basis`.

### Step 4 — Merged Symbol Consolidation & Explicit Symbol Classification
- Verify every detected symbol box against sheet pixel ink density and exact tile `origin_px` to drop zero-ink ghost boxes caused by tile-offset mismatches (**Rule S1**).
- Merge contained tile-boundary fragments (`>=85%` containment or edge-clipped suffix/arrow tips) into their parent symbol or line-number label, keeping the longest complete printed string (**Rule S2**).
- Assign an explicit engineering `symbol_class` (**Rule S3**): `centrifugal_pump`, `motor_driver`, `equipment_tag_label`, `gate_valve`, `globe_valve`, `check_valve`, `control_valve`, `diaphragm_actuator`, `instrument_tag`, `inline_flow_element`, `restriction_orifice`, `reducer`, `inline_strainer`, `spectacle_blind`, `pipe_cap`, `spec_break`, `offpage_connector`, `flow_arrow`, `line_number_label`, and `drawing_text` (archived separately per **Rule S5**).
- For `reducer` items (**Rule S4**), preserve printed callouts verbatim; mark inferred ends `HOLD` with `size_inferred` and `size_basis`.

### Step 5 — Non-Pipe Line Filtering
- Filter out non-pipe line detections (`leader`, `signal`, `connection/instrument_link`, `arrow`, border/title-block lines) using Jev (when configured in Routing & Extraction) or deterministic group classification, keeping only process/utility pipe runs (`thick`/`thin`) and archiving removed non-pipe records separately for auditability.

### Step 6 — Section-to-Line Assembly & Flow Direction
- Run the `trace` model (`reasoning.effort = "high"`) on the 150 DPI verified crop (scaling returned vertices ×2 to 300 DPI) to trace continuous pipe runs, line numbers, and flow direction under the non-negotiable golden rules in `references/pipe-continuity-rules.md` (**R0–R22** and the Continuity QA Gate). Render the multicolor QA overlay with consistent color per core line number. Record any sheet-local engineer overrides as separate versioned per-run inputs in the run audit.
- **Step 6c tile check:** `scripts/tile_trace.py` asks the `trace` model, per 300 DPI tile, which listed inline items each traced pipe really passes through (each item owned by one tile, the nearest centre), plus missed stubs, instrument connections, signals and size callouts. It costs one call per tile; an unanswered tile is skipped. Then R23 recovery (`recover_floating.py`) runs, skipping any recovered pipe that ≥ 80 % overlaps an existing path. Then the hold re-read (`hold_reread.py`, the `reread` model) shows each ink finding no record covers in its own 600 DPI crop rendered from the source PDF; what it identifies is added to the items and its pipe, a misread check valve is retyped, and a finding judged not a symbol is settled. One call per finding. Last, `ink_taps.py` (no model) connects each field instrument nothing connects yet: from its drawn bubble it walks the solid tap line, jumping across bridle or root valves, to a traced pipe (a tee is spliced in) or an equipment outline, and adds `impulse_tube` signals (basis `ink tap`); `audit/ink_taps.json` logs each instrument tried. Equipment that is not a box (a drum with a boot) is traced with `outline_150dpi_px`; its nozzles bind to the equipment whose outline is nearest.
- After tracing, the deterministic gates run in `clean_and_finalize.py`: tag-bubble fold, nozzle-tick endpoints, R34 reducer chains, the pump discharge check and the ink gate (`ink_extract.py`: uncovered ink, circles, bow-ties and spectacle blinds, the check-valve Z test, and instrument boxes read off their drawn bubble moved onto it). Each finding is a HOLD row; nothing is moved except the bubble fold, the nozzle endpoints and a check-valve box snapped onto its drawn Z, and a spectacle blind's box grown to its whole drawn extent (ring, disk, stem and the flange bars on the pipe).
- Preserve each traced pipe section as an immutable, sourced polyline edge between visible endpoints, junctions, devices or designation breaks. Remove non-pipe detections before junction pairing. Build a provisional connectivity graph for review; it is not evidence that its candidate joins are real.
- Confirm junctions, crossings, gaps, inline-device continuation, nozzle-neck contact, equipment boundaries and off-page attachments against the source overlay. Record accepted and rejected join candidates with source location, rule and reason. Never join by proximity, thickness, a shared label or model assertion alone; never continue through equipment.
- Assign exact printed line identity using visible label/leader evidence. Keep the core identity distinct from each section's printed size, class and insulation. A core line can span changes at reducers or class/insulation breaks. Preserve printed designations verbatim; inferred values carry basis and HOLD. An unresolved label assignment stays HOLD and cannot establish a join.
- Assign direction to each section from explicit arrows first, then supported engineering evidence. Record direction, basis, evidence location and `ARROW_CONFIRMED`, `INFERRED` or `HOLD`. Do not use inferred flow to prove physical connectivity. A final line has one direction only when its sections support it; otherwise retain section directions and a line-level HOLD.
- Group sections into final lines only after the accepted joins and line identity are reviewed. Preserve section IDs, branch topology, designation spans and separate connectivity, identity, flow and designation statuses. Do not collapse branches into a single start-to-end chord.
- Before export, check that every pipe section belongs to exactly one final line or is explicitly orphan/HOLD; every accepted join has rule and source evidence; and each multi-section line is connected by its accepted joins. Review the full-sheet overlay. Candidate/HOLD graph edges never become confirmed merely because a graph builder can connect them.

### Step 6.1 — Instrument Text & Signal Connections
- Detect and transcribe every instrument tag and nearby instrument text from the verified crop or targeted 600 DPI region. Store the raw reading, exact printed text, bbox/coordinates, source tile, provider/model, returned usage and confidence/status; unreadable or conflicting text remains HOLD.
- Trace signal and impulse paths on the source raster from visible endpoints through bends and junctions. Distinguish process pipe, impulse tubing and signal lines. A model may propose a path; confirm it against a deterministic overlay and exact source region before recording a connection.
- Record each confirmed or candidate connection with stable IDs, both endpoints (or `UNRESOLVED`), path vertices, source evidence, connection status, direction and basis, and signal-medium status. Do not infer medium from color alone. Keep unresolved endpoints, direction and medium as separate HOLD entries.
- Reconcile instrument text, signal paths and their graph edges before delivery. Preserve raw detections, rejected candidates and review decisions in `audit/`.

### Step 7 — True-Path Overlay Rendering & Final Package Export
- Render visual QA overlays strictly **along every detected polyline vertex/bend** (`polyline_sheet_px`), never straight start-to-end chords, using distinct high-contrast colors per line/run for easy visual review, alongside clean symbol bounding boxes and smart non-overlapping callout labels. Keep one review overlay for each tile and full-sheet/preview overlays where applicable.
- Export auditable registers, instrument text, signal connections, pipe flow evidence, connectivity and knowledge graph JSON/viewers, HOLD list and QA report. Include `drawing_metadata.json`; export DEXPI only when its gates permit. Deliver the complete run folder, including `audit/`, `input/`, `render/`, `tiles/` and raw detections, with no ZIP required.
