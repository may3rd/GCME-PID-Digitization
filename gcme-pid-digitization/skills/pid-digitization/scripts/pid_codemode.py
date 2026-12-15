#!/usr/bin/env python3
"""Code Mode search() and sandboxed execute() for GARNET P&ID runs and multi-sheet jobs.

Usage:
  python3 scripts/pid_codemode.py search [RUN_DIR] [--topic TOPIC]
  python3 scripts/pid_codemode.py exec RUN_DIR --code "result = len(run.holds())"
"""
from __future__ import annotations

import argparse
import ast
import collections
import datetime
import functools
import io
import itertools
import json
import math
import operator
import re
import statistics
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from pid_query_sdk import open_target  # noqa: E402

DEFAULT_TIMEOUT_S = 10.0
DEFAULT_MAX_BYTES = 32768

ALLOWED_IMPORTS = frozenset({
    "collections",
    "datetime",
    "functools",
    "itertools",
    "json",
    "math",
    "operator",
    "re",
    "statistics",
})

BLOCKED_CALLS = frozenset({
    "open",
    "eval",
    "exec",
    "compile",
    "__import__",
    "input",
    "breakpoint",
    "globals",
    "locals",
    "vars",
    "getattr",
    "setattr",
    "delattr",
})

SDK_DOCS: dict[str, str] = {
    "run": (
        "PidRun (pre-bound as `run`):\n"
        "  run.meta -> {run_dir, drawing_metadata, job, freeze, crop_review}\n"
        "  run.available() -> {core, audit, csv, duckdb}\n"
        "  run.items(category=None, status=None, tag_re=None) -> list[item]\n"
        "  run.item(item_id) -> item | None\n"
        "  run.pipes(status=None, flow_status=None, line_no_status=None, line_no_re=None) -> list[pipe]\n"
        "  run.signals() / run.tees() / run.offpages() -> list[dict]\n"
        "  run.holds(category=None) -> list[hold]\n"
        "  run.audit(name) -> dict|list|None  # e.g. 'ink_gate', 'deduction_rules', 'reducer_chains', 'overlap_qa_report'\n"
        "  run.csv(name) -> list[dict]        # e.g. 'line_list', 'valve_list', 'offpage_list', 'hold_list', 'edges'\n"
        "  run.neighbors(node_id) -> {node, pipes, signals, connected_nodes}\n"
        "  run.sql(query, db_rel=None) -> list[dict]  # read-only DuckDB KG query"
    ),
    "job": (
        "PidJob (multi-sheet JOB_DIR, pre-bound as `run` and `job`):\n"
        "  job.meta -> {job_dir, job, run_count, link_count}\n"
        "  job.available() -> {kind, has_job_json, has_links_json, has_links_csv, sheets}\n"
        "  job.sheets() -> list[{id, run_dir, ...}]\n"
        "  job.links(status=None, kind=None) -> list[link]  # status: LINKED|HOLD|EXTERNAL\n"
        "  job.sheet(sheet_id) -> PidRun"
    ),
    "items": (
        "symbols/items.json fields (uncropped 600 DPI px):\n"
        "  id ('s01-I001'), sheet, category (equipment|instrument|valve|reducer|special|spec_break|offpage|line_label|note|other),\n"
        "  tag, type, attributes, bbox_px [x0,y0,x1,y1], outline_px, ports, status (OK|HOLD), hold_reason, type_basis, confidence, source_tile"
    ),
    "pipes": (
        "lines/connections.json -> pipes[] fields:\n"
        "  line_id ('s01-L01'), line_no, line_no_status (OK|HOLD), line_no_basis, size, fluid, spec, insulation,\n"
        "  thickness_class (main|aux), service, nodes [ids], ports {id:port}, edge_sizes [{size,status,basis}],\n"
        "  flow (forward|reverse|HOLD), flow_status (DRAWN|INFERRED|HOLD), direction_basis, path_px, status (OK|HOLD), hold_reason"
    ),
    "holds": (
        "HOLD records (deliver/hold_list.json, deliver/hold_list.csv, connections.json holds):\n"
        "  id, sheet, category, ref, what, location_px_600dpi / px, reason, candidates"
    ),
    "usage": (
        "Assign your final output to `result` (JSON-serializable) or print() concise lines.\n"
        "Pre-bound modules: json, re, math, collections, itertools, statistics. Strictly read-only."
    ),
}


def _check_allowed_root(run_dir: Path, allowed_root: str | Path | None) -> Path:
    resolved = run_dir.expanduser().resolve()
    if allowed_root:
        root = Path(allowed_root).expanduser().resolve()
        if resolved != root and root not in resolved.parents:
            raise PermissionError(f"Path outside allowed root ({root}): {resolved}")
    return resolved


