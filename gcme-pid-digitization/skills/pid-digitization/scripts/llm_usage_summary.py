#!/usr/bin/env python3
"""Total RUN/audit/llm_usage.jsonl by step: calls, tokens, cache hit, cost, time, retries.
  python3 llm_usage_summary.py RUN_DIR [RUN_DIR ...]   (exit 1 if a run has no ledger)
  python3 llm_usage_summary.py --selftest
"""
import collections, json, sys
from pathlib import Path


def summarize(rows):
    """Manual-provider rows carry a prompt key: a re-run re-reads the same answer, so each key counts once."""
    rows = list({(r["step"], r.get("key") or i): r for i, r in enumerate(rows)}.values())
    g = collections.defaultdict(lambda: collections.Counter())
    for r in rows:
        c = g[r["step"]]
        c["calls"] += 1; c["retries"] += r.get("attempts", 1) - 1
        for k in ("in", "cached", "out", "prompt_chars", "img_px"): c[k] += r.get(k) or 0
        c["cost"] += r.get("cost") or 0; c["elapsed_s"] += r.get("elapsed_s") or 0
        c["cost_unknown"] += r.get("cost") is None
    return g


def table(g):
    tot = sum(c["calls"] for c in g.values()) or 1
    out = [f"{'step':36}{'calls':>6}{'%':>5}{'in':>10}{'cache%':>7}{'out':>8}{'cost':>9}{'sec':>7}{'retry':>6}{'Mpx':>7}{'kchar':>7}"]
    for s, c in sorted(g.items(), key=lambda kv: -kv[1]["calls"]):
        out.append(f"{s:36}{c['calls']:>6}{100 * c['calls'] / tot:>5.0f}{c['in']:>10}{100 * c['cached'] / max(c['in'], 1):>7.0f}"
                   f"{c['out']:>8}{c['cost']:>9.4f}{c['elapsed_s']:>7.0f}{c['retries']:>6}{c['img_px'] / 1e6:>7.1f}{c['prompt_chars'] / 1e3:>7.0f}" + ("  cost?" if c["cost_unknown"] else ""))
    return "\n".join(out)


def load(run):
    f = Path(run) / "audit/llm_usage.jsonl"
    return [json.loads(l) for l in f.read_text().splitlines() if l.strip()] if f.is_file() else None


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        g = summarize([{"step": "a.x", "in": 100, "cached": 50, "out": 5, "cost": 0.1, "attempts": 2},
                       {"step": "a.x", "in": 100, "cached": 0, "out": 5, "cost": None}, {"step": "b.y", "in": 1, "cached": 0, "out": 1},
                       {"step": "m.z", "key": "k1", "img_px": 10}, {"step": "m.z", "key": "k1", "img_px": 10}, {"step": "m.z", "key": "k2"}])
        assert g["m.z"]["calls"] == 2 and g["m.z"]["img_px"] == 10
        assert g["a.x"]["calls"] == 2 and g["a.x"]["retries"] == 1 and g["a.x"]["cached"] == 50 and g["a.x"]["cost_unknown"] == 1
        print(table(g)); print("ok"); sys.exit(0)
    bad = 0
    for r in sys.argv[1:]:
        rows = load(r)
        if rows is None:
            print(f"{r}: no audit/llm_usage.jsonl"); bad = 1; continue
        print(f"== {r}\n{table(summarize(rows))}")
    sys.exit(bad)
