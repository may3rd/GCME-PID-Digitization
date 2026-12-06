"""The agent loop: call the model, run the tools it asks for, repeat until it answers in plain text.

The lead agent can delegate to sub-agents (their own conversation, same job folder, same limits and counters).
History is append-only: current Claude models tie their thinking blocks to an unedited conversation.
# ponytail: no context trimming; a reader that views hundreds of tiles grows its context until the 900k guard
# stops it. Upgrade path: the provider's own context editing (clear old tool results) rather than editing history here.
"""
import threading

from . import prompts, providers
from .tools import Toolbox, ToolError

MAX_CONTEXT = 900_000


class Stop(Exception):
    """The run ends early: reason is cancelled | limit | refused."""
    def __init__(self, reason, detail=""):
        super().__init__(detail or reason)
        self.reason, self.detail = reason, detail


class Ctx:
    def __init__(self, cfg, job, plugin, max_turns=400, max_tokens=20_000_000, log=None, on_phase=None):
        self.cfg, self.job, self.plugin = cfg, job, plugin
        self.max_turns, self.max_tokens = max_turns, max_tokens
        self.log = log or (lambda kind, **k: None)
        self.on_phase = on_phase or (lambda n: None)
        self.cancel = threading.Event()
        self.usage = {"in": 0, "out": 0, "turns": 0}

    def guard(self):
        if self.cancel.is_set():
            raise Stop("cancelled")
        if self.usage["turns"] >= self.max_turns:
            raise Stop("limit", f"turn limit reached ({self.max_turns})")
        if self.usage["in"] + self.usage["out"] >= self.max_tokens:
            raise Stop("limit", f"token limit reached ({self.max_tokens})")


def _text(content):
    return "\n".join(b.get("text", "") for b in content if b.get("type") == "text").strip()


def run_agent(ctx, role, task, depth=0):
    """Run one agent to its final text answer."""
    sub = (lambda r, t: run_agent(ctx, r, t, depth + 1)) if depth == 0 else None
    tb = Toolbox(ctx.job, ctx.plugin, on_phase=ctx.on_phase, delegate=sub)
    system, tools = prompts.system(ctx.plugin, role), tb.specs()
    msgs = [{"role": "user", "content": [{"type": "text", "text": task}]}]
    ctx.log("start", agent=role, text=task)
    while True:
        ctx.guard()
        r = providers.chat(ctx.cfg, system, msgs, tools)
        ctx.usage["turns"] += 1
        ctx.usage["in"] += r["usage"]["in"]
        ctx.usage["out"] += r["usage"]["out"]
        ctx.log("usage", **ctx.usage)
        msgs.append({"role": "assistant", "content": r["content"]})
        if _text(r["content"]):
            ctx.log("say", agent=role, text=_text(r["content"]))
        if r["stop"] == "refusal":
            raise Stop("refused", "The model declined this request.")
        if r["usage"]["in"] > MAX_CONTEXT:
            raise Stop("limit", f"{role} filled its context window")
        uses = [b for b in r["content"] if b.get("type") == "tool_use"]
        if not uses:
            if r["stop"] == "max_tokens":   # cut off mid-answer: let it continue
                msgs.append({"role": "user", "content": [{"type": "text", "text": "Continue."}]})
                continue
            ctx.log("end", agent=role)
            return _text(r["content"]) or "(no report)"
        results = []
        for u in uses:   # all results go back in one user message
            ctx.guard()
            ctx.log("tool", agent=role, name=u["name"], input=u.get("input"))
            try:
                out, err = tb.call(u["name"], u.get("input") or {}), False
            except ToolError as e:
                out, err = [{"type": "text", "text": f"Error: {e}"}], True
            ctx.log("result", agent=role, name=u["name"], error=err, text=_text(out))
            results.append({"type": "tool_result", "tool_use_id": u["id"], "content": out, **({"is_error": True} if err else {})})
        msgs.append({"role": "user", "content": results})
