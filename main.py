"""Start GCME-PID-Digitization from the repo root: python -X utf8 main.py [jobs_root] [port]
Restarts the server when a .py file under gcme-pid-digitization/ changes. HITL_NO_RELOAD=1 runs it once, without the watcher."""
import os, subprocess, sys, time

ROOT = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(ROOT, "gcme-pid-digitization", "server", "app.py")


def stamp():
    out = {}
    for d, ds, fs in os.walk(os.path.join(ROOT, "gcme-pid-digitization")):
        ds[:] = [x for x in ds if x not in ("__pycache__", "node_modules", ".git", "workspace", "data")]
        for f in fs:
            if f.endswith(".py"):
                p = os.path.join(d, f)
                try: out[p] = os.stat(p).st_mtime_ns
                except OSError: pass
    return out


if __name__ == "__main__":
    if os.environ.get("HITL_NO_RELOAD"):
        import runpy; sys.argv[0] = APP; runpy.run_path(APP, run_name="__main__"); sys.exit()
    # ponytail: mtime polling of .py files only (web/ is served from disk); watchfiles/uvicorn --reload if it needs to scale
    while True:
        seen = stamp(); p = subprocess.Popen([sys.executable, "-X", "utf8", APP, *sys.argv[1:]])
        try:
            while p.poll() is None and stamp() == seen: time.sleep(.7)
            if p.poll() is not None: sys.exit(p.returncode)   # crashed or stopped: do not respawn-loop
            print("[reload] code changed, restarting", flush=True); p.terminate()
            try: p.wait(5)
            except subprocess.TimeoutExpired: p.kill()
        except KeyboardInterrupt:
            p.terminate(); sys.exit(0)
