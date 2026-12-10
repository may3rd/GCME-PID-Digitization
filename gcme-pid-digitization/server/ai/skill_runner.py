"""Run the vendored pid-digitization skill via direct API/Codex pipeline or CLI agent harnesses (stdlib only)."""
import json, os, re, shutil, subprocess, sys, threading, time
from . import providers

DRAWING_EXTS = (".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff")
API_KEY_ENV = {
    "openrouter": "OPENROUTER_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "ollama_cloud": "OLLAMA_API_KEY",
}

PHASE_HINTS = (
    ("prep.py", "render"),
    ("[Step 2]", "symbols"),
    ("Symbol deduplication:", "symbols"),
    ("[Step 6a]", "topology"),
    ("[Step 6b]", "topology"),
    ("R23 check:", "recovery"),
    ("Pass 3 R23 recovery complete:", "recovery"),
    ("merge_pipes", "merge"),
    ("Step 6d", "labels"),
    ("Step 6e", "flow"),
    ("Step 6f", "qa"),
    ("PIPELINE COMPLETE:", "deliver"),
)


def _scrub(text, key, extra_key=""):
    if not text:
        return text
    if key:
        text = text.replace(key, "[key]")
    if extra_key:
        text = text.replace(extra_key, "[key]")
    return text


def find_drawings(job_dir):
    inp = os.path.join(job_dir, "input")
    if not os.path.isdir(inp):
        return []
    return [os.path.join(inp, fn) for fn in sorted(os.listdir(inp))
            if os.path.isfile(os.path.join(inp, fn)) and os.path.splitext(fn)[1].lower() in DRAWING_EXTS]


def build_harness_prompt(skill_dir, job_dir, drawings):
    files_list = "\n".join(f"- {p}" for p in drawings)
    return (
        f"Run the pid-digitization skill defined at:\n"
        f"  {os.path.join(skill_dir, 'SKILL.md')}\n\n"
        f"Read SKILL.md and follow its workflow and scripts in `{skill_dir}`.\n"
        f"Job directory: `{job_dir}`\n"
        f"Input drawing(s):\n{files_list}\n\n"
        f"Write all deliverables into `{job_dir}` (`pages/`, `symbols/`, `lines/`, `model/`, `dexpi/`, `audit/`, `deliver/`), "
        f"including `deliver/connectivity_model.json`, `deliver/hold_list.csv`, and the register CSVs so GCME-PID-Digitization can open the job. "
        f"Prefer running `{os.path.join(skill_dir, 'scripts', 'run_terra_pipeline.py')}` when applicable. "
        f"If `{os.path.join(job_dir, 'model_config.json')}` exists, run each step it names on that model (SKILL.md, Model selection). "
        f"End with a concise summary of counts, HOLDs, and any issues."
        + (f"\n\nThere are {len(drawings)} drawings: finish each as its own run, then pack them into this job with scripts/multisheet/pack_hitl.py "
           f"(SKILL.md, Multi-sheet jobs). Every drawing must be processed." if len(drawings) > 1 else "")
    )


def write_model_config(cfg, job_dir):
    """Per-step models go to <job>/model_config.json, the run input the skill's model_select.py reads; no steps = no file."""
    f = os.path.join(job_dir, "model_config.json")
    steps = {k: v for k, v in (cfg.get("steps") or {}).items() if k in providers.STEPS and v}
    if steps:
        with open(f, "w", encoding="utf-8") as fh:
            json.dump({"default": (cfg.get("model") or "").strip(), "steps": steps}, fh, indent=1)
    elif os.path.isfile(f):
        os.remove(f)


