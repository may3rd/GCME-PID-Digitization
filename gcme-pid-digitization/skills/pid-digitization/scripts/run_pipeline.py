#!/usr/bin/env python3
"""End-to-end P&ID digitization pipeline (crop gate, symbols, trace, tile check, R23, hold re-read) with 2-pass topology, raster ink-snapping, off-page clipping, auto-tee splicing, DEXPI 2.0.1, and KG."""
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import collections
import csv
import hashlib
import http.client
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from PIL import Image

import model_select
import trace_check

Image.MAX_IMAGE_PIXELS = None
SIZE_RE = re.compile(r'^(\d+(?:\s+\d+/\d+|/\d+|[½¼¾])?|[½¼¾])\s*["\'”]?')
# same groups as clean_and_finalize.LINE_NUM_RE: ¾" sizes, alphanumeric service codes (SC40, S1.5)
LINE_PARSE_RE = re.compile(
    r'^(?P<size>\d+(?:\s*\d+/\d+|/\d+|[½¼¾])?|[½¼¾])["\'”]?\s*[-–]\s*'
    r'(?P<service>[A-Z][A-Z0-9.]{0,5})\s*[-–]\s*(?P<unit>\d{2,4})\s*[-–]\s*(?P<seq>\d{4,6}[A-Z]?)'
    r'(?:\s*[-–]\s*(?P<spec>[A-Z0-9]{2,6}))?(?:\s*[-–]\s*(?P<ins>[A-Z0-9]{1,4}))?'
)
PSV_TAG_RE = re.compile(r'^(?:PSV|PRV|RV|SV)[-\s]?\d', re.I)
CV_TAG_RE = re.compile(r'^(?:PV|PDV|FV|LV|TV|XV|PCV|PDCV|FCV|LCV|TCV|HCV|SDV|BDV|MOV|HV)[-\s]?\d', re.I)


def _extract_json_block(txt: str) -> dict:
    txt = txt.strip()
    if txt.startswith("```"):
        txt = txt.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    try:
        return json.loads(txt)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", txt, re.S)
        if m:
            return json.loads(m.group(0))
        raise


PROVIDER_ENV_VARS = {
    "openrouter": "OPENROUTER_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "opencode-go": "OPENCODE_GO_API_KEY",
    "ollama_cloud": "OLLAMA_API_KEY",
}

CACHE_SPLIT = "<<<DYNAMIC>>>"  # in a prompt: text before it is the same on every call (cacheable), after it is per call
OPENCODE_GO_BASE = "https://opencode.ai/zen/go/v1"
OLLAMA_CLOUD_BASE = "https://ollama.com/v1"


def load_provider_key(provider: str) -> str:
    env_var = PROVIDER_ENV_VARS.get(provider)
    if not env_var:
        return ""
    val = os.environ.get(env_var, "").strip()
    if val:
        return val
    env_file = Path.home() / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith(env_var + "="):
                return line.split("=", 1)[1].strip().strip("'\"")
    # Hermes stores this key in ~/.hermes/.env (user's OpenCode Go subscription)
    hermes_env = Path.home() / ".hermes" / ".env"
    if hermes_env.is_file():
        for line in hermes_env.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith(env_var + "="):
                return line.split("=", 1)[1].strip().strip("'\"")
    raise RuntimeError(f"{env_var} not found in environment or ~/.env")


def fableai_setting(name: str) -> str:
    """fableai: ANTHROPIC_BASE_URL / ANTHROPIC_AUTH_TOKEN from ~/.fableaiapi (KEY="value" lines). The file wins over the
    environment, which may hold another ANTHROPIC_BASE_URL (Claude Code's own); the environment is the fallback."""
    f = Path.home() / ".fableaiapi"
    for line in f.read_text(encoding="utf-8").splitlines() if f.is_file() else []:
        k, _, v = line.strip().removeprefix("export ").partition("=")
        if k.strip() == name and v.strip():
            return v.strip().strip("'\"")
    val = os.environ.get(name, "").strip()
    if not val:
        raise RuntimeError(f"{name} not found in ~/.fableaiapi or environment")
    return val


def load_openrouter_key() -> str:
    return load_provider_key("openrouter")


def call_opencode_go(api_key: str, prompt: str, img_path: Path, high_reasoning: bool = False, model: str = "") -> dict:
    """OpenCode Go is OpenAI-chat-compatible but needs a session header + attribution headers,
    and Muse Spark/Ember reject OpenRouter's `reasoning:{effort}` shape -> use `reasoning_effort`."""
    b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}]}],
        "temperature": 0,
    }
    if high_reasoning:
        payload["reasoning_effort"] = EFFORT
    req = urllib.request.Request(
        f"{OPENCODE_GO_BASE}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "HermesAgent/1.0",
            "HTTP-Referer": "https://hermes-agent.nousresearch.com",
            "X-Title": "Hermes Agent",
            "x-opencode-session": str(uuid.uuid4()),
        },
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=600) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    dt = round(time.perf_counter() - t0, 2)
    txt = data["choices"][0]["message"]["content"].strip()
    return {"parsed": _extract_json_block(txt), "usage": data.get("usage", {}), "elapsed_s": dt}


EFFORT = "high"  # reasoning effort for high_reasoning calls; set by --effort


def call_openrouter(api_key: str, prompt: str, img_path: Path, high_reasoning: bool = False, model: str = "") -> dict:
    b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}]}],
        "temperature": 0,
    }
    if high_reasoning:
        payload["reasoning"] = {"effort": EFFORT}
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    dt = round(time.perf_counter() - t0, 2)
    txt = data["choices"][0]["message"]["content"].strip()
    return {"parsed": _extract_json_block(txt), "usage": data.get("usage", {}), "elapsed_s": dt}


def call_ollama_cloud(api_key: str, prompt: str, img_path: Path, high_reasoning: bool = False, model: str = "") -> dict:
    """Ollama Cloud direct API: OpenAI-chat-compatible at ollama.com/v1, bearer key from ollama.com/settings/keys."""
    b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}]}],
        "temperature": 0,
    }
    if high_reasoning:
        payload["reasoning_effort"] = EFFORT
    req = urllib.request.Request(
        f"{OLLAMA_CLOUD_BASE}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    dt = round(time.perf_counter() - t0, 2)
    if data.get("error") or not data.get("choices"):
        raise RuntimeError(str((data.get("error") or {}).get("message") or "Ollama Cloud returned no answer."))
    txt = (data["choices"][0]["message"].get("content") or "").strip()
    return {"parsed": _extract_json_block(txt), "usage": data.get("usage", {}), "elapsed_s": dt}


def _anthropic_content(prompt: str, b64: str) -> list:
    """Static prompt text first with cache_control (identical on every tile -> cache read at ~10% price), then the image,
    then the per-call tail. Prompts without CACHE_SPLIT are sent uncached (caching a one-off prompt costs 1.25x)."""
    img = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64}}
    if CACHE_SPLIT not in prompt:
        return [img, {"type": "text", "text": prompt}]
    static, dynamic = prompt.split(CACHE_SPLIT, 1)
    return [{"type": "text", "text": static, "cache_control": {"type": "ephemeral"}}, img, {"type": "text", "text": dynamic}]


def call_anthropic(api_key: str, prompt: str, img_path: Path, high_reasoning: bool = False, model: str = "",
                   base: str = "https://api.anthropic.com", bearer: bool = False) -> dict:
    b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
    payload = {
        "model": model,
        "max_tokens": 16000,
        "messages": [{
            "role": "user",
            "content": _anthropic_content(prompt, b64),
        }],
    }
    if high_reasoning:
        payload["thinking"] = {"type": "adaptive"}
        payload["output_config"] = {"effort": EFFORT}
    else:
        payload["temperature"] = 0
    req = urllib.request.Request(
        base.rstrip("/") + "/v1/messages",
        data=json.dumps(payload).encode("utf-8"),
        headers={**({"Authorization": f"Bearer {api_key}"} if bearer else {"x-api-key": api_key}),
                 "anthropic-version": "2023-06-01", "Content-Type": "application/json"},
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    dt = round(time.perf_counter() - t0, 2)
    txt = "\n".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()
    return {"parsed": _extract_json_block(txt), "usage": data.get("usage", {}), "elapsed_s": dt}


def call_fableai(api_key: str, prompt: str, img_path: Path, high_reasoning: bool = False, model: str = "") -> dict:
    """Anthropic Messages API through the fableai gateway; api_key is unused (the token comes from ~/.fableaiapi)."""
    return call_anthropic(fableai_setting("ANTHROPIC_AUTH_TOKEN"), prompt, img_path, high_reasoning, model,
                          base=fableai_setting("ANTHROPIC_BASE_URL"), bearer=True)


def call_openai(api_key: str, prompt: str, img_path: Path, high_reasoning: bool = False, model: str = "") -> dict:
    b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}]}],
    }
    if high_reasoning:
        payload["reasoning_effort"] = EFFORT
    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    dt = round(time.perf_counter() - t0, 2)
    txt = data["choices"][0]["message"]["content"].strip()
    return {"parsed": _extract_json_block(txt), "usage": data.get("usage", {}), "elapsed_s": dt}


def call_gemini(api_key: str, prompt: str, img_path: Path, high_reasoning: bool = False, model: str = "") -> dict:
    b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
    m = model.removeprefix("models/")
    payload = {
        "contents": [{"parts": [{"text": prompt}, {"inline_data": {"mime_type": "image/png", "data": b64}}]}],
        "generationConfig": {"temperature": 0},
    }
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},  # never in the URL (logs, proxies)
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    dt = round(time.perf_counter() - t0, 2)
    parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
    txt = "\n".join(p.get("text", "") for p in parts if "text" in p).strip()
    return {"parsed": _extract_json_block(txt), "usage": data.get("usageMetadata", {}), "elapsed_s": dt}


def manual_key(prompt: str, img_path: Path) -> str:
    """Answer key: the prompt and the image's bytes, so a re-rendered image (new crop, new sheet) never reuses an old answer."""
    return hashlib.sha1(prompt.encode("utf-8") + b"\0" + hashlib.sha1(img_path.read_bytes()).digest()).hexdigest()[:12]


def call_manual(prompt: str, img_path: Path) -> dict:
    """provider 'manual': the calling agent answers. Reply = $PID_MANUAL_DIR/<key>.json; when absent the prompt is written
    to <key>.prompt.md (with the image path) and FileNotFoundError raised, so the step goes HOLD; answer, then re-run."""
    d = Path(os.environ.get("PID_MANUAL_DIR") or img_path.parent / "manual")
    d.mkdir(parents=True, exist_ok=True)
    key = manual_key(prompt, img_path)
    ans = d / f"{key}.json"
    if not ans.is_file():
        (d / f"{key}.prompt.md").write_text(f"IMAGE: {img_path.resolve()}\n\n{prompt}\n")
        raise FileNotFoundError(f"manual answer missing: {ans}")
    return {"parsed": _extract_json_block(ans.read_text()), "usage": {"provider": "manual"}, "elapsed_s": 0.0}


