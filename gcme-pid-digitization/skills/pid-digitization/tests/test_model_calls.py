"""call_vision_provider: no default model, retry then raise, cacheable prompt split. Run: python3 tests/test_model_calls.py"""
import sys
import urllib.error
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import run_pipeline as rtp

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

calls.clear()
import http.client
def dropped(*a, **k):
    calls.append(1)
    if len(calls) == 1:
        raise http.client.RemoteDisconnected("closed")
    return {"parsed": {}, "usage": {}, "elapsed_s": 0}
rtp.call_openrouter = dropped
rtp.call_vision_provider("openrouter", "k", "p", img, model="m")
assert calls == [1, 1]                                                   # dropped connection is retried

f = rtp.parse_line_fields('4"-SC40-66-057006-MS13-H', None)
assert (f["size"], f["service_code"], f["spec"], f["insulation"]) == ("4", "SC40", "MS13", "H"), f
f = rtp.parse_line_fields('¾"-P-25-0001-A1A', None)
assert (f["size"], f["service_code"], f["spec"]) == ("¾", "P", "A1A"), f   # leading-fraction size

c = rtp._anthropic_content("STATIC<<<DYNAMIC>>>tail", "b64")
assert c[0] == {"type": "text", "text": "STATIC", "cache_control": {"type": "ephemeral"}} and c[1]["type"] == "image" and c[2]["text"] == "tail"
assert "cache_control" not in str(rtp._anthropic_content("one-off", "b64"))
tmpl = (Path(rtp.__file__).parents[1] / "references/symbol-detection-prompt.md").read_text()
assert "{{" not in tmpl.split(rtp.CACHE_SPLIT)[0]                        # nothing per-tile before the cache split
import io, json, os, tempfile  # fableai: settings from ~/.fableaiapi (file beats env), Bearer auth, own base URL
home = tempfile.mkdtemp()
Path(home, ".fableaiapi").write_text('ANTHROPIC_BASE_URL="https://gw.example/"\nexport ANTHROPIC_AUTH_TOKEN=tok\n')
os.environ.update(HOME=home, ANTHROPIC_BASE_URL="https://other.example")
assert rtp.fableai_setting("ANTHROPIC_BASE_URL") == "https://gw.example/" and rtp.fableai_setting("ANTHROPIC_AUTH_TOKEN") == "tok"
sent = []
rtp.urllib.request.urlopen = lambda req, timeout: sent.append(req) or io.BytesIO(json.dumps({"content": [{"type": "text", "text": "{}"}]}).encode())
rtp.call_fableai("", "p", img, model="m")
assert sent[0].full_url == "https://gw.example/v1/messages" and sent[0].get_header("Authorization") == "Bearer tok"
assert not sent[0].get_header("X-api-key")
print("model calls OK")
