# Pipe Tracing & Topology Prompt · v5 (High reasoning, Full-Body Equipment + Complete Branches, Tees, Signals & Device Metadata)

Use with **Codex CLI subscription** (`codex exec -i <preview> -c model_reasoning_effort="high"`) on the uncropped 150 DPI preview (`pages/NN_150dpi_preview.png`), then scale all `[x, y]` coordinates to the render pixel frame (`sNN.png`) and raster-snap orthogonal segments to dark ink.

## Input block
- Sheet ID: `{{sheet_id}}`
- Preview image (150 DPI uncropped): `{{preview_150dpi}}`
- Preview width and height (150 DPI px): `{{width}}`, `{{height}}`

## Task
Inspect the ENTIRE uncropped P&ID sheet (`{{width}}x{{height}} px`) systematically—left to right, top to bottom—and extract:
1. **`equipment`**: EVERY major process equipment item (vessel, drum, column, sand filter, pump, exchanger, tank; a vertical can pump is a tall narrow upright capsule, often dashed, with an `M` motor on top and its tag printed beside it) with `tag`, `type`, `service` (short description from data block), and **`bbox_150dpi_px` covering the FULL PHYSICAL EQUIPMENT BODY**. A large solid rectangle naming another plant, area or unit (e.g. `BUTENE-1 PLANT (FUTURE)`, `PTTPL PELLET CONVEYING SYSTEM`) where lines end at its edge is an off-page destination: give it here with `type: "area"`, `tag` = the printed name, and `bbox_150dpi_px` = the whole rectangle; never a dashed package or detail boundary that pipes run inside (e.g. full vertical vessel shell from top head to bottom head—NEVER the small text label box and NEVER the top data block). When the body is not a rectangle (a horizontal drum with a boot, a column with a swage or skirt), also give **`outline_150dpi_px`**: the body's drawn outline as a polygon of corner points in drawing order (for a drum with a boot: the drum's ends and sides, then down one side of the boot, across its bottom head and back up), so instruments and valves drawn beside the boot are not inside the equipment.
2. **`nozzles`**: EVERY nozzle attached to every equipment shell—including process inlet/outlet, overhead, bottoms, level-gauge/bridle taps, pressure/temp nozzles, vent, drain, and relief nozzles—with `id`, `equipment_tag`, `nozzle_tag`, and exact `px` at the nozzle neck.
3. **`pipes`**: EVERY continuous process and utility pipe run—including BOTH main headers AND ALL auxiliary, relief (PSV inlet & flare discharge), control-valve bypass, level-bridle, drain, vent, flush, and sample branches (`1/2"`, `3/4"`, `1"`, `1½"`, `2"`, `3"`, `4"`, etc.)—following non-negotiable GARNET golden rules **R0–R38**:
   - **R0 (Non-Pipe Instrument Connections & LG/LT Bridles):** Lines connecting equipment/vessels or pipes to `LG`, `LT`, `PI`, `TI`, `FI`, `AI`, `PT`, `TT`, `FT`, `AT`, `PDT`, `PDI`, etc. are NOT process pipe lines; trace their ACTUAL drawn orthogonal paths (e.g., vessel nozzles `Q02A`/`L02A`/`L02B`/`Q02B` → isolation valves → `LG`/`LT`, or short vertical/horizontal stems from pipe → `PI`/`PT`) and place them in `signals` with `signal_type: "impulse_tube"`. Put dashed/dotted control signals (e.g. `PT-0401 → PIC-0401`, `PIC-0401 → PV-0401` all the way to the control valve actuator, `LT-0403 → LI-0403`) in `signals` with `signal_type: "electrical"` / `"pneumatic"`. NEVER invent connections across whitespace (e.g., NEVER link `PI` to an unrelated valve, NEVER link `PSV` to `PDT`, and NEVER bridge a `3/4"P` drain stub to a line-number leader arrow!).
   - **R0b (Bypass Lines, PWHT Loops & Small Branches):** Always trace and keep ALL bypass lines (especially the **inner `2"` bypass loop directly beside a control valve like `PV-0401`** between its upstream and downstream tees, NOT just outer loops), thin auxiliary/PWHT piping loops, vessel top/bottom nozzle risers, and `3/4"` drain/vent branches in `pipes` so they appear in the line list.
   - **Line labels:** for every printed line-number label, trace its leader and record `leader_end_px` `[x, y]` where the leader (or the label's own underline) touches the pipe. Step 6d places a label only through that point; a label without a traced leader end numbers nothing.
   - **R25 (Bypass Size Note):** When a printed size note's leader arrow ends on a bypass, record `size_note`: `{"text": "<as printed>", "item_id": "<note id>", "leader_end_px": [x, y]}` on that pipe. Never attach a size note by proximity; no traced leader endpoint means no `size_note`.
   - **R26 (Bi-Directional Line):** Two flow arrows on one line pointing opposite ways make it bi-directional. Record every arrow you see on the line with its drawn direction; do not drop one as a conflict.
   - **R27 (Sample Point Lines):** `SN` is a sampling point. Trace and keep the line connected to it like a bypass line; a missing line number or size on it is not a HOLD.
   - **R28 (Breaks Inline):** For every spec / pipe-class / insulation / rating break record `spec_breaks`: `{"id", "text", "kind": "spec"|"insulation"|"rating", "line_no", "at_px": [[x, y], ...], "classes_by_side": {"above": "B1A1", "below": "B2A1"}}`. `at_px` lists every point ON a line where the break mark or its leader meets it (not the callout text): one point per line the leader reaches (a main line and its bypass), and where the leader runs to a valve, the point is that valve's flange on the leader side. `classes_by_side` names the class printed on each side of the leader (`above`/`below` for a horizontal leader, `left`/`right` for a vertical one); the valve takes the class printed on its own side. At a junction, `line_no` is the line the break ends. Put an unconnected spectacle blind's on-line point in `inline_marks`: `{"id", "at_px"}`.
   - **R30 (Line Jumps):** A line ending in a jump squiggle continues from the matching squiggle; trace each line up to its squiggle and record the squiggle as the endpoint.
   - **R1/R2/R17:** Merge sections sharing the same core line number into ONE continuous run (continue through inline valves, reducers, spectacle blinds, strainers, orifices, flow arrows, and insulation-code changes).
   - **R5/R16:** A pipe line connected to equipment **MUST STOP squarely at the equipment's nozzle flange (`||`) or nozzle neck on the outer shell boundary**—NEVER extend past the flange into the equipment body or run along the vessel shell wall. Also STOP squarely at the **outer attachment edge** of off-page connector boxes (NEVER extend inside or past an off-page box or into the title block), at blankoff caps (never overshoot past a blankoff), and at printed line-number changes. NEVER trace a pipe through an equipment body.
   - **R13/R18:** Crossings without junction dots are NOT junctions; model EVERY branch at a tee as a separate two-ended run whose endpoint lands squarely on the tee `px`, and record EVERY tee in `tees`.
   - **R19:** Record `flow_status` (`ARROW_CONFIRMED`, `INFERRED`, or `HOLD`) and `flow_basis` from explicit arrows or off-page connectors (flat end = `out`, pointed tip = `in`).
4. **`tees`**: EVERY pipe-to-pipe tee/branch junction (`id`, `px`, `run_line`, `branch_lines`)—include bypass tees, PSV header tees, drain/vent tees, and bridle tees.
5. **`off_page_connectors`**: EVERY off-page AND utility destination box (`id`, `tag`, `utility_service`, `text`, `direction` `"in"` if pointed tip connects to pipe / `"out"` if flat end or arrow points into square box, `line_id`, `px`)—include square/rectangle utility boxes (`F` = Flare, `CW`/`CWS`/`CWR` = Cooling Water, `MPS`/`HPS`/`LPS` = Steam, `CD` = Condensate, `PWD`/`WW`/`FD` = Drain) and always capture the drawing number printed below/beside the box (e.g. `92-0054A`, `25-0054A`).
6. **`signals`**: EVERY non-process signal line per `references/pid-symbols-standard-reference.md`—including **dashed electrical lines (`- - -`)**, **dashed lines with small circles (`---o---o---`, software/data link)**, **pneumatic (`//`)**, **hydraulic**, **capillary (`X`)**, and **impulse tubes**—with `id`, `from_tag`, `to_tag`, `signal_type`, `path_px`. **Signal lines can also go to or come from off-page connectors** (e.g. `FROM FLOW CONTROLLER 21-0012 → FY-1006`); use the off-page connector's drawing number as `from_tag` or `to_tag`. Trace every dashed signal from a transmitter (FT, DT, PT, TT, PDT, TE) up to a flow computer, PLC or DCS box, one signal per line, with the box's printed text (`FLOW COMPUTER`) as `to_tag` and `path_px` ending on the box edge. Do NOT trace process pipes through text blocks (lines and symbols rarely overlap text areas).
7. **`device_metadata`**: Safety relief valves (`tag`, `kind`: `"psv"`, `set_pressure`—right-angle triangle with bottom inlet, side outlet, spring slashes, and `PSV` bubble), control valves (`tag`, `kind`: `"cv"`, `fail_position` e.g. `"FC"`/`"FO"`; note manual valve on a control-valve bypass is usually a `globe_valve`), and locked/interlocked valves (`px`, `position_text` `"LO"`/`"LC"`, `interlock` e.g. `"INT-25-0402 NOTE 1"`). Floating alarm/note tags (`PAH`, `TAH`, `CRIT`, etc.) are alarms/notes, NOT standalone elements.


## Dense and crowded areas (pump rows, control-valve stations, PSV clusters, analyzer loops)
Trace ONE line at a time, from a fixed end (equipment nozzle, off-page box, tee, PSV, cap) along its ink to its other end, before starting the next. Do not guess a route from where a line "should" go.
- **Stay on your line at every crossing.** Four arms meeting with no junction dot is a crossing: go straight through and keep your line's exact x (vertical) or y (horizontal). A gap or a small hop in one line where another crosses means that line passes over or under: it continues straight. Only a line that ENDS on another (three arms, a T), or a junction dot, is a tee.
- **Never swap to a neighbouring parallel line.** Where two to six lines run side by side (a header and its bypass, stacked pump discharges, a signal bus), keep the coordinate you started on. Read each horizontal run's y and each vertical run's x off the drawn ink, not off a nearby label or symbol. Two runs at different y are different pipes unless a drawn vertical joins them.
- **A vertex at every bend.** A polyline goes from bend to bend along drawn ink only, orthogonal unless the drawing is diagonal. No segment may cross paper where no line is drawn. If you lose the line, stop at the last point you are sure of and set `flow_status: "HOLD"` instead of bridging.
- **Line style decides the record.** Solid heavy or thin = `pipes`. Dashed `- - -` = electrical, dash with small circles `-o-o-` = software/data link, `//` = pneumatic: these are `signals`, never pipes. A line never changes style mid-run. A pipe never runs into an instrument bubble, and a signal never runs through a valve body (it ends on the actuator or bubble edge).
- **Not lines at all:** revision clouds (wavy outlines) and their triangles, the sheet border and zone grid, title-block and table rules, note and dimension leaders, text underlines, equipment data blocks and hatching. Pipes and signals pass through clouds unchanged; never follow a cloud edge.
- **Signals in loops:** where one signal line splits at a dot or T (one analyzer to two indicators, one controller to two valves), record one signal per from/to pair, each with its full path from the source bubble edge to the target edge. Never link two bubbles because they are close; only a drawn line links them.
- **Zoom when it is crowded.** If you can view crops, re-read every dense area at full resolution before writing its coordinates.

## Self-check before returning
1. Every pipe end lies on a nozzle or equipment edge, an off-page box edge, a tee `px`, an inline item (PSV, blind, cap, valve at an open end), or a jump squiggle, never on blank paper.
2. Every tee `px` lies on its `run_line` polyline, and every `branch_lines` pipe has an end exactly at that `px`.
3. Each straight segment of every polyline lies on ink along its whole length. Re-trace any that cuts a corner, crosses a gap or sits beside its line.
4. Every line reaching the sheet edge ends at an off-page connector, and every off-page connector has exactly one `line_id`.
5. Every control-valve actuator and every DCS/panel bubble has the signals the drawing shows into it.
Fix what fails before returning.

Return ONLY valid JSON:
```json
{
  "prompt_version": "pipe-trace-v5",
  "sheet": "{{sheet_id}}",
  "dpi": 150,
  "equipment": [
    {"tag": "D-2511", "type": "vessel (sand filter)", "service": "CUMENE-AMS SAND FILTER", "bbox_150dpi_px": [480, 340, 520, 560]},
    {"tag": "D-2102", "type": "horizontal drum with boot", "service": "PROPYLENE FEED SURGE DRUM", "bbox_150dpi_px": [242, 785, 738, 975], "outline_150dpi_px": [[242, 785], [738, 785], [738, 862], [660, 862], [660, 975], [610, 975], [610, 862], [242, 862]]}
  ],
  "nozzles": [
    {"id": "N01", "equipment_tag": "D-2511", "nozzle_tag": "N1", "px": [500, 340]}
  ],
  "pipes": [
    {
      "id": "P01",
      "line_number": "exact printed tag or null",
      "size": "printed nominal size e.g. 3\" or null",
      "thickness_class": "main",
      "flow_status": "ARROW_CONFIRMED",
      "flow_basis": "short evidence",
      "polyline_150dpi_px": [[0, 0], [100, 0]]
    }
  ],
  "tees": [
    {"id": "T01", "px": [50, 50], "run_line": "P01", "branch_lines": ["P02"]}
  ],
  "off_page_connectors": [
    {"id": "OPC01", "tag": "25-0004", "text": "FROM CUMENE-AMS WATER WASH", "direction": "in", "line_id": "P01", "px": [10, 50]}
  ],
  "signals": [
    {"id": "S01", "from_tag": "PT-0401", "to_tag": "PIC-0401", "signal_type": "electrical", "path_px": [[80, 20], [120, 20]]}
  ],
  "device_metadata": [
    {"tag": "PSV-0402A", "kind": "psv", "set_pressure": "14.2 kg/cm2g", "px": [120, 310]},
    {"tag": "PV-0401", "kind": "cv", "fail_position": "FC", "px": [610, 520]},
    {"tag": "", "kind": "locked_valve", "position_text": "LO", "interlock": "INT-25-0402 NOTE 1", "px": [200, 340]}
  ]
}
```
Coordinates must follow every actual orthogonal bend in `{{width}}x{{height}} px`.
