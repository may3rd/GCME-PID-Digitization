"""UI check: i18n key parity, every t('key') literal defined, no inline handlers/scripts, JS parses. Exit 0/1."""
import glob, json, os, re, subprocess, sys

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
quiet = "--quiet" in sys.argv
fails = []
en, th = (json.load(open(f"{WEB}/i18n/{l}.json", encoding="utf-8")) for l in ("en", "th"))
if set(en) != set(th):
    fails.append(f"i18n key mismatch: only en {sorted(set(en) - set(th))}, only th {sorted(set(th) - set(en))}")
for p in [x for x in glob.glob(f"{WEB}/js/**/*.js", recursive=True) if not x.endswith("i18n.js")]:
    src = open(p, encoding="utf-8").read()
    for k in re.findall(r"\bt\('([\w.]*\w)'[,)]", src):
        if k not in en:
            fails.append(f"{os.path.relpath(p, WEB)}: t('{k}') undefined")
    if re.search(r"<[a-z][^>]*\son[a-z]+=", src):
        fails.append(f"{os.path.relpath(p, WEB)}: inline on*= handler")
    r = subprocess.run(["node", "--check", "--input-type=module"], input=src, capture_output=True, text=True)
    if r.returncode:
        fails.append(f"{os.path.relpath(p, WEB)}: syntax {r.stderr.strip().splitlines()[-1] if r.stderr.strip() else ''}")
for p in glob.glob(f"{WEB}/css/*.css"):   # a stray brace silently drops every rule after it
    css = re.sub(r"/\*.*?\*/", "", open(p, encoding="utf-8").read(), flags=re.S)
    if css.count("{") != css.count("}"):
        fails.append(f"{os.path.basename(p)}: unbalanced braces ({css.count('{')} vs {css.count('}')})")
if re.search(r"<script(?![^>]*\bsrc=)", open(f"{WEB}/index.html").read()):
    fails.append("index.html: inline <script>")
# ponytail: pre-existing Thai strings with ':' or ';' (found 2026-11-24), allowlisted so only new ones fail; fix the wording, then drop them here
KNOWN = {"rv.resetTo", "undo.done", "undo.redone", "help.steps", "rs.more", "wb.rbDone", "jobs.loadText", "pk.unnumbered", "ad.role.reviewer", "rb.log", "ai.testOk"}
for l, d in (("th", {k: v for k, v in th.items() if k not in KNOWN}),):
    for k, v in d.items():
        if re.search(r"[฀-๿][:;]|[:;]\s*[฀-๿]", v):
            fails.append(f"th.json {k}: Western ':' or ';' inside Thai prose")
for f in fails:
    print("FAIL", f)
if not quiet or fails:
    print("uicheck:", "FAIL" if fails else "ok")
sys.exit(1 if fails else 0)
