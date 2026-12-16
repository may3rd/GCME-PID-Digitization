#!/usr/bin/env python3
"""Freeze a P&ID run and check its mechanical gates.

A run_pipeline.py run (pages/tiles.json) is checked by check_pipeline(); a prepare_tiles.py run (tiles/tile_manifest.json)
by the original check."""
import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read(path, errors):
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        errors.append(f"{path}: {exc}")
        return None


def init(source, run):
    if not source.is_file() or source.suffix.lower() != ".pdf":
        raise ValueError("source must be an existing PDF")
    if run.exists() and any(run.iterdir()):
        raise ValueError("run directory must be empty")
    for folder in ("input", "render", "tiles", "detect/symbol", "detect/line", "detect/instrument_text", "detect/signal",
                   "audit/overlay_symbol", "audit/overlays_line", "audit/superseded",
                   "deliver"):
        (run / folder).mkdir(parents=True, exist_ok=True)
    dst = run / "input/source.pdf"
    shutil.copy2(source, dst)
    (run / "input/source.sha256").write_text(sha(dst) + "\n")
    print(dst)


def check_manifest(deliver, errors):
    mf = read(deliver / "manifest.json", errors)
    if isinstance(mf, dict):
        files = mf.get("files", {})
        if not isinstance(files, dict) or not files:
            errors.append("manifest has no files")
        else:
            for rel, record in files.items():
                target = (deliver / rel).resolve()
                if not target.is_relative_to(deliver.resolve()) or not target.is_file():
                    errors.append(f"manifest target missing/unsafe: {rel}")
                elif sha(target) != (record.get("sha256") if isinstance(record, dict) else record):
                    errors.append(f"manifest hash mismatch: {rel}")


def check_pipeline(run):
    """A run_pipeline.py run (pages/tiles.json, no tiles/tile_manifest.json): the same gates on that path's files."""
    errors = []
    job = read(run / "job.json", errors) or {}
    src = job.get("source") or {}
    if not src.get("file") or not (run / src["file"]).is_file():
        errors.append("frozen source missing (job.json source.file)")
    elif sha(run / src["file"]) != src.get("sha256"):
        errors.append("source hash mismatch")
    info = (job.get("text_layer") or {}).get("s01") or {}
    crop = read(run / "crop_review.json", errors)
    if crop is not None:
        if crop.get("status") != "PASS":
            errors.append("crop gate is not PASS")
        elif crop.get("detect_window_px") != (info.get("detect_window") or [0, 0, *info.get("px", [0, 0])]):
            errors.append("crop gate PASS is for another detection window")
    metadata = read(run / "drawing_metadata.json", errors)
    if metadata is not None and not metadata:
        errors.append("metadata empty")
    tiles = read(run / "pages/tiles.json", errors) or []
    if not tiles:
        errors.append("no tiles")
    held = {Path(h.get("tile", "")).stem for h in (read(run / "audit/symbol_tiles_hold.json", []) or [])} \
        if (run / "audit/symbol_tiles_hold.json").is_file() else set()
    reviews = read(run / "audit/tile_reviews.json", errors)
    review_rows = reviews if isinstance(reviews, list) else []
    for t in tiles:
        tid = Path(t.get("file", "")).stem
        if tid in held:
            errors.append(f"{tid}: symbol detection HOLD (no detections read; audit/symbol_tiles_hold.json)")
        elif not (run / f"audit/raw_tiles/{tid}.json").is_file():
            errors.append(f"{tid}: missing raw symbol detection")
        for kind, name in (("symbol", f"{tid}_overlay.png"), ("line", f"{tid}_lines_overlay.png")):
            if not (run / "audit/tiles" / name).is_file():
                errors.append(f"{tid}: missing {kind} overlay")
            if not any(r.get("tile_id") == tid and r.get("kind") == kind and r.get("status") == "PASS" for r in review_rows):
                errors.append(f"{tid}: {kind} review not PASS")
    if (run / "audit/pass2_hold.json").is_file():
        errors.append("trace Pass 2 failed (audit/pass2_hold.json)")
    if not (run / "model/freeze.json").is_file():
        errors.append("missing model/freeze.json")
    deliver = run / "deliver"
    for name in ("connectivity_model.json", "hold_list.csv", "line_list.csv", "knowledge_graph.json",
                 "connectivity_viewer.html", "knowledge_graph_viewer.html", "overlay_s01.png", "manifest.json"):
        if not (deliver / name).is_file():
            errors.append(f"missing deliver/{name}")
    check_manifest(deliver, errors)
    return errors


