---
name: pid-digitization
description: Digitize a full-sheet GARNET P&ID into audited pipe, symbol, instrument and signal records, connectivity and knowledge graphs, and gated exports. Use for a new P&ID PDF, pipe tracing or merging, instrument/signal extraction, or a requested DEXPI package.
source: person-rule
---

# GARNET P&ID digitization

Run the workflow on the current drawing. A model proposes detections; source evidence and current-run rules decide geometry and engineering status. Keep exact printed tags, numbers and units. Preserve source and raw detections. Never claim engineering acceptance without evidence.

## Bundle map

- Read [approach plan](references/approach-plan.md) at run start and follow its ordered gates. It defines model roles, resolution and Step 6.1 for instrument text and signal connections.
- Read [pipe continuity golden rules](references/pipe-continuity-rules.md) before any pipe tracing or assembly. R0–R40 are non-negotiable for every drawing; sheet-specific overrides remain separate per-run inputs.
- Read [canonical schemas](references/canonical-schemas.md) for the unified **uncropped 600 DPI** coordinate contract, `symbols/items.json`, `lines/connections.json`, and `model/freeze.json`.
- Read [output contract](references/output-contract.md) before creating records or delivery files. It defines the complete working folder, GCME-PID-Digitization layout, and graph deliverables.
- For Step 2 & Step 6, load [symbol detection prompt](references/symbol-detection-prompt.md), [line detection prompt](references/line-detection-prompt.md), and [pipe tracing prompt](references/pipe-tracing-prompt.md) (high reasoning, uncropped 600 DPI).
- Read [guided workflow](references/guided-workflow.md) when the person directs pipe assembly step by step, or [testpack workflow](references/testpack-workflow.md) for fast hydrotest/test-package runs.
- Core deterministic scripts in `scripts/`: `run_pipeline.py` (the pipeline: crop gate, with cross-tile symbol deduplication, tees/nozzles/off-page/signals, printed size parsing, DEXPI 2.0.1 + XSD + round-trip, `build_pipes.py`, `connectivity.py`, and DuckDB KG), `prep.py` (uncropped 600 DPI + GCME-PID-Digitization tiles/preview + PDF text layer), `tile_trace.py` (Step 6c per-tile trace check), `ink_extract.py` (deterministic ink runs, instrument circles, bow-tie valve bodies, spectacle blinds, check-valve Z test), `hold_reread.py` (600 DPI re-read of ink findings no record covers), `recover_floating.py` (R23), `llm_usage_summary.py` (per-step model-call totals from `audit/llm_usage.jsonl`), `ink_taps.py` (instrument tap lines followed in the ink to their pipe or vessel), `merge_pipes.py`, `build_pipes.py` (MD5 freeze gate, CSVs, `.xlsx`, `lineno_overlay.py`, `connectivity.py`), `multisheet/`, `kg_export.py` + `vendor/pid-to-kg/`, `check/delta.py`, `testpack.py`, and `run_package.py`.
- **Multi-sheet jobs:** finish each sheet as its own run, then `python3 scripts/multisheet/pack_hitl.py JOB_DIR RUN_DIR [RUN_DIR ...]` packs them into one GCME-PID-Digitization job (sheet ids from drawing numbers, ids `<sheet>.<id>`, tiles `pages/tiles/<sheet>_r..`). Cross-sheet off-page links come from `scripts/multisheet/link_sheets.py`: a pipe pair only on the exact printed line number on both sheets (opposite or two-way directions), a signal pair only when unique or backed by printed evidence in `JOB_DIR/pairs.json`; everything else stays HOLD. Links go to `job.json` `offpage_links`; `links.csv` and `multisheet_viewer.html` are written beside it. To add a sheet later, run it again with the new run (or `pack_hitl.py JOB_DIR` to rebuild from the runs in `job.json`); `review/` is kept. The job is review-only (no `model/`): GCME-PID-Digitization write-back is untested on multi-sheet models.
- Full DEXPI 2.0.1 exporter, `DEXPI_XML_Schema.xsd`, semantic/size validators, and round-trip graph checker live in `dexpi/`.
- **Code Mode QA & `HOLD` triage (read-only):** For post-run inspection, `HOLD` triage, DuckDB KG queries, or multi-sheet link audits, use `scripts/pid_codemode.py` (`search` / `exec`) or the zero-dependency stdio MCP server `scripts/pid_mcp_server.py` (`pid_search`, `pid_execute`, backed by `scripts/pid_query_sdk.py`) instead of loading raw multi-MB `items.json`, `connections.json`, or `audit/*.json` files into context.
- **Model selection:** no model is built in. Use the model the user names; if they named none, suggest the model you (the calling agent) run on, or the one chosen in GCME-PID-Digitization AI settings, and get their OK before the first paid call. The scripts refuse to run without one. The user may name a model per step (`crop`, `metadata`, `symbols`, `trace`, `recover`, `reread`) via `RUN/model_config.json` or `--step-model STEP=MODEL`. See [approach plan](references/approach-plan.md) Model selection.

## Run