def call_vision_provider(provider: str, api_key: str, prompt: str, img_path: Path, high_reasoning: bool = False, model: str = "",
                         attempts: int = 3) -> dict:
    """Retries transient failures (HTTP 429/5xx, network, timeout, unparsable JSON) with backoff, then raises:
    callers turn a final failure into HOLD for that tile/cluster instead of losing the whole run."""
    if not model and provider != "codex":
        raise SystemExit(f"No model chosen for provider {provider}: pass --model / --step-model or set RUN/model_config.json "
                         "(no built-in default; the user names the model or the calling agent suggests its own)")
    fn = {"openrouter": call_openrouter, "ollama_cloud": call_ollama_cloud, "opencode-go": call_opencode_go,
          "anthropic": call_anthropic, "fableai": call_fableai, "openai": call_openai, "gemini": call_gemini}.get(provider)
    if provider == "manual":  # ledger row per answered prompt; key dedupes re-runs, prompt size + image px stand in for tokens
        p = prompt.replace(CACHE_SPLIT, "")
        res = call_manual(p, img_path)
        with Image.open(img_path) as im:
            px = im.width * im.height
        _ledger(img_path, provider, model, 0, 0, 0, None, 0.0, 1,
                key=manual_key(p, img_path), prompt_chars=len(p), img_px=px)
        return res
    if provider not in ("anthropic", "fableai"):
        prompt = prompt.replace(CACHE_SPLIT, "")  # others cache by identical prefix automatically; the order already gives one
    for i in range(attempts):
        try:
            res = fn(api_key, prompt, img_path, high_reasoning=high_reasoning, model=model) if fn else \
                call_codex(prompt, img_path, high_reasoning=high_reasoning, model=model)
            break
        except urllib.error.HTTPError as e:
            if e.code not in (408, 409, 425, 429) and e.code < 500 or i == attempts - 1:
                raise
        except (urllib.error.URLError, ConnectionError, http.client.HTTPException, TimeoutError, json.JSONDecodeError,
                subprocess.SubprocessError, KeyError, IndexError):
            if i == attempts - 1:
                raise
        print(f"[RETRY] {img_path.name} attempt {i + 2}/{attempts}", flush=True)
        time.sleep(5 * 2 ** i)
    u = res.get("usage") or {}
    in_tok = int(u.get("prompt_tokens") or u.get("input_tokens") or u.get("promptTokenCount") or 0)
    out_tok = int(u.get("completion_tokens") or u.get("output_tokens") or u.get("candidatesTokenCount") or 0)
    cached = int(u.get("cache_read_input_tokens") or (u.get("prompt_tokens_details") or {}).get("cached_tokens") or u.get("cachedContentTokenCount") or 0)
    print(f"[USAGE] in={in_tok} cached={cached} out={out_tok}", flush=True)
    _ledger(img_path, provider, model, in_tok, cached, out_tok, u.get("cost"), res.get("elapsed_s"), i + 1)
    return res


def _ledger(img_path: Path, provider, model, in_tok, cached, out_tok, cost, elapsed, attempts, **extra) -> None:
    """One line per paid call in RUN/audit/llm_usage.jsonl (found by walking up to job.json); never breaks a call."""
    try:
        run = next((d for d in Path(img_path).resolve().parents if (d / "job.json").is_file()), None)
        if run is None:
            return
        fr = sys._getframe(2)  # the caller of call_vision_provider: names the step (run_pipeline's call_model wrapper: its step arg)
        step = f"{Path(fr.f_code.co_filename).stem}.{fr.f_code.co_name}"
        if fr.f_code.co_name == "call_model":
            step += f".{fr.f_locals.get('step')}"
        row = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "step": step,
               "img": Path(img_path).name, "provider": provider, "model": model, "in": in_tok, "cached": cached, "out": out_tok,
               "cost": cost, "elapsed_s": elapsed, "attempts": attempts, **extra}
        (run / "audit").mkdir(exist_ok=True)
        with open(run / "audit/llm_usage.jsonl", "a") as f:
            f.write(json.dumps(row) + "\n")
    except Exception:
        pass


def call_codex(prompt: str, img_path: Path, high_reasoning: bool = False, model: str = "") -> dict:
    """Call the user's Codex subscription via `codex exec -i <img_path>` (no OpenRouter API key needed)."""
    t0 = time.perf_counter()
    full_prompt = (
        "IMPORTANT: Do NOT run any shell commands, scripts, or file tools. "
        "Inspect the attached image directly and return ONLY valid JSON.\n\n" + prompt
    )
    with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as tf:
        out_path = Path(tf.name)
    try:
        cmd = [
            "codex", "exec", "--skip-git-repo-check", "-s", "read-only",
            "-i", str(img_path), "-o", str(out_path),
        ]
        if model:
            cmd += ["-m", model]
        if high_reasoning:
            cmd += ["-c", 'model_reasoning_effort="medium"']
        else:
            cmd += ["-c", 'model_reasoning_effort="low"']
        cmd.append("-")
        subprocess.run(cmd, input=full_prompt, text=True, capture_output=True, timeout=480, check=True)
        txt = out_path.read_text(encoding="utf-8")
        dt = round(time.perf_counter() - t0, 2)
        return {"parsed": _extract_json_block(txt), "usage": {"provider": "codex_subscription"}, "elapsed_s": dt}
    finally:
        out_path.unlink(missing_ok=True)


