"""Model providers and CLI agent harnesses (stdlib only).

Supports:
  - Direct pid-digitization API pipelines: OpenRouter, Anthropic, OpenAI, Google Gemini, Ollama Cloud
  - CLI harnesses: Codex CLI (pipeline), Claude Code, Antigravity, OpenClaw, Hermes, OpenCode, Omp, Pi (harness)
  - Scripted mock provider (for selfcheck.py when HITL_AI_MOCK is set)
"""
import json, os, shutil, socket, subprocess, time, urllib.error, urllib.request

PROVIDERS = [
    {"id": "openrouter",  "label": "OpenRouter API (pid-digitization)",    "mode": "pipeline", "needs_key": True,  "ready": True,  "default_model": "openai/gpt-6.1-terra"},
    {"id": "codex",       "label": "Codex CLI (pid-digitization)",         "mode": "pipeline", "needs_key": False, "ready": True,  "default_model": "", "cli": "codex"},
    {"id": "anthropic",   "label": "Anthropic API (pid-digitization)",     "mode": "pipeline", "needs_key": True,  "ready": True,  "default_model": "claude-opus-5-5"},
    {"id": "fableai",     "label": "FableAI gateway, Anthropic API (~/.fableaiapi)", "mode": "pipeline", "needs_key": False, "ready": True, "default_model": "claude-opus-5-5"},
    {"id": "openai",      "label": "OpenAI API (pid-digitization)",        "mode": "pipeline", "needs_key": True,  "ready": True,  "default_model": "gpt-5.4"},
    {"id": "gemini",      "label": "Google Gemini API (pid-digitization)", "mode": "pipeline", "needs_key": True,  "ready": True,  "default_model": "gemini-2.5-pro"},
    {"id": "ollama_cloud", "label": "Ollama Cloud API (pid-digitization)", "mode": "pipeline", "needs_key": True,  "ready": True,  "default_model": "gemma4:31b"},
    {"id": "claude_cli",  "label": "Claude Code CLI harness",              "mode": "harness",  "needs_key": False, "ready": True,  "default_model": "", "cli": "claude"},
    {"id": "antigravity", "label": "Antigravity CLI harness",              "mode": "harness",  "needs_key": False, "ready": True,  "default_model": "", "cli": "agy"},
    {"id": "openclaw", "label": "OpenClaw CLI harness", "mode": "harness", "needs_key": False, "ready": True, "default_model": "", "cli": "openclaw"},
    {"id": "hermes", "label": "Hermes CLI harness", "mode": "harness", "needs_key": False, "ready": True, "default_model": "", "cli": "hermes"},
    {"id": "opencode", "label": "OpenCode CLI harness", "mode": "harness", "needs_key": False, "ready": True, "default_model": "", "cli": "opencode"},
    {"id": "omp", "label": "Omp CLI harness", "mode": "harness", "needs_key": False, "ready": True, "default_model": "", "cli": "omp"},
    {"id": "pi", "label": "Pi CLI harness", "mode": "harness", "needs_key": False, "ready": True, "default_model": "", "cli": "pi"},
]
THINKING = ("off", "low", "medium", "high")
STEPS = ("crop", "metadata", "symbols", "trace", "recover", "reread")   # skill steps that can run on their own model (skills/*/scripts/model_select.py)
ANTHROPIC = "https://api.anthropic.com/v1/"
OPENROUTER = "https://openrouter.ai/api/v1/"
OLLAMA_CLOUD = "https://ollama.com/v1/"
RETRY = (429, 500, 502, 503, 504, 529)


class ProviderError(RuntimeError):
    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.code = code


def provider_list():
    """Return providers with live availability (`ready`) for CLI harnesses."""
    out = []
    for p in PROVIDERS:
        item = dict(p)
        if item.get("cli"):
            item["ready"] = bool(shutil.which(item["cli"]))
        out.append(item)
    return out


def get_provider(pid):
    return next((p for p in provider_list() if p["id"] == pid), None)


