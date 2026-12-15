#!/usr/bin/env python3
"""Read-only typed query SDK for GARNET P&ID single-sheet RUN_DIR and multi-sheet JOB_DIR.

Designed for Code Mode inspection, QA, and HOLD triage:
- Strictly read-only; never mutates model/, symbols/, lines/, audit/, or deliver/.
- Stdlib-only at import time (duckdb imported lazily inside sql()).
- Path-confined to the opened root directory.
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any


def _safe_path(root: Path, rel: str) -> Path:
    target = (root / rel).resolve()
    if target != root and root not in target.parents:
        raise ValueError(f"Path escapes root directory: {rel}")
    return target


def _read_json(path: Path) -> Any:
    if not path.is_file():
        return None
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


class PidRun:
    """Read-only view of a single-sheet P&ID digitization RUN_DIR."""

    kind = "run"

    def __init__(self, run_dir: str | Path) -> None:
        self.root = Path(run_dir).expanduser().resolve()
        if not self.root.is_dir():
            raise FileNotFoundError(f"RUN_DIR not found: {self.root}")
        self._cache: dict[str, Any] = {}

    def _json(self, rel: str) -> Any:
        if rel not in self._cache:
            self._cache[rel] = _read_json(_safe_path(self.root, rel))
        return self._cache[rel]

    @property
    def meta(self) -> dict[str, Any]:
        return {
            "run_dir": str(self.root),
            "drawing_metadata": self._json("drawing_metadata.json"),
            "job": self._json("job.json"),
            "freeze": self._json("model/freeze.json"),
            "crop_review": self._json("crop_review.json"),
        }

    def available(self) -> dict[str, list[str]]:
        """List available JSON/CSV/DuckDB artifacts inside this run."""
        audits = sorted(
            str(p.relative_to(self.root / "audit").with_suffix(""))
            for p in (self.root / "audit").rglob("*.json")
        ) if (self.root / "audit").is_dir() else []
        csvs = sorted(
            p.stem for p in (self.root / "deliver").glob("*.csv")
        ) if (self.root / "deliver").is_dir() else []
        dbs = sorted(
            str(p.relative_to(self.root)) for p in self.root.rglob("*.duckdb")
        )
        core = [
            rel for rel in (
                "symbols/items.json",
                "lines/connections.json",
                "model/model.json",
                "model/freeze.json",
                "deliver/hold_list.json",
                "deliver/connectivity_model.json",
                "deliver/knowledge_graph.json",
            )
            if (self.root / rel).is_file()
        ]
        return {"core": core, "audit": audits, "csv": csvs, "duckdb": dbs}

    def items(
        self,
        category: str | None = None,
        status: str | None = None,
        tag_re: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = self._json("symbols/items.json") or []
        rx = re.compile(tag_re, re.I) if tag_re else None
        out = []
        for it in rows:
            if category and (it.get("category") or "").lower() != category.lower():
                continue
            if status and (it.get("status") or "").upper() != status.upper():
                continue
            if rx and not rx.search(str(it.get("tag") or "")):
                continue
            out.append(it)
        return out

    def item(self, item_id: str) -> dict[str, Any] | None:
        idx = self._cache.get("_items_by_id")
        if idx is None:
            idx = {it.get("id"): it for it in (self._json("symbols/items.json") or []) if it.get("id")}
            self._cache["_items_by_id"] = idx
        return idx.get(item_id)

    def connections(self) -> dict[str, Any]:
        return self._json("lines/connections.json") or {}

    def pipes(
        self,
        status: str | None = None,
        flow_status: str | None = None,
        line_no_status: str | None = None,
        line_no_re: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = self.connections().get("pipes") or []
        rx = re.compile(line_no_re, re.I) if line_no_re else None
        out = []
        for p in rows:
            if status and (p.get("status") or "").upper() != status.upper():
                continue
            if flow_status and (p.get("flow_status") or "").upper() != flow_status.upper():
                continue
            if line_no_status and (p.get("line_no_status") or "").upper() != line_no_status.upper():
                continue
            if rx and not rx.search(str(p.get("line_no") or "")):
                continue
            out.append(p)
        return out

    def signals(self) -> list[dict[str, Any]]:
        return list(self.connections().get("signals") or [])

    def tees(self) -> list[dict[str, Any]]:
        return list(self.connections().get("tees") or [])

    def offpages(self) -> list[dict[str, Any]]:
        opcs = self.connections().get("off_page_connectors")
        if opcs:
            return list(opcs)
        return self.csv("offpage_list")

    def holds(self, category: str | None = None) -> list[dict[str, Any]]:
        """Unified HOLD records from deliver/hold_list.json, deliver/hold_list.csv, or connections.json."""
        rows = self._json("deliver/hold_list.json")
        if isinstance(rows, dict):
            rows = rows.get("holds") or rows.get("items") or []
        if not rows:
            rows = self.csv("hold_list")
        if not rows:
            rows = list(self.connections().get("holds") or [])
        if not category:
            return list(rows)
        cat = category.lower()
        return [r for r in rows if (r.get("category") or "").lower() == cat]

    def audit(self, name: str) -> Any:
        """Load audit/<name>.json (e.g. 'ink_gate', 'deduction_rules', 'reducer_chains', 'tile_trace/applied')."""
        clean = name[:-5] if name.endswith(".json") else name
        return self._json(f"audit/{clean}.json")

    def csv(self, name: str) -> list[dict[str, str]]:
        """Load deliver/<name>.csv (e.g. 'line_list', 'valve_list', 'offpage_list', 'hold_list', 'edges')."""
        clean = name[:-4] if name.endswith(".csv") else name
        key = f"deliver/{clean}.csv"
        if key not in self._cache:
            self._cache[key] = _read_csv(_safe_path(self.root, key))
        return list(self._cache[key])

    def neighbors(self, node_id: str) -> dict[str, Any]:
        """1-hop connectivity around a symbol/tee/pipe ID."""
        pipes = [p for p in self.pipes() if node_id in (p.get("nodes") or []) or p.get("line_id") == node_id]
        signals = [
            s for s in self.signals()
            if node_id in (s.get("nodes") or [])
            or node_id in (s.get("from"), s.get("to"), s.get("source"), s.get("target"))
        ]
        connected_ids = set()
        for p in pipes:
            connected_ids.update(p.get("nodes") or [])
        for s in signals:
            connected_ids.update(s.get("nodes") or [])
            for k in ("from", "to", "source", "target"):
                if s.get(k):
                    connected_ids.add(s[k])
        connected_ids.discard(node_id)
        return {
            "node": self.item(node_id),
            "pipes": [
                {"line_id": p.get("line_id"), "line_no": p.get("line_no"), "status": p.get("status"), "nodes": p.get("nodes")}
                for p in pipes
            ],
            "signals": signals,
            "connected_nodes": [self.item(cid) or {"id": cid} for cid in sorted(connected_ids)],
        }

    def sql(self, query: str, db_rel: str | None = None) -> list[dict[str, Any]]:
        """Execute a read-only SQL query against a DuckDB KG file inside this run."""
        if db_rel:
            db_path = _safe_path(self.root, db_rel)
        else:
            dbs = sorted(self.root.rglob("*.duckdb"))
            if not dbs:
                raise FileNotFoundError("No .duckdb file found in RUN_DIR")
            db_path = dbs[0]
        if not db_path.is_file():
            raise FileNotFoundError(f"DuckDB file not found: {db_path}")
        try:
            import duckdb  # type: ignore
        except ImportError as exc:
            raise RuntimeError("duckdb is not installed in this Python environment") from exc
        con = duckdb.connect(str(db_path), read_only=True)
        try:
            cur = con.execute(query)
            cols = [d[0] for d in (cur.description or [])]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
        finally:
            con.close()


class PidJob:
    """Read-only view of a multi-sheet P&ID JOB_DIR (packed by multisheet/pack_hitl.py & link_sheets.py)."""

    kind = "job"

    def __init__(self, job_dir: str | Path) -> None:
        self.root = Path(job_dir).expanduser().resolve()
        if not self.root.is_dir():
            raise FileNotFoundError(f"JOB_DIR not found: {self.root}")
        self._job = _read_json(self.root / "job.json") or {}
        self._links_doc = _read_json(self.root / "links.json") or {}

    @property
    def meta(self) -> dict[str, Any]:
        return {
            "job_dir": str(self.root),
            "job": self._job,
            "run_count": len(self.sheets()),
            "link_count": len(self.links()),
        }

    def available(self) -> dict[str, Any]:
        return {
            "kind": "job",
            "has_job_json": (self.root / "job.json").is_file(),
            "has_links_json": (self.root / "links.json").is_file(),
            "has_links_csv": (self.root / "links.csv").is_file(),
            "sheets": [s["id"] for s in self.sheets()],
        }

    def sheets(self) -> list[dict[str, Any]]:
        if isinstance(self._job.get("sheets"), list):
            return list(self._job["sheets"])
        runs = self._links_doc.get("runs") or self._job.get("runs") or []
        return [{"id": Path(r).name, "run_dir": str(r)} for r in runs]

    def links(self, status: str | None = None, kind: str | None = None) -> list[dict[str, Any]]:
        rows = self._links_doc.get("links") or self._job.get("offpage_links") or _read_csv(self.root / "links.csv")
        out = []
        for row in rows:
            if status and (row.get("status") or "").upper() != status.upper():
                continue
            if kind and (row.get("kind") or "").lower() != kind.lower():
                continue
            out.append(row)
        return out

    def sheet(self, sheet_id: str) -> PidRun:
        for s in self.sheets():
            if s.get("id") == sheet_id or Path(str(s.get("run_dir", ""))).name == sheet_id:
                run_dir = s.get("run_dir") or s.get("path")
                if run_dir:
                    return PidRun(run_dir)
        raise KeyError(f"Sheet not found in job: {sheet_id}")


def open_target(path: str | Path) -> PidRun | PidJob:
    """Open either a multi-sheet JOB_DIR or a single-sheet RUN_DIR."""
    root = Path(path).expanduser().resolve()
    job_doc = _read_json(root / "job.json") or {}
    is_multisheet = (
        (root / "links.json").is_file()
        or "offpage_links" in job_doc
        or (isinstance(job_doc.get("runs"), list) and not (root / "symbols/items.json").is_file())
    )
    return PidJob(root) if is_multisheet else PidRun(root)
