# Run output contract

One run directory per source sheet. Use one active `deliver/`; keep earlier attempts under `audit/superseded/`. Deliver the complete run folder, including all working files.

| Path | Required content |
|---|---|
| `input/source.pdf`, `input/source.sha256` | Frozen source and exact SHA-256 |
| `render/` | 300 DPI overview, verified crop, targeted 600 DPI crops when needed |
| `crop_review.json` | `status: PASS` only after visual comparison with source; crop coordinates and reviewer evidence |
| `drawing_metadata.json` | Exact printed fields, each with raw transcription, source region and status |
| `tiles/tile_manifest.json` | One row per nonblank tile with ID, origin, bbox, DPI and source path |
| `detect/symbol/`, `detect/line/`, `detect/instrument_text/`, `detect/signal/` | Raw JSON per routed tile or targeted region; provider/model, returned usage/cost or `unknown`; manifest records skipped routes |
| `audit/overlay_symbol/`, `audit/overlays_line/` | Deterministic overlay per corresponding tile, plus optional contact sheets |
| `audit/tile_reviews.json` | One visual review decision per exact source tile and detection type; HOLD a mismatch |
| `audit/` | Exclusions, non-pipe records and reasons, merge and symbol decisions under current-run rules, instrument text/signal reviews, model logs, superseded versions |
| `deliver/pipe_sections.json` | Immutable pipe-section IDs, source polylines/records, exact printed identity and designation evidence, section flow evidence/status; each section is assigned once or explicitly orphan/HOLD |
| `audit/pipe_joins.json` | Accepted and rejected section-join candidates with rule, source location/evidence and reason |
| `deliver/runs.json` | Final pipe IDs and `section_ids`, preserved branch topology and designation spans; line-level connectivity, identity, flow and designation statuses |
| `deliver/instrument_text.json` | Exact tag/text, raw transcription, source tile/region, coordinates, status and provenance |
| `deliver/signal_connections.json` | Every confirmed or candidate signal path, path vertices, source evidence, endpoint/connection/direction/medium statuses |
| `deliver/hold_list.json` | Stable ID, category, reason, source coordinates/tile, candidates and affected record/field |
| `deliver/connectivity_model.json`, `deliver/connectivity_graph.json`, `deliver/knowledge_graph.json` | Required sourced nodes and edges (`connectivity_model.json` required by GCME-PID-Digitization); confirmed, inferred and HOLD relations distinguished |
| `deliver/connectivity_viewer.html`, `deliver/knowledge_graph_viewer.html` | Required viewers generated from bundled templates with all sample sheet facts replaced; graph and status visible |
| `deliver/run_report.md`, `deliver/qa_report.md`, `deliver/README.md` | Exact counts, model/provider and returned costs, gates, missing checks, acceptance status |
| `deliver/*_list.csv`, `deliver/edges.csv`, `deliver/<sheet>_lists.xlsx` | Engineering registers matching 0018 deliverable (`line_list.csv`, `equipment_list.csv`, `instrument_list.csv`, `valve_list.csv`, `nozzle_list.csv`, `offpage_list.csv`, `special_items_list.csv`, `drawing_notes_list.csv`, `hold_list.csv`, `edges.csv`, and combined Excel workbook) |
| `deliver/overlays/` | Final review overlays (multicolor traced pipes, symbols, HOLDs) |
| `job.json`, `pages/01_150dpi_preview.png`, `pages/tiles/01_r<R>c<C>_<x0>_<y0>.png`, `review/` | GCME-PID-Digitization compatible uncropped 600 DPI sheet & preview (generated via Claude plugin `prep.py`); `deliver/hold_list.csv` must include `sheet,category,ref,what,location_px_600dpi,reason` in uncropped 600 DPI coordinates so hold marks plot on the review canvas |
| `deliver/manifest.json` | SHA-256 of final deliver files, written after finalization |
| `deliver/*.xml` | DEXPI only if the plan gates permit; report XML parsing and XSD validation separately |

Do not fill a field with a previous drawing's content. `HOLD` is an explicit status, never an omitted record. Signal medium uncertainty has its own HOLD entry. A line can be geometry OK and flow HOLD. Printed values remain exact; inferred sizes use `size_inferred`, `size_basis` and `HOLD`.

The viewer templates contain empty graph data. Populate and inspect both before delivery. They reference external Cytoscape/font CDNs; state the online dependency unless bundled assets replace them.

The included checker verifies file integrity, section conservation and accepted-join connectivity. It cannot establish that every visible symbol, line, junction, nozzle or signal was detected correctly. Record visual review and independent review as separate gates; per the user's standalone instruction, do not call another bot.