def snap_polyline_to_ink(pts: list[list[int]], gray_img: Image.Image, search_px: int = 45) -> list[list[int]]:
    """Snap horizontal and vertical pipe segments onto actual dark ink pixels in s01.png (eliminates 150->600 DPI drift).
    Takes the nearest row/column with >= 70 % of the best ink cover, not the darkest one: a run broken by a valve symbol
    must not lose to an unbroken dimension line a few px away (LT-1002 CN2 tube on 0010)."""
    if len(pts) < 2:
        return pts

    def nearest_band(sc: dict, m: int) -> int:  # darkest row of the strong band nearest m (ties: nearest m), never another line's
        ok = {v for v, n in sc.items() if n >= 0.7 * max(sc.values())}
        a = b = min(ok, key=lambda v: abs(v - m))
        while a - 1 in ok: a -= 1
        while b + 1 in ok: b += 1
        return max(range(a, b + 1), key=lambda v: (sc[v], -abs(v - m)))

    w, h = gray_img.size
    pix = gray_img.load()
    out = [list(p) for p in pts]
    for i in range(len(out) - 1):
        x1, y1 = out[i]
        x2, y2 = out[i + 1]
        dx, dy = abs(x2 - x1), abs(y2 - y1)
        if dx >= 25 and dy <= max(12, dx * 0.15):
            # Horizontal segment: search y in [ym - search_px, ym + search_px]
            ym = int(round((y1 + y2) * 0.5))
            xa, xb = max(0, min(x1, x2)), min(w - 1, max(x1, x2))
            step = max(2, (xb - xa) // 40)
            sc = {y: sum(1 for x in range(xa, xb + 1, step) if pix[x, y] < 170) for y in range(max(0, ym - search_px), min(h - 1, ym + search_px) + 1)}
            best_score = max(sc.values())
            best_y = nearest_band(sc, ym)
            if best_score >= max(3, ((xb - xa) // step) // 4):
                out[i][1] = best_y
                out[i + 1][1] = best_y
        elif dy >= 25 and dx <= max(12, dy * 0.15):
            # Vertical segment: search x in [xm - search_px, xm + search_px]
            xm = int(round((x1 + x2) * 0.5))
            ya, yb = max(0, min(y1, y2)), min(h - 1, max(y1, y2))
            step = max(2, (yb - ya) // 40)
            sc = {x: sum(1 for y in range(ya, yb + 1, step) if pix[x, y] < 170) for x in range(max(0, xm - search_px), min(w - 1, xm + search_px) + 1)}
            best_score = max(sc.values())
            best_x = nearest_band(sc, xm)
            if best_score >= max(3, ((yb - ya) // step) // 4):
                out[i][0] = best_x
                out[i + 1][0] = best_x
    return out


def clip_end_at_bbox(pts: list[list[int]], bbox: list[int], is_start: bool) -> list[list[int]]:
    """Clip a pipe endpoint so it stops at the outer edge of an off-page connector box (never overshoots inside/past it)."""
    if len(pts) < 2 or not bbox or len(bbox) != 4:
        return pts
    x1, y1, x2, y2 = bbox
    out = [list(p) for p in pts]
    idx = 0 if is_start else -1
    prev = 1 if is_start else -2
    ex, ey = out[idx]
    px, py = out[prev]
    # Only clip if endpoint is inside or past the box along the approach direction
    if x1 - 15 <= ex <= x2 + 15 and y1 - 15 <= ey <= y2 + 15:
        if abs(ey - py) >= abs(ex - px):
            out[idx][1] = y1 if py < (y1 + y2) * 0.5 else y2
        else:
            out[idx][0] = x1 if px < (x1 + x2) * 0.5 else x2
    return out


def dexpi_rel(run: Path) -> str:
    """DEXPI file pipes_export.py writes: dexpi/<job.json drawing_no>.xml (falls back to the run folder name)."""
    jb = json.loads((run / "job.json").read_text()) if (run / "job.json").is_file() else {}
    return f"dexpi/{(jb.get('title_block') or {}).get('drawing_no') or jb.get('drawing_no') or jb.get('job') or run.name}.xml"


def renumber_pipes(conn: dict, pipes: list[dict]) -> dict:
    """Give pipes sequential ids s01-L001.. and carry the change to everything that names a pipe: tee run_line /
    branch_lines, off-page connector line_id, and the H-<line_id> / ref of holds. Returns {old: new}."""
    m = {}
    for i, p in enumerate(pipes, start=1):
        m[p["line_id"]] = p["line_id"] = f"s01-L{i:03d}"
    for t in conn.get("tees", []):
        t["run_line"] = m.get(t.get("run_line"), t.get("run_line"))
        t["branch_lines"] = [m.get(x, x) for x in t.get("branch_lines") or []]
    for o in conn.get("off_page_connectors", []):
        o["line_id"] = m.get(o.get("line_id"), o.get("line_id"))
    for h in conn.get("holds", []):
        hid = str(h.get("id") or "")
        if hid.startswith("H-") and hid[2:] in m:
            h["id"] = "H-" + m[hid[2:]]
        if h.get("ref") in m:
            h["ref"] = m[h["ref"]]
    return m


def norm_tag(s: str) -> str:
    return re.sub(r"[\s\-_]+", "", (s or "").upper())


def classify_symbol(t: str, tag: str = "") -> str:
    tl = (t or "").lower()
    tu = re.sub(r"\s+", "-", (tag or "").strip()).upper()
    if PSV_TAG_RE.match(tu) or CV_TAG_RE.match(tu):
        return "valve"
    if any(k in tl for k in ("pump", "motor", "vessel", "column", "drum", "exchanger", "heater", "equip", "tank", "compressor", "reboiler", "tower", "filter_vessel")):
        return "equipment"
    if "inline_flow" in tl:  # an untagged inline meter body (coriolis, venturi) sits in the pipe like an orifice
        return "special"
    if any(k in tl for k in ("instrument", "transmitter", "indicator", "controller", "alarm", "switch", "gauge", "sensor", "analyzer", "element", "bubble")):
        return "instrument"
    if any(k in tl for k in ("offpage", "off_page", "page_connector", "connector")):
        return "offpage"
    if "valve" in tl or "psv" in tl or "prv" in tl:
        return "valve"
    # Keep reducers, spectacle blinds, manholes, caps, strainers, spec_breaks under 'special' so connectivity.py never drops them
    if any(k in tl for k in ("reducer", "strainer", "orifice", "blind", "manhole", "handhole", "filter", "trap", "special", "cap", "flange", "spec_break", "insulation_break", "spec_or_insulation", "blankoff")):
        return "special"
    if "line_number" in tl or "line_label" in tl:
        return "line_label"
    if "size_label" in tl or "text" in tl or "note" in tl or "label" in tl:
        return "note"
    return "other"


def normalize_type(cat: str, raw_type: str, tag: str = "") -> str:
    tl = (raw_type or "").lower().replace("_", " ").strip()
    tu = re.sub(r"\s+", "-", (tag or "").strip()).upper()
    if cat == "valve":
        if PSV_TAG_RE.match(tu) or "safety" in tl or "relief" in tl or "psv" in tl or "prv" in tl:
            return "safety relief valve"
        if CV_TAG_RE.match(tu) or "control" in tl or "on-off" in tl or "solenoid" in tl or "sdv" in tl:
            return "control valve"
        if "check" in tl:
            return "check valve"
        if "globe" in tl:
            return "globe valve"
        if "ball" in tl:
            return "ball valve"
        if "butterfly" in tl:
            return "butterfly valve"
        if "gate" in tl or "position" in tl or tl in ("valve", "valve uncertain", ""):
            return "gate valve"
        return tl
    if cat == "special":
        if "spectacle" in tl:
            return "spectacle blind"
        if "manhole" in tl or "handhole" in tl:
            return "manhole"
        if "flange" in tl:
            return "blind flange"
        if "blind" in tl or "blankoff" in tl or "cap" in tl:
            return "blankoff"
        if "reducer" in tl:
            return "reducer"
        if "spec" in tl or "insulation" in tl:
            return "spec break"
        if "strainer" in tl:
            return "strainer"
        return tl or "fitting"
    if cat == "instrument":
        return "instrument"
    return tl or cat


def parse_line_fields(line_no: str | None, explicit_size: str | None) -> dict:
    ln = (line_no or "").strip()
    size, service_code, spec, insulation = "", "", "", ""
    m = LINE_PARSE_RE.match(ln)
    if m:
        size = m.group("size") or ""
        service_code = m.group("service") or ""
        spec = m.group("spec") or ""
        insulation = m.group("ins") or ""
    if explicit_size:
        size = explicit_size.strip().rstrip("\"'”")
    elif not size and ln:
        sm = SIZE_RE.match(ln)
        if sm:
            size = sm.group(1)
    return {
        "size": size,
        "size_status": "OK" if size else "HOLD",
        "size_basis": "parsed_from_line_no" if size else "size pending review",
        "service_code": service_code,
        "spec": spec,
        "insulation": insulation,
    }


def _iou(a: list[int], b: list[int]) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    if inter <= 0:
        return 0.0
    aa = max(0, a[2] - a[0]) * max(0, a[3] - a[1])
    ab = max(0, b[2] - b[0]) * max(0, b[3] - b[1])
    return inter / (aa + ab - inter) if (aa + ab - inter) > 0 else 0.0


def detection_item(d: dict, tile: dict) -> dict | None:
    """One Step 2 tile detection -> a raw sheet item (sheet px). Absent fields count as empty (symbol prompt v4 leaves
    them out), so a compact and a verbose answer give the same item. None when the box is missing or malformed."""
    ox, oy = tile["origin_px"]
    tname = Path(tile["file"]).name
    in_tile = bool(d.get("bbox_tile_px"))  # frame of the box actually used, not mere key presence
    b = d.get("bbox_tile_px") if in_tile else d.get("bbox_sheet_px")
    if not b or len(b) != 4:
        return None
    bpx = [int(round(b[0] + ox)), int(round(b[1] + oy)), int(round(b[2] + ox)), int(round(b[3] + oy))] if in_tile else [int(round(v)) for v in b]
    cls = d.get("class_candidate") or "other"
    tag = (d.get("raw_text") or "").strip()
    cat = classify_symbol(cls, tag)
    return {
        "id": "", "sheet": "01", "category": cat,
        "tag": tag, "type": normalize_type(cat, cls, tag),
        "attributes": {k: str(d[f]).strip() for k, f in (("size_as_drawn", "size_text"), ("location", "enclosure"), ("position_text", "position_text")) if d.get(f)}, "bbox_px": bpx,
        "outline_px": [[bpx[0], bpx[1]], [bpx[2], bpx[1]], [bpx[2], bpx[3]], [bpx[0], bpx[3]]],
        "ports": [], "status": "HOLD" if d.get("status") == "HOLD" else "OK",
        "hold_reason": d.get("hold_reason") or "", "type_basis": "tile_local_v2",
        "confidence": "high", "source_tile": tname,
        "clipped": bool(d.get("edge_clipped")) or (in_tile and (min(b[0], b[1]) <= 2 or b[2] >= tile["size_px"][0] - 2 or b[3] >= tile["size_px"][1] - 2)),
    }


def deduplicate_items(raw_items: list[dict], iou_thresh: float = 0.35, center_thresh: float = 18.0) -> list[dict]:
    """Deduplicate overlapping symbol detections across adjacent tiles via union-find. A box cut by its tile's edge
    (`clipped`) also joins a box from another tile that holds >= 50 % of it; an untagged clipped bubble sliver (`note` /
    `instrument`) joins any non-equipment category
    (a sliver of the full symbol); the group keeps the tagged, unclipped member's category and fields."""
    n = len(raw_items)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i in range(n):
        bi, ci = raw_items[i]["bbox_px"], raw_items[i]["category"]
        cxi, cyi = (bi[0] + bi[2]) * 0.5, (bi[1] + bi[3]) * 0.5
        for j in range(i + 1, n):
            if raw_items[i]["source_tile"] == raw_items[j]["source_tile"]:
                continue
            clip = raw_items[i].get("clipped") or raw_items[j].get("clipped")
            # an untagged clipped bubble sliver reads as `note` / `instrument` whatever bubble it is a piece of (a CV tag bubble
            # reads `valve`); flow arrows and other marks keep their category, so a real arrow beside a valve is never absorbed
            sl = [x for x in (raw_items[i], raw_items[j]) if x.get("clipped") and not x.get("tag") and x["category"] in ("note", "instrument")]
            loose = bool(sl) and "equipment" not in (ci, raw_items[j]["category"])
            if ci != raw_items[j]["category"] and not loose:
                continue
            bj = raw_items[j]["bbox_px"]
            cxj, cyj = (bj[0] + bj[2]) * 0.5, (bj[1] + bj[3]) * 0.5
            inter = max(0, min(bi[2], bj[2]) - max(bi[0], bj[0])) * max(0, min(bi[3], bj[3]) - max(bi[1], bj[1]))
            small = min((bi[2] - bi[0]) * (bi[3] - bi[1]), (bj[2] - bj[0]) * (bj[3] - bj[1]))
            sliver = clip and small > 0 and inter >= 0.5 * small  # a clipped box is a loose estimate: half inside is the same symbol
            if sliver or _iou(bi, bj) >= iou_thresh or math.hypot(cxi - cxj, cyi - cyj) <= center_thresh:
                ra, rb = find(i), find(j)
                if ra != rb:
                    parent[rb] = ra

    groups: dict[int, list[dict]] = {}
    for idx, it in enumerate(raw_items):
        groups.setdefault(find(idx), []).append(it)

    deduped = []
    for k, grp in enumerate(sorted(groups.values(), key=lambda g: (g[0]["bbox_px"][1], g[0]["bbox_px"][0])), start=1):
        boxes = [g["bbox_px"] for g in grp]
        b = [min(x[0] for x in boxes), min(x[1] for x in boxes), max(x[2] for x in boxes), max(x[3] for x in boxes)]
        tags = [g["tag"] for g in grp if g.get("tag")]
        best_tag = max(tags, key=len) if tags else ""
        base = dict(max(grp, key=lambda g: (bool(g.get("tag")), not g.get("clipped"))))
        base.pop("clipped", None)
        base["id"] = f"s01-I{k:03d}"
        base["tag"] = best_tag
        base["type"] = normalize_type(base["category"], base.get("type", ""), best_tag)
        base["bbox_px"] = b
        base["outline_px"] = [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]]]
        base["status"] = "HOLD" if all(g["status"] == "HOLD" for g in grp) else "OK"
        sizes = {(g.get("attributes") or {}).get("size_as_drawn") for g in grp} - {None, ""}
        base["attributes"] = dict(base.get("attributes") or {})
        if len(sizes) == 1:
            base["attributes"]["size_as_drawn"] = sizes.pop()
        elif sizes:  # tiles disagree on the printed size: keep neither, list both
            base["attributes"].pop("size_as_drawn", None)
            base["attributes"]["size_as_drawn_candidates"] = sorted(sizes)
        deduped.append(base)
    return deduped


def pt_seg_proj(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> tuple[float, float, float, float]:
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 == 0:
        return math.hypot(px - x1, py - y1), 0.0, x1, y1
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    qx, qy = x1 + t * dx, y1 + t * dy
    return math.hypot(px - qx, py - qy), t, qx, qy


def pt_poly_proj(px: float, py: float, pts: list[list[int]]) -> tuple[float, float, list[int]]:
    best_d, best_s, best_q, acc = 1e9, 0.0, pts[0], 0.0
    for a, b in zip(pts, pts[1:]):
        sl = math.hypot(b[0] - a[0], b[1] - a[1])
        d, t, qx, qy = pt_seg_proj(px, py, a[0], a[1], b[0], b[1])
        if d < best_d:
            best_d, best_s, best_q = d, acc + t * sl, [int(round(qx)), int(round(qy))]
        acc += sl
    return best_d, best_s, best_q


def is_tag_bubble(it: dict, K: float) -> bool:
    """A PSV / CV tag bubble (near-square, >= 140 px at 600 dpi) beside its body: never inline in a pipe (it is folded
    onto the body at finalize). K = dpi / 600."""
    b = it.get("bbox_px") or [0, 0, 0, 0]
    w, h = b[2] - b[0], b[3] - b[1]
    tag = str(it.get("tag") or "").strip()
    return min(w, h) >= 140 * K and min(w, h) >= 0.75 * max(w, h) and bool(PSV_TAG_RE.match(tag) or CV_TAG_RE.match(tag))


def bodies_at(q, boxes: list, tol: float) -> set[int]:
    """Indexes of the boxes (grown by tol) that hold point q."""
    return {k for k, b in enumerate(boxes) if b[0] - tol <= q[0] <= b[2] + tol and b[1] - tol <= q[1] <= b[3] + tol}


def end_body_hits(pts: list[list[int]], bodies: list[dict], tol: float, ends: tuple = (True, True)) -> list[tuple[float, str]]:
    """(s_pos, id) for the inline bodies (valve, PSV, reducer...) at a free end of the path: the body whose box, grown by
    tol, holds the end (the box it lies in first), then up to two more bodies touching it beyond the end (a PSV behind
    its inlet reducer). The centre corridor misses a large body whose pipe stops at its edge; ends = (start free, end free).
    Beyond the start s_pos < 0, beyond the end s_pos > path length, so the chain sorts in drawing order."""
    grow = lambda b, t=tol: [b[0] - t, b[1] - t, b[2] + t, b[3] + t]
    touch = lambda a, b: a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]
    ctr = lambda b: ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
    box_d = lambda q, b: math.hypot(max(b[0] - q[0], 0, q[0] - b[2]), max(b[1] - q[1], 0, q[1] - b[3]))
    total = pt_poly_proj(pts[-1][0], pts[-1][1], pts)[1]
    out = []
    for free, ep, inner, sign in zip(ends, (pts[0], pts[-1]), (pts[1], pts[-2]), (-1, 1)):
        if not free:
            continue
        n = math.hypot(ep[0] - inner[0], ep[1] - inner[1]) or 1.0
        u = ((ep[0] - inner[0]) / n, (ep[1] - inner[1]) / n)  # pointing out of the path
        cand = [b for b in bodies if b.get("bbox_px")]
        near = [b for b in cand if touch(grow(b["bbox_px"]), [ep[0], ep[1], ep[0], ep[1]])]
        if not near:
            continue
        chain = [min(near, key=lambda b: (box_d(ep, b["bbox_px"]), math.dist(ep, ctr(b["bbox_px"]))))]
        while len(chain) < 3:
            pb = chain[-1]["bbox_px"]
            half = abs(u[1]) * (pb[2] - pb[0]) / 2 + abs(u[0]) * (pb[3] - pb[1]) / 2 + tol  # prev body's half-size across the pipe
            off = lambda b: ((ctr(b["bbox_px"])[0] - ctr(pb)[0]) * u[0] + (ctr(b["bbox_px"])[1] - ctr(pb)[1]) * u[1],   # along
                             abs((ctr(b["bbox_px"])[0] - ctr(pb)[0]) * u[1] - (ctr(b["bbox_px"])[1] - ctr(pb)[1]) * u[0]))  # across
            beyond = [b for b in cand if b not in chain and touch(grow(b["bbox_px"], 2 * tol), grow(pb, 2 * tol)) and off(b)[0] > 0 and off(b)[1] <= half]  # a stub up to 4 tol may part them
            if not beyond:
                break
            chain.append(min(beyond, key=lambda b: math.dist(ctr(b["bbox_px"]), ctr(chain[-1]["bbox_px"]))))
        base = 0.0 if sign < 0 else total
        out += [(base + sign * k, b["id"]) for k, b in enumerate(chain)]
    return out


def verify_polyline_ink(pts: list[list[int]], gray_img: Image.Image, min_ratio: float = 0.25) -> tuple[bool, float]:
    """Verify a traced pipe actually lies on dark ink pixels (rejects hallucinated bridges across empty whitespace)."""
    if len(pts) < 2:
        return False, 0.0
    w, h = gray_img.size
    pix = gray_img.load()
    total_samples, ink_hits = 0, 0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        dist = math.hypot(x2 - x1, y2 - y1)
        if dist < 20:
            continue
        steps = max(8, int(dist // 8))
        for k in range(1, steps):
            t = k / steps
            cx = int(round(x1 + t * (x2 - x1)))
            cy = int(round(y1 + t * (y2 - y1)))
            total_samples += 1
            hit = False
            for ox in (-3, -1, 0, 1, 3):
                for oy in (-3, -1, 0, 1, 3):
                    nx, ny = cx + ox, cy + oy
                    if 0 <= nx < w and 0 <= ny < h and pix[nx, ny] < 190:
                        hit = True
                        break
                if hit:
                    break
            if hit:
                ink_hits += 1
    if total_samples == 0:
        return True, 1.0
    ratio = ink_hits / total_samples
    return ratio >= min_ratio, round(ratio, 3)


def build_pass2_prompt(pw: int, ph: int, p1: dict, problems: list[str] | None = None) -> str:
    traced = [p.get("line_number") or p.get("id") for p in p1.get("pipes", [])]
    fix = "" if not problems else f"""
A check of Pass 1 against the drawn ink found these problems (150 DPI px). Look at each place, find the line as drawn
(stay on it through crossings, do not move to a neighbouring parallel line) and return the corrected run:
{json.dumps(problems, indent=1)}
Return each corrected item in full with its Pass 1 `id`: `replace_pipes` (`id`, `polyline_150dpi_px`), `replace_tees`
(`id`, `px`, `run_line`, `branch_lines`), `replace_signals` (`from_tag`, `to_tag`, `path_px`). If a line is drawn there
as traced (a line jump, a valve gap), leave it out.
"""
    return f"""You are doing PASS 2 (completeness audit) on this uncropped 150 DPI P&ID ({pw}x{ph} px).
Pass 1 already traced {len(traced)} pipe runs: {json.dumps(traced)}, {len(p1.get('tees', []))} tees, and {len(p1.get('signals', []))} signals.

Inspect EVERY quadrant of the sheet carefully and return ONLY the items that Pass 1 MISSED:
1. **`pipes`**: Missing auxiliary/branch/bypass/PWHT/relief/flare/drain/vent/sample pipe runs—specifically check for:
   - Thin **PWHT** overhead/bypass loops above headers
   - The **inner `2"` bypass loop directly beside every control valve (e.g. `PV-0401`)** between its upstream and downstream tees
   - Vessel top/bottom nozzle risers and `3/4"` drain/vent branches
   - NEVER bridge across empty whitespace (e.g. NEVER connect a `3/4"P` drain valve stub to a line-number leader arrow!).
2. **`tees`**: Missing pipe-to-pipe T-junctions where any branch meets a header or bypass (`px` in 150 DPI).
3. **`signals`**: ALL dashed/dotted control signal lines (especially controller → control valve actuator, e.g. `PIC-0401 → PV-0401`, `PT-0401 → PIC-0401`, `LT-0403 → LI-0403`) AND ALL actual drawn orthogonal instrument connection lines (vessel nozzles `Q02A`/`L02A`/`L02B`/`Q02B` → isolation valves → `LG`/`LT`, and drawn stems from pipes to `PI`/`PT`/`PDT` with `signal_type: "impulse_tube"`). NEVER invent connections where no black line is drawn (e.g. NO link between `PSV` and `PDT`, NO link between `PI` and an unrelated nearby valve!).
4. **`device_metadata`**: Complete list of:
   - ALL safety relief valves (`kind: "psv"`, `tag`, `set_pressure`, `px`)
   - ALL control/on-off valves (`kind: "cv"`, `tag`, `fail_position` e.g. `"FC"`/`"FO"`, `px`)
   - ALL locked valves (`kind: "locked_valve"`, `position_text` `"LO"`/`"LC"`, `interlock` text if any, `px`)

{fix}
Return ONLY valid JSON:
{{"pipes": [], "tees": [], "signals": [], "device_metadata": []{', "replace_pipes": [], "replace_tees": [], "replace_signals": []' if problems else ''}}}"""


def crop_gate(run: Path, job_cfg: dict) -> None:
    """Step 1 hard gate: no paid call until a person has checked the detection window against the sheet.
    Writes RUN/crop_review.json (PENDING) and render/crop_review_overlay.png (window red, white-out blue, ink runs
    left outside the window magenta) and stops. Rerun once its status is PASS. A PASS for another window (prep
    changed, or --detect-bbox / --whiteout given) is stale: the review starts again."""
    from cv_crop import long_runs_outside
    info = job_cfg["text_layer"]["s01"]
    W, H = info["px"]
    win = info.get("detect_window") or [0, 0, W, H]
    f = run / "crop_review.json"
    cr = json.loads(f.read_text()) if f.is_file() else {}
    if cr.get("status") == "PASS" and cr.get("detect_window_px") == win and cr.get("whiteout_px", []) == (info.get("whiteout_px") or []):
        return
    sheet = Image.open(run / "pages/s01.png").convert("RGB")
    cx1, cy1, cx2, cy2 = info.get("crop") or [0, 0, W, H]  # the drawing area (inside the frame): border and grid are not drawing
    outside = [[a + cx1, b + cy1, c + cx1, d + cy1] for a, b, c, d in
               long_runs_outside(sheet.crop((cx1, cy1, cx2, cy2)), [win[0] - cx1, win[1] - cy1, win[2] - cx1, win[3] - cy1])]
    from PIL import ImageDraw
    dr = ImageDraw.Draw(sheet)
    dr.rectangle(win, outline=(255, 0, 0), width=8)
    for m in info.get("whiteout_px") or []:
        dr.rectangle(m, outline=(0, 0, 255), width=6)
    for b in outside:
        dr.rectangle([b[0] - 6, b[1] - 6, b[2] + 6, b[3] + 6], outline=(255, 0, 255), width=4)
    (run / "render").mkdir(exist_ok=True)
    sheet.resize((W // 2, H // 2)).save(run / "render/crop_review_overlay.png")
    f.write_text(json.dumps({
        "status": "PENDING", "method": "prep.py --detect-bbox", "dpi": job_cfg.get("dpi"),
        "overlay_path": "render/crop_review_overlay.png", "crop_bbox_px": info.get("crop"), "detect_window_px": win,
        "whiteout_px": info.get("whiteout_px") or [], "detect_outside_long_runs": outside,
        "previous": {k: cr[k] for k in ("status", "detect_window_px") if k in cr} or None,
        "note": "Check the overlay against the sheet: the red window must hold all drawing content and leave out the frame, "
                "title block and data blocks; every magenta ink run outside it must be data block / table border. Then set "
                "status to PASS (or rerun with --detect-bbox x1,y1,x2,y2) and rerun."}, indent=2) + "\n")
    raise SystemExit(f"[crop gate] {f} is PENDING: review render/crop_review_overlay.png "
                     f"({len(outside)} long ink runs outside the window), set status PASS, rerun. No model call was made.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the full P&ID digitization pipeline.")
    parser.add_argument("source", type=Path)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--drawing-no", type=str, default="")
    parser.add_argument("--revision", type=str, default="Z1")
    parser.add_argument("--provider", choices=("codex", "openrouter", "anthropic", "fableai", "openai", "gemini", "ollama_cloud", "opencode-go", "manual"), default="openrouter", help="Vision backend (openrouter, codex, anthropic, fableai, openai, gemini, ollama_cloud, opencode-go)")
    parser.add_argument("--effort", choices=("low", "medium", "high"), default="high", help="Reasoning effort sent on reasoning calls")
    parser.add_argument("--symbol-reasoning", choices=("high", "default"), default="high", help="Reasoning effort for tile symbol detection")
    parser.add_argument("--model", type=str, default="", help="Model for every step (default: RUN/model_config.json, env GARNET_MODEL; none set = stop before any paid call)")
    parser.add_argument("--step-model", action="append", default=[], metavar="STEP=MODEL", help="Model for one step: symbols, trace, recover, reread (repeatable; beats --model)")
    parser.add_argument("--detect-bbox", type=str, default="auto",
                        help="Area of the rendered sheet (--dpi px) to tile for symbol detection: x1,y1,x2,y2 (e.g. drawing only, without title "
                             "block / data block), 'auto' (OpenCV crop + window + title-block white-out, cv_crop.py; default) or 'none' (whole sheet)")
    parser.add_argument("--whiteout", action="append", default=[], metavar="X1,Y1,X2,Y2",
                        help="Box of the rendered sheet (--dpi px) painted white on the detection tiles, e.g. a revision table inside "
                             "the window that cv_crop did not mask (repeatable; added to the auto white-out)")
    parser.add_argument("--dpi", type=int, choices=(300, 600), default=300, help="Render dpi of the detection tiles, tile check and R23 crops")
    parser.add_argument("--sheet", choices=("A0", "A1", "A2", "A3", "A4"), default="A1", help="Paper size of an image input (png/jpg/webp/tif): sets its dpi, which is then resampled to --dpi; ignored for PDF")
    parser.add_argument("--min-overlap", type=int, default=0, help="Minimum tile overlap px (default 225 at 300 dpi, 450 at 600: > largest symbol)")
    args = parser.parse_args()
    global EFFORT
    EFFORT = args.effort

    bundle = Path(__file__).resolve().parent.parent
    scripts = bundle / "scripts"
    refs = bundle / "references"
    dexpi = bundle / "dexpi"
    run = args.run_dir.resolve()
    api_key = load_provider_key(args.provider) if args.provider in PROVIDER_ENV_VARS else ""
    metrics = []

    model_for = model_select.chooser(run, args.model, args.step_model)
    print("[models] " + ", ".join(f"{k}={model_for(k) or '-'}" for k in ("symbols", "trace", "recover", "reread")), flush=True)
    missing = [k for k in ("symbols", "trace", "recover", "reread") if not model_for(k)]
    if missing and args.provider != "codex":  # fail before any paid call, not after Step 2
        raise SystemExit(f"No model for step(s) {missing}: pass --model or --step-model STEP=MODEL (no built-in default)")

    def call_model(prompt: str, img_path: Path, high_reasoning: bool = False, step: str = "symbols") -> dict:
        return call_vision_provider(args.provider, api_key, prompt, img_path, high_reasoning=high_reasoning, model=model_for(step))

    # Step 1: prep.py (uncropped GCME-PID-Digitization tiles & preview)
    t0 = time.perf_counter()
    prep_cmd = ["python3", str(scripts / "prep.py"), str(args.source), str(run)]
    prep_cmd += ["--dpi", str(args.dpi), "--overlap", str(args.min_overlap or round(225 * args.dpi / 300)), "--sheet", args.sheet]
    if args.detect_bbox != "none":
        prep_cmd += ["--detect-bbox", args.detect_bbox]
    for b in args.whiteout:
        prep_cmd += ["--whiteout", b]
    subprocess.check_call(prep_cmd)
    job_cfg = json.loads((run / "job.json").read_text())
    src_copy = run / "input" / args.source.name  # prep.py froze the source here; its hash is the run's source identity
    job_cfg.update({"job": run.name, "drawing_no": args.drawing_no or args.source.stem, "revision": args.revision,
                    "source": {"file": f"input/{args.source.name}", "sha256": hashlib.sha256(src_copy.read_bytes()).hexdigest()}})
    (run / "job.json").write_text(json.dumps(job_cfg, indent=2) + "\n")
    (run / "review").mkdir(exist_ok=True)
    metrics.append({"step": "1 prep.py", "calls": 0, "cost": 0.0, "elapsed_s": round(time.perf_counter() - t0, 2)})
    crop_gate(run, job_cfg)  # hard stop before the first paid call

    # Step 2: tile-local symbols + cross-tile deduplication
    tiles = json.loads((run / "pages/tiles.json").read_text())
    sym_tmpl = (refs / "symbol-detection-prompt.md").read_text()
    src_sha = hashlib.sha256(args.source.read_bytes()).hexdigest()
    render_dpi = job_cfg.get("dpi", 600)

    done_tiles = 0

    def detect_tile(t: dict) -> dict:
        nonlocal done_tiles
        f = t["file"]
        ox, oy = t["origin_px"]
        w, h = t["size_px"]
        p = (sym_tmpl.replace("{{tile_id}}", Path(f).stem).replace("{{tile_image}}", f)
                     .replace("{{origin_x}}", str(ox)).replace("{{origin_y}}", str(oy))
                     .replace("{{width}}", str(w)).replace("{{height}}", str(h))
                     .replace("{{dpi}}", str(render_dpi)).replace("{{source_sha256}}", src_sha))
        try:
            res = call_model(p, run / f, high_reasoning=(args.symbol_reasoning == "high"), step="symbols")
            if not isinstance(res.get("parsed"), dict):
                raise ValueError(f"model reply is {type(res.get('parsed')).__name__}, not a JSON object")
        except SystemExit:
            raise
        except Exception as e:  # retries exhausted: this tile is HOLD, the paid tiles are kept
            done_tiles += 1
            print(f"[Step 2] Tile {Path(f).stem} HOLD after retries: {e!r}", flush=True)
            return {"tile": t, "detections": [], "usage": {}, "hold": f"{type(e).__name__}: {e}"}
        (run / "audit/raw_tiles").mkdir(parents=True, exist_ok=True)
        (run / "audit/raw_tiles" / f"{Path(f).stem}.json").write_text(json.dumps(res["parsed"], indent=1) + "\n")
        dets = res["parsed"].get("detections", [])
        done_tiles += 1
        print(f"[Step 2] Tile {done_tiles}/{len(tiles)} ({Path(f).stem}): {len(dets)} detections ({res['elapsed_s']}s)", flush=True)
        return {"tile": t, "detections": dets, "usage": res["usage"]}

    t0 = time.perf_counter()
    print(f"[Step 2] Detecting symbols on {len(tiles)} tiles ({args.provider}, reasoning={EFFORT if args.symbol_reasoning == "high" else "default"})...", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=6 if args.provider in ("openrouter", "opencode-go") else 4) as ex:
        sym_res = list(ex.map(detect_tile, tiles))
    sym_cost = sum(r["usage"].get("cost", 0.0) or 0.0 for r in sym_res)
    held = [{"tile": r["tile"]["file"], "origin_px": r["tile"]["origin_px"], "size_px": r["tile"]["size_px"], "reason": r["hold"]}
            for r in sym_res if r.get("hold")]
    (run / "audit/symbol_tiles_hold.json").unlink(missing_ok=True)  # a hold from an earlier attempt is not this run's
    if held:
        (run / "audit").mkdir(exist_ok=True)
        (run / "audit/symbol_tiles_hold.json").write_text(json.dumps(held, indent=2) + "\n")
        print(f"[Step 2] {len(held)} tile(s) HOLD (no detections read) -> audit/symbol_tiles_hold.json; re-run or review them", flush=True)
    metrics.append({"step": f"2 {args.provider} symbols ({len(tiles)} tiles)", "calls": len(tiles), "provider": args.provider, "cost": round(sym_cost, 6), "elapsed_s": round(time.perf_counter() - t0, 2)})

    raw_items = []
    for r in sym_res:
        for d in r["detections"]:
            it = detection_item(d, r["tile"])
            if it:
                raw_items.append(it)

    items = deduplicate_items(raw_items, center_thresh=18.0 * render_dpi / 300)  # 18 px was tuned at 300 dpi
    print(f"Symbol deduplication: {len(raw_items)} raw -> {len(items)} unique items", flush=True)
    # saved now so a trace failure below never loses the paid symbol reads (rewritten with trace additions at the end)
    (run / "symbols").mkdir(exist_ok=True)
    (run / "symbols/items.json").write_text(json.dumps(items, indent=2) + "\n")

    # Step 6a: Codex High v5 Pass 1 full-sheet topology
    s01_img = Image.open(run / "pages/s01.png").convert("L")
    K = render_dpi / 600.0  # every px constant below was tuned on a 600 dpi sheet (same scale as recover_floating.py)
    s01_w, s01_h = s01_img.size
    prev_path = run / "pages/01_150dpi_preview.png"
    pw, ph = Image.open(prev_path).size
    sx, sy = s01_w / pw, s01_h / ph

    print(f"[Step 6a] Running Pass 1 full-sheet topology ({pw}x{ph} px)...", flush=True)
    pt_tmpl = (refs / "pipe-tracing-prompt.md").read_text()
    pt_prompt = pt_tmpl.replace("{{sheet_id}}", "01").replace("{{preview_150dpi}}", prev_path.name).replace("{{width}}", str(pw)).replace("{{height}}", str(ph))
    try:
        pt_res = call_model(pt_prompt, prev_path, high_reasoning=True, step="trace")
    except SystemExit:
        raise
    except Exception as e:
        raise SystemExit(f"[Step 6a] trace failed after retries ({type(e).__name__}: {e}); symbols kept in symbols/items.json "
                         "and audit/raw_tiles/ -- rerun the trace, not the tiles")
    pparsed = pt_res["parsed"]
    if not isinstance(pparsed, dict):
        raise SystemExit(f"[Step 6a] trace reply is {type(pparsed).__name__}, not a JSON object; symbols kept in symbols/items.json")
    print(f"[Step 6a] Pass 1 done: {len(pparsed.get('pipes', []))} pipes, {len(pparsed.get('tees', []))} tees, {len(pparsed.get('signals', []))} signals ({pt_res['elapsed_s']}s)", flush=True)
    metrics.append({"step": f"6a {args.provider} High v5 topology pass 1", "calls": 1, "provider": args.provider, "cost": round(pt_res["usage"].get("cost", 0.0) or 0.0, 6), "elapsed_s": pt_res["elapsed_s"]})

    # Step 6b: High Pass 2 completeness audit (missed branches, bypasses, risers, tees, signals, device_metadata)
    print("[Step 6b] Running Pass 2 completeness audit...", flush=True)
    boxes150 = [[it["bbox_px"][0] / sx, it["bbox_px"][1] / sy, it["bbox_px"][2] / sx, it["bbox_px"][3] / sy] for it in items if len(it.get("bbox_px") or []) == 4]
    problems = trace_check.check_trace(pparsed, s01_img, sx, sy, boxes150)
    print(f"[Step 6b] trace self-check: {len(problems)} problems sent to Pass 2", flush=True)
    (run / "audit/pass2_hold.json").unlink(missing_ok=True)  # a hold from an earlier attempt is not this run's
    p2_res, p2 = {"usage": {}, "elapsed_s": 0}, {}
    if not problems:  # ponytail: a clean self-check skips the paid audit (21-0011: 0 problems, Pass 2 added nothing); 6c and R23 still look for misses. Upgrade: run it when 6c / R23 find much
        print("[Step 6b] Pass 2 skipped: self-check found no problems", flush=True)
    else:
        try:
            p2_res = call_model(build_pass2_prompt(pw, ph, pparsed, problems), prev_path, high_reasoning=True, step="trace")
            p2 = p2_res["parsed"] if isinstance(p2_res.get("parsed"), dict) else {}
        except SystemExit:
            raise
        except Exception as e:  # pass 2 only adds what pass 1 missed: keep pass 1, record the gap
            print(f"[Step 6b] Pass 2 HOLD after retries: {e!r}", flush=True)
            (run / "audit").mkdir(exist_ok=True)
            (run / "audit/pass2_hold.json").write_text(json.dumps({"reason": f"{type(e).__name__}: {e}"}, indent=2) + "\n")
            p2_res, p2 = {"usage": {}, "elapsed_s": 0}, {}
    print(f"[Step 6b] Pass 2 done: +{len(p2.get('pipes', []))} pipes, +{len(p2.get('tees', []))} tees, +{len(p2.get('signals', []))} signals ({p2_res['elapsed_s']}s)", flush=True)
    metrics.append({"step": f"6b {args.provider} High topology pass 2 (branches/tees/signals)", "calls": int(bool(problems)), "provider": args.provider, "cost": round(p2_res["usage"].get("cost", 0.0) or 0.0, 6), "elapsed_s": p2_res["elapsed_s"]})

    # Merge Pass 2 into Pass 1: corrections replace the Pass 1 item with the same id, then additions
    for key, rkey, idf in (("pipes", "replace_pipes", lambda x: x.get("id")), ("tees", "replace_tees", lambda x: x.get("id")),
                           ("signals", "replace_signals", lambda x: (norm_tag(x.get("from_tag", "")), norm_tag(x.get("to_tag", ""))))):
        fixes = {idf(x): x for x in p2.get(rkey) or [] if isinstance(x, dict)}
        for x in pparsed.get(key, []):
            if idf(x) in fixes:
                x.update({k: v for k, v in fixes[idf(x)].items() if v not in (None, [], "")})
    p1_ids = {p.get("id") for p in pparsed.get("pipes", []) if p.get("id")}
    for p in p2.get("pipes", []):  # both passes number pipes P01..: keep pass-2 ids distinct (pid_map, off-page line_id)
        if p.get("id") in p1_ids:
            p["id"] = f"p2-{p['id']}"
    pparsed.setdefault("pipes", []).extend(p2.get("pipes", []))
    existing_tees = pparsed.setdefault("tees", [])
    for nt in p2.get("tees", []):
        px = nt.get("px")
        if px and len(px) == 2 and all(math.hypot(px[0] - et["px"][0], px[1] - et["px"][1]) > 8.0 for et in existing_tees if et.get("px")):
            existing_tees.append(nt)
    existing_sigs = pparsed.setdefault("signals", [])
    sig_keys = {(norm_tag(s.get("from_tag", "")), norm_tag(s.get("to_tag", ""))) for s in existing_sigs}
    for ns in p2.get("signals", []):
        sk = (norm_tag(ns.get("from_tag", "")), norm_tag(ns.get("to_tag", "")))
        if sk not in sig_keys:
            existing_sigs.append(ns)
            sig_keys.add(sk)
    after = trace_check.check_trace(pparsed, s01_img, sx, sy, boxes150) if p2 else problems
    (run / "audit").mkdir(exist_ok=True)
    (run / "audit/trace_check.json").write_text(json.dumps({"before_pass2": problems, "after_pass2": after}, indent=2) + "\n")
    print(f"[Step 6b] trace self-check after Pass 2: {len(after)} problems left (audit/trace_check.json)", flush=True)
    all_dev_meta = list(pparsed.get("device_metadata", [])) + list(p2.get("device_metadata", []))

    # Add/override full-body equipment bboxes from the full-sheet trace
    next_idx = len(items) + 1
    for eq in pparsed.get("equipment", []):
        eb = eq.get("bbox_150dpi_px")
        etag = (eq.get("tag") or "").strip().upper()
        if not eb or len(eb) != 4 or not etag:
            continue
        bpx = [int(round(eb[0] * sx)), int(round(eb[1] * sy)), int(round(eb[2] * sx)), int(round(eb[3] * sy))]
        poly = [[int(round(q[0] * sx)), int(round(q[1] * sy))] for q in eq.get("outline_150dpi_px") or [] if len(q) == 2]
        if len(poly) >= 4:  # a body that is not a rectangle (drum with boot): its drawn outline
            bpx = [min(q[0] for q in poly), min(q[1] for q in poly), max(q[0] for q in poly), max(q[1] for q in poly)]
        else:
            poly = [[bpx[0], bpx[1]], [bpx[2], bpx[1]], [bpx[2], bpx[3]], [bpx[0], bpx[3]]]
        eid = f"s01-I{next_idx:03d}"
        next_idx += 1
        area = (eq.get("type") or "").lower() == "area"   # another plant/area box: lines leave the sheet there
        items.append({
            "id": eid, "sheet": "01", "category": "offpage" if area else "equipment",
            "tag": etag, "type": "off page connector" if area else eq.get("type") or "vessel",
            "attributes": {"full_body": True, "name": eq.get("service") or ""},
            "bbox_px": bpx,
            "outline_px": poly,
            "ports": [], "status": "OK", "hold_reason": "",
            "type_basis": "trace_v5_full_body", "confidence": "high", "source_tile": "01_150dpi_preview.png",
        })

    # Apply device_metadata (PSVs, control valves, locked valves) onto items
    for dm in all_dev_meta:
        dk = (dm.get("kind") or "").lower()
        dtag = (dm.get("tag") or "").strip()
        dpx = dm.get("px")
        dx6, dy6 = (dpx[0] * sx, dpx[1] * sy) if dpx and len(dpx) == 2 else (None, None)
        target = None
        if dtag:
            nt = norm_tag(dtag)
            for it in items:
                if norm_tag(it.get("tag", "")) == nt:
                    target = it
                    break
        if target is None and dx6 is not None:
            cands = [it for it in items if it["category"] in ("valve", "instrument")]
            if cands:
                near = min(cands, key=lambda it: math.hypot(dx6 - (it["bbox_px"][0] + it["bbox_px"][2]) * 0.5, dy6 - (it["bbox_px"][1] + it["bbox_px"][3]) * 0.5))
                if math.hypot(dx6 - (near["bbox_px"][0] + near["bbox_px"][2]) * 0.5, dy6 - (near["bbox_px"][1] + near["bbox_px"][3]) * 0.5) <= 100.0 * K:
                    target = near
        if target is None and dtag and dx6 is not None and dk in ("psv", "cv"):
            bpx = [int(round(dx6 - 18 * K)), int(round(dy6 - 18 * K)), int(round(dx6 + 18 * K)), int(round(dy6 + 18 * K))]
            target = {
                "id": f"s01-I{next_idx:03d}", "sheet": "01", "category": "valve", "tag": dtag,
                "type": "safety relief valve" if dk == "psv" else "control valve", "attributes": {},
                "bbox_px": bpx, "outline_px": [[bpx[0], bpx[1]], [bpx[2], bpx[1]], [bpx[2], bpx[3]], [bpx[0], bpx[3]]],
                "ports": [], "status": "OK", "hold_reason": "", "type_basis": "trace_v5_meta",
                "confidence": "high", "source_tile": "01_150dpi_preview.png",
            }
            next_idx += 1
            items.append(target)
        if target is not None:
            attrs = target.setdefault("attributes", {})
            if dk == "psv":
                target["category"] = "valve"
                target["type"] = "safety relief valve"
                if dtag:
                    target["tag"] = dtag
                if dm.get("set_pressure"):
                    attrs["set_pressure"] = dm["set_pressure"]
            elif dk == "cv":
                target["category"] = "valve"
                target["type"] = "control valve"
                if dtag:
                    target["tag"] = dtag
                if dm.get("fail_position"):
                    attrs["fail_position"] = dm["fail_position"]
            elif dk == "locked_valve":
                if dm.get("position_text"):
                    attrs["position_text"] = dm["position_text"]
                if dm.get("interlock"):
                    attrs["key_interlock_valves"] = dm["interlock"]

    # Add detected nozzles as canonical items
    for nz in pparsed.get("nozzles", []):
        px = nz.get("px")
        if not px or len(px) != 2:
            continue
        nx, ny = int(round(px[0] * sx)), int(round(px[1] * sy))
        nid = f"s01-I{next_idx:03d}"
        next_idx += 1
        items.append({
            "id": nid, "sheet": "01", "category": "special",
            "tag": f"{nz.get('equipment_tag', '')}-{nz.get('nozzle_tag', '')}".strip("-"),
            "type": "nozzle", "attributes": {"equipment_tag": nz.get("equipment_tag", ""), "nozzle_tag": nz.get("nozzle_tag", "")},
            "bbox_px": [nx - 12, ny - 12, nx + 12, ny + 12],
            "outline_px": [[nx - 12, ny - 12], [nx + 12, ny - 12], [nx + 12, ny + 12], [nx - 12, ny + 12]],
            "ports": [{"port": "P1", "px": [nx, ny]}], "status": "OK", "hold_reason": "",
            "type_basis": "trace_v5", "confidence": "high", "source_tile": "01_150dpi_preview.png",
        })

    # Build canonical tees
    tees_out = []
    for k, t in enumerate(pparsed.get("tees", []), start=1):
        px = t.get("px")
        if not px or len(px) != 2:
            continue
        tees_out.append({
            "tee_id": f"T{k:02d}",
            "px": [int(round(px[0] * sx)), int(round(px[1] * sy))],
            "run_line": t.get("run_line") or "",
            "branch_lines": t.get("branch_lines") or [],
            "status": "OK", "hold_reason": "",
        })

    # Prepare scaled, ink-snapped & ink-verified pipe polylines (reject hallucinated whitespace bridges!)
    raw_pipes = []
    rejected_pipes = []
    pid_map: dict[str, str] = {}
    for k, p in enumerate(pparsed.get("pipes", []), start=1):
        pts = [[int(round(pt[0] * sx)), int(round(pt[1] * sy))] for pt in p.get("polyline_150dpi_px", p.get("polyline_px", []))]
        if len(pts) < 2:
            continue
        pts = snap_polyline_to_ink(pts, s01_img, search_px=round(45 * K))
        ok_ink, ink_ratio = verify_polyline_ink(pts, s01_img, min_ratio=0.25)
        if not ok_ink:
            rejected_pipes.append({"raw_id": p.get("id"), "line_number": p.get("line_number"), "ink_ratio": ink_ratio, "pts": pts, "reason": "insufficient_dark_ink_whitespace_bridge"})
            continue
        lid = f"s01-L{len(raw_pipes) + 1:02d}"
        pid_map.setdefault(p.get("id") or lid, lid)
        raw_pipes.append({"lid": lid, "raw": p, "pts": pts, "extra_tees": []})
    if rejected_pipes:
        (run / "audit").mkdir(exist_ok=True)
        (run / "audit/rejected_hallucinated_pipes.json").write_text(json.dumps(rejected_pipes, indent=2) + "\n")
        print(f"Rejected {len(rejected_pipes)} whitespace-bridge pipe candidates (saved to audit/rejected_hallucinated_pipes.json)")

    # A traced tee names its run line: put it ON that line's ink-snapped path (the trace point can sit a few px off
    # the drawn header) and splice it into the run, so the branch joins the header and not just a nearby point.
    by_pid = {rp["raw"].get("id"): rp for rp in raw_pipes if rp["raw"].get("id")}
    for t in tees_out:
        rp = by_pid.get(t["run_line"])
        if rp:
            d, s_pos, q = pt_poly_proj(t["px"][0], t["px"][1], rp["pts"])
            if d <= 45 * K:
                t["px"], t["run_line"] = [int(round(q[0])), int(round(q[1]))], rp["lid"]
                rp["extra_tees"].append((s_pos, t["tee_id"]))

    # Endpoint nodes (nozzles, offpage using bbox-edge distance, tees)
    def build_endpoint_nodes():
        return (
            [{"id": it["id"], "px": [(it["bbox_px"][0] + it["bbox_px"][2]) * 0.5, (it["bbox_px"][1] + it["bbox_px"][3]) * 0.5], "bbox": it["bbox_px"] if it["category"] == "offpage" else None, "tol": (65.0 if it["category"] == "offpage" else 80.0) * K}
             for it in items if it.get("type") == "nozzle" or it["category"] == "offpage"]
            + [{"id": t["tee_id"], "px": t["px"], "bbox": None, "tol": 65.0 * K} for t in tees_out]
        )

    def _node_dist(ep, n):
        b = n.get("bbox")
        if b and len(b) == 4:
            dx = max(b[0] - ep[0], 0, ep[0] - b[2])
            dy = max(b[1] - ep[1], 0, ep[1] - b[3])
            return math.hypot(dx, dy)
        return math.hypot(ep[0] - n["px"][0], ep[1] - n["px"][1])

    # Sheets that draw no nozzles run lines straight onto the shell: a pipe end on (or inside) an
    # equipment outline joins that equipment, but only when no nozzle, off-page or tee claims it.
    eq_nodes = [{"id": it["id"], "px": None, "bbox": it["bbox_px"], "tol": 30.0 * K} for it in items if it["category"] == "equipment" and it.get("bbox_px")]

    def match_end(ep, ep_nodes):
        for nodes in (ep_nodes, eq_nodes):
            best = sorted((_node_dist(ep, n), n["tol"], n["id"]) for n in nodes)
            if best and best[0][0] <= best[0][1]:
                return best[0][2]
        return None

    # Auto-tee splicing: if any pipe endpoint is unmatched and lands within 60px of another pipe polyline, create a tee!
    # Two pipes that both end on one valve body (a PSV's inlet and outlet) meet at that body, not at a tee.
    end_bodies = [it["bbox_px"] for it in items if it.get("bbox_px") and (it["category"] == "valve" or (it["category"] == "special" and it.get("type") != "nozzle"))
                  and not is_tag_bubble(it, K)]
    on_body = lambda q: bodies_at(q, end_bodies, 12 * K)
    ep_nodes = build_endpoint_nodes()
    for i, rp in enumerate(raw_pipes):
        for end_idx in (0, -1):
            ep = rp["pts"][end_idx]
            if match_end(ep, ep_nodes):
                continue
            best_hit = None
            for j, other in enumerate(raw_pipes):
                if i == j or on_body(ep) & (on_body(other["pts"][0]) | on_body(other["pts"][-1])):
                    continue
                d, s_pos, qpt = pt_poly_proj(ep[0], ep[1], other["pts"])
                # the gap end -> other pipe must be drawn: a valve stub ending 30 px short of a parallel riser is a dead
                # end (R39), not a branch (0014: BFW-riser ¾" stub valve beside the blowdown riser)
                if d <= 60.0 * K and (best_hit is None or d < best_hit[0]) and (
                        d < 20 or verify_polyline_ink([list(ep), list(qpt)], s01_img, min_ratio=0.6)[0]):
                    best_hit = (d, j, s_pos, qpt)
            if best_hit:
                _, j_idx, s_pos, qpt = best_hit
                tid = f"T{max((int(t['tee_id'][1:]) for t in tees_out), default=0) + 1:02d}"  # ids have gaps (skipped tees)
                tees_out.append({
                    "tee_id": tid, "px": qpt, "run_line": raw_pipes[j_idx]["lid"],
                    "branch_lines": [rp["lid"]], "status": "OK", "hold_reason": "",
                })
                raw_pipes[j_idx]["extra_tees"].append((s_pos, tid))
                ep_nodes = build_endpoint_nodes()

    # Inline items (valve, special non-nozzle): 42 px corridor at 600 dpi (21 px at 300) around the ink-snapped polyline
    inline_nodes = [
        {"id": it["id"], "px": [(it["bbox_px"][0] + it["bbox_px"][2]) * 0.5, (it["bbox_px"][1] + it["bbox_px"][3]) * 0.5]}
        for it in items if (it["category"] == "valve" or (it["category"] == "special" and it.get("type") != "nozzle")) and not is_tag_bubble(it, K)
    ]
    # Also allow inline tee pass-through when a header passes directly over a tee (within 35 px at 600 dpi)
    tee_inline_nodes = [{"id": t["tee_id"], "px": t["px"]} for t in tees_out]

    opc_by_id = {it["id"]: it for it in items if it["category"] == "offpage"}
    pipes_out, open_ends, holds_out = [], [], []
    for rp in raw_pipes:
        lid, p, pts = rp["lid"], rp["raw"], rp["pts"]
        lno = (p.get("line_number") or "").strip()
        start_id = match_end(pts[0], ep_nodes)
        end_id = match_end(pts[-1], ep_nodes)
        tee_px = {t["tee_id"]: t["px"] for t in tees_out}
        pts = [list(tee_px[start_id]) if start_id in tee_px else pts[0]] + pts[1:-1] + [list(tee_px[end_id]) if end_id in tee_px else pts[-1]]  # branch ends AT its tee
        if start_id in opc_by_id:
            pts = clip_end_at_bbox(pts, opc_by_id[start_id]["bbox_px"], is_start=True)
        if end_id in opc_by_id:
            pts = clip_end_at_bbox(pts, opc_by_id[end_id]["bbox_px"], is_start=False)

        hits: list[tuple[float, str]] = list(rp["extra_tees"])
        for ln in inline_nodes:
            d, s_pos, _ = pt_poly_proj(ln["px"][0], ln["px"][1], pts)
            if d <= 42.0 * K:
                hits.append((s_pos, ln["id"]))
        bodies = [it for it in items if any(it["id"] == n["id"] for n in inline_nodes)]
        hits += [h for h in end_body_hits(pts, bodies, 12.0 * K, (not start_id, not end_id)) if h[1] not in {x[1] for x in hits}]
        for tn in tee_inline_nodes:
            if tn["id"] in (start_id, end_id) or tn["id"] in {x[1] for x in rp["extra_tees"]}:
                continue
            d, s_pos, _ = pt_poly_proj(tn["px"][0], tn["px"][1], pts)
            if d <= 35.0 * K:
                hits.append((s_pos, tn["id"]))
        hits.sort(key=lambda x: x[0])

        seq = []
        if start_id:
            seq.append(start_id)
        for _, iid in hits:
            if not seq or seq[-1] != iid:
                seq.append(iid)
        if end_id and (not seq or seq[-1] != end_id):
            seq.append(end_id)

        if len(seq) < 2:
            if len(seq) == 0:
                a, b = f"OE-{lid}-A", f"OE-{lid}-B"
                open_ends.append({"id": a, "px": pts[0], "description": "pipe start", "status": "HOLD", "hold_reason": "endpoint pending review"})
                open_ends.append({"id": b, "px": pts[-1], "description": "pipe end", "status": "HOLD", "hold_reason": "endpoint pending review"})
                seq = [a, b]
            else:
                b = f"OE-{lid}-B"
                open_ends.append({"id": b, "px": pts[-1], "description": "pipe end", "status": "HOLD", "hold_reason": "endpoint pending review"})
                seq = [seq[0], b]

        lf = parse_line_fields(lno, p.get("size"))
        fstat = "DRAWN" if p.get("flow_status") == "ARROW_CONFIRMED" else ("INFERRED" if p.get("flow_status") == "INFERRED" else "HOLD")
        pipes_out.append({
            "line_id": lid, "line_no": lno, "line_no_status": "OK" if lno else "HOLD",
            "line_no_basis": "trace_v5" if lno else "", "size": lf["size"],
            "fluid": lf["service_code"], "service_code": lf["service_code"],
            "spec": lf["spec"], "insulation": lf["insulation"],
            "thickness_class": p.get("thickness_class") or "main", "thickness_basis": "trace_v5", "service": "",
            "nodes": seq, "ports": {},
            "edge_sizes": [{"size": lf["size"], "status": lf["size_status"], "basis": lf["size_basis"]} for _ in range(len(seq) - 1)],
            "flow": "forward" if fstat != "HOLD" else "HOLD", "flow_status": fstat,
            "direction_basis": p.get("flow_basis") or "", "path_px": pts,
            "status": "OK" if lno else "HOLD", "hold_reason": "" if lno else "Unlabeled pipe run",
        })
        if not lno:
            holds_out.append({"id": f"H-{lid}", "px": pts[len(pts) // 2], "reason": "Unlabeled pipe run"})

    # Map off_page_connectors to nearest detected offpage item with normalized 'in'/'out' direction
    opc_items = [it for it in items if it["category"] == "offpage" and not (it.get("attributes") or {}).get("full_body")]
    opcs_out = []
    for opc in pparsed.get("off_page_connectors", []):
        px = opc.get("px")
        if not px or len(px) != 2 or not opc_items:
            continue
        ox6, oy6 = px[0] * sx, px[1] * sy
        nearest = min(opc_items, key=lambda it: math.hypot(ox6 - (it["bbox_px"][0] + it["bbox_px"][2]) * 0.5, oy6 - (it["bbox_px"][1] + it["bbox_px"][3]) * 0.5))
        raw_dir = str(opc.get("direction") or "").strip().lower()
        ndir = "in" if raw_dir in ("in", "from", "incoming") else ("out" if raw_dir in ("out", "to", "outgoing") else "HOLD")
        otag = (opc.get("tag") or nearest["tag"]).strip()
        otext = (opc.get("text") or "").strip()
        nearest.setdefault("attributes", {}).update({
            "arrow": ndir, "connector_number": otag, "text": otext,
        })
        opcs_out.append({
            "id": nearest["id"], "item_id": nearest["id"],
            "line_id": pid_map.get(opc.get("line_id") or "", ""),
            "destination": otag, "direction": ndir,
            "match": "", "text": otext or otag, "status": "OK" if ndir != "HOLD" else "HOLD",
        })
    # area boxes (another plant/unit) are off-page destinations too; no arrow, so direction stays HOLD
    for it in items:
        if it["category"] == "offpage" and (it.get("attributes") or {}).get("full_body"):
            opcs_out.append({"id": it["id"], "item_id": it["id"], "line_id": "", "destination": it["tag"],
                             "direction": "HOLD", "match": "", "text": it["tag"], "status": "OK"})

    # Map signals by tag first, then nearest instrument/valve within 200px
    tag_items = [it for it in items if it["category"] in ("instrument", "valve", "equipment", "offpage")]
    by_tag_all = collections.defaultdict(list)
    for it in tag_items:
        if it.get("tag"):
            by_tag_all[norm_tag(it["tag"])].append(it)

    def tag_near(tag, pt):  # one printed tag can sit on two items (FLOW COMPUTER in two details): take the one at this end
        c = by_tag_all.get(norm_tag(tag or ""), [])
        if len(c) < 2 or not pt:
            return c[0] if c else None
        return min(c, key=lambda it: math.hypot(pt[0] - (it["bbox_px"][0] + it["bbox_px"][2]) * 0.5, pt[1] - (it["bbox_px"][1] + it["bbox_px"][3]) * 0.5))
    sigs_out = []
    trace_pipe_ids = {p.get("id") for p in pparsed.get("pipes", []) if p.get("id")}
    dropped_taps = []
    for k, sg in enumerate(pparsed.get("signals", []), start=1):
        pts = [[int(round(pt[0] * sx)), int(round(pt[1] * sy))] for pt in sg.get("path_px", [])]
        f_it = tag_near(sg.get("from_tag"), pts[0] if pts else None)
        t_it = tag_near(sg.get("to_tag"), pts[-1] if pts else None)
        if (f_it is None or t_it is None) and (sg.get("signal_type") == "impulse_tube" or {sg.get("from_tag"), sg.get("to_tag")} & trace_pipe_ids):
            dropped_taps.append({**sg, "reason": "tube end names no item (a pipe or free text): ink_taps.py joins it from the drawn line; "
                                 "the nearest-item snap tied PI taps to check valves on 21-0011"})
            continue
        if f_it is None and len(pts) >= 2 and tag_items:
            cand = min(tag_items, key=lambda it: math.hypot(pts[0][0] - (it["bbox_px"][0] + it["bbox_px"][2]) * 0.5, pts[0][1] - (it["bbox_px"][1] + it["bbox_px"][3]) * 0.5))
            if math.hypot(pts[0][0] - (cand["bbox_px"][0] + cand["bbox_px"][2]) * 0.5, pts[0][1] - (cand["bbox_px"][1] + cand["bbox_px"][3]) * 0.5) <= 200.0 * K:
                f_it = cand
        if t_it is None and len(pts) >= 2 and tag_items:
            cand = min(tag_items, key=lambda it: math.hypot(pts[-1][0] - (it["bbox_px"][0] + it["bbox_px"][2]) * 0.5, pts[-1][1] - (it["bbox_px"][1] + it["bbox_px"][3]) * 0.5))
            if math.hypot(pts[-1][0] - (cand["bbox_px"][0] + cand["bbox_px"][2]) * 0.5, pts[-1][1] - (cand["bbox_px"][1] + cand["bbox_px"][3]) * 0.5) <= 200.0 * K:
                t_it = cand
        if f_it and t_it and f_it["id"] != t_it["id"]:
            sigs_out.append({
                "id": f"s01-S{k:02d}", "signal_type": sg.get("signal_type") or "electrical",
                "from_item": f_it["id"], "to_item": t_it["id"],
                "path_px": pts, "status": "OK", "hold_reason": "",
            })
    (run / "audit").mkdir(exist_ok=True)
    (run / "audit/trace_taps_dropped.json").write_text(json.dumps(dropped_taps, indent=1) + "\n")

    (run / "symbols/items.json").write_text(json.dumps(items, indent=2) + "\n")
    with (run / "symbols/items.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "sheet", "category", "tag", "type", "status"])
        for it in items:
            w.writerow([it["id"], it["sheet"], it["category"], it["tag"], it["type"], it["status"]])

    spec_breaks_out = []  # R28: placed on the lines by clean_and_finalize (item id resolved there from text / position)
    for k, sb in enumerate(list(pparsed.get("spec_breaks", [])) + list(p2.get("spec_breaks", [])), start=1):
        pts = sb.get("at_px") or []
        pts = [pts] if len(pts) == 2 and all(isinstance(v, (int, float)) for v in pts) else pts
        spec_breaks_out.append({"trace_id": sb.get("id") or f"SB{k:02d}", "text": sb.get("text") or "", "kind": sb.get("kind") or "",
                                "line_no": sb.get("line_no") or "", "classes_by_side": sb.get("classes_by_side") or {},
                                "at_px": [[int(round(q[0] * sx)), int(round(q[1] * sy))] for q in pts if isinstance(q, (list, tuple)) and len(q) == 2]})
    conn = {
        "sheet": "01", "job": run.name, "pipes": pipes_out, "tees": tees_out,
        "open_ends": open_ends, "signals": sigs_out, "spec_breaks": spec_breaks_out,
        "off_page_connectors": opcs_out, "leaders_not_pipes": [], "holds": holds_out,
        "conventions": {"dpi": render_dpi, "uncropped": True},
    }
    (run / "lines/connections.json").write_text(json.dumps(conn, indent=2) + "\n")
    with (run / "lines/lines.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["line_id", "line_no", "size", "flow_status", "status"])
        for p in pipes_out:
            w.writerow([p["line_id"], p["line_no"], p["size"], p["flow_status"], p["status"]])

    # Step 6c: tile trace check at 300 DPI (inline items per pipe, missed small lines, printed size callouts)
    t_tt = time.perf_counter()
    tt_cmd = ["python3", str(scripts / "tile_trace.py"), str(run), "--provider", args.provider]
    if model_for("trace"):
        tt_cmd += ["--model", model_for("trace")]
    subprocess.run(tt_cmd, check=False)
    metrics.append({"step": f"6c {args.provider} tile trace check ({len(tiles)} tiles, {render_dpi}dpi)", "provider": args.provider, "elapsed_s": round(time.perf_counter() - t_tt, 2)})

    # Step 6c (cont.): deterministic ink taps first, so R23 only pays for instruments the drawn ink cannot join
    (run / "audit/ink_taps.json").unlink(missing_ok=True)  # the two passes below append to a fresh log
    subprocess.run(["python3", str(scripts / "ink_taps.py"), str(run)], check=False)

    # Step 6c (cont.): Rule R23 Pass 3 zoomed 300 DPI recovery for any floating valves or measurement instruments
    t_r23 = time.perf_counter()
    r23_cmd = ["python3", str(scripts / "recover_floating.py"), str(run), "--provider", args.provider]
    if model_for("recover"):
        r23_cmd += ["--model", model_for("recover")]
    subprocess.run(r23_cmd, check=False)
    metrics.append({"step": f"6c {args.provider} R23 Pass 3 floating-symbol {render_dpi}dpi recovery", "provider": args.provider, "elapsed_s": round(time.perf_counter() - t_r23, 2)})

    # Step 6c (cont.): 600 DPI hold re-read of what the ink shows but no record covers (missed valves / blinds / instruments, check-valve shape)
    t_hr = time.perf_counter()
    hr_cmd = ["python3", str(scripts / "hold_reread.py"), str(run), "--provider", args.provider]
    if model_for("reread"):
        hr_cmd += ["--model", model_for("reread")]
    subprocess.run(hr_cmd, check=False)
    metrics.append({"step": f"6c {args.provider} 600dpi hold re-read", "provider": args.provider, "elapsed_s": round(time.perf_counter() - t_hr, 2)})

    # Step 6c (cont.): deterministic ink taps: each unconnected field instrument joined by its drawn tap line
    subprocess.run(["python3", str(scripts / "ink_taps.py"), str(run)], check=False)

    # Step 7: merge_pipes.py -> DEXPI 2.0.1 -> freeze -> build_pipes.py -> clean_and_finalize.py
    t0 = time.perf_counter()
    subprocess.check_call(["python3", str(scripts / "merge_pipes.py")], cwd=run)

    (run / "dexpi/graph").mkdir(parents=True, exist_ok=True)
    xml_path = run / dexpi_rel(run)
    r_dexpi = subprocess.run(["python3", str(dexpi / "tools/pipes_export.py")], cwd=run, capture_output=True, text=True)
    dexpi_ok = r_dexpi.returncode == 0 and xml_path.is_file()
    if not dexpi_ok:  # gate failed: no DEXPI deliverable (a stand-in XML would pass for DEXPI downstream)
        xml_path.unlink(missing_ok=True)
        (run / "dexpi/export_failed.md").write_text(
            f"# DEXPI export FAILED (HOLD)\n\n`pipes_export.py` exit {r_dexpi.returncode}; no `{dexpi_rel(run)}` written.\n\n"
            f"```\n{r_dexpi.stderr[-2000:]}\n```\n")
        print(f"[Step 7] DEXPI export FAILED -> dexpi/export_failed.md (no XML delivered)", flush=True)
    else:
        (run / "dexpi/export_failed.md").unlink(missing_ok=True)  # from an earlier failed run in this folder
        subprocess.run(["python3", str(dexpi / "tools/validate.py"), str(dexpi / "schema/DEXPI_XML_Schema.xsd"), str(xml_path)], cwd=run, check=False)
        subprocess.run(["python3", str(dexpi / "tools/dexpi_graph.py"), str(xml_path), str(run / "dexpi/graph"), "--compare", str(run / "model/model.json")], cwd=run, check=False)

    freeze_paths = ["model/model.json", "symbols/items.json", "lines/connections.json", "lines/lines.csv", dexpi_rel(run)]
    if (run / "dexpi/graph/dexpi_graph.json").is_file():
        freeze_paths.append("dexpi/graph/dexpi_graph.json")
    md5s = {rel: hashlib.md5((run / rel).read_bytes()).hexdigest() for rel in freeze_paths if (run / rel).is_file()}
    verdict = "PASS WITH HOLDS" if dexpi_ok else "FAIL (DEXPI export failed: dexpi/export_failed.md)"
    (run / "model/freeze.json").write_text(json.dumps({"job": run.name, "verdict": verdict, "md5": md5s}, indent=2) + "\n")

    subprocess.run(["python3", str(scripts / "build_pipes.py")], cwd=run, check=False)
    deliver = run / "deliver"
    src_cm = deliver / f"{run.name}_connectivity_model.json"
    if src_cm.is_file():
        shutil.copy2(src_cm, deliver / "connectivity_model.json")
        src_cm.unlink()
    subprocess.run(["python3", str(scripts / "clean_and_finalize.py"), str(run)], check=True)
    metrics.append({"step": "7 clean + merge + dexpi + build + connectivity + kg_html", "calls": 0, "cost": 0.0, "elapsed_s": round(time.perf_counter() - t0, 2)})
    (run / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")
    print("PIPELINE COMPLETE:", json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
