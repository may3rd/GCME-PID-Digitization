"""Stand-in for the `claude` CLI in the self-check (selected with HITL_CLAUDE_BIN). Replays a stream-json run, no network.

FAKE_CC_OUT: file to record argv and whether ANTHROPIC_API_KEY was set. FAKE_CC_MODE: ok | slow | turns.
"""
import json, os, sys, time

if "--version" in sys.argv:
    print("9.9.9 (fake Claude Code)")
    sys.exit(0)
json.dump({"argv": sys.argv[1:], "key": os.environ.get("ANTHROPIC_API_KEY"), "cwd": os.getcwd()}, open(os.environ["FAKE_CC_OUT"], "w"))
mode = os.environ.get("FAKE_CC_MODE", "ok")
out = lambda e: (print(json.dumps(e)), sys.stdout.flush())
usage = lambda i, o: {"input_tokens": i, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 0, "output_tokens": o}
msg = lambda mid, content, parent=None, i=10, o=5: out({"type": "assistant", "parent_tool_use_id": parent, "message": {"id": mid, "content": content, "usage": usage(i, o)}})
out({"type": "system", "subtype": "init", "model": "fake"})
if mode == "slow":
    msg("m1", [{"type": "text", "text": "working"}])
    time.sleep(120)
if mode == "turns":
    for n in range(20):
        msg(f"t{n}", [{"type": "text", "text": f"turn {n}"}])
        time.sleep(.05)
msg("m1", [{"type": "thinking", "thinking": ""}])
msg("m1", [{"type": "text", "text": "Starting the digitization."}])            # same API message as above: counted once
msg("m2", [{"type": "tool_use", "id": "tu1", "name": "Task", "input": {"subagent_type": "pid-digitization:symbol-reader", "prompt": "read sheet 01"}}])
msg("s1", [{"type": "tool_use", "id": "tu2", "name": "Bash", "input": {"command": "ls"}}], parent="tu1")
out({"type": "user", "parent_tool_use_id": "tu1", "message": {"content": [{"type": "tool_result", "tool_use_id": "tu2", "content": "pages", "is_error": False}]}})
msg("s2", [{"type": "text", "text": "symbols done"}], parent="tu1")
out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tu1", "content": [{"type": "text", "text": "symbols done"}]}]}})
msg("m3", [{"type": "tool_use", "id": "tu3", "name": "Write", "input": {"file_path": "review/events.jsonl", "content": "x"}}])
out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tu3", "content": "Permission denied", "is_error": True}]}})
msg("m4", [{"type": "text", "text": "Done. Report " + (os.environ.get("ANTHROPIC_API_KEY") or "")}])
out({"type": "result", "subtype": "success", "is_error": False, "num_turns": 4, "result": "Final report " + (os.environ.get("ANTHROPIC_API_KEY") or ""), "total_cost_usd": 0.1234})
