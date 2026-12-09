# Vendored: pid-to-kg

Upstream: https://github.com/ScottDuncanAI/PID-to-Knowledge-Graph by Scott Duncan.
Licence: MIT (see `LICENSE`). Vendored commit: `7ee3a82e655c13c11aa26ee25bdc2c0c01bd58f1`.

Vendored verbatim except for the local patches below. Re-vendor by copying
`skills/pid-to-kg/{scripts,references}` from a fresh clone and re-applying these.

## What is used here
| Part | Used for |
|---|---|
| `scripts/probe_pdf.py` | page classification (vector/outlined/raster/hybrid), page selection, orientation |
| `scripts/make_hints.py` | OCR / text-layer tag hints, feeding the `possible_missed_tags` QA check |
| `scripts/pidkg/loops.py` | derived control loops (ACTUATES, CASCADES_TO, TRIPS, MEMBER_OF) |
| `scripts/build_kg.py`, `pidkg/` | graph build, QA, DuckDB store, summary |
| `scripts/kg_query.py`, `export.py` | SQL / upstream / downstream queries, GraphML and Neo4j export |
| `scripts/eval_kg.py` | precision/recall of a sheet against a hand-checked gold file |
| `references/{ontology,isa_5_1,symbol_guide}.md`, `references/schema/` | vocabularies and schemas |

## Deliberately NOT adopted
`references/extraction_procedure.md` is **not** vendored. It permits things
Maetee's rules forbid: confidence 0.5 for "a tag guessed from a neighbour",
`flow_direction: inferred` from general "equipment logic", and "give your best
reading" when no arrow is drawn. Reading stays governed by the
`pid-trace-rules` skill and the HOLD rule. `scripts/render_pages.py` is
vendored but not used in the pipeline: it picks DPI from text size and upscales
rasters up to 2.5x, both of which conflict with the 600 dpi / no-upscaling rule
and would break the pixel coordinates `thick.py`, `rule7.py`, `snap.py` and
`overlay.py` depend on.

## Local patches
1. `scripts/pidkg/models.py` — `Line.flow_direction` accepts `"hold"` as well as
   `"shown"` / `"inferred"`. Upstream has no value for "direction not drawn",
   so every undirected line would otherwise be exported as `shown`, i.e. a guess.
2. `references/schema/extraction.schema.json` — same enum, kept in step with (1).
3. `scripts/pidkg/summary.py` — a banner at the top of `summary.md` when any flow edge
   has HOLD direction, so an LLM reading it as context cannot take the order as flow.
4. `scripts/kg_query.py` — the same warning on every query, text and `--json`.
5. `scripts/pidkg/qa.py` — new `flow_direction_hold` warning counting FLOWS_TO
   edges whose direction is HOLD, so `qa_report.md` states plainly that
   upstream/downstream across those edges is not reliable.
6. `scripts/pidkg/models.py`, `references/schema/extraction.schema.json`, `scripts/pidkg/build.py` —
   `flow_direction: "bidirectional"` (GARNET R26: arrows drawn both ways on one line); `FLOWS_TO`
   is emitted in both directions for such a line.
7. `scripts/pidkg/models.py`, `references/schema/extraction.schema.json` — `flow_direction: "none"`
   (GARNET R39: dead-end drain / vent / blankoff / instrument root-valve stub, no process flow). `FLOWS_TO`
   keeps the traced order for connectivity; QA and query warnings count only `"hold"`.

## Requirements
`pydantic>=2.6` and `duckdb>=1.1` for the build and query layer; `pypdfium2`,
`pillow` for probe/render; `networkx` for GraphML export. The OCR extra
(`rapidocr-onnxruntime`, used by `make_hints.py`) supports Python 3.10-3.12
only; on newer Python the hints step is skipped and `possible_missed_tags`
cannot fire. Use a virtual environment:

```bash
python3   -m venv ~/.venvs/pidkg     && ~/.venvs/pidkg/bin/pip     install -r <this dir>/scripts/requirements.txt
python3.12 -m venv ~/.venvs/pidkg-ocr && ~/.venvs/pidkg-ocr/bin/pip install -r <this dir>/scripts/requirements.txt
```

The second venv exists only so `make_hints.py` can OCR `vector_outlined` and `raster` sheets, which is most
of this project's drawings. Everything else runs on either venv.
