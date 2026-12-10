# pid-digitization job files → DEXPI 2.0.1 (Plant) mapping

Scope: job `14780-8120-25-25-0002A` (rev Z1, V-2501 caustic wash column). Reader files only (`model/` not ready).
Exporter: `/workspace/dexpi/tools/pid_to_dexpi.py`; draft: `/workspace/dexpi/scratch/0002A_draft.xml` (run log `scratch/0002A_run.log`).
Citations: `Plant.xml:N` / `Core.xml:N` = line in `schema/dexpi-xml-models-2.0.1/`; `ref:N` = line in `repos/Specification/src/documentation/_static/reference_pid.xml`.
Every class, property and enum literal the exporter writes is looked up in the model files at run time (`tools/model_index.py`); an unknown name aborts the export, and reference targets are type-checked against the declared type.

## 1. Inventory (current reader files)

| file | content |
|---|---|
| symbols/items.json | 237 items (SR-0001..SR-0238; SR-0011 merged into SR-0228). instrument 36, valve 60 (gate 31, gate drain/vent 9, check 9, ball 7, PSV body 2, control 2), special 75 (reducer 25, spectacle blind 14, spec break 12, orifice pair 3, T/Y strainer 3, blankoff 2, P box 2, sight flow 1, sampling box 1, internals 5, HOLD/unidentified 3, software-link symbol 1, vendor boundary 1), nozzle 18, off-page 13, equipment 8 (column, static mixer, 3 pumps, 3 motors), note 29. Status: 4 HOLD (SR-0161, SR-0162, SR-0163, SR-0194). Per-item fields: id, category, tag, type, attributes{…}, bbox_px, confidence, status, hold_reason, type_basis, crop_file |
| lines/lines.csv | **27** rows L01..L27 (task said 26; L26/L27 were added). Fields: line_no, size, fluid, sequence, spec, insulation, from, to, flow_direction (free text), flow_basis, spec_breaks, pwht, path_native_px, inline_and_notes, status, hold_reason. 11 HOLD (L03, L07, L10, L14, L20, L22–L27); L22–L27 have no printed line number |
| lines/connections.json | process_lines_by_item (27: from/to endpoint = {item[, port, port_tag]} or {line[, type "tee (x,y)"]}, inline_order), inline_edges (75), off_page_connectors (13: sheet_ref, label, dir, line incl. S08/S17/S18), signals (21), unnumbered_small_bore U01..U08 (free text only) |
| lines/instrument_signals.csv | S01..S21: sig_id, from, to, line_type (impulse, electrical (dashed), dashed, software/data link (-o-), dashed box), note |

## 2. How the reference P&ID models things (snippets)

| topic | ref lines | pattern |
|---|---|---|
| envelope | ref:1-6, ref:28151-28160 | `<Model>` → `Import Core/Plant` → `Core/EngineeringModel` → `Components ConceptualModel` → `Plant/PlantModel`; ExportDateTime / OriginatingSystem* on EngineeringModel |
| meta data | ref:123-153 | `Plant/Diagram.PlantMetaData` in PlantModel.MetaData; text fields as String or MultiLanguageString |
| off-page in → nozzle | ref:336-381 | `Pipe` with SourceItem=FlowInPipeOffPageConnector1 / SourceNode=its PipingNode, TargetItem=Nozzle1 / TargetNode; segment SegmentNumber "S1" |
| spec change at reducer | ref:714-793 | segments split, PipingClassCode on each segment |
| tee | ref:1061-1333 | PipeTee with 3 PipingNodes, each branch a segment referencing one node |
| safety valve | ref:923-960 | SafetyValveOrFitting, PositionNumber, SetPressureHigh |
| off-page out | ref:1955, Pipes ref:2152, ref:2211 | FlowOutPipeOffPageConnector as TargetItem |
| PIF + PSGF + measuring line | ref:2479-2500 | PIF Category "P", Functions "I", Number "4712.01", Location=Field; PSGF Number "PT4712.01" with SensingLocation; MeasuringLineFunction Source=PSGF Target=PIF inside PIF.SignalConveyingFunctions |
| control valve | ref:8-60, ref:2500-2540 | ActuatingFunction (Number "PV4712.02", Systems→ActuatingSystem) inside controller PIF; ActuatingSystem with ControlledActuator (FailAction FailClose, FailActionRepresentation "F.C.") and OperatedValveReference Valve→GlobeValve1 |
| loop | ref:97 | InstrumentationLoopFunction referencing PIFs |
| equipment / tags / nozzles | ref:2616, ref:3106, ref:3661 (InstrumentNozzle), ref:3682 (AccessNozzle) | TaggedPlantItems; TagName + TagNamePrefix/SequenceNumber/Suffix; Nozzles under equipment with PipingNode |
| graphics | ref:3720+ | Core/Diagram objects (not produced by us) |
| notes / HOLD | — | reference uses **no** Note, ReferencedNotes, PersistentIdentifier or OnHold (grep = 0); spec example of OnHold: spec txt line 20233 |

