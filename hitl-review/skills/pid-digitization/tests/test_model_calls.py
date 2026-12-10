"""call_vision_provider: no default model, retry then raise, cacheable prompt split. Run: python3 tests/test_model_calls.py"""
import sys
import urllib.error
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import run_terra_pipeline as rtp

rtp.time.sleep = lambda s: None
img = Path(__file__)

try:  # no model -> refuse before any call
    rtp.call_vision_provider("openrouter", "k", "p", img, model="")
    raise AssertionError("expected SystemExit")
except SystemExit:
    pass

calls = []
def flaky(api_key, prompt, img_path, high_reasoning=False, model=""):
    calls.append(prompt)
    if len(calls) < 3:
        raise urllib.error.HTTPError("u", 429, "rate", {}, None)
    return {"parsed": {"detections": []}, "usage": {}, "elapsed_s": 0}
rtp.call_openrouter = flaky
assert rtp.call_vision_provider("openrouter", "k", "A<<<DYNAMIC>>>B", img, model="m")["parsed"] == {"detections": []}
assert len(calls) == 3 and calls[0] == "AB"                              # retried 429; marker stripped for non-Anthropic

calls.clear()
def bad(*a, **k):
    calls.append(1)
    raise urllib.error.HTTPError("u", 400, "bad", {}, None)
rtp.call_openrouter = bad
try:
    rtp.call_vision_provider("openrouter", "k", "p", img, model="m")
    raise AssertionError("expected HTTPError")
except urllib.error.HTTPError:
    assert calls == [1]                                                  # 4xx is not retried

c = rtp._anthropic_content("STATIC<<<DYNAMIC>>>tail", "b64")
assert c[0] == {"type": "text", "text": "STATIC", "cache_control": {"type": "ephemeral"}} and c[1]["type"] == "image" and c[2]["text"] == "tail"
assert "cache_control" not in str(rtp._anthropic_content("one-off", "b64"))
tmpl = (Path(rtp.__file__).parents[1] / "references/symbol-detection-prompt.md").read_text()
assert "{{" not in tmpl.split(rtp.CACHE_SPLIT)[0]                        # nothing per-tile before the cache split
print("model calls OK")
