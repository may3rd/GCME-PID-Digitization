"""Per-step model choice for the API pipelines. Default = the model the caller is running on (no built-in default).

Order, first non-empty wins:  --step-model STEP=MODEL  >  RUN/model_config.json "steps"  >  --model  >
RUN/model_config.json "default"  >  env GARNET_MODEL  >  "" (no model: the pipelines stop and ask).
RUN/model_config.json: {"default": "", "steps": {"symbols": "claude-sonnet-5-5", ...}}  (a versioned run input).
STEPS that call a model from a script: symbols, trace, recover, reread (hold_reread.py). crop and metadata are in-session reads: when
the caller is an agent, a step model other than its own means delegating that read to a sub-agent on that model."""
import json
import os
from pathlib import Path

STEPS = ("crop", "metadata", "symbols", "trace", "recover", "reread")


def chooser(run_dir, cli_default="", cli_steps=()):
    cli = {}
    for s in cli_steps or ():
        k, _, v = s.partition("=")
        if k.strip() not in STEPS or not v.strip():
            raise SystemExit(f"--step-model {s!r}: expected STEP=MODEL, STEP one of {', '.join(STEPS)}")
        cli[k.strip()] = v.strip()
    f = Path(run_dir) / "model_config.json"
    cfg = json.loads(f.read_text()) if f.is_file() else {}
    steps = cfg.get("steps") or {}
    bad = sorted(set(steps) - set(STEPS))
    if bad:
        raise SystemExit(f"{f}: unknown step(s) {bad}; allowed {list(STEPS)}")

    def model_for(step):
        assert step in STEPS, step
        return (cli.get(step) or str(steps.get(step) or "").strip() or (cli_default or "").strip()
                or str(cfg.get("default") or "").strip() or os.environ.get("GARNET_MODEL", "").strip())
    return model_for


if __name__ == "__main__":
    import tempfile
    os.environ.pop("GARNET_MODEL", None)
    with tempfile.TemporaryDirectory() as d:
        assert chooser(d)("symbols") == ""                                   # nothing set: caller must ask the user
        os.environ["GARNET_MODEL"] = "env-m"
        assert chooser(d)("trace") == "env-m"
        assert chooser(d, "cli-m")("trace") == "cli-m"                       # --model beats env
        Path(d, "model_config.json").write_text(json.dumps({"default": "cfg-m", "steps": {"trace": "cfg-trace"}}))
        m = chooser(d, "cli-m", ["symbols=cli-sym"])
        assert (m("symbols"), m("trace"), m("recover")) == ("cli-sym", "cfg-trace", "cli-m")
        assert chooser(d)("recover") == "cfg-m"                              # config default beats env
        for bad in (["nope=x"], ["trace="]):
            try:
                chooser(d, "", bad); raise AssertionError(bad)
            except SystemExit:
                pass
    print("model_select self-check OK")
