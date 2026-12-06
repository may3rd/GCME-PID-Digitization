"""End-to-end self-check for HITL-Review (stdlib only). Never touches the real job folders.

  python -X utf8 hitl-review/selfcheck.py [job_dir ...]     default: every job folder next to hitl-review/

Copies the jobs to a temp folder, starts the server there with its own users/config, then checks:
sign-in and roles, events and 409 conflicts, SSE, presence, diff/QA, and for writable jobs
write-back (ok, XSD valid, hold count) and a byte-exact rollback. If Node.js is installed it also checks
that the browser fold (web/js/store.js) and the server fold (server/events.py) agree.
"""
import csv, glob, hashlib, http.cookiejar, json, os, shutil, socket, subprocess, sys, tempfile, threading, time, urllib.error, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "server"))
import events  # noqa: E402
import apply as WB  # noqa: E402
import jobs as J  # noqa: E402
from ai import agent as AG, providers as AP, tools as AT  # noqa: E402

PLUGIN = next((p for p in (os.path.join(os.path.dirname(HERE), "pid-digitization"),
                              os.path.abspath(os.path.join(HERE, "../../pid-digitization")))
               if os.path.isdir(os.path.join(p, "agents"))), os.path.join(os.path.dirname(HERE), "pid-digitization"))
KEY = "sk-selfcheck-SECRET"
TU = lambda i, tool, **inp: {"type": "tool_use", "id": "t%d" % i, "name": tool, "input": inp}
MOCK = [[TU(1, "write_text", path="ai_test/a.txt", content="hello")],
        [TU(2, "read_text", path="../../outside.txt"), TU(3, "set_phase", name="symbols")],
        [TU(4, "delegate", role="symbol-reader", task="say hi")],
        [{"type": "text", "text": "sub report"}],                       # the sub-agent's answer
        [TU(5, "write_text", path="input/x.txt", content="no")],
        [{"type": "text", "text": "final report " + KEY}]]


def event_input_unit():
    """Malformed event shapes must not poison the append-only log."""
    job = tempfile.mkdtemp(prefix="hitl-events-")
    try:
        log = events.JobLog(job)
        bad = ([None], [{"type": "comment", "target": "H001", "data": []}])
        for evs in bad:
            try:
                log.append(evs, {"user": "u", "name": "U"})
                check(False, "malformed event rejected")
            except ValueError:
                check(log.all() == [], "malformed event rejected without writing to the log")
    finally:
        shutil.rmtree(job, ignore_errors=True)


def state_unit():
    """Rollback removes generated files and job payload cache sees nested tile updates."""
    job = tempfile.mkdtemp(prefix="hitl-state-")
    try:
        for sub in WB.TREES:
            os.makedirs(os.path.join(job, "review", "baseline", sub), exist_ok=True)
            os.makedirs(os.path.join(job, sub), exist_ok=True)
        base_file = os.path.join(job, "review", "baseline", "deliver", "kept.csv")
        live_file = os.path.join(job, "deliver", "kept.csv")
        extra = os.path.join(job, "deliver", "generated.csv")
        os.makedirs(os.path.dirname(base_file), exist_ok=True)
        open(base_file, "w").write("original")
        open(live_file, "w").write("changed")
        open(extra, "w").write("generated")
        WB.rollback(job)
        check(open(live_file).read() == "original" and not os.path.exists(extra), "rollback restores baseline and removes generated deliverables")

        model = os.path.join(job, "review", "baseline", "deliver", "x_connectivity_model.json")
        open(model, "w").write(json.dumps({"nodes": [], "edges": [], "sheet": "01"}))
        tile = os.path.join(job, "pages", "tiles", "01_r1c1_0_0.png")
        os.makedirs(os.path.dirname(tile), exist_ok=True)
        def png(w):
            import struct
            return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">IIBBBBB", w, 2, 8, 2, 0, 0, 0) + b"0000"
        open(tile, "wb").write(png(10))
        J._cache.pop(job, None)
        first = J.job_data(job, "fixture")["sheets"][0]["w"]
        open(tile, "wb").write(png(25))
        os.utime(tile, (os.path.getmtime(tile) + 2, os.path.getmtime(tile) + 2))
        second = J.job_data(job, "fixture")["sheets"][0]["w"]
        check(first == 10 and second == 25, "job payload cache refreshes after nested tile changes")
    finally:
        shutil.rmtree(job, ignore_errors=True)