def build_command(cfg, skill_dir, job_dir, src_file, drawings=None):
    """Return (argv, env_overrides, stdin_text) for the selected pid-digitization backend."""
    write_model_config(cfg, job_dir)
    pid = cfg["provider"]
    meta = providers.get_provider(pid)
    if not meta:
        raise ValueError(f"Unknown provider: {pid}")
    model = (cfg.get("model") or "").strip()
    thinking = cfg.get("thinking") or "medium"
    env = {"PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
    if cfg.get("typesafe_key"):
        env["TYPESAFE_API_KEY"] = cfg["typesafe_key"]

    if meta["mode"] == "pipeline":
        script = os.path.join(skill_dir, "scripts", "run_terra_pipeline.py")
        if not os.path.isfile(script):
            raise FileNotFoundError(f"Skill pipeline script not found: {script}")
        if pid in API_KEY_ENV and cfg.get("key"):
            env[API_KEY_ENV[pid]] = cfg["key"]
        reasoning = "high" if thinking in ("medium", "high") else "default"
        argv = [
            sys.executable, "-u", "-X", "utf8", script,
            src_file, job_dir,
            "--provider", pid,
            "--symbol-reasoning", reasoning,
        ]
        if model:
            argv += ["--model", model]
        return argv, env, None

    if meta["mode"] == "harness":
        cli = meta.get("cli") or pid
        exe = shutil.which(cli) or cli
        prompt = build_harness_prompt(skill_dir, job_dir, drawings or [src_file])
        if pid == "claude_cli":
            argv = [exe, "-p", "--dangerously-skip-permissions", "--add-dir", skill_dir, "--add-dir", job_dir]
            if model:
                argv += ["--model", model]
            return argv, env, prompt
        if pid == "antigravity":
            argv = [exe, "-p", "--dangerously-skip-permissions", "--add-dir", skill_dir, "--add-dir", job_dir]
            if model:
                argv += ["--model", model]
            if thinking in ("low", "medium", "high"):
                argv += ["--effort", thinking]
            return argv, env, prompt
        lvl = thinking if thinking in ("low", "medium", "high") else None
        if pid == "openclaw":   # embedded agent, no gateway; cwd is the job folder
            argv = [exe, "agent", "--local", "--session-id", "hitl-" + os.path.basename(job_dir.rstrip("/\\")) + "-" + str(int(time.time())), "--timeout", "7200", "--message", prompt]
            if model: argv += ["--model", model]
            if lvl: argv += ["--thinking", lvl]
            return argv, env, None
        if pid == "hermes":
            argv = [exe, "--yolo", "--in", job_dir, "-z", prompt]
            if model: argv += ["-m", model]
            if lvl: argv += ["--reasoning", lvl]
            return argv, env, None
        if pid == "opencode":
            argv = [exe, "run", "--auto", "--dir", job_dir]
            if model: argv += ["-m", model]
            if lvl: argv += ["--variant", lvl]
            return argv + ["--", prompt], env, None
        if pid == "omp":
            argv = [exe, "-p", "--auto-approve", "--cwd", job_dir, "--add-dir", skill_dir]
            if model: argv += ["--model", model]
            if lvl: argv += ["--thinking", lvl]
            return argv + [prompt], env, None
        if pid == "pi":   # no cwd or approval flags: it runs in the job folder (Popen cwd) and has no approval prompts
            argv = [exe, "-p"]
            if model: argv += ["--model", model]
            if lvl: argv += ["--thinking", lvl]
            return argv + [prompt], env, None
        raise ValueError(f"Unsupported CLI harness: {pid}")

    raise ValueError(f"Unsupported provider mode: {meta['mode']}")


def _detect_phase(line):
    for marker, phase in PHASE_HINTS:
        if marker in line:
            return phase
    return None


USAGE_RE = re.compile(r"^\[USAGE\]\s+in=(\d+)\s+out=(\d+)")


def _stream_process(proc, ctx, key, extra_key=""):
    tail = []

    def reader():
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = _scrub(raw.rstrip("\r\n"), key, extra_key)
            if not line:
                continue
            um = USAGE_RE.match(line)
            if um:
                ctx.usage["turns"] = ctx.usage.get("turns", 0) + 1
                ctx.usage["in"] = ctx.usage.get("in", 0) + int(um.group(1))
                ctx.usage["out"] = ctx.usage.get("out", 0) + int(um.group(2))
                ctx.log("usage", **ctx.usage)
                continue
            ph = _detect_phase(line)
            if ph:
                ctx.on_phase(ph)
            ctx.log("say", agent=ctx.cfg.get("provider", "skill"), text=line[:2000])
            tail.append(line)
            if len(tail) > 40:
                tail.pop(0)

    th = threading.Thread(target=reader, daemon=True)
    th.start()
    while proc.poll() is None:
        if ctx.cancel.is_set():
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            th.join(timeout=2)
            return -1, tail, True
        time.sleep(0.2)
    th.join(timeout=5)
    return proc.returncode, tail, False


def _collect_metrics(job_dir, ctx):
    mp = os.path.join(job_dir, "metrics.json")
    if not os.path.isfile(mp):
        return []
    try:
        rows = json.load(open(mp, encoding="utf-8"))
    except Exception:
        return []
    calls = sum(int(r.get("calls") or 0) for r in rows if isinstance(r, dict))
    ctx.usage["turns"] = max(ctx.usage.get("turns", 0), calls or len(rows))
    ctx.log("usage", **ctx.usage)
    return rows


SHEET_NO = re.compile(r"\d\d-\d{4}[A-Z]?")


def _run_many(ctx, cfg, meta, skill_dir, drawings, key, ts_key):
    """Several drawings through the one-sheet pipeline: each in <job>/runs/<name>, then packed into this job (multisheet/pack_hitl.py)."""
    nos = {d: (SHEET_NO.findall(os.path.splitext(os.path.basename(d))[0]) or [None])[-1] for d in drawings}
    bad = [os.path.basename(d) for d, n in nos.items() if not n]
    if bad or len(set(nos.values())) < len(nos):
        raise ValueError("Several drawings need a distinct sheet number like 21-0004 in each file name: " + ", ".join(bad or [os.path.basename(d) for d in drawings]))
    runs, rows = [], []
    for i, src in enumerate(drawings, 1):
        run = os.path.join(ctx.job, "runs", nos[src])
        os.makedirs(run, exist_ok=True)
        ctx.log("say", agent="server", text=f"Drawing {i}/{len(drawings)}: {os.path.basename(src)} (sheet {nos[src]})")
        argv, env_over, _ = build_command(cfg, skill_dir, run, src)
        argv += ["--drawing-no", nos[src]]
        proc = subprocess.Popen(argv, cwd=run, env={**os.environ, **env_over}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace")
        rc, tail, cancelled = _stream_process(proc, ctx, key, ts_key)
        if cancelled:
            return "cancelled", "Cancelled by reviewer."
        rows += _collect_metrics(run, ctx)
        if rc != 0:
            raise RuntimeError(f"{meta['label']} exited with code {rc} on {os.path.basename(src)}: {_scrub(tail[-1] if tail else '', key, ts_key)}")
        if not os.path.isfile(os.path.join(run, "deliver", "connectivity_model.json")):
            raise RuntimeError(f"{os.path.basename(src)} finished without deliver/connectivity_model.json.")
        runs.append(run)
    ctx.on_phase("deliver")
    pack = os.path.join(skill_dir, "scripts", "multisheet", "pack_hitl.py")
    r = subprocess.run([sys.executable, "-X", "utf8", pack, ctx.job, *runs], capture_output=True, text=True, encoding="utf-8", errors="replace")
    ctx.log("say", agent="server", text=(r.stdout + r.stderr).strip()[-2000:])
    if r.returncode != 0:
        raise RuntimeError("Packing the sheets into one job failed: " + (r.stderr.strip().splitlines() or ["see log"])[-1])
    ctx.on_phase("done")
    return "done", _scrub(f"Completed pid-digitization on {len(drawings)} drawings ({', '.join(nos.values())}) and packed them into one job."
                          + (f" Steps: {len(rows)}." if rows else ""), key, ts_key)


def run_skill(ctx, cfg, skill_dir):
    """Execute the pid-digitization skill for a job and stream live progress to GCME-PID-Digitization."""
    drawings = find_drawings(ctx.job)
    if not drawings:
        raise ValueError("No drawing files found in input/ (upload a PDF, PNG, JPG, or TIFF first).")

    pid = cfg["provider"]
    meta = providers.get_provider(pid)
    if not meta:
        raise ValueError(f"Unknown provider: {pid}")
    if meta.get("cli") and not shutil.which(meta["cli"]):
        raise RuntimeError(f"CLI tool '{meta['cli']}' was not found on PATH.")

    ctx.on_phase("render")
    key = cfg.get("key") or ""
    ts_key = cfg.get("typesafe_key") or ""
    src = drawings[0]
    if len(drawings) > 1 and meta["mode"] == "pipeline":
        return _run_many(ctx, cfg, meta, skill_dir, drawings, key, ts_key)

    argv, env_over, stdin_text = build_command(cfg, skill_dir, ctx.job, src, drawings=drawings)
    safe_cmd = " ".join(argv)
    ctx.log("say", agent="server", text=f"Starting pid-digitization via {meta['label']}: {safe_cmd}")

    env = dict(os.environ)
    env.update(env_over)
    proc = subprocess.Popen(
        argv,
        cwd=ctx.job,
        env=env,
        stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if stdin_text is not None and proc.stdin is not None:
        try:
            proc.stdin.write(stdin_text)
            proc.stdin.close()
        except OSError:
            pass

    rc, tail, cancelled = _stream_process(proc, ctx, key, ts_key)
    if cancelled:
        return "cancelled", "Cancelled by reviewer."

    metrics = _collect_metrics(ctx.job, ctx)
    if rc != 0:
        err = _scrub(tail[-1] if tail else f"exit code {rc}", key, ts_key)
        raise RuntimeError(f"{meta['label']} exited with code {rc}: {err}")

    cm = os.path.join(ctx.job, "deliver", "connectivity_model.json")
    if not os.path.isfile(cm):
        raise RuntimeError("Digitization finished without producing deliver/connectivity_model.json.")

    ctx.on_phase("done")
    summary_bits = [f"Completed pid-digitization with {meta['label']} on {os.path.basename(src)}."]
    if metrics:
        total_s = round(sum(float(r.get("elapsed_s") or 0.0) for r in metrics if isinstance(r, dict)), 1)
        total_cost = round(sum(float(r.get("cost") or 0.0) for r in metrics if isinstance(r, dict)), 4)
        summary_bits.append(f"Steps: {len(metrics)}, elapsed: {total_s}s" + (f", cost: ${total_cost}" if total_cost > 0 else "") + ".")
    return "done", _scrub(" ".join(summary_bits), key)
