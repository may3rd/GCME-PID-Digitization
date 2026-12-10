# Jev Zero-API-Call HOLD Resolution Template

Use this template after stitching detected tiles back into the full sheet (`deliver/connectivity_model.json` + `deliver/hold_list.csv`) to triage and clear straightforward HOLDs with **zero external model API calls** using the built-in Jev decision model (`decide`) — escalating to a zoomed vision crop ONLY when Jev returns `uncertain` / `Other` / low confidence.

## Verified TypeSafe Jev API Schema (`https://api.typesafe.ai/v1/systemone`)
- **Auth:** `Authorization: Bearer $TYPESAFE_API_KEY` (loaded from environment or `~/.env`)
- **Model:** `"jev-latest"` (served as `jev-1.14.0`)
- **Question types:** `"noul"` (returns `0.0–1.0` probability) and `"choice"` (requires `"criteria": {key: description}`, returns `choice`, `confidence`, and `probabilities`).
- **Live smoke-test verified:** `0.32s` latency, `600 in / 146 out` tokens (`utility_service -> Flare 0.83`, `is_alarm_annotation -> 0.90`, `psv_confirmed -> 0.79`).

### 1. Utility / Off-Page Destination Inference
Use when a square/rectangular box at a pipe end is on HOLD for missing destination or utility service:
```json
{
  "state": "Item <id> at (<x>, <y>): box text='<box_text>', nearby drawing_no='<dwg_no>', connected line='<line_no>', arrow_direction='<into_box|out_of_box>'.",
  "questions": {
    "is_utility_offpage": {
      "type": "noul",
      "instructions": "Is this square/rectangular box with a utility code (F=Flare, CW/CWS/CWR=Cooling Water, MPS/HPS/LPS=Steam, CD=Condensate, PWD/WW/FD=Drain, N2/IA/PA=Utility Gas) and adjacent drawing number an off-page utility connector?"
    },
    "utility_service": {
      "type": "choice",
      "criteria": {
        "Flare": "Flare header (F)",
        "Cooling_Water": "Cooling Water (CW/CWS/CWR)",
        "Steam": "Steam (HPS/MPS/LPS)",
        "Condensate": "Condensate (CD)",
        "Drain": "Drain / Waste Water (PWD/WW/FD)",
        "Utility_Gas": "Nitrogen / Instrument Air / Plant Air (N2/IA/PA)",
        "Process": "Process off-page connector",
        "Other": "Other or unclear"
      },
      "instructions": "Infer the utility service from the printed box code and line service code."
    }
  }
}
```

### 2. Pressure Relief Valve (PSV) Deduction
Use when a right-angle triangle or relief-header symbol is on HOLD for classification:
```json
{
  "state": "Item <id> at (<x>, <y>): shape='right-angle triangle', bottom_inlet=<true|false>, side_outlet=<true|false>, spring_slashes=<true|false>, nearby_bubble='<tag>'.",
  "questions": {
    "is_psv": {
      "type": "noul",
      "instructions": "Is a right-angle triangle with bottom inlet, side outlet, spring symbol slashes, and an adjacent PSV bubble a pressure relief valve?"
    }
  }
}
```

### 3. Valve Type Inference (Bow-Tie Overlay & Control-Valve Bypass)
Use when a manual valve is on HOLD for valve subtype:
```json
{
  "state": "Item <id> at (<x>, <y>): symbol='bow-tie', center_mark='<none|solid_dot|open_circle|diagonal>', on_control_valve_bypass=<true|false>, connected_line='<line_no>'.",
  "questions": {
    "valve_type": {
      "type": "choice",
      "criteria": {
        "globe_valve": "Globe valve (solid center dot or control-valve bypass)",
        "gate_valve": "Gate valve (plain bow-tie)",
        "ball_valve": "Ball valve (open center circle)",
        "butterfly_valve": "Butterfly valve (diagonal slash)",
        "check_valve": "Check valve (directional slash/arrow)",
        "unknown": "Cannot determine"
      },
      "instructions": "Infer valve type from bow-tie center mark and control-valve bypass context."
    }
  }
}
```

### 4. Floating Alarm / Note Tag Filtering
Use when an isolated text item (`PAH`, `PAL`, `TAH`, `TAL`, `LAH`, `LAL`, `CRIT`, `FF`, `GWR`, `COR`, `PWHT`) is flagged as an isolated instrument HOLD:
```json
{
  "state": "Item <id> at (<x>, <y>): text='<raw_text>', enclosed_in_circle=<false>, nearest_instrument='<tag>' (<dist> px).",
  "questions": {
    "is_alarm_or_note": {
      "type": "noul",
      "instructions": "Is this floating text an alarm/note annotation rather than a standalone physical instrument element?"
    }
  }
}
```

### 5. Signal Line vs. Process Pipe Check
```json
{
  "state": "Line <id>: style='<dashed_with_circles|dashed|solid>', endpoints='<from_tag> -> <to_tag>', overlaps_text_block=<true|false>.",
  "questions": {
    "is_signal_line": {
      "type": "noul",
      "instructions": "Is a dashed line with small circles along it (---o---o---) between instruments/controllers a signal line rather than a process pipe?"
    }
  }
}
```

### 6. Tapped Valve Stub (Short Drain / Vent / Sample Tap)
Use when a short pipe stub connects only a tee/header to a single valve (open/capped end) and is on HOLD for missing flow direction, size, or line number:
```json
{
  "state": "Short pipe stub <line_id>: nodes=<nodes>, connected_valve=<valve_id> (size='<valve_size>'), length_px=<len>, no equipment/off-page endpoint.",
  "questions": {
    "is_tapped_valve_stub": {
      "type": "noul",
      "instructions": "Is this short pipe stub (connecting only a tee/header to a single valve with an open/capped end) a tapped valve stub (drain/vent/sample tap) that needs no flow direction and takes the connected valve's size?"
    }
  }
}
```
When confirmed (`noul >= 0.70`), set `flow = "N/A (tapped valve)"`, `flow_status = "OK"`, inherit `size` from the connected valve if available, and clear the stub's HOLD.

### 7. Bypass Line (Parallel Loop on Main Line)
Use when a parallel bypass line (both ends landing on tees of the same main line, typically with a manual globe valve) has no printed line number or size:
- Most bypass lines carry **no separate line number** (keep `line_no` as drawn, record `line_no_basis = "bypass_of:<parent_line_no>"`).
- If no size is printed on the bypass, inherit `size` from the parent main line (`size_basis = "bypass_from_main:<parent_line_id>"`) and infer flow direction from the parent main line (`flow_status = "INFERRED"`).

## Escalation Rule
- Clear or reclassify the HOLD automatically ONLY when Jev returns a decisive answer with high confidence AND the geometric/printed evidence is consistent.
- If Jev returns `Other` / `unknown` or evidence conflicts, crop a 300 DPI window around the HOLD area on the stitched full sheet and run a targeted vision check, or keep `HOLD` for human review in GCME-PID-Digitization.
