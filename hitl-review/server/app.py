"""HITL-Review server: stdlib only. Serves web/, the JSON API, page images and live updates (SSE).

  python -X utf8 hitl-review/server/app.py [jobs_root] [port]     start (settings in hitl-review/config.json)
  python -X utf8 hitl-review/server/app.py adduser <user> <role> [display name]     add / reset a user
Roles: reviewer < lead (write-back, rollback) < admin (users, job folders).
"""
import getpass, json, math, os, queue, socket, ssl, subprocess, sys, threading, time
from http.cookies import SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
APPDIR = os.path.dirname(HERE)
WEB = os.path.join(APPDIR, "web")
sys.path.insert(0, HERE)
import apply as writeback  # noqa: E402
import auth, events, jobs  # noqa: E402
from ai import claudecode, providers, runs  # noqa: E402

CONFIG = os.path.join(auth.DATA, "config.json")
DEFAULTS = {"host": "127.0.0.1", "port": 8765, "allowed_hosts": [], "tls_cert": "", "tls_key": "", "jobs_roots": [".."], "session_hours": 12, "plugin_dir": "../pid-digitization"}
CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


def load_config(argv):
    cfg = dict(DEFAULTS)
    if os.path.exists(CONFIG):
        cfg.update(json.load(open(CONFIG, encoding="utf-8")))
    else:
        json.dump(DEFAULTS, open(CONFIG, "w", encoding="utf-8"), indent=1)
    if len(argv) > 1:
        cfg["jobs_roots"] = [argv[1]]
    if len(argv) > 2:
        cfg["port"] = int(argv[2])
    jobs.ROOTS[:] = [os.path.abspath(os.path.join(APPDIR, r)) for r in cfg["jobs_roots"]]
    auth.SESSION_HOURS = cfg["session_hours"]
    hosts = set(cfg["allowed_hosts"]) | {"localhost", "127.0.0.1", "::1"}
    if not cfg["allowed_hosts"] and cfg["host"] not in ("127.0.0.1", "localhost"):  # office mode: this PC's names and addresses
        hosts |= {socket.gethostname().lower(), socket.getfqdn().lower()}
        try:
            hosts |= set(socket.gethostbyname_ex(socket.gethostname())[2])
        except OSError:
            pass
    cfg["_hosts"] = {h.lower() for h in hosts}
    return cfg


CFG = DEFAULTS
AI = {}   # session token -> {provider, model, thinking, key}: each user's AI settings, memory only (the key never touches disk)


def ai_cfg(tok):
    for t in [t for t in AI if t not in auth._sessions]:   # signed out or expired: forget the key
        AI.pop(t, None)
    return AI.setdefault(tok, {"provider": "anthropic", "model": "claude-opus-5-5", "thinking": "medium", "key": ""})


def ai_ready(c):
    """Settings usable for a call. The scripted mock provider exists only when HITL_AI_MOCK names a script file (tests)."""
    if c["provider"] == "mock" and os.environ.get("HITL_AI_MOCK"):
        return {**c, "script": json.load(open(os.environ["HITL_AI_MOCK"], encoding="utf-8"))}
    if not any(p["id"] == c["provider"] and p["ready"] for p in providers.PROVIDERS):
        raise HttpError(400, "This provider is not available yet.")
    if c["provider"] == "claude_code":   # the key is optional: without one, the Claude Code login on this PC is used
        if not c["model"]:
            raise HttpError(400, "Pick a model in AI settings first.")
        return dict(c)
    if not c["key"] or not c["model"]:
        raise HttpError(400, "Enter an API key and pick a model in AI settings first.")
    return dict(c)


