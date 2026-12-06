"""AI runs: one background thread per job, recorded under <job>/ai/runs/<id>/ (run.json + log.jsonl).

The API key is held only in the Run object's cfg while the thread lives. It is never written to run.json or the
log; log text is scrubbed of the key in case a tool echoes it.
"""
import datetime, glob, json, os, subprocess, sys, threading

from . import agent, claudecode, prompts

ACTIVE = {}            # job folder -> Run (only while its thread is alive)
_lock = threading.Lock()
DIGITIZE = ("Digitize the P&ID drawing(s) in input/ following the pid-digitization skill end to end: set up job.json, read symbols, "
            "trace lines, merge the model, export and validate DEXPI, run the independent check, fix what it rejects, then build deliver/. "
            "First list the job folder: steps whose outputs already exist and are complete can be skipped.")


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class Run(threading.Thread):
    def __init__(self, job, name, cfg, me, task, kind, plugin, limits, publish):
        super().__init__(daemon=True)
        self.job, self.name_, self.cfg, self.publish = job, name, cfg, publish
        self.id = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        self.dir = os.path.join(job, "ai", "runs", self.id)
        os.makedirs(self.dir)
        self.info = {"id": self.id, "kind": kind, "status": "running", "phase": "", "by": me["user"], "name": me["name"], "started": _now(), "ended": None,
                     "provider": cfg["provider"], "model": cfg["model"], "thinking": cfg.get("thinking"), "limits": limits,
                     "usage": {"in": 0, "out": 0, "turns": 0}, "error": "", "report": "", "task": task, "pid": None}
        self.max_usd = limits.pop("max_usd", None)
        if self.max_usd:
            self.info["limits"] = {**limits, "max_usd": self.max_usd}
        self.ctx = agent.Ctx(cfg, job, plugin, log=self.log, on_phase=self.phase, **limits)
        self.wlock = threading.Lock()
        self.save()

    def save(self):
        tmp = os.path.join(self.dir, "run.json.tmp")
        with self.wlock:
            json.dump(self.info, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            os.replace(tmp, os.path.join(self.dir, "run.json"))

    def scrub(self, v):
        key = self.cfg.get("key")
        s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
        s = s.replace(key, "[key]") if key else s
        return s if len(s) <= 4000 else s[:4000] + f" [... {len(s) - 4000} more]"

    def log(self, kind, **k):
        if kind == "usage":
            self.info["usage"] = dict(k)
            self.publish(self.name_, {"type": "ai.usage", "usage": k})
            return
        line = {"at": _now(), "kind": kind, **{a: (self.scrub(v) if a in ("text", "input") else v) for a, v in k.items()}}
        with self.wlock, open(os.path.join(self.dir, "log.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
        self.publish(self.name_, {"type": "ai.line", "line": line})

    def phase(self, name):
        self.info["phase"] = name
        self.save()
        self.publish(self.name_, {"type": "ai.phase", "phase": name})

    def render(self):
        """Tiles for the review app (and the agents) from the input PDFs, once: one sheet id (01, 02 ...) per PDF page."""
        if glob.glob(os.path.join(self.job, "pages", "tiles", "*.png")):
            return
        try:
            import pymupdf
        except ImportError:
            return self.log("say", agent="server", text="PyMuPDF is not installed: pages were not rendered")
        args = []
        for pdf in sorted(glob.glob(os.path.join(self.job, "input", "*.pdf"))):
            args += [f"{len(args) + i + 1:02d}={pdf}#{i + 1}" for i in range(len(pymupdf.open(pdf)))]
        if not args:
            return
        self.phase("render pages")
        r = subprocess.run([sys.executable, "-X", "utf8", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "render_pages.py"), self.job, *args],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.log("say", agent="server", text=(r.stdout + r.stderr).strip()[-2000:] or "rendered")
        if r.returncode == 0:
            self.info["task"] += ("\n\nThe server already rendered the input PDF pages: 600 dpi tiles in pages/tiles/<sheet>_r<row>c<col>_<x0>_<y0>.png (x0, y0 = tile origin "
                                  "in sheet px), 300 dpi tiles in pages/tiles300/, and pages/<sheet>_150dpi_preview.png. Sheet ids, in input file order then page order: "
                                  + ", ".join(a.split("=")[0] for a in args) + ". Use exactly these sheet ids in every output, and sheet px at 600 dpi for all coordinates.")

    def run(self):
        try:
            self.render()
            if self.cfg["provider"] == "claude_code":   # Claude Code runs the plugin itself; the lead's role text rides along
                lead = prompts._body(os.path.join(self.ctx.plugin, "agents", "digitization-lead.md"))
                self.info["report"] = self.scrub(claudecode.run(self.ctx, self.info["task"], lead, self.info, self.max_usd, on_start=self.started))
            else:
                self.info["report"] = self.scrub(agent.run_agent(self.ctx, "digitization-lead", self.info["task"]))
            self.info["status"] = "done"
        except agent.Stop as e:
            self.info["status"], self.info["error"] = e.reason, e.detail
        except Exception as e:   # provider errors, bugs: the run fails, the server keeps going
            self.info["status"], self.info["error"] = "failed", self.scrub(f"{type(e).__name__}: {e}")
        finally:
            self.cfg.pop("key", None)   # drop the key as soon as the run ends
            self.info["ended"] = _now()
            self.save()
            with _lock:
                ACTIVE.pop(self.job, None)
            self.done()

    done = lambda self: None   # set by the caller: clears the busy flag and tells the browsers

    def started(self, pid):
        self.info["pid"] = pid
        self.save()


def start(job, name, cfg, me, plugin, publish, task=None, kind="digitize", limits=None):
    lim = {"max_turns": 400, "max_tokens": 20_000_000, **{k: int(v) for k, v in (limits or {}).items() if k in ("max_turns", "max_tokens")}}
    if not 1 <= lim["max_turns"] <= 5000 or not 1000 <= lim["max_tokens"] <= 500_000_000:
        raise ValueError("limits out of range")
    if (limits or {}).get("max_usd"):   # Claude Code only: --max-budget-usd
        lim["max_usd"] = float(limits["max_usd"])
        if not 0.5 <= lim["max_usd"] <= 5000:
            raise ValueError("budget out of range")
    with _lock:
        if job in ACTIVE:
            raise RuntimeError("An AI run is already active on this job.")
        r = ACTIVE[job] = Run(job, name, dict(cfg), me, task or DIGITIZE, kind, plugin, lim, publish)
    return r


def cancel(job):
    r = ACTIVE.get(job)
    if r:
        r.ctx.cancel.set()
    return bool(r)


def listing(job):
    """Run records, newest first. A record still marked running without a live thread was cut off by a restart."""
    out, root = [], os.path.join(job, "ai", "runs")
    for rid in sorted(os.listdir(root), reverse=True) if os.path.isdir(root) else []:
        try:
            info = json.load(open(os.path.join(root, rid, "run.json"), encoding="utf-8"))
        except (OSError, ValueError):
            continue
        live = ACTIVE.get(job)
        if info["status"] == "running" and not (live and live.id == rid):
            info["status"] = "interrupted"
            claudecode.kill_stale(info.get("pid"))   # a claude process that outlived a server restart must not keep writing
        out.append(info)
    return out


def detail(job, rid, tail=200):
    info = next((r for r in listing(job) if r["id"] == rid), None)
    if not info:
        raise KeyError(rid)
    p = os.path.join(job, "ai", "runs", rid, "log.jsonl")
    lines = [json.loads(x) for x in open(p, encoding="utf-8").read().splitlines()[-max(1, min(int(tail), 2000)):]] if os.path.exists(p) else []
    return {**info, "log": lines}
