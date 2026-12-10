---
name: dexpi
description: DEXPI 2.0/2.0.1 reference, mapping and tooling - create, read, validate and translate DEXPI XML (Process and Plant/P&ID, plus old Proteus). Use when exporting a digitized P&ID model to DEXPI, validating a DEXPI file, or mapping between DEXPI and other formats.
---

# DEXPI

- Ground every class/attribute in the real spec: `schema/dexpi-xml-models-2.0.1/{Core,Plant,Process,Builtin}.xml` and `schema/DEXPI_XML_Schema.xsd`. Never invent element names; label custom extensions clearly.
- Mapping from the digitization model to DEXPI classes: `mapping/pid_digitization_to_dexpi.md`.
- Export: `tools/model_export.py` (model.json → DEXPI 2.0.1 Plant XML), `tools/pid_to_dexpi.py`, `tools/model_index.py`.
- Graph + round-trip: `python tools/dexpi_graph.py <xml> <outdir> [--compare model.json]` → dexpi_graph.json, dexpi_graph.html (offline viewer), dexpi_roundtrip.md; `--selftest <xml> <model.json>`.
- Multi-sheet: `python tools/sheet_export.py <job_dir> [--no-validate]` → per-sheet `dexpi/<drawing_no>.xml` + `export_report_<sheet>.md` (every model holds[] carried as a HOLD Note), copied to deliver/. `python tools/run_sheets.py <job_dir>` runs that plus `tools/build_combined_html.py` (combined cross-sheet connectivity HTML from the XMLs). build_combined_html.py is a 0002A/0002/0003 job template: it needs `<job>/input/reference_connectivity_0002A.html` and `skills/dexpi/vendor/cytoscape.min.js` (3.28.1, not bundled); adapt per job.
- Validate every file: `python validate.py <file.xml>` (XSD, lxml) and `python tools/check_semantics.py <file.xml>` (class/property names exist in the models, refs resolve). Report both results and model-vs-XML counts.
- Examples: `examples/reference_pid_2.0.1.xml` (official), `minimal_process_CONSTRUCTED*.xml` (self-made teaching files, not official).
- Missing engineering data stays empty and listed; HOLD stays HOLD.
- Sources, licences and the large files not bundled: `SOURCES.md`. Notes: `notes/`.
- Scripts reference the original box paths (/workspace/dexpi/...); point them at `${CLAUDE_PLUGIN_ROOT}/skills/dexpi/` or pass paths. Needs `pip install lxml networkx openpyxl`.