def _http(url, headers, body=None, timeout=600):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers}, method="POST" if body is not None else "GET")
    for wait in (0, 2, 6, 15, 30):
        if wait:
            time.sleep(wait)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            if e.code in RETRY and wait < 30:
                continue
            try:
                msg = (json.loads(raw).get("error") or {}).get("message") or raw
            except ValueError:
                msg = raw
            raise ProviderError(f"Provider HTTP {e.code}: {msg[:400]}", e.code) from None
        except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as e:
            if wait < 30:
                continue
            raise ProviderError(f"Could not reach provider: {e}") from None


# ---------- Anthropic (and the fableai gateway: same Messages API, Bearer token, own base URL) ----------
def _fableai(name):
    """ANTHROPIC_BASE_URL / ANTHROPIC_AUTH_TOKEN from ~/.fableaiapi (KEY="value" lines); the file wins over the
    environment, which may hold another ANTHROPIC_BASE_URL (Claude Code's own)."""
    f = os.path.expanduser("~/.fableaiapi")
    for line in open(f, encoding="utf-8").read().splitlines() if os.path.isfile(f) else []:
        k, _, v = line.strip().removeprefix("export ").partition("=")
        if k.strip() == name and v.strip():
            return v.strip().strip("'\"")
    if not os.environ.get(name, "").strip():
        raise ProviderError(f"{name} not found in ~/.fableaiapi or environment")
    return os.environ[name].strip()


def _anth_base(cfg):
    return _fableai("ANTHROPIC_BASE_URL").rstrip("/") + "/v1/" if cfg.get("provider") == "fableai" else ANTHROPIC


def _anth_headers(cfg):
    if cfg.get("provider") == "fableai":
        return {"Authorization": "Bearer " + _fableai("ANTHROPIC_AUTH_TOKEN"), "anthropic-version": "2023-06-01"}
    return {"x-api-key": cfg["key"], "anthropic-version": "2023-06-01"}


def _anth_thinking(cfg):
    t, m = cfg.get("thinking") or "medium", cfg.get("model") or ""
    if t == "off":
        return {}
    if any(x in m for x in ("4-6", "4-7", "5-5", "opus-4-6", "sonnet-4-6")):
        return {"thinking": {"type": "adaptive"}, "output_config": {"effort": t}}
    return {"thinking": {"type": "enabled", "budget_tokens": {"low": 2048, "medium": 6000, "high": 12000}[t]}}


def _anthropic_chat(cfg, system, messages, tools, max_tokens):
    body = {"model": cfg["model"], "max_tokens": max_tokens,
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": messages, **_anth_thinking(cfg)}
    if tools:
        body["tools"] = tools
    r = _http(_anth_base(cfg) + "messages", _anth_headers(cfg), body)
    u = r.get("usage") or {}
    return {"content": r.get("content") or [], "stop": r.get("stop_reason") or "end_turn",
            "usage": {"in": u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0),
                      "out": u.get("output_tokens", 0)}}


def _anthropic_models(cfg):
    return [m["id"] for m in _http(_anth_base(cfg) + "models?limit=100", _anth_headers(cfg)).get("data", [])]


# ---------- OpenRouter / Ollama Cloud (OpenAI Chat Completions wire) ----------
def _or_headers(cfg):
    return {"Authorization": "Bearer " + cfg["key"], "X-Title": "GCME-PID-Digitization"}


def _ollama_headers(cfg):
    return {"Authorization": "Bearer " + cfg["key"]}