# ---------- live hub: SSE subscribers, presence, busy jobs ----------
class Hub:
    def __init__(self):
        self.lock = threading.Lock()
        self.subs = {}       # job -> set(Queue)
        self.presence = {}   # job -> {user: {name, target, at}}
        self.busy = {}       # job -> "writeback" | "render"

    def sub(self, job):
        q = queue.Queue(maxsize=1000)
        with self.lock:
            self.subs.setdefault(job, set()).add(q)
        return q

    def unsub(self, job, q):
        with self.lock:
            self.subs.get(job, set()).discard(q)

    def publish(self, job, msg):
        with self.lock:
            for q in list(self.subs.get(job, ())):
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    pass  # a stalled client; it reloads from /events?since= on reconnect

    def present(self, job, me, target):
        with self.lock:
            p = self.presence.setdefault(job, {})
            if target is None:
                p.pop(me["user"], None)
            else:
                p[me["user"]] = {"name": me["name"], "target": target, "at": time.time()}
        self.publish(job, {"type": "presence", "users": self.who(job)})

    def who(self, job):
        now = time.time()
        with self.lock:
            p = self.presence.get(job, {})
            for u in [u for u, v in p.items() if now - v["at"] > 60]:
                p.pop(u)
            return {u: {"name": v["name"], "target": v["target"]} for u, v in p.items()}

    def prune(self):
        while True:
            time.sleep(20)
            for job in list(self.presence):
                before = len(self.presence.get(job, {}))
                if len(self.who(job)) != before:
                    self.publish(job, {"type": "presence", "users": self.who(job)})


HUB = Hub()


class HttpError(Exception):
    def __init__(self, code, msg, extra=None):
        super().__init__(msg)
        self.code, self.extra = code, extra or {}


