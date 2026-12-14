"""End-to-end self-check for GCME-PID-Digitization (stdlib only). Never touches the real job folders.

  python -X utf8 gcme-pid-digitization/selfcheck.py [job_dir ...]     default: every job folder next to gcme-pid-digitization/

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

SKILL = os.path.join(HERE, "skills", "pid-digitization")
KEY = "sk-selfcheck-SECRET"
TU = lambda i, tool, **inp: {"type": "tool_use", "id": "t%d" % i, "name": tool, "input": inp}
MOCK = [[TU(1, "write_text", path="ai_test/a.txt", content="hello")],
        [TU(2, "read_text", path="../../outside.txt"), TU(3, "set_phase", name="symbols")],
        [TU(4, "write_text", path="input/x.txt", content="no")],
        [{"type": "text", "text": "final report " + KEY}]]


def event_input_unit():
    """Malformed event shapes must not poison the append-only log."""
    job = tempfile.mkdtemp(prefix="hitl-events-")
    try:
        log = events.JobLog(job)
        bad = ([None], [{"type": "comment", "target": "H001", "data": []}],
               [{"type": "geom", "target": "O1", "data": {"bbox": [1, 2, 3]}}], [{"type": "geom", "target": "O1", "data": {"path": [[0, 0]]}}], [{"type": "geom", "target": "O1", "data": {}}],
               [{"type": "geom", "target": "O1", "data": {"path": [[0, 0], [float("nan"), 1]]}}], [{"type": "obj.add", "target": "A1", "data": {"kind": "blob", "sheet": "01"}}],
               [{"type": "obj.add", "target": "A1", "data": {"kind": "valve"}}], [{"type": "geom", "target": "L1", "data": {"path": [[0, 0], [1, 1]], "run": [1]}}],
               [{"type": "edit", "target": "O1", "data": {"col": "kind", "value": "line"}}])
        for evs in bad:
            try:
                log.append(evs, {"user": "u", "name": "U"})
                check(False, "malformed event rejected")
            except ValueError:
                check(log.all() == [], "malformed event rejected without writing to the log")
        log.append([{"type": "geom", "target": "L1", "data": {"path": [[0, 0], [5, 5]], "run": ["a"], "from": "x", "to": "y"}}, {"type": "edit", "target": "O1", "data": {"col": "kind", "value": "instrument"}},
                    {"type": "obj.add", "target": "A1", "data": {"kind": "junction", "sheet": "01", "bbox": [0, 0, 1, 1]}}, {"type": "obj.delete", "target": "O1"}], {"user": "u", "name": "U"})
        check(len(log.all()) == 4, "valid geometry events accepted")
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
        tb = AT.Toolbox(job, SKILL)
        for bad in ("../x", "C:/Windows/win.ini", "skill:/../x", "a/../../x"):   # a leading / is read as job-relative
            try:
                tb.path(bad); check(False, f"path refused: {bad}")
            except AT.ToolError:
                pass
        check(tb.path("skill:/SKILL.md").endswith("SKILL.md"), "tool paths stay inside the job; skill files readable")
        log, phases = [], []
        ctx = AG.Ctx({"provider": "mock", "model": "m", "script": json.loads(json.dumps(MOCK))}, job, SKILL, log=lambda k, **kw: log.append((k, kw)), on_phase=phases.append)
        rep = AG.run_agent(ctx, "go")
        errs = [kw["name"] for k, kw in log if k == "result" and kw["error"]]
        check(rep.startswith("final report") and open(os.path.join(job, "ai_test", "a.txt")).read() == "hello" and phases == ["symbols"], "scripted run: writes a file, reports a phase, finishes")
        check(errs == ["read_text", "write_text"] and not os.path.exists(os.path.join(job, "input", "x.txt")), "path escape and write to input/ come back as tool errors")

        ctx = AG.Ctx({"provider": "mock", "model": "m", "script": json.loads(json.dumps(MOCK))}, job, SKILL, max_turns=2)
        try:
            AG.run_agent(ctx, "go"); check(False, "turn limit stops the run")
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
            ctx = AG.Ctx({"provider": "openrouter", "model": "x/y", "thinking": "off", "key": KEY}, job, SKILL)
            rep = AG.run_agent(ctx, "go")
            b1, b2 = sent[0][2], sent[1][2]
            check(rep == "all done" and ctx.usage == {"in": 16, "out": 5, "turns": 2} and sent[0][1]["Authorization"] == "Bearer " + KEY and sent[0][0].endswith("chat/completions"),
                  "OpenRouter: tool call, answer and usage come through")
            check(b1["messages"][0]["role"] == "system" and b1["tools"][0]["function"]["name"] == "list_dir" and b1["reasoning"] == {"effort": "none"}
                  and b2["messages"][2] == first and b2["messages"][3]["role"] == "tool" and b2["messages"][3]["tool_call_id"] == "c1",
                  "OpenRouter: request has system, tools and reasoning; the assistant turn is replayed unchanged before its tool result")
            m = AP._oai_messages("s", [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c9", "content": [{"type": "text", "text": "tile"}, img]}]}])
            check(m[1] == {"role": "tool", "tool_call_id": "c9", "content": "tile"} and m[2]["role"] == "user" and m[2]["content"][1]["image_url"]["url"] == "data:image/png;base64,AAAA",
                  "OpenRouter: an image from a tool follows its tool message as a user image")
        finally:
            AP._http = real
        # Skill runner command building: API pipeline key goes in env only, CLI harnesses are keyless
        from ai import skill_runner as SR
        src_pdf = os.path.join(job, "input", "p.pdf")
        argv, env_ov, stdin_txt = SR.build_command({"provider": "openrouter", "model": "openai/gpt-6.1-terra", "thinking": "high", "key": KEY}, SKILL, job, src_pdf)
        check("run_pipeline.py" in argv[4] and "--provider" in argv and "openrouter" in argv and env_ov.get("OPENROUTER_API_KEY") == KEY and KEY not in " ".join(argv) and stdin_txt is None,
              "skill_runner: OpenRouter pipeline runs run_pipeline.py with key in env only")
        mc = os.path.join(job, "model_config.json")
        check(not os.path.exists(mc), "skill_runner: no step models, no model_config.json")
        SR.build_command({"provider": "openrouter", "model": "m0", "thinking": "high", "key": KEY, "steps": {"trace": "m1", "bogus": "x", "recover": ""}}, SKILL, job, src_pdf)
        check(json.load(open(mc)) == {"default": "m0", "steps": {"trace": "m1"}}, "skill_runner: per-step models go to model_config.json (unknown steps and empty values dropped)")
        SR.build_command({"provider": "openrouter", "model": "m0", "thinking": "high", "key": KEY, "steps": {}}, SKILL, job, src_pdf)
        check(not os.path.exists(mc), "skill_runner: clearing the step models removes model_config.json")
        argv_cx, env_cx, _ = SR.build_command({"provider": "codex", "model": "", "thinking": "high", "key": ""}, SKILL, job, src_pdf)
        check("codex" in argv_cx and "OPENROUTER_API_KEY" not in env_cx and AP.get_provider("codex")["needs_key"] is False,
              "skill_runner: Codex CLI pipeline runs keyless")
        argv_cl, _, stdin_cl = SR.build_command({"provider": "claude_cli", "model": "opus", "thinking": "high", "key": ""}, SKILL, job, src_pdf)
        argv_ag, _, stdin_ag = SR.build_command({"provider": "antigravity", "model": "", "thinking": "high", "key": ""}, SKILL, job, src_pdf)
        check("-p" in argv_cl and "--model" in argv_cl and "SKILL.md" in stdin_cl and "-p" in argv_ag and "--effort" in argv_ag and "SKILL.md" in stdin_ag,
              "skill_runner: Claude Code and Antigravity CLI harnesses pass SKILL.md prompt")
        H = {i: SR.build_command({"provider": i, "model": "m/x", "thinking": "high", "key": ""}, SKILL, job, src_pdf)[:3:2] for i in ("openclaw", "hermes", "opencode", "omp", "pi")}
        check(all(AP.get_provider(i) and AP.get_provider(i)["needs_key"] is False and any("SKILL.md" in a for a in H[i][0]) and "m/x" in H[i][0] and H[i][1] is None for i in H)
              and "--local" in H["openclaw"][0] and "-z" in H["hermes"][0] and "run" in H["opencode"][0] and "--cwd" in H["omp"][0] and "-p" in H["pi"][0],
              "skill_runner: OpenClaw, Hermes, OpenCode, Omp and Pi harnesses build a keyless command with the SKILL.md prompt")
        _job = job

        class _Ctx:
            job = _job; usage = {}; cancel = threading.Event(); on_phase = lambda s, n: None; log = lambda s, *a, **k: None
        try:
            SR._run_many(_Ctx(), {"provider": "openrouter"}, {"label": "x"}, SKILL, ["/i/a-21-0004.pdf", "/i/b.pdf"], "", "")
            check(False, "skill_runner: several drawings without a sheet number are refused")
        except ValueError:
            check(True, "skill_runner: several drawings without a sheet number are refused")
        check("[key]" in SR._scrub(f"err {KEY}", KEY) and KEY not in SR._scrub(f"err {KEY}", KEY),
              "skill_runner: API key scrubbed from subprocess output")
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
         E(16, "rebase", "job", {"map": {"H001": "H003", "H002": "H001"}, "gone": [], "added": [], "carried": 2, "holds": []}),
         E(17, "obj.add", "A1", {"kind": "valve", "sheet": "01", "bbox": [10, 10, 30, 30]}), E(18, "geom", "A1", {"bbox": [12, 12, 32, 32]}),
         E(19, "geom", "L1", {"path": [[0, 0], [10, 0]], "run": ["a"], "from": "x", "to": "y"}), E(20, "obj.delete", "O2"), E(21, "obj.delete", "L2", {"into": "L1"}),
         E(22, "obj.restore", "L2"), E(23, "geom", "L1", {"reset": True}), E(24, "obj.delete", "A1"), E(25, "obj.add", "A1", {"kind": "valve", "sheet": "01", "bbox": [1, 1, 5, 5]}),
         E(26, "obj.delete", "O3", {"into": "L1"}), E(27, "geom", "O3", {"bbox": [1, 2, 3, 4]})]


def geometry_unit():
    """apply_geometry on a small model: pipe L1 N1 -V1(8")- V2(6")- N2, signal edge V1->T1, off-page entry on V2, scale 2."""
    import copy
    m = {"nodes": [{"id": i, "sheet": "01", "kind": k, "xy_px": [x, 0], "bbox_px": [x - 1, -1, x + 1, 1]} for i, k, x in
                   (("N1", "equipment", 0), ("V1", "valve", 10), ("V2", "valve", 20), ("N2", "equipment", 30), ("T1", "instrument", 40))],
         "edges": [{"id": "L1-E1", "source": "N1", "target": "V1", "line_id": "L1", "size": '8"'}, {"id": "L1-E2", "source": "V1", "target": "V2", "line_id": "L1", "size": '8"'},
                   {"id": "L1-E3", "source": "V2", "target": "N2", "line_id": "L1", "size": '6"'}, {"id": "S1", "kind": "signal", "source": "V1", "target": "T1"}],
         "lines": [{"line_id": "L1", "from": "N1", "to": "N2", "run": ["V1", "V2"], "edge_sizes": [{"size": '8"'}, {"size": '8"'}, {"size": '6"'}]}],
         "off_page_connectors": [{"id": "OP1", "item_id": "V2"}], "isolated_nodes": ["V2", "T1"]}
    st = {"added": {"A1": {"kind": "junction", "sheet": "01", "bbox": [21, 1, 25, 5], "by": "u", "at": "2026-01-01"}, "A2": {"kind": "valve", "sheet": "01", "bbox": [0, 0, 2, 2]}},
          "deleted": {"V2": {}, "A2": {}}, "geom": {"N1": {"bbox": [1, 2, 3, 4]}, "A1": {"bbox": [21, 1, 25, 5]}}}
    base = copy.deepcopy(m)
    r = WB.apply_geometry(m, st, 2)
    ids = {n["id"] for n in m["nodes"]}
    n1, a1 = next(n for n in m["nodes"] if n["id"] == "N1"), next(n for n in m["nodes"] if n["id"] == "A1")
    check(ids == {"N1", "V1", "N2", "T1", "A1"} and r["added"] == 1 and r["deleted"] == 1 and r["moved"] == 1, "apply_geometry: add, move and delete counts (a deleted added object never lands)")
    check(n1["bbox_px"] == [0, 1, 2, 2] and a1["bbox_px"] == [10, 0, 12, 2] and a1["attributes"]["point_px"] == a1["xy_px"] == [11, 1] and a1["source"].startswith("HITL u 2026-01-01"), "apply_geometry: coordinates divided by coord_scale and rounded")
    check([e["id"] for e in m["edges"]] == ["L1-E1", "L1-E2", "S1"] and m["edges"][1]["target"] == "N2" and m["edges"][1]["size"] == "HOLD" and r["holds"][0][0] == "L1-E2" and m["edges"][0] == base["edges"][0] and m["edges"][2] == base["edges"][3],
          "apply_geometry: pipe joined across the deleted valve, untouched edges identical, size change across it gives HOLD")
    check(m["lines"][0]["run"] == ["V1"] and [z["size"] for z in m["lines"][0]["edge_sizes"]] == ['8"', "HOLD"] and not m["off_page_connectors"] and m["isolated_nodes"] == ["T1"],
          "apply_geometry: line run, edge_sizes, off-page and isolated lists follow the deletion")
    m3 = copy.deepcopy(base)
    r3 = WB.apply_geometry(m3, {"deleted": {"V1": {}}}, 1)
    check([e["id"] for e in m3["edges"]] == ["L1-E1", "L1-E3"] and not r3["holds"] and m3["edges"][0]["target"] == "V2", "apply_geometry: deleting a valve removes its signal edge, equal sizes give no HOLD")
    m2 = copy.deepcopy(base)
    WB.apply_geometry(m2, {"deleted": {"N2": {}, "V2": {}}}, 1)
    check(m2["lines"][0]["to"] == "OPEN@30,0" and not m2["off_page_connectors"] and m2["isolated_nodes"] == ["T1"] and all(e.get("source") in {n["id"] for n in m2["nodes"]} and e.get("target") in {n["id"] for n in m2["nodes"]} for e in m2["edges"]),
          "apply_geometry: a deleted line end becomes OPEN@x,y, no reference to a missing object is left")


def line_unit():
    """apply_geometry on lines: L1 N1 -V1(8")- V2(6")- N2 and L2 N2 - N3, scale 2."""
    import copy
    def mk():
        e = lambda i, a, b, sz, ln="L1": {"id": i, "kind": "process", "source": a, "target": b, "a": a, "b": b, "line_id": ln, "line": ln, "size": sz, "status": "OK", "hold_reason": "", "sheet": "01"}
        return {"nodes": [{"id": i, "sheet": "01", "kind": "equipment" if i[0] == "N" else "valve", "xy_px": [0, 0]} for i in ("N1", "V1", "V2", "N2", "N3")],
                "edges": [e("L1-E01", "N1", "V1", "8"), e("L1-E02", "V1", "V2", "8"), e("L1-E03", "V2", "N2", "6"), e("L2-E01", "N2", "N3", "6", "L2")],
                "lines": [{"line_id": "L1", "sheet": "01", "from": "N1", "to": "N2", "run": ["V1", "V2"], "nodes": ["N1", "V1", "V2", "N2"], "path_px": [[0, 0], [30, 0]], "path_native_px": [[0, 0]],
                           "edge_sizes": [{"size": "8"}, {"size": "8"}, {"size": "6"}]},
                          {"line_id": "L2", "sheet": "01", "from": "N2", "to": "N3", "run": [], "nodes": ["N2", "N3"], "edge_sizes": [{"size": "6"}]}],
                "off_page_connectors": [{"id": "OP1", "line_id": "L2"}]}
    base = mk()
    # split L1 at a new junction J between V1 and V2: L1 = N1 V1 J, A1 = J V2 N2 (the edge V2-N2 moves to A1, keeps its id)
    m = mk(); st = {"added": {"J": {"kind": "junction", "sheet": "01", "bbox": [20, 0, 24, 4]}, "A1": {"kind": "line", "sheet": "01", "path": [[40, 0], [60, 0]], "run": ["V2"], "from": "J", "to": "N2"}},
                    "geom": {"L1": {"path": [[0, 0], [40, 0]], "run": ["V1"], "from": "N1", "to": "J"}}}
    r = WB.apply_geometry(m, st, 2)
    E = {e["id"]: e for e in m["edges"]}; L = {l["line_id"]: l for l in m["lines"]}
    check(E["L1-E01"] == base["edges"][0] and E["L1-E03"]["line_id"] == "A1" and E["L1-E03"]["source"] == "V2" and L["L1"]["to"] == "J" and L["A1"]["from"] == "J" and L["L1"]["path_px"] == [[0, 0], [20, 0]] and "path_native_px" not in L["L1"],
          "apply_geometry: split keeps surviving edge ids (the moved edge too), halves the path coordinates, drops path_native_px")
    new = [e for e in m["edges"] if e["id"] not in {x["id"] for x in base["edges"]}]
    check(sorted((e["source"], e["target"], e["line_id"], e["size"]) for e in new) == [("J", "V2", "A1", "8"), ("V1", "J", "L1", "8")] and not r["holds"],
          "apply_geometry: split edges copy the edge they replace (no HOLD when sizes agree)")
    check(all(e["source"] in {n["id"] for n in m["nodes"]} and e["target"] in {n["id"] for n in m["nodes"]} for e in m["edges"]) and len(L["L1"]["edge_sizes"]) == 2, "apply_geometry: split leaves no edge on a missing node, edge_sizes follow")
    # combine A1 back into L1 (L1 = N1 V1 V2 N2), A1 deleted into L1: its edges move across
    st2 = {"added": st["added"], "geom": {"L1": {"path": [[0, 0], [60, 0]], "run": ["V1", "V2"], "from": "N1", "to": "N2"}}, "deleted": {"A1": {"into": "L1"}, "J": {}}}
    m2 = copy.deepcopy(m); WB.apply_geometry(m2, {"added": {}, "geom": st2["geom"], "deleted": {"A1": {"into": "L1"}}}, 2)
    check("A1" not in {l["line_id"] for l in m2["lines"]} and {e["line_id"] for e in m2["edges"] if e["id"].startswith(("L1", "A1"))} == {"L1"} and "L1-E03" in {e["id"] for e in m2["edges"]},
          "apply_geometry: combine re-points the absorbed line's edges, the absorbed line is gone")
    # trim: L1 stops at V1 (to = open end): edges after V1 go, the end is OPEN@
    m3 = mk(); WB.apply_geometry(m3, {"geom": {"L1": {"path": [[0, 0], [10, 0]], "run": ["V1"], "from": "N1", "to": "OPEN@5,0"}}}, 2)
    check([e["id"] for e in m3["edges"] if e["line_id"] == "L1"] == ["L1-E01"] and m3["lines"][0]["to"] == "OPEN@5,0" and m3["lines"][0]["nodes"] == ["N1", "V1"], "apply_geometry: trim removes the edges past the cut, the end is OPEN@x,y")
    # extend over a reducer: a run that skips V2 spans two sizes -> HOLD and a hold row
    m4 = mk(); r4 = WB.apply_geometry(m4, {"geom": {"L1": {"run": ["V1"], "from": "N1", "to": "N2"}}}, 2)
    bad = [e for e in m4["edges"] if e["line_id"] == "L1" and e["size"] == "HOLD"]
    check(len(bad) == 1 and bad[0]["source"] == "V1" and bad[0]["target"] == "N2" and r4["holds"][0][0] == bad[0]["id"] and bad[0]["geom_hold"], "apply_geometry: a new edge across two different sizes is HOLD with a hold row")
    # add line, delete line (off-page entry follows into a combine, goes with a plain delete)
    m5 = mk(); WB.apply_geometry(m5, {"added": {"A9": {"kind": "line", "sheet": "01", "path": [[0, 10], [20, 10]], "run": [], "from": "N1", "to": "N3", "by": "u", "at": "2026-01-01"}}, "deleted": {"L2": {}}}, 2)
    check({l["line_id"] for l in m5["lines"]} == {"L1", "A9"} and [e["id"] for e in m5["edges"] if e["line_id"] == "A9"] == ["A9-E01"] and not m5["off_page_connectors"] and "L2-E01" not in {e["id"] for e in m5["edges"]},
          "apply_geometry: added line gets a record and an edge, a deleted line takes its edges and off-page entry with it")


def size_unit():
    """settle_sizes: a closed 'size A->B' hold confirms that one edge (and its edge_sizes entry), nothing else."""
    m = {"edges": [{"id": "E1", "line_id": "L1", "source": "A", "target": "B", "size": "", "size_status": "HOLD"},
                   {"id": "E2", "line_id": "L1", "source": "B", "target": "C", "size": "", "size_status": "HOLD"}],
         "lines": [{"line_id": "L1", "edge_sizes": [{"size": "", "status": "HOLD"}, {"size": "", "status": "HOLD"}]}]}
    n = WB.settle_sizes(m, [{"category": "line", "ref": "L1", "what": "size B->A"}, {"category": "item", "ref": "L1", "what": "size B->C"}])
    check(n == 1 and [e["size_status"] for e in m["edges"]] == ["OK", "HOLD"] and [z["status"] for z in m["lines"][0]["edge_sizes"]] == ["OK", "HOLD"]
          and m["edges"][0]["size"] == "", "closed size hold sets that edge and its edge_sizes entry OK, size value untouched")


def packed_unit():
    """split_state: packed review state -> one state per source run (hold numbers, id prefixes, refusals)."""
    rows = [{"sheet": "S1", "ref": "S1.a"}, {"sheet": "S1", "ref": "S1.b"}, {"sheet": "S1A", "ref": "S1A.a"}, {"sheet": "S2", "ref": "S2.c"}]
    st = {"reviewer": "R", "holds": {"H002": {"d": "accept"}, "H003": {"d": "defer"}, "H004": {"d": "reject"}, "F1": {"d": "defer"}},
          "edits": {"S1A.v": {"tag": "T-1"}, "A-u-1": {"tag": "NEW"}}, "newHolds": [{"id": "F1", "ref": "S2.c", "sheet": "S2", "reason": "r"}],
          "added": {"A-u-1": {"kind": "valve", "sheet": "S1A", "bbox": [0, 0, 1, 1]}, "A-u-2": {"kind": "line", "sheet": "S1", "from": "S1.x", "to": "OPEN@1,2", "run": ["S1.y"]}},
          "deleted": {"S2.q": {"into": "S2.r"}}, "geom": {"S1.L1": {"run": ["S1.p"], "from": "S1.x", "to": "S1.z"}}}
    sub, bad = WB.split_state(st, rows, ["S1", "S1A", "S2"], {"S1": "01", "S1A": "01", "S2": "01"})
    check(not bad and sub["S1"]["holds"] == {"H002": {"d": "accept"}} and sub["S1A"]["holds"] == {"H001": {"d": "defer"}}
          and sub["S2"]["holds"] == {"H001": {"d": "reject"}, "F1": {"d": "defer"}}, "packed hold H<i> becomes the run's H<n>; flag decisions follow the flag")
    check(sub["S1A"]["edits"] == {"v": {"tag": "T-1"}, "A-u-1": {"tag": "NEW"}} and not sub["S1"]["edits"], "S1 is not S1A: exact sheet prefix, added ids by their sheet")
    check(sub["S1A"]["added"]["A-u-1"]["sheet"] == "01" and sub["S1"]["added"]["A-u-2"]["run"] == ["y"] and sub["S1"]["added"]["A-u-2"]["from"] == "x"
          and sub["S2"]["newHolds"][0]["ref"] == "c" and sub["S2"]["deleted"] == {"q": {"into": "r"}} and sub["S1"]["geom"]["L1"] == {"run": ["p"], "from": "x", "to": "z"},
          "prefixes stripped from refs, runs, ends and into; run sheet id set")
    _, bad = WB.split_state({"geom": {"S1.L1": {"run": ["S2.p"]}}, "edits": {"S2.o": {"tag": "x"}}, "holds": {"H009": {"d": "accept"}}}, rows, ["S1", "S1A", "S2"],
                            {"S1": "01", "S1A": "01", "S2": "01"}, [["S1.o", "S2.o"]])
    check(len(bad) == 3 and "joins sheets" in bad[0] + bad[1] + bad[2] and "linked" in " ".join(bad) and "H009" in " ".join(bad), "cross-sheet runs, linked off-page edits and unknown holds refused")


def _catch(f):
    try:
        f()
    except Exception as e:   # the expected Stop, or anything unexpected: the caller checks which
        return e


def main(src_jobs):
    parity(SYNTH, "synthetic fold parity")
    geometry_unit()
    line_unit()
    packed_unit()
    size_unit()
    node = shutil.which("node")
    if node:
        o = subprocess.run([node, os.path.join(HERE, "web", "js", "lib", "lineops.js"), "--selfcheck"], capture_output=True, text=True)
        check(o.returncode == 0 and "lineops ok" in o.stdout, "lineops (redraw / trim / extend / split / combine) geometry")
    check(set(events.fold(SYNTH)["checked"]) == set(), "edit / geom / obj.delete clear a check, uncheck removes it")
    g = events.fold(SYNTH)
    check(g["added"]["A1"]["bbox"] == [1, 1, 5, 5] and "A1" not in g["deleted"] and "L1" not in g["geom"] and "L2" not in g["deleted"] and g["deleted"]["O3"]["into"] == "L1" and g["geom"]["O3"] == {"bbox": [1, 2, 3, 4]},
          "obj.add / delete / restore / geom fold (re-add clears delete, geom reset, restore)")
    check([m["id"] for m in events.fold(SYNTH)["markups"]] == ["MK1"], "markup.save / markup.delete fold")
    f = events.fold(SYNTH)
    check("H003" in f["holds"] and "H001" not in f["holds"] and "H001" in f["assign"] and "H003" in f["verified"] and f["markups"][0]["hold"] == "H001", "rebase re-maps holds, assign, verified and markup holds")
    check(J.fingerprint("A", "c", "Riser (1909,2163) no label") == J.fingerprint("A", "c", "riser  (1910,2160) No label") != J.fingerprint("A", "c", "riser no label 2"), "fingerprint ignores case, spacing and pixel coordinates")
    hd = lambda i, fp, ref, c="c": {"id": i, "fp": fp, "ref": ref, "category": c}
    check(J.match([hd("H1", "a", "A"), hd("H2", "b", "B"), hd("H3", "b", "B"), hd("H4", "c", "C")], [hd("H1", "b", "B"), hd("H2", "a", "A"), hd("H3", "c2", "C"), hd("H4", "d", "D")])
          == ({"H1": "H2", "H2": "H1", "H4": "H3"}, ["H3"], ["H4"]), "match: exact, duplicate #n, reworded; one gone, one added")
    print("ai engine")
    ai_unit()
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
        dst = os.path.join(root, os.path.basename(j))
        shutil.copytree(j, dst, ignore=shutil.ignore_patterns("review", "__pycache__"))
        if J.packed_runs(dst):   # a packed job writes back into the runs job.json names: copy them too, never touch the real ones
            meta = json.load(open(os.path.join(dst, "job.json"), encoding="utf-8"))
            for i, r in enumerate(meta["runs"]):
                meta["runs"][i] = os.path.join(tmp, "runs", "%s-%s" % (os.path.basename(j), os.path.basename(r)))
                if os.path.isdir(r):
                    shutil.copytree(r, meta["runs"][i], ignore=lambda d, names, r=r: [n for n in names if n in ("review", "__pycache__") or (
                        os.path.samefile(d, r) and n in ("audit", "detect", "extract", "render", "input", "kg", "check", "tiles"))])   # what write-back and pack_hitl.py never read
            json.dump(meta, open(os.path.join(dst, "job.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    json.dump({"host": "127.0.0.1", "port": port, "jobs_roots": [root]}, open(os.path.join(data, "config.json"), "w"))
    json.dump(MOCK, open(os.path.join(tmp, "mock.json"), "w"))
    env = dict(os.environ, HITL_DATA=data, HITL_PASSWORD="selfcheck-pass-1", HITL_AI_MOCK=os.path.join(tmp, "mock.json"))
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
        check(sw["provider"] == "openrouter" and sw["hasKey"] is False and sw["model"] == "openai/gpt-6.1-terra", "switching provider drops the old provider's key")
        sm = Lc("ai/settings", {"stepModels": {"trace": " m1 ", "bogus": "x", "symbols": ""}})[1]
        check(sm["stepModels"] == {"trace": "m1"} and "trace" in sm["steps"], "step models: kept per user, unknown steps and empty values dropped")
        check(Lc("ai/settings", {"provider": "anthropic"})[1]["stepModels"] == {}, "switching provider drops the step models")
        Lc("ai/settings", {"provider": "mock", "model": "mock-1", "key": KEY})
        code, r = Lc(f"job/{n0}/ai/start", {"limits": {"max_turns": 50}})
        check(code == 200 and r.get("id"), "run starts")   # the scripted run ends too fast to test the busy refusal here
        for _ in range(100):
            runs = Lc(f"job/{n0}/ai/runs")[1]
            if runs and runs[0]["status"] != "running":
                break
            time.sleep(.1)
        det = Lc(f"job/{n0}/ai/runs/{runs[0]['id']}")[1]
        check(runs[0]["status"] == "done" and runs[0]["phase"] == "symbols" and runs[0]["usage"]["turns"] == 4 and len(det["log"]) > 5, "run finishes with phase, usage and a log")
        rd = os.path.join(jd, "ai", "runs", runs[0]["id"])
        check(all(KEY not in open(os.path.join(rd, f), encoding="utf-8").read() for f in os.listdir(rd)) and "[key]" in runs[0]["report"], "API key is not in the run record or log, even when the model echoes it")
        check(Lc(f"job/{n0}", None)[1]["busy"] is None, "job is free again after the run")
        shutil.rmtree(os.path.join(jd, "ai")), shutil.rmtree(os.path.join(jd, "ai_test"))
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

            if not j["writable"]:
                print(f"  SKIP write-back: {name} not writable (no model/model.json, or a packed job whose runs are missing)")
            if j["writable"]:
                job = os.path.join(root, name)
                snap = lambda: [md5s(job)] + [md5s(r) for _, r in J.packed_runs(job)]
                before = snap()
                code, r = Lc(f"job/{name}/apply", {})
                check(code == 200, "write-back started")
                res = None
                for _ in range(600):
                    if (A("job/" + name)[1] or {}).get("busy", 0) is None and os.path.exists(os.path.join(job, "review", "writeback.json")):   # a re-pack briefly empties deliver/: 404
                        res = json.load(open(os.path.join(job, "review", "writeback.json"), encoding="utf-8")); break
                    time.sleep(1)
                check(bool(res) and res["ok"], f"write-back ok ({res and res.get('error', '')})")
                dx = [res] if res and res.get("mode") != "packed" else list((res or {}).get("runs", {}).values())
                check(bool(dx) and all(r["dexpi"] == "XSD valid" or r["dexpi"].startswith(WB.NO_DEXPI) for r in dx), "DEXPI XSD valid (or not exported in the original run either)")
                n = len(J.rd(os.path.join(job, "deliver", "hold_list.csv")))
                check(bool(res) and n == res["holds_remaining"] == len(D["holds"]) - 1, f"hold list has {n} rows (one closed)")
                check(snap() != before, "deliverables changed")
                check(Lc(f"job/{name}/rollback", {})[0] == 200, "rollback")
                check(snap() == before, "rollback restores every file byte for byte" + (" (packed job and every run)" if J.packed_runs(job) else ""))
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
    root_dir = os.path.dirname(HERE)
    ws_jobs = [d for d in glob.glob(os.path.join(root_dir, "workspace", "*")) if J.is_job(d)]
    args = sys.argv[1:] or ws_jobs or [d for d in glob.glob(os.path.join(root_dir, "*")) if J.is_job(d)]
    sys.exit(0 if main([os.path.abspath(a) for a in args]) else 1)
