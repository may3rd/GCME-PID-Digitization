"""Tools the model may call. Every path is resolved inside the job folder (or, read-only, the plugin folder).

run_python is the one tool that cannot be confined: Python started in the job folder can still reach the disk and
the network. It is limited to scripts stored in the job, a time limit and a full log; see AGENTS.md (AI runs).
"""
import base64, os, shutil, subprocess, sys

MAX_TEXT = 60_000      # characters returned by read_text / run_python
MAX_IMAGE = 1568       # px on the long side sent to the model


class ToolError(Exception):
    pass


def _spec(name, desc, props, req):
    return {"name": name, "description": desc, "input_schema": {"type": "object", "properties": props, "required": req}}


S, I = {"type": "string"}, {"type": "integer"}
SPECS = [
    _spec("list_dir", "List a folder in the job (or under plugin:/). Returns names; folders end with /.", {"path": S}, []),
    _spec("read_text", "Read a text file (job, or plugin:/). Long files: use offset (characters) to continue.", {"path": S, "offset": I}, ["path"]),
    _spec("write_text", "Create or replace a text file in the job folder. input/ is read-only.", {"path": S, "content": S}, ["path", "content"]),
    _spec("view_image", "Look at an image file in the job (PNG/JPG). Optional box [x0,y0,x1,y1] in image px crops first. "
          f"The result is scaled so its long side is at most {MAX_IMAGE} px; crop to read small text.",
          {"path": S, "box": {"type": "array", "items": I, "minItems": 4, "maxItems": 4}}, ["path"]),
    _spec("run_python", "Run a .py file that is stored in the job folder, with the job folder as working directory. Returns exit code and output.",
          {"path": S, "args": {"type": "array", "items": S}, "timeout_s": I}, ["path"]),
    _spec("copy_template", "Copy a plugin file into the job, e.g. src plugin:/skills/pid-digitization/scripts/merge.py.", {"src": S, "dst": S}, ["src", "dst"]),
    _spec("set_phase", "Tell the person watching which pipeline step is starting (short text).", {"name": S}, ["name"]),
    _spec("delegate", "Lead only: give a task to a sub-agent and get its final report back.",
          {"role": {"type": "string", "enum": ["symbol-reader", "line-reader", "dexpi-engineer", "digitization-checker"]}, "task": S}, ["role", "task"]),
]


class Toolbox:
    def __init__(self, job, plugin, on_phase=None, delegate=None):
        self.job, self.plugin = os.path.realpath(job), os.path.realpath(plugin)
        self.on_phase, self.delegate = on_phase or (lambda n: None), delegate

    def specs(self):
        return [s for s in SPECS if s["name"] != "delegate" or self.delegate]

    def path(self, rel, write=False):
        """Resolve a model-supplied path; refuse anything outside the job (or plugin, read-only)."""
        rel = str(rel or ".").replace("\\", "/")
        if len(rel) >= 3 and rel[0].isalpha() and rel[1:3] == ":/":
            raise ToolError("absolute paths are not allowed")
        base = self.job
        if rel.startswith("plugin:/"):
            if write:
                raise ToolError("plugin:/ is read-only")
            base, rel = self.plugin, rel[8:]
        full = os.path.realpath(os.path.join(base, rel.lstrip("/")))
        if full != base and not full.startswith(base + os.sep):
            raise ToolError("path is outside the job folder")
        if write and (full == base or os.path.relpath(full, base).replace("\\", "/").split("/")[0] in ("input", "review")):
            raise ToolError("input/ and review/ are read-only")
        return full

    def call(self, name, a):
        """Run one tool. Returns a list of content blocks; raises ToolError with a message the model can act on."""
        fn = getattr(self, "t_" + name, None)
        if not fn or (name == "delegate" and not self.delegate):
            raise ToolError(f"unknown tool: {name}")
        try:
            out = fn(**a)
        except TypeError as e:
            raise ToolError(f"bad arguments: {e}")
        except OSError as e:
            raise ToolError(f"{type(e).__name__}: {e.strerror or e}")
        return out if isinstance(out, list) else [{"type": "text", "text": str(out)}]

    def t_list_dir(self, path="."):
        p = self.path(path)
        return "\n".join(sorted(n + ("/" if os.path.isdir(os.path.join(p, n)) else "") for n in os.listdir(p))) or "(empty)"

    def t_read_text(self, path, offset=0):
        s = open(self.path(path), encoding="utf-8", errors="replace").read()
        part = s[offset:offset + MAX_TEXT]
        more = len(s) - offset - len(part)
        return part + (f"\n[... {more} more characters; call again with offset={offset + len(part)}]" if more > 0 else "")

    def t_write_text(self, path, content):
        p = self.path(path, write=True)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(content)
        return f"wrote {len(content)} characters"

    def t_view_image(self, path, box=None):
        p = self.path(path)
        if not p.lower().endswith((".png", ".jpg", ".jpeg")):
            raise ToolError("only PNG and JPG images")
        try:
            import pymupdf
        except ImportError:
            raise ToolError("PyMuPDF is not installed on the server; view_image needs it")
        pix = pymupdf.Pixmap(p)
        x0, y0, x1, y1 = box or (0, 0, pix.width, pix.height)
        x0, y0, x1, y1 = max(0, x0), max(0, y0), min(pix.width, x1), min(pix.height, y1)
        if x1 - x0 < 2 or y1 - y0 < 2:
            raise ToolError(f"box is outside the image ({pix.width}x{pix.height})")
        k = min(1, MAX_IMAGE / max(x1 - x0, y1 - y0))
        if pix.alpha:
            pix = pymupdf.Pixmap(pix, 0)
        out = pix
        if (x0, y0, x1, y1) != (0, 0, pix.width, pix.height):   # crop by copying: a scaled copy with an offset clip crashes PyMuPDF 1.28
            out = pymupdf.Pixmap(pix.colorspace, pymupdf.IRect(x0, y0, x1, y1), 0)
            out.copy(pix, pymupdf.IRect(x0, y0, x1, y1))
        if k < 1:
            out = pymupdf.Pixmap(out, max(1, round((x1 - x0) * k)), max(1, round((y1 - y0) * k)))
        return [{"type": "text", "text": f"{path} box [{x0},{y0},{x1},{y1}] of {pix.width}x{pix.height}, shown at scale {k:.3f}"},
                {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(out.tobytes("png")).decode()}}]

    def t_run_python(self, path, args=None, timeout_s=600):
        p = self.path(path)
        if not p.endswith(".py") or not os.path.isfile(p) or p.startswith(self.plugin + os.sep):
            raise ToolError("run_python needs a .py file stored in the job folder")
        try:
            r = subprocess.run([sys.executable, "-X", "utf8", p, *[str(x) for x in args or []]], cwd=self.job, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=max(1, min(int(timeout_s), 1800)), stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise ToolError(f"timed out after {timeout_s} s")
        out = (r.stdout + ("\n[stderr]\n" + r.stderr if r.stderr.strip() else "")).strip()
        return f"exit code {r.returncode}\n" + (out[-MAX_TEXT:] if out else "(no output)")

    def t_copy_template(self, src, dst):
        if not str(src).startswith("plugin:/"):
            raise ToolError("src must start with plugin:/")
        s, d = self.path(src), self.path(dst, write=True)
        if not os.path.isfile(s):
            raise ToolError("src is not a file")
        os.makedirs(os.path.dirname(d), exist_ok=True)
        shutil.copyfile(s, d)
        return f"copied to {dst}"

    def t_set_phase(self, name):
        self.on_phase(str(name)[:80])
        return "ok"

    def t_delegate(self, role, task):
        return self.delegate(role, task)