def validate_code(code: str) -> None:
    """AST static check blocking writes, network, shell, and dunder escapes."""
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as exc:
        raise ValueError(f"Syntax error: {exc}") from exc

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                if top not in ALLOWED_IMPORTS:
                    raise PermissionError(f"Import not allowed in read-only sandbox: {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            top = (node.module or "").split(".", 1)[0]
            if top not in ALLOWED_IMPORTS:
                raise PermissionError(f"Import not allowed in read-only sandbox: {node.module}")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__"):
                raise PermissionError(f"Dunder attribute access blocked: {node.attr}")
        elif isinstance(node, ast.Name):
            if node.id in BLOCKED_CALLS or node.id.startswith("__"):
                raise PermissionError(f"Identifier blocked in sandbox: {node.id}")


def search(
    run_dir: str | None = None,
    topic: str = "",
    allowed_root: str | Path | None = None,
) -> dict[str, Any]:
    """Return compact SDK signatures, matching schema docs, and available artifacts for run_dir."""
    q = (topic or "").strip().lower()
    if q:
        docs = {k: v for k, v in SDK_DOCS.items() if q in k or q in v.lower()}
        if not docs:
            docs = SDK_DOCS
    else:
        docs = SDK_DOCS

    out: dict[str, Any] = {"sdk": docs}
    if run_dir:
        resolved = _check_allowed_root(Path(run_dir), allowed_root)
        target = open_target(resolved)
        out["target_kind"] = target.kind
        out["run_dir"] = str(resolved)
        out["available"] = target.available()
    return out


def _safe_builtins() -> dict[str, Any]:
    allowed = (
        "abs", "all", "any", "bool", "dict", "enumerate", "filter", "float",
        "frozenset", "int", "isinstance", "len", "list", "map", "max", "min",
        "next", "pow", "print", "range", "reversed", "round", "set", "slice",
        "sorted", "str", "sum", "tuple", "zip", "Exception", "KeyError", "ValueError",
    )
    import builtins as _bi
    safe = {name: getattr(_bi, name) for name in allowed}

    def _restricted_import(name: str, globals=None, locals=None, fromlist=(), level=0):
        top = name.split(".", 1)[0]
        if top not in ALLOWED_IMPORTS:
            raise PermissionError(f"Import not allowed: {name}")
        return __import__(name, globals, locals, fromlist, level)

    safe["__import__"] = _restricted_import
    return safe


def _truncate_text(text: str, limit: int) -> tuple[str, bool]:
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= limit:
        return text, False
    cut = raw[:limit].decode("utf-8", errors="ignore")
    return cut + "\n...[truncated]", True


def _run_worker() -> int:
    """Isolated child worker entrypoint: reads JSON payload on stdin, prints JSON result."""
    payload = json.loads(sys.stdin.read())
    run_dir = payload["run_dir"]
    code = payload["code"]
    max_bytes = int(payload.get("max_bytes", DEFAULT_MAX_BYTES))

    try:
        validate_code(code)
        target = open_target(run_dir)
        env: dict[str, Any] = {
            "__builtins__": _safe_builtins(),
            "run": target,
            "job": target,
            "json": json,
            "re": re,
            "math": math,
            "collections": collections,
            "itertools": itertools,
            "statistics": statistics,
            "datetime": datetime,
            "functools": functools,
            "operator": operator,
            "result": None,
        }
        buf = io.StringIO()
        with redirect_stdout(buf):
            exec(compile(code, "<pid_codemode>", "exec"), env, env)

        stdout_text, trunc_out = _truncate_text(buf.getvalue(), max_bytes)
        res_val = env.get("result")
        res_json = json.dumps(res_val, ensure_ascii=False, default=str)
        trunc_res = False
        if len(res_json.encode("utf-8")) > max_bytes:
            res_text, trunc_res = _truncate_text(res_json, max_bytes)
            res_val = res_text
        else:
            res_val = json.loads(res_json)

        out = {
            "ok": True,
            "target_kind": target.kind,
            "result": res_val,
            "stdout": stdout_text,
            "truncated": trunc_out or trunc_res,
            "error": None,
        }
    except Exception as exc:
        out = {
            "ok": False,
            "result": None,
            "stdout": "",
            "truncated": False,
            "error": f"{type(exc).__name__}: {exc}",
        }
    sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    return 0


def execute(
    run_dir: str,
    code: str,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    max_bytes: int = DEFAULT_MAX_BYTES,
    allowed_root: str | Path | None = None,
) -> dict[str, Any]:
    """Execute read-only Python code against RUN_DIR/JOB_DIR in an isolated subprocess."""
    try:
        resolved = _check_allowed_root(Path(run_dir), allowed_root)
        validate_code(code)
    except Exception as exc:
        return {
            "ok": False,
            "result": None,
            "stdout": "",
            "truncated": False,
            "error": f"{type(exc).__name__}: {exc}",
        }

    req = json.dumps({"run_dir": str(resolved), "code": code, "max_bytes": max_bytes})
    try:
        proc = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).resolve()), "--worker"],
            input=req,
            text=True,
            capture_output=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "result": None,
            "stdout": "",
            "truncated": False,
            "error": f"TimeoutError: execution exceeded {timeout_s}s",
        }

    if proc.returncode != 0 or not proc.stdout.strip():
        err = (proc.stderr or proc.stdout or f"worker exited with code {proc.returncode}").strip()
        return {"ok": False, "result": None, "stdout": "", "truncated": False, "error": err}

    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return {"ok": False, "result": None, "stdout": proc.stdout[:1000], "truncated": True, "error": f"Bad worker JSON: {exc}"}


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv == ["--worker"]:
        return _run_worker()

    parser = argparse.ArgumentParser(description="Read-only Code Mode runner for GARNET P&ID runs.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_search = sub.add_parser("search", help="Inspect SDK signatures, schemas, and available artifacts.")
    p_search.add_argument("run_dir", nargs="?", default=None)
    p_search.add_argument("--topic", default="")
    p_search.add_argument("--allowed-root", default=None)

    p_exec = sub.add_parser("exec", help="Execute a read-only Python query snippet against RUN_DIR/JOB_DIR.")
    p_exec.add_argument("run_dir")
    p_exec.add_argument("--code", required=True)
    p_exec.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S)
    p_exec.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    p_exec.add_argument("--allowed-root", default=None)

    args = parser.parse_args(argv)
    if args.cmd == "search":
        print(json.dumps(search(args.run_dir, args.topic, args.allowed_root), indent=2, ensure_ascii=False))
        return 0
    res = execute(args.run_dir, args.code, args.timeout, args.max_bytes, args.allowed_root)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
