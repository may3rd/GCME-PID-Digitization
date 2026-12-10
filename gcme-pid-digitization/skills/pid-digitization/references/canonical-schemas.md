# Canonical Schemas & Uncropped 600 DPI Coordinate Contract

All coordinates across `symbols/items.json`, `lines/connections.json`, `model/model.json`, `deliver/connectivity_model.json`, and `deliver/hold_list.csv` (`location_px_600dpi`) use **uncropped 600 DPI sheet pixels** on `pages/sNN.png` (matching `scripts/prep.py` and GCME-PID-Digitization `pages/tiles/NN_r<R>c<C>_<x0>_<y0>.png`).

## 1. `symbols/items.json`
List of objects (IDs: `sNN-Ixxx`):
```json
{
  "id": "s01-I001",
  "sheet": "01",
  "category": "equipment|instrument|valve|reducer|special|spec_break|offpage|line_label|note|other",
  "tag": "exact printed tag or empty string",
  "type": "symbol class",
  "attributes": {"drives": "", "associated_instrument": "", "size_as_drawn": ""},
  "bbox_px": [0, 0, 10, 10],
  "outline_px": [[0, 0], [10, 0], [10, 10], [0, 10]],
  "ports": [{"port": "P1", "px": [0, 5]}],
  "status": "OK|HOLD",
  "hold_reason": "",
  "type_basis": "",
  "confidence": 0.95,
  "source_tile": "01_r0c0_0_0.png"
}
```

## 2. `lines/connections.json`
Object (IDs: pipes `sNN-Lxx`, signals `sNN-Sxx`, tees `Txx`):
```json
{
  "sheet": "01",
  "job": "<job_name>",
  "pipes": [
    {
      "line_id": "s01-L01",
      "line_no": "exact printed line number or empty",
      "line_no_status": "OK|HOLD",
      "line_no_basis": "",
      "size": "",
      "fluid": "",
      "spec": "",
      "insulation": "",
      "thickness_class": "main|aux",
      "thickness_basis": "",
      "service": "",
      "nodes": ["s01-I001", "T01"],
      "ports": {"s01-I001": "P1"},
      "edge_sizes": [{"size": "", "status": "OK|HOLD", "basis": ""}],
      "flow": "forward|reverse|HOLD",
      "flow_status": "DRAWN|INFERRED|HOLD",
      "direction_basis": "",
      "path_px": [[0, 0], [100, 0]],
      "status": "OK|HOLD",
      "hold_reason": ""
    }
  ],
  "tees": [],
  "open_ends": [],
  "signals": [],
  "spec_breaks": [],
  "off_page_connectors": [],
  "leaders_not_pipes": [],
  "holds": [{"id": "H001", "px": [0, 0], "reason": ""}],
  "conventions": {}
}
```

## 3. `model/freeze.json`
Written before running `scripts/build_pipes.py`:
```json
{
  "job": "<job_name>",
  "verdict": "PASS|PASS WITH HOLDS",
  "md5": {
    "model/model.json": "<md5>",
    "symbols/items.json": "<md5>",
    "lines/connections.json": "<md5>",
    "lines/lines.csv": "<md5>",
    "dexpi/<job>.xml": "<md5>",
    "dexpi/graph/dexpi_graph.json": "<md5>"
  }
}
```