def _oai_messages(system, messages, cache=True, replay_extra=("reasoning", "reasoning_details")):
    """Translate the internal Anthropic-shaped message history to Chat Completions format.
    Assistant turns that came from the wire replay their verbatim response message
    (the `openai_message` block), so reasoning details stay attached to their tool calls."""
    head = {"type": "text", "text": system}
    if cache:
        head["cache_control"] = {"type": "ephemeral"}
    out = [{"role": "system", "content": [head]}]
    img = lambda b: {"type": "image_url", "image_url": {"url": "data:%s;base64,%s" % (b["source"]["media_type"], b["source"]["data"])}}
    for m in messages:
        raw = next((b["message"] for b in m["content"] if b.get("type") == "openai_message"), None)
        if raw:
            out.append({k: v for k, v in raw.items() if k in ("role", "content", "tool_calls", *replay_extra)})
        elif m["role"] == "assistant":
            calls = [{"id": b["id"], "type": "function", "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {})}} for b in m["content"] if b.get("type") == "tool_use"]
            out.append({"role": "assistant", "content": "\n".join(b["text"] for b in m["content"] if b.get("type") == "text") or None, **({"tool_calls": calls} if calls else {})})
        else:
            images, parts = [], []
            for b in m["content"]:
                if b.get("type") == "tool_result":
                    out.append({"role": "tool", "tool_call_id": b["tool_use_id"], "content": "\n".join(x["text"] for x in b["content"] if x.get("type") == "text") or "(no text)"})
                    images += [img(x) for x in b["content"] if x.get("type") == "image"]
                elif b.get("type") == "image":
                    parts.append(img(b))
                elif b.get("type") == "text":
                    parts.append({"type": "text", "text": b["text"]})
            if images:
                parts = [{"type": "text", "text": "Image(s) returned by the tool call(s) above:"}] + images + parts
            if parts:
                out.append({"role": "user", "content": parts})
    return out


def _oai_chat(base, headers, cfg, system, messages, tools, max_tokens, cache=True, replay_extra=("reasoning", "reasoning_details")):
    body = {"model": cfg["model"], "max_tokens": max_tokens, "messages": _oai_messages(system, messages, cache=cache, replay_extra=replay_extra),
            "reasoning": {"effort": {"off": "none"}.get(cfg.get("thinking"), cfg.get("thinking") or "medium")}}
    if tools:
        body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}} for t in tools]
    try:
        r = _http(base + "chat/completions", headers, body)
    except ProviderError as e:   # models without a reasoning control, or where it cannot be switched off
        if e.code != 400 or "reasoning" not in str(e).lower():
            raise
        body.pop("reasoning")
        r = _http(base + "chat/completions", headers, body)
    if r.get("error") or not r.get("choices"):   # OpenRouter can answer 200 with an error body
        raise ProviderError(str((r.get("error") or {}).get("message") or "The provider returned no answer.")[:400])
    ch = r["choices"][0]
    msg = ch.get("message") or {}
    content = [{"type": "text", "text": msg["content"]}] if isinstance(msg.get("content"), str) and msg["content"].strip() else []
    for c in msg.get("tool_calls") or []:
        try:
            args = json.loads(c["function"].get("arguments") or "{}")
        except ValueError:
            args = None
        content.append({"type": "tool_use", "id": c["id"], "name": c["function"]["name"], "input": args if isinstance(args, dict) else {"_invalid_arguments": str(c["function"].get("arguments"))[:200]}})
    content.append({"type": "openai_message", "message": {k: v for k, v in msg.items() if k in ("role", "content", "tool_calls", "reasoning", "reasoning_details")}})
    fin, u = ch.get("finish_reason"), r.get("usage") or {}
    stop = "tool_use" if msg.get("tool_calls") else {"length": "max_tokens", "content_filter": "refusal"}.get(fin, "end_turn")
    return {"content": content, "stop": stop, "usage": {"in": u.get("prompt_tokens", 0), "out": u.get("completion_tokens", 0)}}


def _or_chat(cfg, system, messages, tools, max_tokens):
    return _oai_chat(OPENROUTER, _or_headers(cfg), cfg, system, messages, tools, max_tokens)


def _or_models(cfg):
    return sorted(m["id"] for m in _http(OPENROUTER + "models", _or_headers(cfg)).get("data", []))


def _ollama_chat(cfg, system, messages, tools, max_tokens):
    return _oai_chat(OLLAMA_CLOUD, _ollama_headers(cfg), cfg, system, messages, tools, max_tokens, cache=False, replay_extra=())


def _ollama_models(cfg):
    return sorted(m["id"] for m in _http(OLLAMA_CLOUD + "models", _ollama_headers(cfg)).get("data", []))