def ai_unit():
    """The agent loop and tools on a scratch folder with the scripted provider (no network, no server)."""
    job = tempfile.mkdtemp(prefix="hitl-ai-")
    try:
        tb = AT.Toolbox(job, PLUGIN)
        for bad in ("../x", "C:/Windows/win.ini", "plugin:/../x", "a/../../x"):   # a leading / is read as job-relative
            try:
                tb.path(bad); check(False, f"path refused: {bad}")
            except AT.ToolError:
                pass
        check(tb.path("plugin:/agents/digitization-lead.md").endswith("digitization-lead.md"), "tool paths stay inside the job; plugin files readable")
        log, phases = [], []
        ctx = AG.Ctx({"provider": "mock", "model": "m", "script": json.loads(json.dumps(MOCK))}, job, PLUGIN, log=lambda k, **kw: log.append((k, kw)), on_phase=phases.append)
        rep = AG.run_agent(ctx, "digitization-lead", "go")
        errs = [kw["name"] for k, kw in log if k == "result" and kw["error"]]
        check(rep.startswith("final report") and open(os.path.join(job, "ai_test", "a.txt")).read() == "hello" and phases == ["symbols"], "scripted run: writes a file, reports a phase, finishes")
        check(errs == ["read_text", "write_text"] and not os.path.exists(os.path.join(job, "input", "x.txt")), "path escape and write to input/ come back as tool errors")
        check(any(k == "say" and kw["agent"] == "symbol-reader" for k, kw in log) and ctx.usage["turns"] == 6, "delegate runs a sub-agent on the shared counters")
        ctx = AG.Ctx({"provider": "mock", "model": "m", "script": json.loads(json.dumps(MOCK))}, job, PLUGIN, max_turns=2)
        try:
            AG.run_agent(ctx, "digitization-lead", "go"); check(False, "turn limit stops the run")
        except AG.Stop as e:
            check(e.reason == "limit", "turn limit stops the run")
        # OpenRouter adapter with the HTTP call stubbed: request shape out, tool call in, reasoning replayed untouched
        sent, real = [], AP._http
        img = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}}
        first = {"role": "assistant", "content": None, "reasoning_details": [{"type": "reasoning.text", "text": "t", "signature": "s"}],
                 "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "list_dir", "arguments": "{\"path\": \".\"}"}}]}
        answers = [{"choices": [{"finish_reason": "tool_calls", "message": first}], "usage": {"prompt_tokens": 7, "completion_tokens": 3}},
                   {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "all done"}}], "usage": {"prompt_tokens": 9, "completion_tokens": 2}}]
        AP._http = lambda url, headers, body=None, timeout=600: (sent.append((url, headers, body)), answers.pop(0))[1]
        try:
            ctx = AG.Ctx({"provider": "openrouter", "model": "x/y", "thinking": "off", "key": KEY}, job, PLUGIN)
            rep = AG.run_agent(ctx, "symbol-reader", "go")
            b1, b2 = sent[0][2], sent[1][2]
            check(rep == "all done" and ctx.usage == {"in": 16, "out": 5, "turns": 2} and sent[0][1]["Authorization"] == "Bearer " + KEY and sent[0][0].endswith("chat/completions"),
                  "OpenRouter: tool call, answer and usage come through")
            check(b1["messages"][0]["role"] == "system" and b1["tools"][0]["function"]["name"] == "list_dir" and b1["reasoning"] == {"effort": "none"}
                  and b2["messages"][2] == first and b2["messages"][3]["role"] == "tool" and b2["messages"][3]["tool_call_id"] == "c1",
                  "OpenRouter: request has system, tools and reasoning; the assistant turn is replayed unchanged before its tool result")
            m = AP._or_messages("s", [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c9", "content": [{"type": "text", "text": "tile"}, img]}]}])
            check(m[1] == {"role": "tool", "tool_call_id": "c9", "content": "tile"} and m[2]["role"] == "user" and m[2]["content"][1]["image_url"]["url"] == "data:image/png;base64,AAAA",
                  "OpenRouter: an image from a tool follows its tool message as a user image")
        finally:
            AP._http = real
    finally:
        shutil.rmtree(job, ignore_errors=True)

ok = lambda c, msg: print(("  PASS " if c else "  FAIL ") + msg) or c
fails = []


def check(c, msg):
    if not ok(c, msg):
        fails.append(msg)


def client(base):
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(path, body=None):
        req = urllib.request.Request(base + "/api/" + urllib.parse.quote(path, safe="/?=&"), data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"} if body is not None else {}, method="POST" if body is not None else "GET")
        try:
            r = op.open(req, timeout=900)
            return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"null")
    call.op = op
    return call


def md5s(job):
    return {os.path.relpath(p, job): hashlib.md5(open(p, "rb").read()).hexdigest()
            for sub in ("model", "deliver", "dexpi") for p in glob.glob(os.path.join(job, sub, "**", "*"), recursive=True)
            if os.path.isfile(p) and not p.endswith(".png") and os.sep + "tools" + os.sep not in p and "__pycache__" not in p}


def parity(evs, label):
    """Python fold == browser fold (needs Node)."""
    node = shutil.which("node")
    if not node:
        return
    store = "file:///" + os.path.join(HERE, "web", "js", "store.js").replace(os.sep, "/")
    js_code = f"import {{fold}} from '{store}'; let s=''; process.stdin.on('data',d=>s+=d).on('end',()=>process.stdout.write(JSON.stringify(fold(JSON.parse(s)))));"
    out = subprocess.run([node, "--input-type=module", "-e", js_code], input=json.dumps(evs), capture_output=True, text=True, encoding="utf-8")
    check(out.returncode == 0 and json.loads(out.stdout) == json.loads(json.dumps(events.fold(evs))), label)


E = lambda i, ty, tg, d=None: {"seq": i, "at": "2026-01-01T00:00:%02dZ" % i, "by": "u", "name": "U", "type": ty, "target": tg, "data": d or {}}
SYNTH = [E(1, "decide", "H001", {"d": "accept", "note": ""}), E(2, "comment", "H001", {"text": "x"}), E(3, "assign", "H002", {"to": "u"}),
         E(4, "verify", "H001"), E(5, "edit", "O1", {"col": "tag", "value": "T"}), E(6, "flag", "R1", {"ref": "O1", "reason": "r"}),
         E(7, "package.save", "P1", {"name": "TP", "lines": []}),
         E(8, "check", "O1"), E(9, "check", "O2"), E(10, "edit", "O2", {"col": "tag", "value": "X"}), E(11, "uncheck", "O1"), E(12, "check", "O3"),
         E(13, "markup.save", "MK1", {"kind": "cloud", "sheet": "01", "pts": [[0, 0], [100, 80]], "text": "", "ref": "O1", "hold": "H002"}),
         E(14, "markup.save", "MK2", {"kind": "text", "sheet": "01", "pts": [[5, 5], [5, 5]], "text": "note", "ref": "", "hold": ""}), E(15, "markup.delete", "MK2"),
         E(16, "rebase", "job", {"map": {"H001": "H003", "H002": "H001"}, "gone": [], "added": [], "carried": 2, "holds": []})]


def cc_unit():
    """Claude Code harness with a fake claude: stream mapping, usage, key handling, write guard settings, cancel, limits."""
    from ai import claudecode as CC, runs as AR
    job, out = tempfile.mkdtemp(prefix="hitl-cc-"), tempfile.mktemp(prefix="hitl-cc-out-")
    os.makedirs(os.path.join(job, "review")); open(os.path.join(job, "review", "events.jsonl"), "w").write("{}\n")
    before = hashlib.md5(open(os.path.join(job, "review", "events.jsonl"), "rb").read()).hexdigest()
    os.environ.update(HITL_CLAUDE_BIN=os.path.join(HERE, "fake_claude.py"), FAKE_CC_OUT=out, FAKE_CC_MODE="ok")
    try:
        def go(cfg, mode="ok", **lim):
            os.environ["FAKE_CC_MODE"] = mode
            logs, phases = [], []
            ctx = AG.Ctx(cfg, job, PLUGIN, log=lambda k, **a: logs.append((k, a)), on_phase=phases.append, **lim)
            info = {"usage": {}}
            return ctx, logs, phases, info, (lambda: CC.run(ctx, "digitize", "lead role", info, max_usd=5))
        ctx, logs, phases, info, f = go({"provider": "claude_code", "model": "opus", "thinking": "high", "key": ""})
        report, rec = f(), json.load(open(out))
        kinds = {k for k, _ in logs}
        check(report.startswith("Final report") and kinds >= {"say", "tool", "result", "usage"}, "claude code: report and log kinds mapped")
        check(ctx.usage == {"in": 6 * 110, "out": 6 * 5, "turns": 6} and info["usage"]["usd"] == 0.1234, "claude code: usage counted once per message (cache reads included), cost recorded")
        check("symbol-reader" in phases and any(a.get("agent") == "symbol-reader" for k, a in logs if k == "tool"), "claude code: sub-agent named from the Task call")
        check(any(k == "result" and a.get("error") for k, a in logs), "claude code: denied tool result logged as an error")
        a = rec["argv"]
        check(rec["key"] is None and "--setting-sources" in a and "--bare" not in a and rec["cwd"] == os.path.realpath(job), "claude code: no key -> own login, user settings off, runs in the job folder")
        check("--strict-mcp-config" in a and "--no-session-persistence" in a and a[a.index("--effort") + 1] == "high" and a[a.index("--max-budget-usd") + 1] == "5", "claude code: no MCP, no session files, effort and budget passed")
        deny = json.loads(a[a.index("--settings") + 1])["permissions"]["deny"]
        check(any("/review/**" in d and d.startswith("Edit(//") for d in deny) and any("/input/**" in d for d in deny) and "WebFetch" in deny, "claude code: file tools denied review/ and input/, no web")
        ctx, logs, phases, info, f = go({"provider": "claude_code", "model": "opus", "thinking": "low", "key": KEY})
        r = AR.Run.__new__(AR.Run); r.cfg = {"key": KEY}   # the run's scrubber, as runs.Run applies it to the report and log
        report, rec = r.scrub(f()), json.load(open(out))
        check(rec["key"] == KEY and "--bare" in rec["argv"] and KEY not in report, "claude code: a given key goes in the env only, --bare, scrubbed from the report")
        ctx, logs, phases, info, f = go({"provider": "claude_code", "model": "opus", "key": ""}, "slow")
        res = {}
        th = threading.Thread(target=lambda: res.update(e=_catch(f)), daemon=True); th.start()
        time.sleep(1.5); ctx.cancel.set(); th.join(15)
        check(not th.is_alive() and isinstance(res.get("e"), AG.Stop) and res["e"].reason == "cancelled" and not CC.CHILDREN, "claude code: cancel kills the process")
        ctx, logs, phases, info, f = go({"provider": "claude_code", "model": "opus", "key": ""}, "turns", max_turns=3)
        e = _catch(f)
        check(isinstance(e, AG.Stop) and e.reason == "limit" and not CC.CHILDREN, "claude code: turn limit stops the run")
        check(hashlib.md5(open(os.path.join(job, "review", "events.jsonl"), "rb").read()).hexdigest() == before, "claude code: review/ untouched")
    finally:
        for k in ("HITL_CLAUDE_BIN", "FAKE_CC_OUT", "FAKE_CC_MODE"):
            os.environ.pop(k, None)
        shutil.rmtree(job, ignore_errors=True)


def _catch(f):
    try:
        f()
    except Exception as e:   # the expected Stop, or anything unexpected: the caller checks which
        return e


def main(src_jobs):
    parity(SYNTH, "synthetic fold parity")
    check(set(events.fold(SYNTH)["checked"]) == {"O3"}, "edit clears a check, uncheck removes it")
    check([m["id"] for m in events.fold(SYNTH)["markups"]] == ["MK1"], "markup.save / markup.delete fold")
    f = events.fold(SYNTH)
    check("H003" in f["holds"] and "H001" not in f["holds"] and "H001" in f["assign"] and "H003" in f["verified"] and f["markups"][0]["hold"] == "H001", "rebase re-maps holds, assign, verified and markup holds")
    check(J.fingerprint("A", "c", "Riser (1909,2163) no label") == J.fingerprint("A", "c", "riser  (1910,2160) No label") != J.fingerprint("A", "c", "riser no label 2"), "fingerprint ignores case, spacing and pixel coordinates")
    hd = lambda i, fp, ref, c="c": {"id": i, "fp": fp, "ref": ref, "category": c}
    check(J.match([hd("H1", "a", "A"), hd("H2", "b", "B"), hd("H3", "b", "B"), hd("H4", "c", "C")], [hd("H1", "b", "B"), hd("H2", "a", "A"), hd("H3", "c2", "C"), hd("H4", "d", "D")])
          == ({"H1": "H2", "H2": "H1", "H4": "H3"}, ["H3"], ["H4"]), "match: exact, duplicate #n, reworded; one gone, one added")
    print("ai engine")
    ai_unit()
    print("claude code harness")
    cc_unit()
    print("state handling")
    event_input_unit()
    state_unit()
    if not src_jobs:
        print("No job folders supplied; API and write-back checks skipped")
        return not fails
    tmp = tempfile.mkdtemp(prefix="hitl-selfcheck-")
    root, data = os.path.join(tmp, "jobs"), os.path.join(tmp, "data")
    os.makedirs(root), os.makedirs(data)
    for j in src_jobs:
        shutil.copytree(j, os.path.join(root, os.path.basename(j)), ignore=shutil.ignore_patterns("review", "__pycache__"))
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    json.dump({"host": "127.0.0.1", "port": port, "jobs_roots": [root]}, open(os.path.join(data, "config.json"), "w"))
    json.dump(MOCK, open(os.path.join(tmp, "mock.json"), "w"))
    env = dict(os.environ, HITL_DATA=data, HITL_PASSWORD="selfcheck-pass-1", HITL_AI_MOCK=os.path.join(tmp, "mock.json"),
               HITL_CLAUDE_BIN=os.path.join(HERE, "fake_claude.py"), FAKE_CC_OUT=os.path.join(tmp, "fake_cc.json"))
    py = [sys.executable, "-X", "utf8", os.path.join(HERE, "server", "app.py")]
    for u, r in (("admin", "admin"), ("rev", "reviewer"), ("lead", "lead")):
        subprocess.run(py + ["adduser", u, r, u.title()], env=env, check=True, capture_output=True)
    srv = subprocess.Popen(py, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    base = f"http://localhost:{port}"
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen(base + "/", timeout=1); break
            except OSError:
                time.sleep(.2)
        A, R, Lc = client(base), client(base), client(base)
        print("auth")
        check(A("jobs")[0] == 401, "API refuses requests without a session")
        check(A("login", {"user": "admin", "password": "wrong"})[0] == 401, "wrong password refused")
        for c, u in ((A, "admin"), (R, "rev"), (Lc, "lead")):
            check(c("login", {"user": u, "password": "selfcheck-pass-1"})[0] == 200, f"{u} signs in")
        code, js = A("jobs")
        check(code == 200 and len(js) == len(src_jobs), f"jobs listed ({len(js)})")
        check(R("admin/users")[0] == 403, "reviewer cannot manage users")
        try:
            urllib.request.urlopen(urllib.request.Request(base + "/api/jobs", headers={"Host": "evil.example"}))
            check(False, "foreign Host header refused")
        except urllib.error.HTTPError as e:
            check(e.code == 403, "foreign Host header refused")

        print("ai runs")
        n0, jd = js[0]["name"], os.path.join(root, js[0]["name"])
        check(R("ai/settings")[0] == 403 and R(f"job/{n0}/ai/start", {})[0] == 403, "reviewer cannot use AI settings or start a run")
        check(Lc(f"job/{n0}/ai/start", {})[0] == 400, "no run without a key")
        code, st = Lc("ai/settings", {"provider": "mock", "model": "mock-1", "thinking": "high", "key": KEY})
        check(code == 200 and st["hasKey"] and KEY not in json.dumps(st) and A("ai/settings")[1]["hasKey"] is False, "key is kept per session and never sent back")
        sw = Lc("ai/settings", {"provider": "openrouter"})[1]
        check(sw["provider"] == "openrouter" and sw["hasKey"] is False and sw["model"].startswith("anthropic/"), "switching provider drops the old provider's key")
        Lc("ai/settings", {"provider": "mock", "model": "mock-1", "key": KEY})
        code, r = Lc(f"job/{n0}/ai/start", {"limits": {"max_turns": 50}})
        check(code == 200 and r.get("id"), "run starts")   # the scripted run ends too fast to test the busy refusal here
        for _ in range(100):
            runs = Lc(f"job/{n0}/ai/runs")[1]
            if runs and runs[0]["status"] != "running":
                break
            time.sleep(.1)
        det = Lc(f"job/{n0}/ai/runs/{runs[0]['id']}")[1]
        check(runs[0]["status"] == "done" and runs[0]["phase"] == "symbols" and runs[0]["usage"]["turns"] == 6 and len(det["log"]) > 5, "run finishes with phase, usage and a log")
        rd = os.path.join(jd, "ai", "runs", runs[0]["id"])
        check(all(KEY not in open(os.path.join(rd, f), encoding="utf-8").read() for f in os.listdir(rd)) and "[key]" in runs[0]["report"], "API key is not in the run record or log, even when the model echoes it")
        check(Lc(f"job/{n0}", None)[1]["busy"] is None, "job is free again after the run")
        shutil.rmtree(os.path.join(jd, "ai")), shutil.rmtree(os.path.join(jd, "ai_test"))
        code, st = Lc("ai/settings", {"provider": "claude_code"})
        tv = Lc("ai/test", {})
        check(code == 200 and st["model"] == "opus" and not st["hasKey"] and tv[0] == 200 and "fake" in tv[1]["reply"], "Claude Code: usable without a key, Test asks the CLI for its version only")
        code, r = Lc(f"job/{n0}/ai/start", {"limits": {"max_turns": 50, "max_usd": 3}})
        for _ in range(100):
            runs = Lc(f"job/{n0}/ai/runs")[1]
            if runs and runs[0]["status"] != "running":
                break
            time.sleep(.1)
        check(code == 200 and runs[0]["status"] == "done" and runs[0]["provider"] == "claude_code" and runs[0]["pid"] and runs[0]["usage"]["usd"] == 0.1234
              and runs[0]["limits"]["max_usd"] == 3 and Lc(f"job/{n0}", None)[1]["busy"] is None, "Claude Code run through the API: done, pid, cost and budget recorded, job freed")
        check(Lc(f"job/{n0}/ai/start", {"limits": {"max_usd": 0.01}})[0] == 400, "Claude Code: budget below $0.50 refused")
        shutil.rmtree(os.path.join(jd, "ai"))
        code, nj = Lc("ai/new", {"name": "new: job/x"})
        up = lambda fn, data=b"%PDF-1.4": urllib.request.Request(base + f"/api/ai/new/{urllib.parse.quote(nj['name'])}/file?name=" + urllib.parse.quote(fn), data=data, headers={"Content-Type": "application/octet-stream"})
        try:
            Lc.op.open(up("tool.exe")); bad = False
        except urllib.error.HTTPError as e:
            bad = e.code == 400
        Lc.op.open(up("../../up.pdf"))
        pend = [j for j in Lc("jobs")[1] if j.get("pending")]
        check(code == 200 and R("ai/new", {"name": "x"})[0] == 403 and bad and len(pend) == 1 and pend[0]["files"] == ["up.pdf"]
              and os.path.isfile(os.path.join(root, nj["name"], "input", "up.pdf")) and not os.path.exists(os.path.join(tmp, "up.pdf")),
              "new job from an upload: listed as pending, file kept inside input/, other file types refused")
        shutil.rmtree(os.path.join(root, nj["name"]))

        for j in js:
            name = j["name"]
            print(name)
            code, D = A("job/" + name)
            check(code == 200 and D["holds"] and all(h["xy"] for h in D["holds"]), f"payload loads, {len(D['holds'])} holds all located")
            check(all(any(s["sheet"] == sh["id"] for s in D["shapes"]) for sh in D["sheets"]), f"shapes on every sheet ({len(D['sheets'])})")
            h1, h2 = D["holds"][0]["id"], D["holds"][1]["id"]
            # live stream
            got = []

            def listen():
                try:
                    r = R.op.open(base + f"/api/job/{urllib.parse.quote(name)}/stream", timeout=10)
                    for line in r:
                        if line.startswith(b"data:"):
                            got.append(json.loads(line[5:]))
                            if any(g["type"] == "event" for g in got):
                                return
                except OSError:
                    pass
            th = threading.Thread(target=listen, daemon=True); th.start(); time.sleep(.5)
            code, r1 = A(f"job/{name}/events", {"events": [{"type": "decide", "target": h1, "data": {"d": "accept", "note": "selfcheck"}, "base": 0}]})
            check(code == 200, "decision stored")
            th.join(5)
            check(any(g["type"] == "event" for g in got), "other users receive it live (SSE)")
            code, c = R(f"job/{name}/events", {"events": [{"type": "decide", "target": h1, "data": {"d": "reject", "note": "x"}, "base": 0}]})
            check(code == 409 and c["conflicts"][0]["current"]["by"] == "admin", "stale write gets 409 with the other change")
            check(R(f"job/{name}/events", {"events": [{"type": "verify", "target": h1}]})[0] == 403, "reviewer cannot verify")
            check(Lc(f"job/{name}/events", {"events": [{"type": "verify", "target": h1}]})[0] == 200, "lead verifies")
            R(f"job/{name}/presence", {"target": h2})
            check("rev" in A("job/" + name)[1]["presence"], "presence visible to others")
            # undo = inverse event
            A(f"job/{name}/events", {"events": [{"type": "decide", "target": h2, "data": {"d": "defer", "note": "later"}, "base": 0}]})
            A(f"job/{name}/events", {"events": [{"type": "clear", "target": h2}]})
            st = json.load(open(os.path.join(root, name, "review", "state.json"), encoding="utf-8"))
            check(h1 in st["holds"] and h2 not in st["holds"], "state.json is the fold of the log")
            r0 = next(iter(D["lists"].values()))["rows"][0]; oid = r0.get("id") or r0.get("line_id") or r0.get("ref")
            ev = lambda ty, d=None: A(f"job/{name}/events", {"events": [{"type": ty, "target": oid, "data": d or {}, "base": 0}]})[0]
            check(ev("check") == 200 and ev("edit", {"col": "selfcheck", "value": "1"}) == 200 and ev("edit", {"col": "selfcheck", "reset": True}) == 200, "check, edit, reset posted")
            check(oid not in json.load(open(os.path.join(root, name, "review", "state.json"), encoding="utf-8"))["checked"], "an edit clears the check")
            ev("check")
            check(oid in json.load(open(os.path.join(root, name, "review", "state.json"), encoding="utf-8"))["checked"], "check is stored")
            mk = {"kind": "cloud", "sheet": D["sheets"][0]["id"], "pts": [[0, 0], [100, 80]], "text": "", "ref": oid, "hold": h1}
            mp = lambda d: A(f"job/{name}/events", {"events": [{"type": "markup.save", "target": "MK1", "data": d, "base": 0}]})[0]
            check(mp(mk) == 200, "valid markup stored")
            check(all(mp(d) == 400 for d in ({**mk, "kind": "blob"}, {**mk, "pts": [[0, 0]]}, {**mk, "pts": [[0, 0], [1, "x"]]}, {**mk, "text": "x" * 501}, {**mk, "kind": "text"}, {**mk, "sheet": 5})), "bad markups refused (400)")
            check(A(f"job/{name}/events", {"events": [{"type": "markup.delete", "target": "MK1", "base": 0}]})[0] == 200
                  and json.load(open(os.path.join(root, name, "review", "state.json"), encoding="utf-8"))["markups"] == [], "markup.delete leaves no markups in state.json")
            check(A(f"job/{name}/qa")[0] == 200 and A(f"job/{name}/diff")[0] == 200, "QA and diff respond")

            if j["writable"]:
                job = os.path.join(root, name)
                before = md5s(job)
                code, r = Lc(f"job/{name}/apply", {})
                check(code == 200, "write-back started")
                res = None
                for _ in range(600):
                    if A("job/" + name)[1]["busy"] is None and os.path.exists(os.path.join(job, "review", "writeback.json")):
                        res = json.load(open(os.path.join(job, "review", "writeback.json"), encoding="utf-8")); break
                    time.sleep(1)
                check(bool(res) and res["ok"], f"write-back ok ({res and res.get('error', '')})")
                check(bool(res) and res["dexpi"] == "XSD valid", "DEXPI XSD valid")
                n = len(J.rd(os.path.join(job, "deliver", "hold_list.csv")))
                check(bool(res) and n == res["holds_remaining"] == len(D["holds"]) - 1, f"hold list has {n} rows (one closed)")
                check(md5s(job) != before, "deliverables changed")
                check(Lc(f"job/{name}/rollback", {})[0] == 200, "rollback")
                check(md5s(job) == before, "rollback restores every file byte for byte")
            # digitization re-run: change the hold list (after write-back and rollback, on the temp copy only)
            job = os.path.join(root, name)
            rb = lambda: [e for e in (json.loads(l) for l in open(os.path.join(job, "review", "events.jsonl"), encoding="utf-8") if l.strip()) if e["type"] == "rebase"]
            hp = os.path.join(J.deliver_dir(job), "hold_list.csv")
            rows = J.rd(hp); cols = list(rows[0].keys()); n0 = len(rows)
            new = rows[1:] + rows[:1]; del new[0]
            extra = dict(rows[2]); extra.update({k: v for k, v in (("ref", "SELFCHECK-NEW"), ("id", "SELFCHECK-NEW"), ("category", "selfcheck"), ("reason", "selfcheck new")) if k in cols}); new.append(extra)
            with open(hp, "w", newline="", encoding="utf-8-sig") as fh:
                w = csv.DictWriter(fh, fieldnames=cols); w.writeheader(); w.writerows(new)
            check(not rb(), "no rebase before the list changes")
            code, D2 = A("job/" + name)
            r1 = rb()
            check(code == 200 and len(r1) == 1 and len(r1[0]["data"]["gone"]) == 1 and len(r1[0]["data"]["added"]) == 1 and r1[0]["data"]["carried"] == n0 - 1, "hold list change gives one rebase: 1 gone, 1 added, rest carried")
            nid = next((h["id"] for h in D2["holds"] if h["fp"] == D["holds"][0]["fp"]), None)
            st = json.load(open(os.path.join(job, "review", "state.json"), encoding="utf-8"))
            check(nid is not None and st["holds"].get(nid, {}).get("d") == "accept" and nid in st["verified"], "decision and verification follow the hold to its new id")
            if j["writable"]:
                check(not os.path.isdir(os.path.join(job, "review", "baseline")) and bool(glob.glob(os.path.join(job, "review", "baseline-stale-*"))), "stale baseline retired, not deleted")
            A("job/" + name)
            check(len(rb()) == 1, "second open adds no second rebase")
            code, c = A(f"job/{name}/events", {"events": [{"type": "decide", "target": D2["holds"][0]["id"], "data": {"d": "defer", "note": "x"}, "base": 0}], "seen": 0})
            check(code == 409 and c.get("rebase") is True, "stale client (seen before the rebase) gets 409 with rebase")
            check(A(f"job/{name}/events", {"events": [{"type": "rebase", "target": "job"}]})[0] == 400, "clients cannot post rebase")
            parity(events.log(os.path.join(root, name)).all(), "browser and server fold agree")
    finally:
        srv.terminate()
        try:
            srv.wait(5)
        except subprocess.TimeoutExpired:
            srv.kill()
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n%s: %d failed" % ("FAIL" if fails else "ALL PASS", len(fails)))
    return not fails


if __name__ == "__main__":
    args = sys.argv[1:] or [d for d in glob.glob(os.path.join(os.path.dirname(HERE), "*")) if J.is_job(d)]
    sys.exit(0 if main([os.path.abspath(a) for a in args]) else 1)