`scripts/run_pipeline.py` is the pipeline. The older `prepare_tiles.py` → `merge_tiles.py` → `offline_consolidate.py` path is kept only for manual / guided runs; never run both on one sheet.

1. Locate the source, approach plan and continuity rules. Keep drawing-specific rules and sheet overrides as versioned, hashed **run inputs**; none are bundled here. A needed rule that is absent keeps its decisions HOLD.
2. Agree the model (see Model selection), then run `python3 scripts/run_pipeline.py SOURCE_PDF RUN_DIR --provider P --model M --drawing-no N`. `prep.py` freezes the source in `input/` (sha256 in `job.json` `source`), renders, proposes the drawing area / detection window / white-out boxes with OpenCV (`cv_crop.py`) and tiles the window (smart tiling, ≤ 1500 px, 225 px overlap).
3. **Crop gate (hard stop, no model call before it):** the first run stops after prep and writes `crop_review.json` (`PENDING`) and `render/crop_review_overlay.png`: window red, white-out blue, every straight ink run ≥ 150 px outside the window magenta. Check the overlay against the sheet: the window must hold all drawing content (off-page connector text included) and leave out the frame, title block and data blocks; every magenta run must be data block or table border. Then either set `status` to `PASS` or rerun with `--detect-bbox x1,y1,x2,y2` (300 DPI sheet px; the `crop` model with [drawing-crop-prompt.md](references/drawing-crop-prompt.md) may propose it), and rerun. A PASS holds only for the window it was given for: a new window starts the review again.
4. Read the title block yourself from the sheet (never from a summary) into `drawing_metadata.json`: each printed field with raw transcription, source region and status; unreadable = `HOLD`. Data blocks left outside the window are transcribed here too.
5. The pipeline then runs without stopping (details: [approach plan](references/approach-plan.md) Steps 2–7 and "run_pipeline.py internals"):
   - Step 2: symbols per tile (`symbols` model, high reasoning), cross-tile dedup; a tile whose call fails is HOLD in `audit/symbol_tiles_hold.json`.
   - Step 6a/6b: full-sheet trace on the 150 DPI preview (`trace` model, high reasoning); Pass 2 only when the self-check finds problems.
   - Step 6c: tile check (`trace`) on tiles that own an inline item; ink taps; R23 floating-item recovery (`recover`); hold re-read of uncovered ink findings at 600 DPI (`reread`); ink taps again.
   - Step 6d–6g and Step 7: deterministic rule passes (R24–R40), `clean_and_finalize.py` gates, freeze, lists, graphs, viewers, overlays, `deliver/manifest.json`.
   With `--provider manual` each call writes `<key>.prompt.md` beside its image; answer it in `<key>.json` and rerun. Every call is logged with provider, model, tokens and returned cost (unknown cost kept as unknown) in `audit/llm_usage.jsonl`; `python3 scripts/llm_usage_summary.py RUN_DIR` totals it by step.
6. Review every tile: compare `audit/tiles/<tile>_overlay.png` (symbols + lines) and `audit/tiles/<tile>_lines_overlay.png` with the source tile, and record one row per tile and kind in `audit/tile_reviews.json`: `{"tile_id": "<tile file stem>", "kind": "symbol" | "line", "status": "PASS" | "HOLD", "note": "..."}`. A mismatch is HOLD with its reason; fix and rerun, or keep the area HOLD.
7. Detect exact instrument text and trace signal/impulse paths (approach plan Step 6.1); keep connection, direction and medium statuses separate.
8. Run `python3 scripts/run_package.py check RUN_DIR`. It checks the source hash, crop gate, metadata, per-tile raw detections / overlays / reviews, Pass 2 HOLD, freeze and the `deliver/` manifest hashes. Inspect source and overlays, verify viewer rendering, and report every unverified gate. The checker proves only package mechanics; record independent review as pending unless documented review exists.

Pipe tracing obeys [pipe-continuity-rules.md](references/pipe-continuity-rules.md) **R0–R40** (R39 dead-end valve stubs, R40 bypass line numbers included). The post-trace gates and overlay rules are in the approach plan "run_pipeline.py internals".

## Gotchas

- **Misaligned crop or tile overlay:** stop before consolidation, correct coordinates and re-review the exact source tile.
- **Invalid tile JSON:** retry or mark the affected tile HOLD; never interpret a parse error as an empty detection.
- **Leader or impulse line mistaken for pipe:** retain its raw geometry and exclusion reason; remove it from pipe assembly before junction pairing.
- **Label near several lines:** follow visible leader endpoints; a nearest-line match or model assertion alone is not proof. Keep competing assignments HOLD.
- **Undotted crossing, gap or equipment body:** require explicit continuity and visible nozzle-neck contact; never merge by proximity or thickness alone, or through equipment.
- **Reducer or insulation change:** retain exact printed segment designations; connection-size callouts do not redefine parent-line size. Every inferred size stays HOLD with its source basis.
- **Flow arrow or off-page connector:** trace the actual attachment and line continuation. Flat-end attachment flows out; pointed-tip attachment flows in. Conflicts stay HOLD.
- **Viewer or DEXPI looks valid:** inspect rendered current-run data. XML well-formedness is distinct from XSD validation and engineering acceptance.
