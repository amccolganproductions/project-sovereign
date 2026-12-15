"""provider_switch scenario -- api-providers plan A1 + A14, over real HTTP.

A provider change (Claude -> NanoGPT) restarts the backend (exit 42), and the NEW
process must end up with the right thing on :8080 -- never the old provider's
cloud bridge (A1: schedule_restart(stop_model=True) + _wrong_server_reason).

Steps: refuse if :8080 is already held (a dev's own llama-server) -> fake upstream
(Anthropic Messages + OpenAI chat-completions) -> server A booted with the provider
read from machine_settings (claude) -> POST /api/llm/apply nanogpt -> A exits 42 ->
:8080 is no longer the claude bridge -> server B on the SAME world copy comes up as
nanogpt -> one chat turn reaches the fake as an OpenAI-shaped body -> teardown, and
:8080 is free again.

ISOLATION: SOVEREIGN_WORLDS_DIR moves machine_settings.json (llama_launch.
machine_settings_path) and the world registry into a temp dir; SOVEREIGN_API_KEYS_FILE
holds dummy keys; the dummy keys are also forced into the env so a developer's real
ANTHROPIC_API_KEY / NANOGPT_API_KEY can never reach the fake. The real
backend/worlds/machine_settings.json is checked for byte-identity before/after.
The scenario never touches an existing :8080 listener and only kills a bridge on
:8080 that /props says is sovereign-cloud.

    backend\\.venv\\Scripts\\python.exe backend\\db\\provider_switch_scenario.py
"""
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph      # noqa: E402
from db import scenario_harness as sh   # noqa: E402

GEMMA = "google/gemma-4-31b-it"
PASSED, FAILED = [], []
SEEN = []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" -- {detail}" if detail and not cond else ""), flush=True)