## 3. Mapping table

### Envelope, meta data, traceability
| job field | DEXPI | citation |
|---|---|---|
| job.json title_block.drawing_no / title / revision / project_no / owner | Plant/Diagram.PlantMetaData: DrawingNumber, DrawingName, RevisionNumber, ProjectNumber, EnterpriseName | Plant.xml:111; Core.xml:1448, 1430, 1659, 1587; Plant.xml:130 |
| revision_desc/date, prior_revs, contractor, licensor, based_on | Core/Note "AS-READ" on MetaData | Core.xml:2704, NoteText 2767 |
| every item / line / signal id | Core/PersistentIdentifier Context=`pid-digitization/<file>`, Value=SR-/L-/S- id, in ConceptualObject.PersistentIdentifiers | Core.xml:2790 (Context 2791, Value 2803); Core.xml:34 |
| export info | EngineeringModel ExportDateTime, OriginatingSystemName | Core.xml:2645, 2655 |

### Equipment
| item type | DEXPI class / properties | citation |
|---|---|---|
| column (V-2501) | ProcessEquipment.ProcessColumn; TagName/Prefix/SequenceNumber/Suffix; EquipmentDescription (MLS) = name | Plant.xml:12483; 13958/13977/13998/14017; 12532 |
| vessel internal: trays | ColumnTraysArrangement in SubTaggedColumnSection.Internals (section = container only, no data) ; NumberOfTrays left empty | Plant.xml:8878, 13917, 8868 |
| static mixer (X-2501) | StaticMixer (no nozzles on sheet) | Plant.xml:13771 |
| centrifugal pump | CentrifugalPump; DesignVolumeFlowRate m³/h (VolumeFlowRateUnit.MetreCubedPerHour) | Plant.xml:8297; 12612; Core.xml:4885/4942 |
| electric motor (driver_of) | MotorAsComponent in pump.Motors; NominalPower kW (PowerUnit.Kilowatt) | Plant.xml:12022, 12544, 12023; Core.xml:4200/4201 |
| vessel nozzle | ProcessEquipment.Nozzle in NozzleOwner.Nozzles; SubTagName = mark; 1 PipingNode with NominalDiameterRepresentation/NumericalValue only for clean sizes (`2"`) | Plant.xml:12131, 12238, 12209; 6093, 6169 |

