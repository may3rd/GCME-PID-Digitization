"""Code Mode SDK, sandbox, and stdlib MCP server tests. Run: python3 tests/test_pid_codemode.py"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from pid_codemode import execute, search
from pid_query_sdk import PidJob, PidRun, open_target


def _make_fixture_run(base: Path) -> Path:
    run_dir = base / "run_0011"
    for sub in ("symbols", "lines", "model", "audit", "deliver"):
        (run_dir / sub).mkdir(parents=True, exist_ok=True)

    (run_dir / "drawing_metadata.json").write_text(json.dumps({"drawing_no": "SH-20-0011", "rev": "A"}))
    (run_dir / "model/freeze.json").write_text(json.dumps({"job": "0011", "verdict": "PASS WITH HOLDS", "md5": {}}))
    (run_dir / "symbols/items.json").write_text(json.dumps([
        {"id": "s01-I001", "sheet": "01", "category": "valve", "tag": "PSV-2101", "type": "relief_valve", "status": "OK"},
        {"id": "s01-I002", "sheet": "01", "category": "instrument", "tag": "PT-2101", "type": "pressure_transmitter", "status": "HOLD", "hold_reason": "unclear tag"},
    ]))
    (run_dir / "lines/connections.json").write_text(json.dumps({
        "sheet": "01",
        "job": "0011",
        "pipes": [
            {"line_id": "s01-L01", "line_no": '4"-P-2101-A1A', "line_no_status": "OK", "nodes": ["s01-I001", "T01"], "flow": "forward", "flow_status": "DRAWN", "status": "OK"},
            {"line_id": "s01-L02", "line_no": "", "line_no_status": "HOLD", "nodes": ["s01-I001", "s01-I002"], "flow": "HOLD", "flow_status": "HOLD", "status": "HOLD", "hold_reason": "missing line number"},
        ],
        "tees": [{"id": "T01", "px": [100, 200]}],
        "signals": [{"id": "s01-S01", "from": "s01-I002", "to": "s01-I001"}],
        "holds": [{"id": "H001", "px": [100, 200], "reason": "missing line number"}],
    }))
    (run_dir / "audit/reducer_chains.json").write_text(json.dumps({"s01-L02": {"status": "HOLD", "candidates": ['2"', '4"']}}))
    (run_dir / "deliver/hold_list.csv").write_text(
        "sheet,category,ref,what,location_px_600dpi,reason\n"
        "01,pipe,s01-L02,line_no,\"[100,200]\",missing line number\n"
    )
    return run_dir


def _make_fixture_job(base: Path, run_dir: Path) -> Path:
    job_dir = base / "job_multi"
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "job.json").write_text(json.dumps({"sheets": [{"id": "20-0011", "run_dir": str(run_dir)}]}))
    (job_dir / "links.json").write_text(json.dumps({
        "runs": [str(run_dir)],
        "links": [
            {"a_sheet": "20-0011", "b_sheet": "20-0012", "kind": "pipe", "status": "LINKED", "basis": "line number match"},
            {"a_sheet": "20-0011", "b_sheet": "", "kind": "signal", "status": "HOLD", "basis": "2 candidates"},
        ],
    }))
    return job_dir


with tempfile.TemporaryDirectory() as td:
    base = Path(td)
    run_dir = _make_fixture_run(base)
    job_dir = _make_fixture_job(base, run_dir)

    # 1. SDK direct checks (PidRun & PidJob)
    r = open_target(run_dir)
    assert isinstance(r, PidRun)
    assert len(r.items(category="valve", tag_re="PSV")) == 1
    assert len(r.pipes(status="HOLD")) == 1
    assert len(r.holds(category="pipe")) == 1
    assert r.audit("reducer_chains")["s01-L02"]["status"] == "HOLD"
    nb = r.neighbors("s01-I001")
    assert len(nb["pipes"]) == 2 and len(nb["signals"]) == 1

    j = open_target(job_dir)
    assert isinstance(j, PidJob)
    assert len(j.links(status="HOLD")) == 1
    assert j.sheet("20-0011").meta["drawing_metadata"]["drawing_no"] == "SH-20-0011"

    # 2. Code Mode search() & execute()
    s = search(str(run_dir), topic="holds")
    assert s["target_kind"] == "run" and "reducer_chains" in s["available"]["audit"]

    res = execute(
        str(run_dir),
        (
            "psv = {i['id'] for i in run.items(category='valve', tag_re='PSV')}\n"
            "chains = run.audit('reducer_chains')\n"
            "result = [dict(line_id=p['line_id'], chain=chains.get(p['line_id'])) "
            "for p in run.pipes(status='HOLD') if set(p['nodes']) & psv]\n"
        ),
        allowed_root=base,
    )
    assert res["ok"] and len(res["result"]) == 1 and res["result"][0]["line_id"] == "s01-L02", res

    # 3. Sandbox & read-only enforcement
    for bad_code in (
        "import os; result = os.listdir('.')",
        "open('hack.txt', 'w').write('x')",
        "result = ().__class__.__mro__",
        "import subprocess; subprocess.run(['ls'])",
    ):
        blocked = execute(str(run_dir), bad_code, allowed_root=base)
        assert not blocked["ok"] and "PermissionError" in (blocked["error"] or ""), (bad_code, blocked)

    # Path confinement
    outside = execute("/tmp", "result = 1", allowed_root=base)
    assert not outside["ok"] and "PermissionError" in (outside["error"] or ""), outside

    # Timeout & truncation
    timed = execute(str(run_dir), "while True: pass", timeout_s=0.3, allowed_root=base)
    assert not timed["ok"] and "TimeoutError" in (timed["error"] or ""), timed

    trunc = execute(str(run_dir), "print('A' * 2000)", max_bytes=256, allowed_root=base)
    assert trunc["ok"] and trunc["truncated"], trunc

    # 4. End-to-end stdio MCP server (initialize -> tools/list -> pid_search -> pid_execute)
    mcp_reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "pid_search", "arguments": {"run_dir": str(job_dir), "topic": "job"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "pid_execute", "arguments": {"run_dir": str(job_dir), "code": "result = len(job.links(status='LINKED'))"}}},
    ]
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "pid_mcp_server.py"), "--allowed-root", str(base)],
        input="\n".join(json.dumps(m) for m in mcp_reqs) + "\n",
        text=True,
        capture_output=True,
        timeout=10,
        check=True,
    )
    replies = [json.loads(line) for line in proc.stdout.strip().splitlines()]
    assert len(replies) == 4, replies
    assert [t["name"] for t in replies[1]["result"]["tools"]] == ["pid_search", "pid_execute"]
    search_payload = json.loads(replies[2]["result"]["content"][0]["text"])
    assert search_payload["target_kind"] == "job"
    exec_payload = json.loads(replies[3]["result"]["content"][0]["text"])
    assert exec_payload["ok"] and exec_payload["result"] == 1, exec_payload

print("PASS test_pid_codemode")
