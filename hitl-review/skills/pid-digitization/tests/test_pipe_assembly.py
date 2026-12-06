#!/usr/bin/env python3
"""Runnable package-gate check: python3 tests/test_pipe_assembly.py [--quiet]."""
import argparse
import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from run_package import check, init, sha


def put(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value) if not isinstance(value, str) else value)


def exercise():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        source = root / "source.pdf"
        source.write_bytes(b"%PDF-1.4\n")
        run = root / "run"
        with contextlib.redirect_stdout(io.StringIO()):
            init(source, run)
        put(run / "crop_review.json", {"status": "PASS"})
        put(run / "drawing_metadata.json", {"drawing_number": "TEST"})
        put(run / "tiles/tile_manifest.json", {"tiles": [{"id": "T1"}]})
        put(run / "audit/tile_reviews.json", [{"tile_id": "T1", "kind": kind, "status": "PASS"}
                                                for kind in ("symbol", "line")])
        for kind, overlay in (("symbol", "overlay_symbol"), ("line", "overlays_line")):
            put(run / f"detect/{kind}/T1.json", [])
            (run / f"audit/{overlay}/T1.png").write_bytes(b"image")
        sections = [{"id": sid, "polyline_sheet_px": [[x, 0], [x + 1, 0]],
                     "source_records": ["T1"], "flow_status": "HOLD", "flow_basis": "no arrow"}
                    for x, sid in enumerate(("S1", "S2"))]
        runs = [{"id": "L1", "section_ids": ["S1", "S2"], "flow_status": "HOLD",
                 "flow_basis": "section directions unresolved", "status": "OK", "polylines": [[]]}]
        joins = [{"section_a": "S1", "section_b": "S2", "status": "ACCEPTED",
                  "rule_id": "R-test", "evidence_location": "T1", "evidence": "visible contact"}]
        put(run / "deliver/pipe_sections.json", sections)
        put(run / "deliver/runs.json", runs)
        put(run / "audit/pipe_joins.json", joins)
        for name in ("instrument_text.json", "signal_connections.json", "hold_list.json",
                     "connectivity_graph.json", "knowledge_graph.json"):
            put(run / "deliver" / name, [])
        for name in ("connectivity_viewer.html", "knowledge_graph_viewer.html",
                     "run_report.md", "qa_report.md"):
            put(run / "deliver" / name, "fixture")
        put(run / "deliver/manifest.json", {"files": {"runs.json": sha(run / "deliver/runs.json")}})
        assert check(run) == [], check(run)
        put(run / "audit/pipe_joins.json", [])
        assert any("not connected" in e for e in check(run))
        put(run / "audit/pipe_joins.json", joins)
        runs[0]["section_ids"].append("S1")
        put(run / "deliver/runs.json", runs)
        assert any("duplicate section membership" in e for e in check(run))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()
    exercise()
    if not args.quiet:
        print("PASS: pipe assembly gate")