### Piping
| line field / item type | DEXPI | citation |
|---|---|---|
| line row | Piping.PipingNetworkSystem | Plant.xml:5780 |
| sequence (`25-002019`) → LineNumber (`--line-number full` writes the printed line_no); "(none shown)" → empty | LineNumber | Plant.xml:5920 |
| fluid / spec / insulation / size | FluidCode, PipingClassCode, InsulationType, NominalDiameterRepresentation + NumericalValueRepresentation (only clean sizes) | Plant.xml:5781, 6042, 5851, 5979, 5960 |
| status HOLD | OnHold = OnHoldClassification.OnHold (system + segment) | Plant.xml:6030, 5619; enum 2167/2179 |
| traced path | one PipingNetworkSegment "S1" per line; FluidCode/InsulationType/ND; PipingClassCode only when the line has no spec break; FlowDirection left empty; SourceItem/Node, TargetItem/Node | Plant.xml:5364, 5701, 5651, 5389, 5744-5762 |
| inline_order + endpoints | Pipe objects in Segment.Connections (SourceItem/SourceNode → TargetItem/TargetNode), reader from→to order; items in Segment.Items | Plant.xml:4906, 5331-5352, 5383, 5510 |
| line-to-line endpoint (tee) | PipeTee (3 nodes) in the parent line's segment; keyed by tee coordinates when given | Plant.xml:5198 |
| gate valve, gate valve (drain/vent) | GateValve | Plant.xml:4547 |
| ball valve / check valve | BallValve / CheckValve | Plant.xml:4179 / 4235 |
| control valve FV-xxxx | OperatedValve, PipingComponentNumber = tag | Plant.xml:4755, 4858 |
| PSV body (+ PSV bubble merged) | SafetyValveOrFitting, PositionNumber = tag; set pressure kept AS-READ (kg/cm²g) | Plant.xml:6335, 6390 (SetPressureHigh 6408 not set) |
| reducer | PipeReducer; end sizes AS-READ (which end is which not known) | Plant.xml:5184 |
| spectacle blind | LineBlind | Plant.xml:4716 |
| blankoff (blind) | BlindFlange (1 node) | Plant.xml:4193 |
| piping spec break | PropertyBreak, PipingClassBreak = PipingClassBreakClassification.PipingClassBreak; "B1A2 / L1A1, PWHT" text AS-READ | Plant.xml:6223, 6263; enum 2248/2260 |
| T-/Y-strainer | Strainer, PipingComponentNumber = tag | Plant.xml:6655, 5004 |
| sight flow indicator | SightGlass | Plant.xml:6577 |
| orifice flange pair (element_of FE-xxxx) | FlowMeasuringElement; also SensingLocation of the FE PSGF | Plant.xml:4495 |
| off-page connector, dir in/out | FlowInPipeOffPageConnector / FlowOutPipeOffPageConnector; PipeConnectorDescription (MLS) = label; ConnectorReference = PipeOffPageConnectorReferenceByNumber.ReferencedDrawingNumber = sheet ref as printed | Plant.xml:4482/4520, 5071, 5064, 5135/5154 |

### Instrumentation
| item / field | DEXPI | citation |
|---|---|---|
| bubble (function_letters, loop) | ProcessInstrumentationFunction: Category = 1st letter, Functions = rest, Number = loop as printed | Plant.xml:3435, 3526, 3589, 3567 |
| location "field" / "DCS shared display" | Location = LocationClassification.Field / CentralLocation (ISA 5.1 fallback; legend sheets not supplied) | Plant.xml:3496; enum 855/878/856 |
| xE (FE/TE/AE) | ProcessSignalGeneratingFunction in the loop's xT PIF; Number = tag; SensingLocation → FlowMeasuringElement where element_of says so | Plant.xml:3740, 3741, 3762, 3609 |
| xV (FV) + control valve fail_position FC | ActuatingFunction in loop controller PIF (Systems →) ActuatingSystem with ControlledActuator (FailAction FailClose, FailActionRepresentation "FC") and OperatedValveReference.Valve → OperatedValve | Plant.xml:2652, 2653, 2680, 2696, 2697, 2762, 2781, 2793, 3342, 3361; enum 622/623 |
| signal impulse | MeasuringLineFunction | Plant.xml:2991 |
| other signals | SignalLineFunction; SignalConveyingType = ElectricalSignalConveying only when line_type says "electrical" | Plant.xml:3944, 3859; enum 2454/2477 |
| signal from/to | Source / Target references | Plant.xml:3908, 3914 |
| √ function block | SignalProcessControlFunctions = "√" on the signal into that controller | Plant.xml:3889 |
| signal off-page (OPC) | FlowIn/FlowOutSignalOffPageConnector in PIF.SignalConnectors; SignalOffPageConnectorReferenceByNumber.ReferencedDrawingNumber | Plant.xml:2879/2892, 3648, 4027/4046 |

### Notes
| item | DEXPI | citation |
|---|---|---|
| General Notes, Note 1-3, local notes, signal labels, level data, title block, revision table, border text, signatures | Core/Note in ConceptualModel.Notes; LocalNoteIdentifier = note number; NoteClassification = reader type; NoteText (MLS) = text | Core.xml:2704/2705/2731/2767; Core.xml:10 |

## 4. HOLD and as-read data (standard mechanism, project-convention values)
* DEXPI has a standard HOLD flag only on some classes: `OnHold` (OnHoldClassification, Plant.xml:2167) on PipingNetworkSystem (6030), PipingNetworkSegment (5619) and PipingComponent (5284). Used for the 11 HOLD lines.
* Everything else (nozzle SR-0194, unidentified symbols, the reason text) uses **Core/Note** (Core.xml:2704) with `NoteClassification` = `HOLD` and `NoteText` = hold_reason, linked from the object through `ReferencedNotes` (Core.xml:40). Classes and properties are standard; the classification values `HOLD`, `AS-READ`, `NOT MAPPED` are a **project convention**.
* Values we cannot write without converting or guessing (kg/cm²g pressures, reducer end sizes, LO/LC, alarms, size codes, flow-direction text) are copied verbatim into an `AS-READ` note on the object. `--no-as-read-notes` turns this off.

