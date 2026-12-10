# Fast Test-Package (Hydrotest) Workflow

Use when only pipe routing, equipment, major inline items, and off-page connectors are needed (skipping full instrumentation/signal detail).

## Command & Output
1. Prepare uncropped 600 DPI tiles & preview: `python3 scripts/prep.py <input.pdf> <job_dir> --dpi 300`
2. Trace pipe routing, equipment, major inline items, and off-page connectors into `testpack/sNN.json`.
3. Build GCME-PID-Digitization compatible test-package deliverables (line list, off-page match, overlays, `connectivity_model.json`, `hold_list.csv` in 600 DPI uncropped coordinates):
   ```bash
   python3 scripts/testpack.py <job_dir>
   ```
4. Self-check: `python3 scripts/testpack.py --selfcheck`