# ------------------------------------------------------------- the fake upstream
class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        SEEN.append({"path": self.path, "body": body})
        if "/messages" in self.path.split("?")[0]:
            return self._send({"id": "msg_1", "type": "message", "role": "assistant", "model": body.get("model"),
                               "content": [{"type": "text", "text": "hello"}], "stop_reason": "end_turn",
                               "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 5}})
        self._send({"id": "x", "choices": [{"index": 0, "finish_reason": "stop", "message": {
            "role": "assistant", "content": "hello from the fake"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}})


# --------------------------------------------------------------------- helpers
def listening(port):
    with socket.socket() as s:
        s.settimeout(1.0)
        return s.connect_ex(("127.0.0.1", port)) == 0


def get_json(url, timeout=3.0, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode() or "{}")


def props():
    try:
        return get_json("http://127.0.0.1:8080/props")
    except Exception:
        return None


def wait_for(fn, timeout_s, every=1.0):
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        try:
            v = fn()
            if v:
                return v
        except Exception:
            pass
        time.sleep(every)
    return None


def file_hash(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def kill_our_bridge():
    """Stop whatever answers :8080 ONLY if /props says it is a sovereign-cloud bridge."""
    p = props()
    if not p or p.get("bridge") != "sovereign-cloud":
        return
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "(Get-NetTCPConnection -LocalPort 8080 -State Listen -ErrorAction SilentlyContinue)"
                          ".OwningProcess"], capture_output=True, text=True, timeout=20).stdout
    for pid in {int(x) for x in out.split() if x.strip().isdigit()}:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=20)


def main():
    if listening(8080):
        print("SKIPPED: 127.0.0.1:8080 is already listening (a developer's own llama-server?); "
              "this scenario never touches it.", flush=True)
        return 0

    src_db = ph.resolve_src_db(_BACKEND)
    work = tempfile.mkdtemp(prefix="provider_switch_")
    world_dir = os.path.join(work, "world")
    worlds_dir = os.path.join(work, "worlds")     # SOVEREIGN_WORLDS_DIR: settings + registry
    os.makedirs(worlds_dir)
    sh.copy_world(src_db, world_dir)

    real_settings = os.path.join(_BACKEND, "worlds", "machine_settings.json")
    real_before = file_hash(real_settings)

    keys = os.path.join(work, "keys.json")
    with open(keys, "w") as f:
        json.dump({"claude": "dummy-claude", "nanogpt": "dummy-nano"}, f)
    with open(os.path.join(worlds_dir, "machine_settings.json"), "w") as f:
        json.dump({"llm_provider": "claude", "llm_model": {"claude": "claude-haiku-5-5"}}, f)

    fake = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    upstream = f"http://127.0.0.1:{fake.server_address[1]}"
    env = {"SOVEREIGN_WORLDS_DIR": worlds_dir,
           "SOVEREIGN_API_KEYS_FILE": keys,
           "SOVEREIGN_API_KEY_FILE": os.path.join(work, "none.txt"),
           "SOVEREIGN_CLOUD_USAGE_FILE": os.path.join(work, "usage.txt"),
           "SOVEREIGN_CLOUD_UPSTREAM": upstream,   # claude: bare base; server B gets base + /v1 for nanogpt
           "ANTHROPIC_API_KEY": "dummy-claude", "NANOGPT_API_KEY": "dummy-nano",
           "SOVEREIGN_LLM": ""}    # EMPTY, not unset: the harness setdefaults "local"; "" falls through to the saved choice

    srv_a = srv_b = None
    log_a = ""
    try:
        # ---- server A: provider from machine_settings = claude, bridge starts
        srv_a = sh.ScenarioServer(_BACKEND, world_dir, probe=False, no_llm=False, extra_env=env)
        srv_a.__enter__()
        st = wait_for(lambda: (lambda s: s if s.get("provider") == "claude" and s.get("model") else None)(
            srv_a.get("/api/llm/status")), 120)
        check("A: /api/llm/status reports the claude bridge", bool(st), str(srv_a.get("/api/llm/status")))
        pa = props() or {}
        check("A: :8080 is the claude bridge", pa.get("bridge") == "sovereign-cloud" and pa.get("provider") == "claude", str(pa))

        # ---- the switch
        res = srv_a.post("/api/llm/apply", {"provider": "nanogpt", "model": GEMMA})
        check("apply -> {restart: true}", res == {"restart": True}, str(res))
        try:
            rc = srv_a.proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            rc = None
        check("A exits with code 42", rc == 42, f"rc={rc}")
        log_a = srv_a.log_text()
        srv_a.shutdown()   # already dead: just closes the log file

        # ---- :8080 must not still be the claude bridge
        time.sleep(2)
        pw = props()
        check(":8080 is not the claude bridge any more",
              pw is None or pw.get("provider") != "claude", str(pw))

        # ---- server B on the same world copy
        srv_b = sh.ScenarioServer(_BACKEND, world_dir, probe=False, no_llm=False,
                                  extra_env=dict(env, SOVEREIGN_CLOUD_UPSTREAM=upstream + "/v1"))
        srv_b.__enter__()
        stb = wait_for(lambda: (lambda s: s if s.get("provider") == "nanogpt" and s.get("model") else None)(
            srv_b.get("/api/llm/status")), 120)
        check("B: /api/llm/status provider nanogpt", bool(stb), str(srv_b.get("/api/llm/status")))
        pb = wait_for(lambda: (lambda p: p if p and p.get("provider") == "nanogpt" else None)(props()), 60) or props() or {}
        check("B: /props provider nanogpt, model google/gemma-4-31b-it",
              pb.get("bridge") == "sovereign-cloud" and pb.get("provider") == "nanogpt"
              and pb.get("model_path") == GEMMA, str(pb))

        # ---- one chat turn straight through :8080 (a llama-shaped body: extras must be dropped)
        SEEN.clear()
        rep = get_json("http://127.0.0.1:8080/v1/chat/completions", timeout=60, body={
            "model": "default", "temperature": 0.7, "max_tokens": 50, "id_slot": 0, "thinking_budget_tokens": 0,
            "min_p": 0.05, "messages": [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}]})
        check("chat turn answered with the fake's text",
              "fake" in str(rep.get("choices", [{}])[0].get("message", {}).get("content", "")), str(rep)[:200])
        sent = SEEN[-1]["body"] if SEEN else {}
        check("fake saw an OpenAI chat-completions request for the gemma model",
              bool(SEEN) and "/messages" not in SEEN[-1]["path"] and sent.get("model") == GEMMA
              and "messages" in sent, str(SEEN[-1:])[:300])
        check("none of id_slot / thinking_budget_tokens / min_p reached the upstream",
              not ({"id_slot", "thinking_budget_tokens", "min_p"} & set(sent)), str(sorted(sent)))
    finally:
        for s in (srv_b, srv_a):
            try:
                if s:
                    s.shutdown()
            except Exception as exc:
                print(f"[teardown] server shutdown: {exc}", flush=True)
        # The bridge may outlive its server (os._exit leaves children): stop OURS only.
        wait_for(lambda: props() is None, 5)
        kill_our_bridge()
        fake.shutdown()
        fake.server_close()
        after = file_hash(real_settings)
        check("the developer's machine_settings.json was never touched", after == real_before)
        check(":8080 is free after teardown", wait_for(lambda: not listening(8080), 20) is True)
        shutil.rmtree(work, ignore_errors=True)
        if FAILED and log_a:
            print("--- server A log tail ---\n" + "\n".join(log_a.splitlines()[-25:]), flush=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