## 5. Not mappable / needs a custom extension
No 2.0.1 class (grep of Plant.xml) exists for these. They are exported only as `NOT MAPPED` Core/Notes with a PersistentIdentifier:
* vessel internals: distributor SR-0157, baffle SR-0158, vortex breaker "VB at EO" SR-0160
* pressure pickup "P box" SR-0154/155, sampling connection box SN-2502 SR-0156 (no sampling point class)
* vendor scope boundary SR-0165, grade/level datum SR-0163 (HOLD)
* software/data-link symbol SR-0164: DEXPI SignalConveyingTypeClassification (Plant.xml:2454) has no software/data literal, so SignalConveyingType stays empty on those signals
* SR-0161 and SR-0162 (HOLD, unidentified): no class is guessed
* unnumbered small bore U01..U08: free text, no endpoints → Notes
* units: kg/cm²g is not in PressureGaugeUnit (Core.xml:4329). Design, operating, set and differential pressures stay AS-READ. If a decision allows it, they convert to Bar with 1 kgf/cm² = 0.980665 bar
* "locked open/closed" (LO/LC) valve position: no property → AS-READ
* reader provenance: bbox_px, confidence, type_basis, crop_file
* **Proposed custom extension (NOT emitted, clearly non-standard):** a sidecar model `PIDX.xml` using XSD `ClassExtension` (spec txt line 291: "inject additional properties", attributes baseType/name) on `Core/ConceptualObject` with DataProperties `DigitizationStatus` (OK/HOLD), `HoldReason`, `TypeBasis`, `Confidence`, `BBoxPx`; plus `ProcessEquipment.VesselInternal`-like classes for distributor, baffle and vortex breaker. check_semantics does not understand ClassExtension, so the draft stays pure 2.0.1.

## 6. Fields needed from the Lead's merged model
1. Flow direction confirmed per line/segment. DEXPI encodes it only as the Source→Target order (FlowDirection, Plant.xml:5389, just says single/dual). The draft uses the reader's from→to order.
2. Piping class on each side of every spec break, with segment splits at the breaks. 12 breaks; 9 of them are not on any traced line.
3. Tee run position: which inline items sit upstream and downstream of each of the 12 tees on the parent line. Today the tee is connected only to its branch.
4. Untraced piping items: 37 valves, blinds, breaks and so on have no inline_order position. They are parked in an `UNASSIGNED` container system that is flagged by a note.
5. A cleaned inline_order with piping items only. It currently holds X-2501, XC-2512, FY-0207A, FIF-0202, SR-0156, SR-0160, SR-0162, SR-0165 and SR-0154. This breaks the chains (11 breaks), and the L07 mixer has no nozzles.
6. Blankoff SR-0146 sits mid-chain on L19, which means 2 connections on a 1-port blind. Confirm where it is.
7. X-2501 nozzles/ports, pump suction/discharge nozzles, and nozzle sizes where the readers wrote "not shown".
8. Reducer end sizes oriented upstream and downstream, and valve sizes where not shown (PSVs).
9. PSV inlet/outlet ports and the set-pressure unit decision (kg/cm²g → bar?).
10. Control valve body type (globe?) and actuator DeviceTypeName.
11. Sensing locations for TE-0201, AE-0202 and the PIs (which line or nozzle).
12. Instrument loop grouping. InstrumentationLoopFunction is not emitted because loop numbers repeat across variables (T-0201 / L-0201).
13. Letters for LG-T-0202A/B, and confirmation of FIF-0202 and XC.
14. Off-page pairing to the target sheets. The SR-0203 sheet_ref is printed `25-24-0015` but the connections entry says `24-0015`.
15. Which of SR-0206/SR-0207 is S17 and which is S18. The Source of both signals is left empty.
16. Line numbers for L22–L27, and the true sizes for "3\" (6\" after X-2501)"-style rows.
17. Discrepancy: summary.md counts 5 symbol HOLDs (incl. SR-0238); items.json status has 4.
