"""llm_api_probe: the /api/llm/* routes (api-providers P4), no bridge, no network.

FastAPI's TestClient on JUST the llm_api router, with SOVEREIGN_CLOUD_UPSTREAM
pointed at a tiny fake upstream, and every store (keys, machine settings) in a
temp dir so a real key or setting is never touched. Checks: state shape and no
key leak, key shape 400s, key-check ok / bad_key / no_credit with NO bridge
running (Claude and NanoGPT), the open-url allowlist, the model lookup.
"""
import json
import os
import socket
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

work = tempfile.mkdtemp(prefix="llm_api_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.gettempdir())
os.environ["SOVEREIGN_API_KEYS_FILE"] = os.path.join(work, "API_KEYS.json")
os.environ["SOVEREIGN_API_KEY_FILE"] = os.path.join(work, "none.txt")
os.environ["SOVEREIGN_WORLDS_DIR"] = work
os.environ["SOVEREIGN_LLM"] = "nanogpt"
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ.pop("NANOGPT_API_KEY", None)

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  PASS {name}")
    else:
        failed += 1
        print(f"  FAIL {name} {detail}")


MODELS = [{"id": "vendor/fancy-1", "name": "Fancy One",
           "pricing": {"prompt": 1.0, "completion": 3.0},
           "capabilities": {"structured_output": True}}]


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._send(200, {"data": MODELS})

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        key = (self.headers.get("x-api-key") or self.headers.get("Authorization") or "").replace("Bearer ", "")
        anth = "/messages" in self.path
        code = {"badkey": 401, "broke": 402}.get(key.split("-")[-1], 200)
        if code != 200:
            msg = "invalid api key" if code == 401 else "Insufficient balance"
            return self._send(code, {"type": "error", "error": {"type": "api_error", "message": msg}}
                              if anth else {"error": {"message": msg}})
        if anth:
            return self._send(200, {"id": "m", "type": "message", "role": "assistant", "model": "x",
                                    "content": [{"type": "text", "text": "."}], "stop_reason": "end_turn",
                                    "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}})
        self._send(200, {"id": "x", "choices": [{"index": 0, "finish_reason": "stop",
                                                 "message": {"role": "assistant", "content": "."}}]})


s = socket.socket()
s.bind(("127.0.0.1", 0))
port = s.getsockname()[1]
s.close()
server = ThreadingHTTPServer(("127.0.0.1", port), Fake)
threading.Thread(target=server.serve_forever, daemon=True).start()
os.environ["SOVEREIGN_CLOUD_UPSTREAM"] = f"http://127.0.0.1:{port}"

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
import llm_api  # noqa: E402
import llm_providers as LP  # noqa: E402

app = FastAPI()
app.include_router(llm_api.router)
c = TestClient(app)

try:
    SECRET = "nk-SECRETSECRETgood"
    # --- state
    st = c.get("/api/llm/state").json()
    check("state shape", all(k in st for k in (
        "provider", "configured", "local_available", "models", "chosen_model", "custom_nanogpt",
        "key_hint", "boot_status", "session_cost", "last_error")), str(list(st)))
    check("state provider", st["provider"] == "nanogpt")
    check("state rows carry no price", all("in" not in r and "out" not in r
                                           for p in st["models"].values() for r in p))
    # Opus and Argon are unlisted (user 11-22): valid when chosen, not offered.
    check("state lists both providers (Opus, Argon unlisted)",
          len(st["models"]["claude"]) == 2 and len(st["models"]["nanogpt"]) == 3
          and not any(r["id"] in ("claude-opus-5-5", "google/gemini-4-argon")
                      for p in st["models"].values() for r in p))
    check("state no key yet", st["key_hint"] == {"claude": "", "nanogpt": ""})

    # --- key shape
    r = c.post("/api/llm/key", json={"provider": "claude", "key": "nk-wrong"})
    check("claude key shape 400", r.status_code == 400 and "sk-ant-" in r.json()["detail"])
    r = c.post("/api/llm/key", json={"provider": "nanogpt", "key": "sk-ant-xyz1234"})
    check("claude key in nanogpt box 400", r.status_code == 400)
    r = c.post("/api/llm/key", json={"provider": "nanogpt", "key": "   "})
    check("empty key 400", r.status_code == 400)
    r = c.post("/api/llm/key", json={"provider": "nanogpt", "key": f"  {SECRET} "})
    check("key saved, trailing space trimmed", r.status_code == 200 and r.json()["ok"]
          and r.json()["key_hint"] == "..." + SECRET[-4:], r.text)
    check("stored trimmed", LP.read_key("nanogpt") == SECRET)
    check("no key in state", SECRET not in c.get("/api/llm/state").text and SECRET not in r.text)

    # --- key check, no bridge anywhere
    r = c.post("/api/llm/key-check", json={"provider": "nanogpt", "model": "google/gemma-4-31b-it"}).json()
    check("nanogpt key-check ok (stored key)", r["ok"] is True and r["reason"] == "", str(r))
    r = c.post("/api/llm/key-check", json={"provider": "nanogpt", "model": "google/gemma-4-31b-it",
                                           "key": "nk-badkey"}).json()
    check("nanogpt bad_key", not r["ok"] and r["reason"] == "bad_key", str(r))
    r = c.post("/api/llm/key-check", json={"provider": "nanogpt", "model": "google/gemma-4-31b-it",
                                           "key": "nk-broke"}).json()
    check("nanogpt no_credit", not r["ok"] and r["reason"] == "no_credit", str(r))
    for mid in ("claude-haiku-5-5", "claude-opus-5-5"):
        r = c.post("/api/llm/key-check", json={"provider": "claude", "model": mid,
                                               "key": "sk-ant-good"}).json()
        check(f"claude ok {mid}", r["ok"] is True, str(r))
    r = c.post("/api/llm/key-check", json={"provider": "claude", "model": "claude-haiku-5-5",
                                           "key": "sk-ant-badkey"}).json()
    check("claude bad_key", not r["ok"] and r["reason"] == "bad_key", str(r))
    r = c.post("/api/llm/key-check", json={"provider": "claude", "model": "claude-haiku-5-5",
                                           "key": "sk-ant-broke"}).json()
    check("claude no_credit", not r["ok"] and r["reason"] == "no_credit", str(r))
    r = c.post("/api/llm/key-check", json={"provider": "claude", "model": "claude-haiku-5-5"}).json()
    check("claude no key stored", not r["ok"] and r["reason"] == "bad_key")
    os.environ["SOVEREIGN_CLOUD_UPSTREAM"] = "http://127.0.0.1:9"
    r = c.post("/api/llm/key-check", json={"provider": "nanogpt", "model": "x/y", "key": "nk-good"}).json()
    check("offline", not r["ok"] and r["reason"] == "offline", str(r))
    os.environ["SOVEREIGN_CLOUD_UPSTREAM"] = f"http://127.0.0.1:{port}"

    # --- open-url
    llm_api.webbrowser.open = lambda u: True       # never open a browser from a probe
    ok = c.post("/api/llm/open-url", json={"url": "https://nano-gpt.com/api"})
    check("open-url accepts nano-gpt.com", ok.status_code == 200 and ok.json() == {"ok": True})
    check("open-url accepts subdomain", c.post("/api/llm/open-url",
          json={"url": "https://docs.nano-gpt.com/x"}).status_code == 200)
    for bad in ("http://nano-gpt.com/api", "https://evil.com/", "https://nano-gpt.com.evil.com/",
                "https://evilnano-gpt.com/", "file:///c:/x", "javascript:alert(1)"):
        check(f"open-url rejects {bad}", c.post("/api/llm/open-url", json={"url": bad}).status_code == 400)

    # --- model lookup
    r = c.get("/api/llm/nanogpt/model", params={"id": "vendor/fancy-1"}).json()
    check("lookup found", r["ok"] and r["row"]["id"] == "vendor/fancy-1" and r["row"]["band"] == "$$"
          and "in" not in r["row"], str(r))
    r = c.get("/api/llm/nanogpt/model", params={"id": "no/such"}).json()
    check("lookup not found", not r["ok"] and r["message"] == "NanoGPT does not list no/such.", str(r))

    # --- a key replaced on the provider IN USE relaunches the bridge (N1/C3)
    import time as _time
    import types as _types
    _calls = []
    _fm = _types.SimpleNamespace(
        worlds_api=_types.SimpleNamespace(forge_in_progress=lambda: False),
        relaunch_cloud_bridge=lambda model: _calls.append(model) or {"restart": False})
    llm_api.mainref.live_main = lambda: _fm
    r = c.post("/api/llm/key", json={"provider": "nanogpt", "key": "nk-replacement-key-1"}).json()
    for _ in range(50):
        if _calls:
            break
        _time.sleep(0.05)
    check("a replaced key on the provider in use relaunches the bridge, returning at once",
          r.get("relaunching") is True and _calls == [llm_api.llama_launch.cloud_model("nanogpt")], str((r, _calls)))
    r = c.post("/api/llm/key", json={"provider": "claude", "key": "sk-ant-other-key-1"}).json()
    _time.sleep(0.2)
    check("a key for the OTHER provider does not", "relaunching" not in r and len(_calls) == 1, str((r, _calls)))
    check("state says the launcher pins the provider (SOVEREIGN_LLM is set here)",
          c.get("/api/llm/state").json().get("env_pinned") is True)

    # --- the boot age pass never reads the ACTIVE pointer under an env world dir
    # (N2/C1: a probe/scenario child owns its own directory). main.py is too big to
    # import here, so the function is lifted by ast and run against stubs.
    import ast as _ast
    _src = open(os.path.join(_BACKEND, "main.py"), encoding="utf-8").read()
    _fn = next(n for n in _ast.parse(_src).body
               if isinstance(n, _ast.FunctionDef) and n.name == "_bring_world_to_age_floor")
    _touched = []
    _ns = {"world_paths": _types.SimpleNamespace(
               env_world_dir=lambda: "C:/scratch/copy",
               active_world_id=lambda: _touched.append("active_world_id") or "live-world",
               world_dir=lambda *a: _touched.append("world_dir")),
           "world_manager": _types.SimpleNamespace(
               AGE_FLOOR=18, read_meta=lambda w: _touched.append("read_meta") or {}),
           "os": os, "sys": sys}
    exec(compile(_ast.Module([_fn], []), "main_fn", "exec"), _ns)
    _ns["_bring_world_to_age_floor"]()
    check("the boot age pass is a no-op under SOVEREIGN_WORLD_DIR", _touched == [], str(_touched))

    # --- status / sub-usage degrade quietly
    check("status without bridge", c.get("/api/llm/status").json() == {"provider": "nanogpt"})
finally:
    server.shutdown()

print(f"llm_api_probe: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
