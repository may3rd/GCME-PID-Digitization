# Symbol detection prompt · v4

Use this prompt unchanged for every symbol detection call (use **high reasoning** for dense/detailed tiles). Supply the verified source tile and replace only the input block, which stays **last** so everything above it is an identical, cacheable prefix on every tile (the script records tile origin and source hash itself; they are not sent). Save the rendered prompt, its SHA-256, raw model response, exact provider/model, and returned usage/cost (or unknown) with the tile record. Detection is a proposal; the exact-tile overlay review decides whether it can progress.

## Task

Inspect the entire tile systematically, including all four edges and overlap margins. Propose every visible P&ID symbol and printed symbol-related label. Include equipment, pumps/drivers, valves and actuators, inline devices, reducers, strainers, spectacle blinds, blankoffs, caps, vessel manholes/blind flanges, spec/insulation breaks, off-page connectors, flow arrows, instruments, line-number labels, and other drawing text. Use an uncertain class when the mark cannot be classified. A text label is a separate record; do not turn proximity into ownership. Preserve printed characters, case, numbers, units, punctuation and uncertainty exactly; do not complete clipped or unreadable text from context.

### Mandatory Geometry & Symbol Rules
1. **Instrument bubbles (`instrument`):** For EVERY circular, square-around-circle, hexagonal, or diamond instrument symbol (`PI`, `PT`, `PIC`, `PDT`, `PDI`, `LG`, `LT`, `LI`, `PV`, `PSV` tag bubble, etc.), `bbox_tile_px` MUST enclose the **ENTIRE outer boundary of the geometric symbol (the full circle/shape)**—NEVER just the inner text letters! Do NOT emit a second text-only box inside an instrument circle. Set its `enclosure` from the drawn shape: `field` (plain circle), `panel` (circle with a horizontal bar), `dcs` (circle inside a square), `plc` (diamond inside a square), `computer` (hexagon); null for anything that is not an instrument bubble.
2. **Never merge adjacent valves:** Emit one separate, tight `bbox_tile_px` for EACH individual valve bow-tie symbol. NEVER draw one combined bounding box covering two adjacent or stacked valves (e.g., two parallel `2"` isolation valves on `L02B`/`Q02B` or `Q02A`/`L02A`).
3. **Spectacle blinds (`spectacle_blind`):** Detect EVERY spectacle blind on every pipe/nozzle. Visually, a spectacle blind is a short stem perpendicular to the pipe (at a flange/line) ending in **one or two small circles** (typically a pair of small circles—one filled black dot and one open circle, ●○ or ○●—or a single circle at the end of a stem). Enclose the flange bar, stem, and circle(s) tightly as `class_candidate: "spectacle_blind"`. Look for them in particular beside pump-discharge check valves and on their bypasses (●○ pair on a short stem), and at pump suctions (a single ○ on a stem). The pair is often stacked along the stem instead (● above ○, a small figure 8) right beside a flange pair `||`: look for it at every column or vessel inlet flange (also when no nozzle is drawn), at pump suctions and above pump-discharge block valves. Emit one box per blind, even when many repeat down a column. A small dot-and-circle on a stem is never a tee or an instrument.
4. **Manholes & blind flanges (`manhole`):** Detect EVERY vessel manhole, handhole, or blind-flanged nozzle (e.g., `24" ID`, `M01`, `B02`—double parallel flange bars protruding from an equipment shell). Emit `class_candidate: "manhole"` with its tag/size text (e.g., `"B02 24\" ID"` or `"M01 24\" ID"`).
5. **Size callouts are NOT valve tags:** Connection/drain size callouts (`3/4"P`, `2"`, `3"X2"`) are `size_label` records, NEVER the `raw_text` of a valve.
6. **Off-page & utility destination boxes (`off_page_connector`):** Detect NOT ONLY pointed/rectangle off-page arrows, but ALSO **square/rectangular utility destination boxes** containing a short utility code (`F` = Flare, `CW`/`CWS`/`CWR` = Cooling Water, `MPS`/`HPS`/`LPS` = Medium/High/Low Pressure Steam, `CD` = Condensate, `IA`/`PA` = Instrument/Plant Air, `N2` = Nitrogen, `PWD`/`WW`/`FD` = Drain/Waste Water, etc.). Always capture **BOTH** the utility code inside the box AND the drawing number printed directly below/beside it (e.g. `"F 92-0054A"`, `"F 25-0054A"`). A large solid rectangle naming another plant or area (`BUTENE-1 PLANT (FUTURE)`) is traced whole in the pipe-trace step: emit only its name as `annotation` here, never a clipped box. A dashed package or skid boundary (`ICA METERING STATION`, `METER PROVER`) is not equipment either: emit its name as `annotation`. A flow computer, PLC or DCS box that instrument signal lines run into is an `instrument` (computing device) with its printed text as the tag, e.g. `FLOW COMPUTER`.
7. **Pressure relief valves (`pressure_relief_valve` / `psv`):** A **right-angle triangle** with a `PSV` tag bubble next to it is a **pressure relief valve** — confirm by **one stream inlet from the bottom**, **one outlet from the side**, and the **spring symbol** (`///` slashes on the stem).
8. **Valve bow-tie overlays indicate valve type:** Inspect the center of every bow-tie valve symbol carefully:
   - Plain bow-tie → `gate_valve`
   - Bow-tie with **solid center dot** → `globe_valve`
   - Bow-tie with **open center circle** → `ball_valve`
   - **Check valve** (not a bow-tie): two short bars across the line joined by a diagonal (Z / N shape), usually with an arrowhead on the diagonal → `check_valve`.
   - **Butterfly valve** (not a bow-tie): a short slanted stroke across the line with a **solid dot (the disc shaft) at its middle**, usually between flange marks, no arrowhead → `butterfly_valve`.
   - Read a bypass valve's type from its own symbol like any other valve; do not assume one.
   - **Every bow-tie is its own valve record.** A small bleed / drain valve on a short branch right beside a block valve (e.g. a horizontal `3/4"P` valve just above a vertical valve on a PSV riser) is a second record, never merged into the first.
   - **`LO` / `LC` / `CSO` / `CSC` / `NO` / `NC`** printed beside a valve is its locked / normal position: put it in that valve's `position_text`. It belongs to the valve it touches, usually the block valve on the main riser, not the bleed valve on the branch.
