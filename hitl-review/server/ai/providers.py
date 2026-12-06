"""Model providers over plain HTTPS (urllib), one common shape.

Messages use the Anthropic block shape everywhere: text, image, tool_use {id, name, input},
tool_result {tool_use_id, content, is_error}. chat() returns {"content": [blocks], "stop": str, "usage": {"in", "out"}}.
Raw HTTP on purpose: the app is stdlib-only and must talk to several providers. The key lives in cfg["key"] and
is only ever put in a request header.
"""
import json, time, urllib.error, urllib.request

from . import claudecode

PROVIDERS = [  # ready=False: adapter not built yet (plan phase 6)
    {"id": "anthropic", "label": "Anthropic (Claude)", "ready": True, "default_model": "claude-opus-5-5"},
    {"id": "openrouter", "label": "OpenRouter", "ready": True, "default_model": "anthropic/claude-opus-5.5"},
    # Claude Code CLI on the server PC runs the plugin itself (server/ai/claudecode.py); key optional: without one its own login pays
    {"id": "claude_code", "label": "Claude Code (claude CLI on the server)", "ready": bool(claudecode.binary()), "default_model": "opus", "harness": True, "keyOptional": True},
    {"id": "openai", "label": "OpenAI", "ready": False},
    {"id": "gemini", "label": "Google Gemini", "ready": False},
    {"id": "openai_compat", "label": "OpenAI-compatible URL", "ready": False},
]
THINKING = ("off", "low", "medium", "high")
ANTHROPIC = "https://api.anthropic.com/v1/"
VERSION = "2026-10-21"
OPENROUTER = "https://openrouter.ai/api/v1/"


class ProviderError(RuntimeError):   # RuntimeError: the API layer reports it as a 400 with the message
    def __init__(self, msg, code=0):
        super().__init__(msg)
        self.code = code


def _http(url, headers, body=None, timeout=600):
    """One JSON request. Retries 429 / 5xx / network errors with backoff; other errors raise ProviderError."""
    data = None if body is None else json.dumps(body).encode("utf-8")
    for attempt in range(5):
        try:
            req = urllib.request.Request(url, data=data, headers={**headers, "content-type": "application/json"}, method="POST" if data else "GET")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                msg = json.loads(raw).get("error", {}).get("message") or raw
            except (ValueError, AttributeError):
                msg = raw
            if e.code in (429, 500, 502, 503, 504, 529) and attempt < 4:
                time.sleep(min(60, float(e.headers.get("retry-after") or 2 ** attempt * 2)))
                continue
            raise ProviderError({401: "The API key was rejected.", 403: "The API key is not allowed to use this."}.get(e.code, f"{e.code}: {msg[:400]}"), e.code)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt < 4:
                time.sleep(2 ** attempt * 2)
                continue
            raise ProviderError(f"Could not reach the provider: {e}")


def _anthropic_headers(cfg):
    return {"x-api-key": cfg["key"], "anthropic-version": VERSION}


def _anthropic_chat(cfg, system, messages, tools, max_tokens):
    body = {"model": cfg["model"], "max_tokens": max_tokens, "system": system, "messages": messages, **({"tools": tools} if tools else {}),
            "cache_control": {"type": "ephemeral"},   # the agent loop resends a growing prefix: cache it
            "thinking": {"type": "adaptive"},
            # thinking cannot be switched off on current Claude models; "off" asks for the least effort instead
            "output_config": {"effort": {"off": "low"}.get(cfg.get("thinking"), cfg.get("thinking") or "medium")}}
    try:
        r = _http(ANTHROPIC + "messages", _anthropic_headers(cfg), body)
    except ProviderError as e:   # older models reject adaptive thinking / effort: send the plain request once
        if e.code != 400 or not any(w in str(e) for w in ("thinking", "effort", "output_config")):
            raise
        body.pop("thinking")
        body.pop("output_config")
        r = _http(ANTHROPIC + "messages", _anthropic_headers(cfg), body)
    u = r.get("usage", {})
    return {"content": r.get("content", []), "stop": r.get("stop_reason"),
            "usage": {"in": u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0) + u.get("cache_read_input_tokens", 0), "out": u.get("output_tokens", 0)}}


# ---------- OpenRouter (OpenAI chat-completions shape)
def _or_headers(cfg):
    return {"Authorization": "Bearer " + cfg["key"], "X-Title": "HITL-Review"}


def _or_messages(system, messages):
    """Common blocks -> chat-completions messages. Tool results become `tool` messages; images a tool returned follow in
    one user message, because tool messages carry text only. An assistant turn is replayed exactly as the provider sent it
    (the `openai_message` block), so reasoning details stay attached to their tool calls."""
    out = [{"role": "system", "content": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]}]
    img = lambda b: {"type": "image_url", "image_url": {"url": "data:%s;base64,%s" % (b["source"]["media_type"], b["source"]["data"])}}
    for m in messages:
        raw = next((b["message"] for b in m["content"] if b.get("type") == "openai_message"), None)
        if raw:
            out.append(raw)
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


def _or_chat(cfg, system, messages, tools, max_tokens):
    body = {"model": cfg["model"], "max_tokens": max_tokens, "messages": _or_messages(system, messages),
            "reasoning": {"effort": {"off": "none"}.get(cfg.get("thinking"), cfg.get("thinking") or "medium")}}
    if tools:
        body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}} for t in tools]
    try:
        r = _http(OPENROUTER + "chat/completions", _or_headers(cfg), body)
    except ProviderError as e:   # models without a reasoning control, or where it cannot be switched off
        if e.code != 400 or "reasoning" not in str(e).lower():
            raise
        body.pop("reasoning")
        r = _http(OPENROUTER + "chat/completions", _or_headers(cfg), body)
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


def _or_models(cfg):
    """Models that can do this job: tool calling and image input (when the listing says so)."""
    out = []
    for m in _http(OPENROUTER + "models", _or_headers(cfg)).get("data", []):
        sp, mods = m.get("supported_parameters"), (m.get("architecture") or {}).get("input_modalities")
        if (sp is None or "tools" in sp) and (mods is None or "image" in mods):
            out.append(m["id"])
    return sorted(out)


def _mock_chat(cfg, system, messages, tools, max_tokens):
    """Scripted stand-in for tests: cfg["script"] is a list of content-block lists, used in order."""
    content = cfg["script"].pop(0) if cfg.get("script") else [{"type": "text", "text": "done"}]
    return {"content": content, "stop": "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn", "usage": {"in": 100, "out": 10}}


def chat(cfg, system, messages, tools, max_tokens=16000):
    p = cfg.get("provider")
    if p == "anthropic":
        return _anthropic_chat(cfg, system, messages, tools, max_tokens)
    if p == "openrouter":
        return _or_chat(cfg, system, messages, tools, max_tokens)
    if p == "mock":
        return _mock_chat(cfg, system, messages, tools, max_tokens)
    raise ProviderError(f"The {p} provider is not available yet.")


def models(cfg):
    """Model ids the key can use."""
    if cfg.get("provider") == "anthropic":
        return [m["id"] for m in _http(ANTHROPIC + "models?limit=100", _anthropic_headers(cfg)).get("data", [])]
    if cfg.get("provider") == "openrouter":
        return _or_models(cfg)
    if cfg.get("provider") == "mock":
        return ["mock-1"]
    if cfg.get("provider") == "claude_code":
        return claudecode.MODELS
    raise ProviderError(f"The {cfg.get('provider')} provider is not available yet.")
