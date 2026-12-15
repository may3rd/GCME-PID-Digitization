#!/usr/bin/env python3
"""Zero-dependency stdlib MCP stdio server for GARNET P&ID Code Mode.

Exposes only 2 tools (~500 tokens total schema):
  - pid_search: discover PidRun/PidJob SDK methods, canonical schemas, and available files
  - pid_execute: run read-only Python queries in an isolated subprocess

Usage:
  python3 scripts/pid_mcp_server.py [--allowed-root /path/to/runs]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from pid_codemode import DEFAULT_MAX_BYTES, DEFAULT_TIMEOUT_S, execute, search  # noqa: E402

SERVER_INFO = {"name": "pid-digitization-codemode", "version": "1.0.0"}
PROTOCOL_VERSION = "2025-03-26"

TOOLS = [
    {
        "name": "pid_search",
        "description": (
            "Inspect the read-only PidRun/PidJob Python SDK signatures, canonical P&ID schemas, "
            "and available artifacts in a RUN_DIR or multi-sheet JOB_DIR. Call before pid_execute."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_dir": {"type": "string", "description": "Optional path to a RUN_DIR or JOB_DIR."},
                "topic": {"type": "string", "description": "Optional filter: run, job, items, pipes, holds, usage."},
            },
        },
    },
    {
        "name": "pid_execute",
        "description": (
            "Run a read-only Python snippet against a GARNET P&ID RUN_DIR or JOB_DIR in an isolated "
            "sandbox with pre-bound `run`/`job` SDK. Assign final output to `result` or print()."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_dir": {"type": "string", "description": "Path to a RUN_DIR or multi-sheet JOB_DIR."},
                "code": {"type": "string", "description": "Read-only Python code using `run` / `job`."},
                "timeout_s": {"type": "number", "description": "Optional timeout in seconds (default 10, max 30)."},
            },
            "required": ["run_dir", "code"],
        },
    },
]


def _reply(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def handle_message(msg: dict[str, Any], allowed_root: str | None = None) -> dict[str, Any] | None:
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        proto = params.get("protocolVersion") or PROTOCOL_VERSION
        return _reply(req_id, {
            "protocolVersion": proto,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        })
    if method == "notifications/initialized":
        return None
    if method == "ping":
        return _reply(req_id, {})
    if method == "tools/list":
        return _reply(req_id, {"tools": TOOLS})
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            if name == "pid_search":
                data = search(
                    run_dir=args.get("run_dir"),
                    topic=args.get("topic", ""),
                    allowed_root=allowed_root,
                )
                return _reply(req_id, {
                    "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                    "isError": False,
                })
            if name == "pid_execute":
                run_dir = args.get("run_dir")
                code = args.get("code")
                if not run_dir or not isinstance(code, str):
                    return _error(req_id, -32602, "pid_execute requires string arguments 'run_dir' and 'code'")
                timeout_s = min(float(args.get("timeout_s", DEFAULT_TIMEOUT_S)), 30.0)
                data = execute(
                    run_dir=run_dir,
                    code=code,
                    timeout_s=timeout_s,
                    max_bytes=DEFAULT_MAX_BYTES,
                    allowed_root=allowed_root,
                )
                return _reply(req_id, {
                    "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                    "isError": not data.get("ok", False),
                })
            return _error(req_id, -32601, f"Unknown tool: {name}")
        except Exception as exc:
            return _reply(req_id, {
                "content": [{"type": "text", "text": json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"})}],
                "isError": True,
            })

    if req_id is None:
        return None
    return _error(req_id, -32601, f"Method not found: {method}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stdlib MCP stdio server for GARNET P&ID Code Mode.")
    parser.add_argument("--allowed-root", default=None, help="Optional root directory to confine all queries.")
    args = parser.parse_args(argv)

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = _error(None, -32700, f"Parse error: {exc}")
        else:
            resp = handle_message(msg, allowed_root=args.allowed_root)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