def check(run):
    if not (run / "tiles/tile_manifest.json").is_file() and (run / "pages/tiles.json").is_file():
        return check_pipeline(run)
    errors = []
    source = run / "input/source.pdf"
    hash_file = run / "input/source.sha256"
    if not source.is_file() or not hash_file.is_file():
        errors.append("frozen source or source hash missing")
    elif hash_file.read_text().strip() != sha(source):
        errors.append("source hash mismatch")
    crop = read(run / "crop_review.json", errors)
    if crop is not None and crop.get("status") != "PASS":
        errors.append("crop gate is not PASS")
    metadata = read(run / "drawing_metadata.json", errors)
    if metadata is not None and not metadata:
        errors.append("metadata empty")
    manifest = read(run / "tiles/tile_manifest.json", errors)
    tiles = manifest.get("tiles", []) if isinstance(manifest, dict) else []
    if not tiles:
        errors.append("no tiles")
    ids = [t.get("id") for t in tiles]
    if len(ids) != len(set(ids)) or any(not x for x in ids):
        errors.append("tile IDs missing or duplicated")
    reviews = read(run / "audit/tile_reviews.json", errors)
    review_rows = reviews if isinstance(reviews, list) else []
    for tile in tiles:
        tid = tile.get("id")
        for kind, overlay in (("symbol", "overlay_symbol"), ("line", "overlays_line")):
            if not (run / f"detect/{kind}/{tid}.json").is_file():
                errors.append(f"{tid}: missing raw {kind} detection")
            if not (run / f"audit/{overlay}/{tid}.png").is_file():
                errors.append(f"{tid}: missing {kind} overlay")
            if not any(r.get("tile_id") == tid and r.get("kind") == kind and r.get("status") == "PASS"
                       for r in review_rows):
                errors.append(f"{tid}: {kind} review not PASS")
    deliver = run / "deliver"
    for name in ("runs.json", "pipe_sections.json", "instrument_text.json", "signal_connections.json", "hold_list.json",
                 "connectivity_graph.json", "knowledge_graph.json",
                 "connectivity_viewer.html", "knowledge_graph_viewer.html",
                 "run_report.md", "qa_report.md", "manifest.json"):
        if not (deliver / name).is_file():
            errors.append(f"missing deliver/{name}")
    runs = read(deliver / "runs.json", errors)
    sections = read(deliver / "pipe_sections.json", errors)
    joins = read(run / "audit/pipe_joins.json", errors)
    holds = read(deliver / "hold_list.json", errors)
    instruments = read(deliver / "instrument_text.json", errors)
    signals = read(deliver / "signal_connections.json", errors)
    for label, rows in (("runs", runs), ("sections", sections), ("joins", joins),
                        ("instruments", instruments), ("holds", holds), ("signals", signals)):
        if rows is not None and not isinstance(rows, list):
            errors.append(f"{label} must be a list")
    if isinstance(runs, list):
        for row in runs:
            if not isinstance(row, dict):
                errors.append("run row must be an object")
                continue
            if row.get("flow_status") not in ("ARROW_CONFIRMED", "INFERRED", "HOLD"):
                errors.append(f"{row.get('id')}: invalid flow status")
            if not row.get("flow_basis"):
                errors.append(f"{row.get('id')}: missing flow basis")
            if row.get("status") == "OK" and not row.get("polylines"):
                errors.append(f"{row.get('id')}: OK run has no polyline")
    if isinstance(runs, list) and isinstance(sections, list) and isinstance(joins, list):
        section_by_id = {s["id"]: s for s in sections if isinstance(s, dict)
                         and isinstance(s.get("id"), str) and s["id"]}
        if len(section_by_id) != len(sections) or None in section_by_id:
            errors.append("pipe section IDs missing or duplicated")
        memberships = {}
        run_by_section = {}
        for row in runs:
            if not isinstance(row, dict):
                continue
            section_ids = row.get("section_ids")
            if not isinstance(section_ids, list) or any(not isinstance(sid, str) for sid in section_ids):
                errors.append(f"{row.get('id')}: section_ids must be a string list")
                continue
            for sid in section_ids:
                memberships[sid] = memberships.get(sid, 0) + 1
                run_by_section[sid] = row.get("id")
                if sid not in section_by_id:
                    errors.append(f"{row.get('id')}: unknown section {sid}")
        for sid, section in section_by_id.items():
            count = memberships.get(sid, 0)
            if count != 1 and not (count == 0 and section.get("disposition") == "ORPHAN_HOLD" and section.get("hold_id")):
                errors.append(f"{sid}: expected one line membership or explicit orphan HOLD, got {count}")
            if not section.get("polyline_sheet_px") or not section.get("source_records"):
                errors.append(f"{sid}: missing source geometry/provenance")
            if section.get("flow_status") not in ("ARROW_CONFIRMED", "INFERRED", "HOLD") or not section.get("flow_basis"):
                errors.append(f"{sid}: missing section flow status/basis")
        accepted = set()
        for join in joins:
            if not isinstance(join, dict) or join.get("status") != "ACCEPTED":
                continue
            a, b = join.get("section_a"), join.get("section_b")
            if not isinstance(a, str) or not isinstance(b, str) or not a or not b or a == b or a not in section_by_id or b not in section_by_id:
                errors.append("accepted join has invalid section IDs")
                continue
            if not join.get("rule_id") or not join.get("evidence_location") or not join.get("evidence"):
                errors.append(f"{a}/{b}: accepted join lacks rule or source evidence")
            if run_by_section.get(a) != run_by_section.get(b) or not run_by_section.get(a):
                errors.append(f"{a}/{b}: accepted join crosses line membership")
            accepted.add(frozenset((a, b)))
        for row in runs:
            if not isinstance(row, dict):
                continue
            section_ids = row.get("section_ids")
            if not isinstance(section_ids, list) or any(not isinstance(sid, str) for sid in section_ids):
                continue
            ids = set(section_ids)
            if len(ids) != len(section_ids):
                errors.append(f"{row.get('id')}: duplicate section membership")
            if len(ids) > 1:
                reached = {next(iter(ids))}
                while True:
                    more = set().union(*(pair for pair in accepted if pair <= ids and pair & reached))
                    if more <= reached:
                        break
                    reached |= more
                if reached != ids:
                    errors.append(f"{row.get('id')}: sections not connected by accepted joins")
    check_manifest(deliver, errors)
    return errors


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("init", "check"))
    parser.add_argument("path", type=Path)
    parser.add_argument("run", nargs="?", type=Path)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()
    if args.action == "init":
        if args.run is None:
            parser.error("init requires SOURCE_PDF RUN_DIR")
        init(args.path, args.run)
        return
    if args.run is not None:
        parser.error("check requires RUN_DIR only")
    errors = check(args.path)
    if not args.quiet:
        for error in errors:
            print(error, file=sys.stderr)
    if errors:
        raise SystemExit(1)
    if not args.quiet:
        print("PASS: mechanical package checks")


if __name__ == "__main__":
    main()