class H(SimpleHTTPRequestHandler):
    server_version = "HITL-Review"
    protocol_version = "HTTP/1.1"   # keep-alive: one connection (and one TLS handshake) for all modules and tiles
    timeout = 60                    # an idle keep-alive connection gives its thread back
    sys_version = ""

    def __init__(self, *a, **k):
        super().__init__(*a, directory=WEB, **k)

    def log_message(self, *a):
        pass

    # ----- helpers
    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        if not self.path.startswith("/files/"):
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("Cache-Control", "no-store" if self.path.startswith("/api/") else "no-cache")
        super().end_headers()

    def send_json(self, obj, code=200, cookie=None):
        b = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(code)
        if code >= 400:   # errors can come before the request body is read: never reuse that connection
            self.send_header("Connection", "close")
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(b)

    def token(self):
        c = SimpleCookie(self.headers.get("Cookie", ""))
        return c["hitl"].value if "hitl" in c else None

    def me(self):
        return auth.session(self.token())

    def need(self, role="reviewer"):
        me = self.me()
        if not me:
            raise HttpError(401, "Sign in first.")
        if not auth.can(me, role):
            raise HttpError(403, f"This needs the {role} role.")
        return me

    def body(self):
        if "application/json" not in self.headers.get("Content-Type", ""):  # other sites cannot send this without CORS
            raise HttpError(415, "JSON only")
        n = int(self.headers.get("Content-Length", 0))
        if n > 5_000_000:
            raise HttpError(413, "Request too large")
        self.body_read = True
        return json.loads(self.rfile.read(n) or b"{}")

    def cookie(self, tok, age):
        secure = "; Secure" if CFG.get("tls_cert") else ""
        return f"hitl={tok}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}{secure}"

    def host_ok(self):
        host = self.headers.get("Host", "").rsplit(":", 1)[0].strip("[]").lower()
        if host not in CFG["_hosts"]:  # DNS-rebinding guard
            return False
        origin = self.headers.get("Origin")
        if self.command == "POST" and origin and urlsplit(origin).hostname.lower() != host:  # CSRF guard
            return False
        return True

    # ----- static + files
    def translate_path(self, path):
        p = unquote(urlsplit(path).path)
        if not p.startswith("/files/"):
            return super().translate_path(path)
        name, _, rel = p[7:].partition("/")
        try:
            base = os.path.realpath(jobs.job_dir(name))
            full = os.path.realpath(os.path.join(base, rel))
            return full if full.startswith(base + os.sep) and full.lower().endswith((".png", ".html")) else os.path.join(WEB, "__none__")
        except KeyError:
            return os.path.join(WEB, "__none__")

    def do_GET(self):
        if not self.host_ok():
            return self.send_json({"error": "bad host"}, 403)
        if self.path.startswith("/api/"):
            return self.api("GET")
        if self.path.startswith("/files/") and not self.me():  # drawings are confidential: signed-in users only
            return self.send_json({"error": "Sign in first."}, 401)
        super().do_GET()

    def do_POST(self):
        self.body_read = False
        if not self.host_ok():
            return self.send_json({"error": "bad host"}, 403)
        self.api("POST")
        if not self.body_read and int(self.headers.get("Content-Length") or 0):  # unread body would be parsed as the next request
            self.close_connection = True

    # ----- API
    def api(self, method):
        url = urlsplit(self.path)
        parts = [unquote(x) for x in url.path.split("/")[2:]]
        qs = parse_qs(url.query)
        try:
            r = self.route(method, parts, qs)
            if r is not None:
                self.send_json(r)
        except HttpError as e:
            self.send_json({"error": str(e), **e.extra}, e.code)
        except KeyError as e:
            self.send_json({"error": f"Not found: {e}"}, 404)
        except (ValueError, PermissionError, RuntimeError) as e:
            self.send_json({"error": str(e)}, 400 if not isinstance(e, PermissionError) else 429)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:  # show the reviewer what went wrong instead of a dropped connection
            self.send_json({"error": f"{type(e).__name__}: {e}"}, 500)

    def route(self, method, p, qs):
        G, P = method == "GET", method == "POST"
        if G and p == ["me"]:
            return {"user": self.me(), "setup": not auth.users(), "local": self.client_address[0] in ("127.0.0.1", "::1")}
        if P and p == ["setup"]:
            if auth.users():
                raise HttpError(409, "Already set up.")
            if self.client_address[0] not in ("127.0.0.1", "::1"):
                raise HttpError(403, "The first admin can only be created on the server PC itself.")
            b = self.body()
            auth.set_user(b.get("user", ""), b.get("name"), "admin", b.get("password"))
            return self.login(b)
        if P and p == ["login"]:
            return self.login(self.body())
        if P and p == ["logout"]:
            AI.pop(self.token(), None)
            auth.logout(self.token())
            self.send_json({"ok": True}, cookie=self.cookie("", 0))
            return None
        if P and p == ["me", "password"]:
            me, b = self.need(), self.body()
            if not auth.check_password(me["user"], b.get("old")):
                raise HttpError(400, "Current password is wrong.")
            auth.set_user(me["user"], password=b.get("new"))
            return {"ok": True}

        me = self.need()
        if G and p == ["find"]:   # a tag or line number in every job (reviewed values first: an inferred tag is found by its new value)
            q = qs.get("q", [""])[0].strip().lower()[:60]
            if len(q) < 2:
                return []
            out = []
            for n, d in jobs.jobs().items():
                try:
                    D, st = jobs.job_data(d, n), events.log(d).state()[0]
                except Exception:   # an unreadable job must not break the search of the others
                    continue
                sheet = {s["id"]: s["sheet"] for s in D["shapes"]}
                for k, L in D["lists"].items():
                    for r in L["rows"]:
                        rid = r.get("id") or r.get("line_id") or r.get("ref")
                        ed = st.get("edits", {}).get(rid, {})
                        vals = {c: str(ed.get(c, r.get(c)) or "") for c in ("tag", "line_no")}
                        col = next((c for c, v in vals.items() if q in v.lower()), None) or (q in str(rid).lower() and "id")
                        if not col:
                            continue
                        hs = [h for h in D["holds"] if h["ref"] == rid]
                        out.append({"job": n, "dwg": D["job"]["dwg"], "id": rid, "list": k, "value": vals.get(col) or rid, "col": col,
                                    "sheet": sheet.get(rid) or r.get("sheet") or "", "open": sum(1 for h in hs if st.get("holds", {}).get(h["id"], {}).get("d") in (None, "defer"))})
                        if len(out) >= 40:
                            return out
            return out
        if G and p == ["pulse"]:   # jobs page: who is in which job now, decisions per person since `since`, latest activity in every job
            since = qs.get("since", [""])[0][:40]   # the client's local midnight as ISO UTC; compared as text like every `at`
            today, feed, here = {}, [], {}
            for n, d in jobs.jobs().items():
                for e in events.log(d).all():
                    if e.get("by") in (None, "import", "system"):
                        continue
                    if e["type"] == "decide" and e.get("at", "") >= since:
                        t = today.setdefault(e["by"], {"name": e.get("name") or e["by"], "n": 0}); t["n"] += 1
                    if e["type"] in ("decide", "comment", "flag", "verify", "markup.save", "check", "assign"):
                        feed.append({"job": n, "by": e["by"], "name": e.get("name") or e["by"], "type": e["type"], "target": e.get("target"),
                                     "d": (e.get("data") or {}).get("d"), "at": e.get("at")})
                who = HUB.who(n)
                if who:
                    here[n] = who
            feed.sort(key=lambda x: x["at"] or "", reverse=True)
            return {"today": today, "feed": feed[:8], "here": here}
        if G and p == ["jobs"]:
            out = []
            for n, d in jobs.jobs().items():
                L = events.log(d)
                st, _ = L.state()
                out.append(jobs.summary(n, d, st, L.last_at()))
            for n, d in jobs.pending().items():   # made by "New digitization", no results yet
                out.append({"name": n, "path": d, "pending": True, "files": sorted(os.listdir(os.path.join(d, "input")))})
            for j in out:
                r = runs.listing(j["path"])[:1]
                j["ai"] = {k: r[0][k] for k in ("id", "status", "phase", "started")} if r else None
            return out
        if P and p == ["open"]:
            self.need("admin")
            return {"jobs": jobs.open_path(self.body()["path"])}
        if P and p == ["browse"]:  # native folder dialog, shown on the server PC: only for a browser on that PC
            self.need("admin")
            if self.client_address[0] not in ("127.0.0.1", "::1"):
                raise HttpError(403, "Browse works only on the server PC. Drop the folder instead to upload a copy.")
            code = ("import tkinter as tk, tkinter.filedialog as f; r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True); "
                    "print(f.askdirectory(parent=r, title='Select a job folder', mustexist=True) or '')")
            out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8", timeout=900)
            if out.returncode:
                raise RuntimeError("Folder dialog failed: " + (out.stderr.strip().splitlines() or ["no output"])[-1])
            return {"path": os.path.normpath(out.stdout.strip()) if out.stdout.strip() else ""}
        if P and p == ["upload"]:
            self.need("admin")
            return {"id": jobs.upload_begin()}
        if P and len(p) == 3 and p[0] == "upload" and p[2] == "file":
            self.need("admin")
            if self.headers.get("Content-Type", "") != "application/octet-stream":  # not a CORS-simple type: no cross-site posts
                raise HttpError(415, "application/octet-stream only")
            n = int(self.headers.get("Content-Length", 0))
            with open(jobs.upload_path(p[1], qs.get("path", [""])[0]), "wb") as f:
                while n > 0:
                    b = self.rfile.read(min(n, 1 << 20))
                    if not b:
                        raise ValueError("Upload cut short")
                    f.write(b)
                    n -= len(b)
            self.body_read = True
            return {"ok": True}
        if P and len(p) == 3 and p[0] == "upload" and p[2] in ("done", "cancel"):
            self.need("admin")
            return {"jobs": jobs.upload_done(p[1], cancel=p[2] == "cancel")}
        if P and p == ["jobs", "forget"]:
            self.need("admin")
            jobs.forget(self.body()["name"])
            return {"ok": True}
        if G and p == ["admin", "users"]:
            self.need("admin")
            return [auth.public(r) for r in auth.users().values()]
        if P and p == ["admin", "users"]:
            self.need("admin")
            b = self.body()
            if b.get("delete"):
                if b["user"] == me["user"]:
                    raise HttpError(400, "You cannot delete yourself.")
                auth.delete_user(b["user"])
                return {"ok": True}
            return auth.set_user(b["user"], b.get("name"), b.get("role"), b.get("password") or None)

        if p and p[0] == "ai":
            self.need("lead")
            c = ai_cfg(self.token())
            if P and p == ["ai", "settings"]:
                b = self.body()
                if b.get("provider") is not None and (b["provider"] == "mock" and os.environ.get("HITL_AI_MOCK") or any(x["id"] == b["provider"] for x in providers.PROVIDERS)):
                    if b["provider"] != c["provider"]:   # a key belongs to one provider: never carry it over to another
                        c["key"], c["model"] = "", next((x.get("default_model", "") for x in providers.PROVIDERS if x["id"] == b["provider"]), "")
                    c["provider"] = b["provider"]
                if isinstance(b.get("model"), str) and len(b["model"]) <= 100:
                    c["model"] = b["model"].strip()
                if b.get("thinking") in providers.THINKING:
                    c["thinking"] = b["thinking"]
                if isinstance(b.get("key"), str) and len(b["key"]) <= 500:   # "" clears it
                    c["key"] = b["key"].strip()
            if p == ["ai", "settings"]:
                return {"provider": c["provider"], "model": c["model"], "thinking": c["thinking"], "hasKey": bool(c["key"]),
                        "providers": providers.PROVIDERS, "thinkingModes": providers.THINKING, "secure": bool(CFG.get("tls_cert")) or self.client_address[0] in ("127.0.0.1", "::1")}
            if G and p == ["ai", "models"]:
                return providers.models(ai_ready(c))
            if P and p == ["ai", "new"]:
                return {"name": jobs.new_job(self.body().get("name"))}
            if P and len(p) == 4 and p[:2] == ["ai", "new"] and p[3] == "file":
                if self.headers.get("Content-Type", "") != "application/octet-stream":  # not a CORS-simple type: no cross-site posts
                    raise HttpError(415, "application/octet-stream only")
                n = int(self.headers.get("Content-Length", 0))
                if not 0 < n <= 300_000_000:
                    raise HttpError(413, "A drawing must be between 1 byte and 300 MB.")
                with open(jobs.new_file(p[2], qs.get("name", [""])[0]), "wb") as f:
                    while n > 0:
                        blk = self.rfile.read(min(n, 1 << 20))
                        if not blk:
                            raise ValueError("Upload cut short")
                        f.write(blk)
                        n -= len(blk)
                self.body_read = True
                return {"ok": True}
            if P and p == ["ai", "test"] and c["provider"] == "claude_code":   # free check: the CLI answers, no model call
                try:
                    return {"ok": True, "reply": claudecode.version(), "usage": {"in": 0, "out": 0}}
                except (RuntimeError, OSError, subprocess.SubprocessError) as e:
                    raise HttpError(400, str(e))
            if P and p == ["ai", "test"]:
                r = providers.chat(ai_ready(c), "Reply with the single word OK.", [{"role": "user", "content": [{"type": "text", "text": "ping"}]}], [], max_tokens=2000)
                return {"ok": True, "reply": " ".join(x.get("text", "") for x in r["content"] if x.get("type") == "text")[:200], "usage": r["usage"]}
            raise HttpError(404, "Not found")

        if len(p) >= 2 and p[0] == "job":
            name, rest = p[1], p[2:]
            job = jobs.job_dir(name)
            L = events.log(job)
            if (G and not rest) or (P and rest == ["apply"]):
                self.reconcile(name, job, L)   # re-map decisions before anything reads or writes them
            if G and not rest:
                st, seq = L.state()
                wb = os.path.join(job, "review", "writeback.json")
                return {**jobs.job_data(job, name), "events": L.all(), "seq": seq, "me": me,
                        "presence": HUB.who(name), "busy": HUB.busy.get(name),
                        "written": json.load(open(wb, encoding="utf-8")) if os.path.exists(wb) else None}
            if G and rest == ["events"]:
                return L.since(int(qs.get("since", ["0"])[0]))
            if G and rest == ["stream"]:
                return self.stream(name)
            if P and rest == ["events"]:
                if HUB.busy.get(name) in ("writeback", "ai"):
                    raise HttpError(423, "A write-back or AI run is in progress; changes are paused until it finishes.")
                b = self.body()
                evs = b.get("events") or []
                if not isinstance(evs, list) or not evs or len(evs) > 2000:
                    raise HttpError(400, "events must be a non-empty list")
                if any(e.get("type") in ("writeback", "rollback", "gate.approve", "import", "rebase") for e in evs):
                    raise HttpError(400, "system events cannot be posted")
                if any(e.get("type") == "verify" for e in evs):
                    self.need("lead")
                with L.lock:   # re-entrant: the stale-list check and the write are one step
                    if b.get("seen") is not None and int(b["seen"]) < L.last_rebase():
                        raise HttpError(409, "The hold list changed; reload the job.", {"conflicts": [], "rebase": True})
                    stored, conflicts = L.append(evs, me, force=bool(b.get("force")))
                if conflicts:
                    raise HttpError(409, "Someone else changed this first.", {"conflicts": conflicts})
                for e in stored:
                    HUB.publish(name, {"type": "event", "event": e})
                return {"ok": True, "events": stored}
            if P and rest == ["presence"]:
                HUB.present(name, me, self.body().get("target"))
                return {"ok": True}
            if P and rest == ["cursor"]:   # live pointer on the drawing: relayed to the job's stream, never stored
                b = self.body()
                try:
                    x, y = float(b["x"]), float(b["y"])
                except (KeyError, TypeError, ValueError):
                    raise HttpError(400, "x and y are required")
                if not (math.isfinite(x) and math.isfinite(y)):
                    raise HttpError(400, "x and y must be numbers")
                HUB.publish(name, {"type": "cursor", "user": me["user"], "name": me.get("name") or me["user"], "sheet": str(b.get("sheet") or "")[:40],
                                   "x": round(x), "y": round(y), "gone": bool(b.get("gone"))})
                return {"ok": True}
            if G and rest == ["diff"]:
                return jobs.diff(job)
            if G and rest == ["qa"]:
                return jobs.qa(job)
            if P and rest == ["apply"]:
                self.need("lead")
                return self.start_writeback(name, job, L, me)
            if P and rest == ["rollback"]:
                self.need("lead")
                if HUB.busy.get(name):
                    raise HttpError(423, "Wait for the running task to finish.")
                r = writeback.rollback(job)
                for e in L.append([{"type": "rollback", "target": "job", "data": r}], me, force=True)[0]:
                    HUB.publish(name, {"type": "event", "event": e})
                return r
            if rest[:1] == ["ai"]:
                self.need("lead")
                if G and rest == ["ai", "runs"]:
                    return runs.listing(job)
                if G and len(rest) == 3 and rest[1] == "runs":
                    return runs.detail(job, rest[2], qs.get("tail", ["200"])[0])
                if P and rest == ["ai", "cancel"]:
                    return {"cancelling": runs.cancel(job)}
                if P and rest == ["ai", "start"]:
                    return self.start_ai(name, job, me, self.body())
            if G and rest == ["pdfs"]:
                self.need("admin")
                return jobs.pdfs(job)
            if P and rest == ["render"]:
                self.need("admin")
                return self.start_render(name, job, self.body().get("sheets") or {})
        raise HttpError(404, "Not found")

    def login(self, b):
        tok = auth.login(b.get("user"), b.get("password"), self.client_address[0])
        if not tok:
            raise HttpError(401, "Wrong user name or password.")
        self.send_json({"user": auth.session(tok)}, cookie=self.cookie(tok, auth.SESSION_HOURS * 3600))
        return None

    def stream(self, name):
        q = HUB.sub(name)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Connection", "close")   # no length: the stream ends when the connection closes
        self.end_headers()
        try:
            self.wfile.write(b"retry: 3000\n\n")
            self.wfile.write(("data: " + json.dumps({"type": "presence", "users": HUB.who(name)}) + "\n\n").encode())
            self.wfile.flush()
            while True:
                try:
                    data = "data: " + json.dumps(q.get(timeout=15), ensure_ascii=False) + "\n\n"
                except queue.Empty:
                    data = ": ping\n\n"
                self.wfile.write(data.encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            HUB.unsub(name, q)
        self.close_connection = True
        return None

    def reconcile(self, name, job, L):
        """Digitization re-run? Retire a stale baseline and record one rebase event. Atomic per job (L.lock is an RLock)."""
        if HUB.busy.get(name):
            return
        with L.lock:
            moved = jobs.retire_baseline(job)
            data = jobs.reconcile(job, jobs.job_data(job, name)["holds"], L.all(), L.state()[0])
            if data:
                data["baseline"] = moved or ""
                for e in L.append([{"type": "rebase", "target": "job", "data": data}], {"user": "system", "name": "system"}, force=True)[0]:
                    HUB.publish(name, {"type": "event", "event": e})

    def start_writeback(self, name, job, L, me):
        with HUB.lock:
            if HUB.busy.get(name):
                raise HttpError(423, "Another task is already running on this job.")
            HUB.busy[name] = "writeback"
        HUB.publish(name, {"type": "busy", "busy": "writeback", "by": me["name"]})

        def run():
            res = None
            try:
                res = writeback.apply(job, on_step=lambda i, t, s: HUB.publish(name, {"type": "wb.step", "i": i, "title": t, "status": s}),
                                      on_line=lambda i, s: HUB.publish(name, {"type": "wb.line", "i": i, "text": s}))
            except Exception as e:
                res = {"ok": False, "error": f"{type(e).__name__}: {e}", "steps": []}
            finally:
                HUB.busy.pop(name, None)
            summary = {k: res.get(k) for k in ("ok", "mode", "holds_before", "holds_closed", "holds_remaining", "dexpi", "error", "warning")}
            for e in L.append([{"type": "writeback", "target": "job", "data": summary}], me, force=True)[0]:
                HUB.publish(name, {"type": "event", "event": e})
            HUB.publish(name, {"type": "wb.done", "result": res})
            HUB.publish(name, {"type": "busy", "busy": None})

        threading.Thread(target=run, daemon=True).start()
        return {"started": True}

    def start_ai(self, name, job, me, b):
        cfg = ai_ready(ai_cfg(self.token()))
        configured = os.path.abspath(os.path.join(APPDIR, CFG.get("plugin_dir") or "../pid-digitization"))
        plugin = configured
        if not os.path.isdir(os.path.join(plugin, "agents")) and CFG.get("plugin_dir") in (None, "../pid-digitization"):
            sibling = os.path.abspath(os.path.join(APPDIR, "../../pid-digitization"))
            if os.path.isdir(os.path.join(sibling, "agents")):
                plugin = sibling
        if not os.path.isdir(os.path.join(plugin, "agents")):
            raise HttpError(400, f"The pid-digitization plugin was not found at {configured} (plugin_dir in config.json).")
        with HUB.lock:
            if HUB.busy.get(name):
                raise HttpError(423, "Another task is already running on this job.")
            HUB.busy[name] = "ai"
        try:
            r = runs.start(job, name, cfg, me, plugin, HUB.publish, limits=b.get("limits"))
        except Exception:
            HUB.busy.pop(name, None)
            raise

        def done():
            HUB.busy.pop(name, None)
            HUB.publish(name, {"type": "ai.done", "run": {k: r.info[k] for k in ("id", "status", "error", "usage")}})
            HUB.publish(name, {"type": "busy", "busy": None})
        r.done = done
        r.start()
        HUB.publish(name, {"type": "busy", "busy": "ai", "by": me["name"]})
        return {"started": True, "id": r.id}

    def start_render(self, name, job, sheets):
        if not sheets:
            raise HttpError(400, "Pick a PDF for at least one sheet.")
        args = []
        for sid, rel in sheets.items():
            full = os.path.realpath(os.path.join(job, rel))
            if not full.startswith(os.path.realpath(job) + os.sep) or not full.lower().endswith(".pdf") or not os.path.exists(full):
                raise HttpError(400, f"Not a PDF inside the job: {rel}")
            args.append(f"{sid}={full}")
        with HUB.lock:
            if HUB.busy.get(name):
                raise HttpError(423, "Another task is already running on this job.")
            HUB.busy[name] = "render"

        def run():
            try:
                p = subprocess.Popen([sys.executable, "-X", "utf8", os.path.join(HERE, "render_pages.py"), job, *args],
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
                for line in p.stdout:
                    HUB.publish(name, {"type": "render.line", "text": line.rstrip()})
                ok = p.wait() == 0
            except Exception as e:
                ok = False
                HUB.publish(name, {"type": "render.line", "text": str(e)})
            finally:
                HUB.busy.pop(name, None)
            HUB.publish(name, {"type": "render.done", "ok": ok})

        threading.Thread(target=run, daemon=True).start()
        return {"started": True}


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"   # on Windows this option lets a second server share the port, and the old one keeps answering


def main(argv):
    global CFG
    if len(argv) > 1 and argv[1] == "adduser":
        if len(argv) < 4:
            sys.exit("usage: app.py adduser <user> <reviewer|lead|admin> [display name]")
        pw = os.environ.get("HITL_PASSWORD") or getpass.getpass(f"Password for {argv[2]}: ")
        print(auth.set_user(argv[2], " ".join(argv[4:]) or None, argv[3], pw))
        return
    CFG = load_config(argv)
    srv = Server((CFG["host"], CFG["port"]), H)
    scheme = "http"
    if CFG.get("tls_cert"):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(CFG["tls_cert"], CFG.get("tls_key") or None)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        scheme = "https"
    threading.Thread(target=HUB.prune, daemon=True).start()
    where = "localhost" if CFG["host"] in ("127.0.0.1", "localhost") else socket.gethostname()
    print(f"HITL-Review: {scheme}://{where}:{CFG['port']}   jobs roots: {', '.join(jobs.ROOTS)}   jobs: {len(jobs.jobs())}")
    if not auth.users():
        print("No users yet: open the address above on this PC to create the first admin.")
    srv.serve_forever()


if __name__ == "__main__":
    try:
        main(sys.argv)
    except OSError as e:  # usually: already running in another window
        sys.exit(f"Could not start ({e}). If the review server is already running, just open it in the browser.")