# ---------- OpenAI / Gemini lightweight API pings & model lists ----------
def _openai_chat(cfg, system, messages, tools, max_tokens):
    body = {"model": cfg["model"], "messages": [{"role": "system", "content": system}, {"role": "user", "content": "ping"}]}
    r = _http("https://api.openai.com/v1/chat/completions", {"Authorization": "Bearer " + cfg["key"]}, body)
    ch = (r.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    u = r.get("usage") or {}
    return {"content": [{"type": "text", "text": msg.get("content") or ""}], "stop": "end_turn",
            "usage": {"in": u.get("prompt_tokens", 0), "out": u.get("completion_tokens", 0)}}


def _openai_models(cfg):
    r = _http("https://api.openai.com/v1/models", {"Authorization": "Bearer " + cfg["key"]})
    return sorted(m["id"] for m in (r.get("data") or []) if any(k in m["id"] for k in ("gpt-", "o3", "o4", "codex")))


def _gemini_chat(cfg, system, messages, tools, max_tokens):
    m = (cfg["model"] or "gemini-2.5-pro").removeprefix("models/")
    body = {"contents": [{"parts": [{"text": system + "\n\nping"}]}]}
    r = _http(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent?key={cfg['key']}", {}, body)
    parts = (r.get("candidates") or [{}])[0].get("content", {}).get("parts") or []
    txt = "\n".join(p.get("text", "") for p in parts if "text" in p)
    u = r.get("usageMetadata") or {}
    return {"content": [{"type": "text", "text": txt}], "stop": "end_turn",
            "usage": {"in": u.get("promptTokenCount", 0), "out": u.get("candidatesTokenCount", 0)}}


def _gemini_models(cfg):
    r = _http(f"https://generativelanguage.googleapis.com/v1beta/models?key={cfg['key']}", {})
    return sorted(m["name"].removeprefix("models/") for m in (r.get("models") or [])
                  if "generateContent" in (m.get("supportedGenerationMethods") or []))


# ---------- Scripted mock (tests) ----------
def _mock_chat(cfg, system, messages, tools, max_tokens):
    """Scripted stand-in for tests: cfg["script"] is a list of content-block lists, used in order."""
    content = cfg["script"].pop(0) if cfg.get("script") else [{"type": "text", "text": "done"}]
    return {"content": content, "stop": "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn", "usage": {"in": 100, "out": 10}}


def chat(cfg, system, messages, tools, max_tokens=16000):
    p = cfg.get("provider")
    if p in ("anthropic", "fableai"):
        return _anthropic_chat(cfg, system, messages, tools, max_tokens)
    if p == "openrouter":
        return _or_chat(cfg, system, messages, tools, max_tokens)
    if p == "openai":
        return _openai_chat(cfg, system, messages, tools, max_tokens)
    if p == "gemini":
        return _gemini_chat(cfg, system, messages, tools, max_tokens)
    if p == "ollama_cloud":
        return _ollama_chat(cfg, system, messages, tools, max_tokens)
    if p == "mock":
        return _mock_chat(cfg, system, messages, tools, max_tokens)
    raise ValueError(f"Provider {p!r} is not available yet.")


def test_connection(cfg):
    """Verify either an API provider (ping) or a CLI harness (--version)."""
    p = cfg.get("provider")
    meta = get_provider(p)
    if meta and meta.get("cli"):
        exe = shutil.which(meta["cli"])
        if not exe:
            raise RuntimeError(f"CLI tool '{meta['cli']}' was not found on PATH.")
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, encoding="utf-8", timeout=10)
        ver = (out.stdout or out.stderr or "").strip().splitlines()
        return {"ok": True, "reply": f"{meta['cli']} ready ({ver[0] if ver else exe})", "usage": {}}
    r = chat(cfg, "Reply with the single word OK.", [{"role": "user", "content": [{"type": "text", "text": "ping"}]}], [], max_tokens=2000)
    return {"ok": True, "reply": " ".join(x.get("text", "") for x in r["content"] if x.get("type") == "text")[:200], "usage": r["usage"]}


def models(cfg):
    p = cfg.get("provider")
    if p in ("anthropic", "fableai"):
        return _anthropic_models(cfg)
    if p == "openrouter":
        return _or_models(cfg)
    if p == "openai":
        return _openai_models(cfg)
    if p == "gemini":
        return _gemini_models(cfg)
    if p == "ollama_cloud":
        return _ollama_models(cfg)
    if p == "codex":
        return ["gpt-5.4", "gpt-5.3-codex"]
    if p == "claude_cli":
        return ["opus", "sonnet"]
    if p in ("antigravity", "openclaw", "hermes", "opencode", "omp", "pi"):
        return []   # these pick their own configured model; the Model box is an optional override
    if p == "mock":
        return ["mock-1"]
    raise ValueError(f"Provider {p!r} is not available yet.")