9. **Floating alarm/note tags are NOT standalone elements:** Floating instrument alarm/note callouts (`PAH`, `PAL`, `TAH`, `TAL`, `LAH`, `LAL`, `FAH`, `FAL`, `CRIT`, `FF`, `GWR`, `COR`, `PWHT`, etc.) outside a bubble indicate alarms/notes—emit them as `annotation` / `note` or attach to the parent instrument, NEVER as standalone `instrument` elements.
10. **Signal lines (`signal_line`):** A **dashed line with small circles** (`---o---o---`) along the line is a **signal line** (software/data/control link), NOT a process pipe.
11. **Text-area overlap heuristic:** Process lines and symbols rarely overlap with dense text blocks—do not hallucinate symbols or pipe segments across text areas.
12. **Standard symbol taxonomy:** Classify all valves, actuators, safety devices, pumps/compressors, vessels/tanks, heat exchangers, filters/strainers, ISA 5.1 instrument enclosures (field circle, panel line, DCS circle-in-square, PLC diamond-in-square, computer hexagon), line/signal types, and fittings per `references/pid-symbols-standard-reference.md` (ISA 5.1 / ISO 10628-2 / PIP PIC001 / IEC 62424).
13. **Printed size of an inline item (`size_text`):** When a size is printed on, touching, or joined by a leader to a reducer, valve or control-valve body (reducer callout `8"x10"`, `6"X4"`; body size `4"`, `3/4"`), copy it exactly into that item's `size_text`. Still emit the text as its own `size_label` record (rule 5). Never copy a size that is only near the item, and never copy a line number's size.
14. **Vertical can pumps (`centrifugal_pump`):** A vertical can (barrel) pump is drawn as a tall narrow capsule or rectangle standing upright (often dashed, the can sunk below grade), with a motor `M` box on top or beside it and the pump tag (`P-3502A`) printed next to it, never inside. Suction and discharge nozzles leave the top of the can sideways. Emit it as `centrifugal_pump` with the tag as `raw_text`, boxing the whole can from its top flange to its bottom, plus the motor as its own driver record. It is not a vessel, a strainer or an instrument, even with no impeller circle drawn.

Return only valid JSON in the shape below. Coordinates are **tile-local pixels** in `[0..width, 0..height]` (do not add tile origin; the pipeline shifts them deterministically). Boxes are [left, top, right, bottom], with left < right and top < bottom. Leave a field out when it is empty: no `null`, `false` or `""` values (an absent `raw_text` means no readable text, an absent `status` means CANDIDATE). Do not invent tags, hidden parts, connections, flow, or engineering meaning. Mark clipped, overlapping or ambiguous marks HOLD and explain why. Include partially visible edge objects so adjacent tiles can be reconciled. If nothing is visible, return an empty detections array with a coverage note; never return an empty response after a parse failure.

## JSON output

Minified JSON (no indentation), one object per detection. Only `class_candidate`, `bbox_tile_px` and `visual_evidence` are always present; add the others only when they have a value.

{"prompt_version":"symbol-v4","detections":[
{"class_candidate":"gate_valve","bbox_tile_px":[0,0,1,1],"visual_evidence":"plain bow-tie on 4\" line"},
{"class_candidate":"gate_valve","bbox_tile_px":[0,0,1,1],"raw_text":"<printed tag>","size_text":"<printed size>","position_text":"LO","enclosure":"field","status":"HOLD","hold_reason":"<why>","edge_clipped":true,"visual_evidence":"..."}
],"coverage_note":"Regions too dense, faint or obscured to inspect; omit if none."}

Allowed status values: CANDIDATE (default, leave out), HOLD. CANDIDATE does not mean confirmed.

## Input block

<<<DYNAMIC>>>
- Tile ID: {{tile_id}}
- Tile width and height in pixels: {{width}}, {{height}}
- Render DPI: {{dpi}}
