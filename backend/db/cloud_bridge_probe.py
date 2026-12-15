"""cloud_bridge probe -- the cloud adapters, against a FAKE upstream.

Offline, free, deterministic, no world. A fake HTTP server plays both the
Anthropic Messages API and an OpenAI chat-completions API, records every
request body, and answers 200 / an error status / an SSE stream on command.
cloud_bridge runs as real subprocesses on free ports (NEVER 8080: a developer's
live llama-server may be there), pointed at the fake by SOVEREIGN_CLOUD_UPSTREAM.

Pins:
  * NanoGPT: the upstream body is EXACTLY the allowlist (id_slot,
    thinking_budget_tokens, min_p, dry_multiplier and a literal extra_body never
    arrive), model:"default" rewritten, reasoning_effort + 512 headroom only for
    a reasoning row, stream_options on streams, reasoning_content passed back,
    fenced JSON stripped; a json_schema the upstream 400s is retried once as
    json_object and remembered; an unpriced custom model costs null;
  * Claude: Haiku thinking disabled / Sonnet between_tools / Opus no thinking
    field (+1024 headroom, thinking blocks not read), Sonnet and Opus on the
    beta endpoint with the refusal fallback, Haiku not; /key-check uses the same
    shape; the old bridge's request shape for Haiku;
  * errors: every status -> the right reason (and the status the game sees),
    last_error.seq rises once per EPISODE, a dialogue success stamps cleared_at,
    our own background budget is "budget", never an error episode;
  * /props carries the bridge marker; /status reports cost; the usage file.

    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe cloud_bridge_probe
"""
import collections
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import llm_providers as LP  # noqa: E402

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  PASS {name}")
    else:
        failed += 1
        print(f"  FAIL {name} {detail}")


# --------------------------------------------------------------- the fake upstream
SEEN = []
FAKE = {"queue": collections.deque(), "reject_schema": False}
_MSG = {401: "invalid api key", 402: "Insufficient balance", 404: "model not found",
        429: "rate limit reached", 500: "boom", 529: "overloaded",
        "credit400": "Your credit balance is too low to access the API. Insufficient balance.",
        # an upstream 401 that echoes the key it refused (the bridge's key is "dummy-key")
        "echo401": "Incorrect API key provided: dummy-key (sk-ant-api03-abcdefghij123456). Bearer abcdefghijklmnop1234"}
_SSE = [{"choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]},
        {"choices": [{"index": 0, "delta": {"content": "Hel"}}]},
        {"choices": [{"index": 0, "delta": {"content": "lo"}}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        {"choices": [], "usage": {"prompt_tokens": 200, "completion_tokens": 100}}]


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, status, obj, headers=None):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("x-should-retry", "false")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        SEEN.append({"path": self.path, "body": body,
                     "headers": {k.lower(): v for k, v in self.headers.items()}})
        anth = "/messages" in self.path.split("?")[0]
        status = FAKE["queue"].popleft() if FAKE["queue"] else 200
        if status == 200 and FAKE["reject_schema"] and \
                (body.get("response_format") or {}).get("type") == "json_schema":
            status = "schema400"
        if status == "schema400":
            return self._send(400, {"error": {"message": "json_schema is not supported here"}})
        if status != 200:
            code = {"credit400": 400, "echo401": 401}.get(status, status)
            if anth:
                return self._send(code, {"type": "error", "error": {
                    "type": "api_error", "message": _MSG[status]}})
            return self._send(code, {"error": {"message": _MSG[status]}})
        if anth:
            content = [{"type": "text", "text": "hello"}]
            if "opus" in body.get("model", ""):
                content.insert(0, {"type": "thinking", "thinking": "hmm", "signature": "sig"})
            return self._send(200, {"id": "msg_1", "type": "message", "role": "assistant",
                                    "model": body.get("model"), "content": content,
                                    "stop_reason": "end_turn", "stop_sequence": None,
                                    "usage": {"input_tokens": 1000, "output_tokens": 500,
                                              "cache_read_input_tokens": 0,
                                              "cache_creation_input_tokens": 0}})
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for ev in _SSE:
                self.wfile.write(b"data: " + json.dumps(ev).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")
            return
        self._send(200, {"id": "x", "choices": [{"index": 0, "finish_reason": "stop", "message": {
            "role": "assistant", "content": "```json\n{\"a\": 1}\n```", "reasoning_content": "thought"}}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 500}})


# -------------------------------------------------------------------- the bridges
work = tempfile.mkdtemp(prefix="cloud_bridge_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.gettempdir())
procs = {}
server = None


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def launch(tag, provider, model, upstream, key=True, burst=None):
    env = dict(os.environ)
    for k in ("ANTHROPIC_API_KEY", "NANOGPT_API_KEY"):
        env.pop(k, None)
    if key:
        env["ANTHROPIC_API_KEY" if provider == "claude" else "NANOGPT_API_KEY"] = "dummy-key"
    env.update(SOVEREIGN_API_KEYS_FILE=os.path.join(work, tag + "_keys.json"),
               SOVEREIGN_API_KEY_FILE=os.path.join(work, "none.txt"),
               SOVEREIGN_CLOUD_UPSTREAM=upstream,
               SOVEREIGN_CLOUD_USAGE_FILE=os.path.join(work, tag + "_usage.txt"))
    if burst:
        env["SOVEREIGN_CLAUDE_BG_BURST"] = str(burst)
    port = free_port()
    log = open(os.path.join(work, tag + ".log"), "w")
    p = subprocess.Popen([sys.executable, os.path.join(_BACKEND, "cloud_bridge.py"), "--port", str(port),
                          "--provider", provider, "--model", model, "--llama-flag", "ignored"],
                         cwd=_BACKEND, env=env, stdout=log, stderr=log)
    procs[tag] = (p, port, log)
    return port


def req(port, path, body=None):
    r = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                               data=None if body is None else json.dumps(body).encode(),
                               headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=60) as resp:
            raw = resp.read().decode()
            code = resp.status
    except urllib.error.HTTPError as e:
        raw, code = e.read().decode(), e.code
    try:
        return code, json.loads(raw)
    except ValueError:
        return code, raw


def chat(port, extra=None, slot=0):
    body = {"model": "default", "temperature": 0.7, "max_tokens": 100, "frequency_penalty": 0.3,
            "messages": [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}],
            "id_slot": slot, "thinking_budget_tokens": 0, "min_p": 0.05, "dry_multiplier": 0.8,
            "extra_body": {"x": 1}}
    body.update(extra or {})
    SEEN.clear()
    return req(port, "/v1/chat/completions", body)


def err(port):
    return req(port, "/status")[1]["last_error"]


def fail_once(port, status, **kw):
    FAKE["queue"].append(status)
    return chat(port, **kw)


try:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    GEMMA, DEEP = "google/gemma-4-31b-it", "deepseek/deepseek-v4.1-flash-1017"
    ports = {
        "gemma": launch("gemma", "nanogpt", GEMMA, base + "/v1"),
        "deep": launch("deep", "nanogpt", DEEP, base + "/v1"),
        "custom": launch("custom", "nanogpt", "acme/model-x", base + "/v1", burst=2),
        "dead": launch("dead", "nanogpt", GEMMA, f"http://127.0.0.1:{free_port()}/v1", key=False),
        "haiku": launch("haiku", "claude", "claude-haiku-5-5", base),
        "sonnet": launch("sonnet", "claude", "claude-sonnet-5-5", base),
        "opus": launch("opus", "claude", "claude-opus-5-5", base),
    }
    for tag, port in ports.items():
        for _ in range(150):
            try:
                if req(port, "/health")[0] == 200:
                    break
            except OSError:
                pass
            time.sleep(0.2)
        else:
            raise RuntimeError(f"bridge {tag} did not start: " + open(os.path.join(work, tag + ".log")).read()[-800:])

    print("--- NanoGPT: the allowlist body ---")
    code, rep = chat(ports["gemma"])
    sent = SEEN[0]["body"]
    check("200 from the fake", code == 200, str(rep)[:200])
    check("body is exactly the allowlist (no id_slot / thinking_budget / min_p / dry / extra_body)",
          set(sent) == {"model", "messages", "temperature", "max_tokens", "frequency_penalty"}, str(sorted(sent)))
    check("model 'default' rewritten to the bridge's id", sent["model"] == GEMMA)
    check("Gemma: no reasoning_effort, no headroom", "reasoning_effort" not in sent and sent["max_tokens"] == 100)
    check("Bearer key sent", SEEN[0]["headers"].get("authorization") == "Bearer dummy-key")
    check("usage passed back", rep["usage"]["prompt_tokens"] == 1000 and rep["usage"]["completion_tokens"] == 500)
    check("no JSON asked for -> the fenced text is left alone",
          rep["choices"][0]["message"]["content"].startswith("```"))
    code, rep = chat(ports["deep"], {"response_format": {"type": "json_object"}})
    sent = SEEN[0]["body"]
    check("DeepSeek: reasoning_effort none + 512 headroom",
          sent.get("reasoning_effort") == "none" and sent["max_tokens"] == 612, str(sent))
    check("response_format json_object passed through", sent["response_format"] == {"type": "json_object"})
    check("fences stripped from a JSON reply", rep["choices"][0]["message"]["content"] == '{"a": 1}')
    check("reasoning_content passed through", rep["choices"][0]["message"].get("reasoning_content") == "thought")

    print("--- NanoGPT: json_schema refused -> json_object, remembered ---")
    schema = {"type": "json_schema", "json_schema": {"name": "turn", "schema": {
        "type": "object", "properties": {"k": {"const": "x"}, "n": {"type": ["string", "null"]}}}}}
    FAKE["reject_schema"] = True
    code, rep = chat(ports["gemma"], {"response_format": schema})
    first, second = SEEN[0]["body"], SEEN[1]["body"] if len(SEEN) > 1 else {}
    props = first["response_format"]["json_schema"]["schema"]["properties"]
    check("first try: json_schema, const -> enum, type list -> anyOf",
          first["response_format"]["type"] == "json_schema" and props["k"].get("enum") == ["x"]
          and "anyOf" in props["n"], str(props))
    check("retried once as json_object, caller got 200",
          len(SEEN) == 2 and second["response_format"] == {"type": "json_object"} and code == 200, str(len(SEEN)))
    code, rep = chat(ports["gemma"], {"response_format": schema})
    check("second call goes straight to json_object", len(SEEN) == 1
          and SEEN[0]["body"]["response_format"] == {"type": "json_object"})
    FAKE["reject_schema"] = False
    code, rep = chat(ports["gemma"], {"response_format": {**schema, "json_schema": {**schema["json_schema"], "name": "other"}}})
    check("a different schema name is still tried as json_schema",
          SEEN[0]["body"]["response_format"]["type"] == "json_schema")
    check("a schema refused by name is not an outage", err(ports["gemma"]) is None)

    print("--- NanoGPT: stream ---")
    s0 = req(ports["gemma"], "/status")[1]
    SEEN.clear()
    r = urllib.request.Request(f"http://127.0.0.1:{ports['gemma']}/v1/chat/completions", data=json.dumps({
        "model": "default", "stream": True, "id_slot": 0, "messages": [{"role": "user", "content": "hi"}]}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=60) as resp:
        lines = [ln.decode().strip() for ln in resp if ln.strip()]
    frames = [json.loads(ln[6:]) for ln in lines if ln.startswith("data: ") and ln != "data: [DONE]"]
    check("upstream asked for stream_options include_usage",
          SEEN[0]["body"].get("stream_options") == {"include_usage": True} and SEEN[0]["body"]["stream"] is True)
    check("OpenAI SSE shape: role chunk first, content deltas, finish chunk, [DONE]",
          frames[0]["choices"][0]["delta"].get("role") == "assistant"
          and "".join(f["choices"][0]["delta"].get("content") or "" for f in frames) == "Hello"
          and frames[-1]["choices"][0]["finish_reason"] == "stop" and lines[-1] == "data: [DONE]"
          and frames[0]["object"] == "chat.completion.chunk", str(lines))
    s1 = req(ports["gemma"], "/status")[1]
    want = (200 * 0.11 + 100 * 0.33) / 1e6
    check("stream usage counted at the row's price", s1["calls"] == s0["calls"] + 1
          and abs((s1["session_cost"] - s0["session_cost"]) - want) < 1e-9, str((s0, s1)))
    code, rep = fail_once(ports["gemma"], 402, extra={"stream": True})
    check("an error before the first token answers with its own status, not a 200",
          code == 402 and rep["error"]["type"] == "no_credit", str((code, rep)))

    print("--- NanoGPT: error reasons and episodes ---")
    g = ports["gemma"]
    chat(g)   # a dialogue success closes whatever the checks above opened
    seq0 = (err(g) or {}).get("seq", 0)
    code, rep = fail_once(g, 401)
    e1 = err(g)
    check("401 -> bad_key, status kept, in the error JSON and last_error",
          code == 401 and rep["error"]["type"] == "bad_key" and e1["reason"] == "bad_key"
          and e1["seq"] == seq0 + 1 and "at" in e1 and "cleared_at" not in e1, str((rep, e1)))
    fail_once(g, 401)
    check("the same failure again is the same episode", err(g)["seq"] == seq0 + 1)
    chat(g)
    check("a dialogue success stamps cleared_at", "cleared_at" in err(g))
    n = seq0 + 1
    for status, reason, http in ((402, "no_credit", 402), ("credit400", "no_credit", 402),
                                 (429, "rate_limited", 429), (500, "overloaded", 500),
                                 (404, "model_gone", 404)):
        if status != "credit400":
            chat(g)
            n += 1
        code, rep = fail_once(g, status)
        check(f"{status} -> {reason}", code == http and rep["error"]["type"] == reason
              and err(g)["reason"] == reason and err(g)["seq"] == n, str((code, rep, err(g))))
    # THE KEY NEVER LEAVES: an upstream message that echoes it is scrubbed in the
    # log, the last-error banner and the answer body alike (C2).
    chat(g)
    code, rep = fail_once(g, "echo401")
    e_s = err(g)
    leaked = json.dumps([rep, e_s])
    check("an upstream 401 echoing the key is scrubbed from the body and last_error",
          code == 401 and "dummy-key" not in leaked and "sk-ant-api03" not in leaked
          and "abcdefghijklmnop" not in leaked and "[key]" in rep["error"]["message"], leaked)
    check("...and from the bridge's own log", "dummy-key" not in open(os.path.join(work, "gemma.log")).read()
          and "sk-ant-api03" not in open(os.path.join(work, "gemma.log")).read())
    scr = LP.scrub_secrets('POST {"provider": "claude", "key": "not-a-real-key-123"} sk-abcdefghijklmnopqrstu')
    check("scrub_secrets blanks a JSON key field and an sk- token",
          "not-a-real-key" not in scr and "abcdefghijklmnop" not in scr and scr.count("[key]") == 2, scr)
    scr = LP.scrub_secrets('{\\"key\\":\\"not-a-real-key-123\\"}')
    check("...also when the JSON is escaped inside a string", "not-a-real-key" not in scr, scr)
    chat(g)   # close the echo episode
    code, rep = chat(ports["custom"], slot=1)
    for _ in range(2):
        code, rep = chat(ports["custom"], slot=1)
    check("our own background budget answers 429 type 'budget', never an error episode",
          code == 429 and rep["error"]["type"] == "budget" and err(ports["custom"]) is None, str((code, rep)))
    code, rep = chat(ports["dead"])
    check("no key yet -> 401 bad_key", code == 401 and rep["error"]["type"] == "bad_key", str((code, rep)))
    with open(os.path.join(work, "dead_keys.json"), "w") as f:
        json.dump({"nanogpt": "late-key"}, f)
    code, rep = chat(ports["dead"])
    check("a key saved later is picked up; unreachable upstream -> offline",
          code == 503 and rep["error"]["type"] == "offline" and err(ports["dead"])["reason"] == "offline", str((code, rep)))

    print("--- NanoGPT: custom model, /props, /status, key check ---")
    c = ports["custom"]
    st = req(c, "/status")[1]
    check("an unpriced custom model costs null, not another model's price",
          st["session_cost"] is None and st["provider"] == "nanogpt" and st["model"] == "acme/model-x"
          and set(st) == {"provider", "model", "last_error", "session_cost", "calls", "throttled"}
          and st["calls"] >= 1 and st["throttled"] == 1, str(st))
    check("usage file says the cost is unknown", "unknown" in open(os.path.join(work, "custom_usage.txt")).read())
    props = req(c, "/props")[1]
    check("/props carries the bridge marker, provider and the model id as model_path",
          props["bridge"] == LP.BRIDGE_MARKER and props["provider"] == "nanogpt"
          and props["model_path"] == "acme/model-x" and props["total_slots"] and
          props["default_generation_settings"]["n_ctx"], str(props))
    SEEN.clear()
    check("/key-check passes", req(g, "/key-check") == (200, {"ok": True}))
    check("Gemma key check is one token", SEEN[0]["body"]["max_tokens"] == 1)
    req(ports["deep"], "/key-check")
    check("DeepSeek key check carries the reasoning shape",
          SEEN[-1]["body"]["reasoning_effort"] == "none" and SEEN[-1]["body"]["max_tokens"] == 513)
    seq = err(g)["seq"]
    FAKE["queue"].append(401)
    code, rep = req(g, "/key-check")
    check("/key-check fails correctly: status + ok false + message, not an outage episode",
          code == 401 and rep["ok"] is False and rep["message"] and err(g)["seq"] == seq, str((code, rep)))
    FAKE["queue"].append(402)
    check("/key-check 402 is no credit", req(g, "/key-check")[0] == 402)

    print("--- Claude: the shape per model ---")
    h, so, op = ports["haiku"], ports["sonnet"], ports["opus"]
    code, rep = chat(h)
    sent = SEEN[0]["body"]
    check("Haiku: plain endpoint, thinking disabled, effort low, no fallback",
          code == 200 and "anthropic-beta" not in SEEN[0]["headers"] and sent["thinking"] == {"type": "disabled"}
          and sent["output_config"] == {"effort": "low"} and "fallbacks" not in sent
          and sent["max_tokens"] == 256 and sent["model"] == "claude-haiku-5-5", str((SEEN[0]["path"], sent)))
    check("Haiku: no sampling knobs or llama extras sent",
          not ({"temperature", "id_slot", "min_p", "frequency_penalty", "extra_body"} & set(sent)))
    check("Haiku reply is OpenAI-shaped", rep["choices"][0]["message"]["content"] == "hello"
          and rep["usage"]["prompt_tokens"] == 1000)
    code, rep = chat(so)
    sent = SEEN[0]["body"]
    check("Sonnet: thinking between_tools, beta fallback requested",
          sent["thinking"] == {"type": "between_tools"} and sent["fallbacks"] == "default"
          and "server-side-fallback-2026-07-01" in SEEN[0]["headers"].get("anthropic-beta", ""),
          str((SEEN[0]["path"], SEEN[0]["headers"].get("anthropic-beta"), sent)))
    code, rep = chat(op)
    sent = SEEN[0]["body"]
    check("Opus: no thinking field, +1024 headroom, fallback",
          code == 200 and "thinking" not in sent and sent["max_tokens"] == 256 + 1024
          and sent["fallbacks"] == "default", str(sent))
    check("Opus: only the text block is read", rep["choices"][0]["message"]["content"] == "hello")
    for tag, port, want, mt in (("Haiku", h, {"type": "disabled"}, 1), ("Sonnet", so, {"type": "between_tools"}, 1),
                                ("Opus", op, None, 64)):
        SEEN.clear()
        ok = req(port, "/key-check") == (200, {"ok": True})
        sent = SEEN[0]["body"]
        check(f"{tag} /key-check uses the model's own shape",
              ok and sent.get("thinking") == want and sent["max_tokens"] == mt, str(sent))
    st = req(h, "/status")[1]
    check("Haiku /status cost = row price x tokens",
          abs(st["session_cost"] - (1000 * 0.10 + 500 * 0.50) / 1e6 * st["calls"]) < 1e-9, str(st))
    check("usage file carries provider and model", "provider: claude" in open(os.path.join(work, "haiku_usage.txt")).read()
          and "claude-haiku-5-5" in open(os.path.join(work, "haiku_usage.txt")).read())
    check("Claude /props: marker and an id the old 'claude' test still passes",
          req(h, "/props")[1]["bridge"] == LP.BRIDGE_MARKER and req(h, "/props")[1]["model_path"].startswith("claude"))

    print("--- Claude: error reasons and episodes ---")
    n = 0
    for status, reason, http in ((401, "bad_key", 401), ("credit400", "no_credit", 402),
                                 (429, "rate_limited", 429), (529, "overloaded", 529)):
        chat(h)
        n += 1
        code, rep = fail_once(h, status)
        check(f"Claude {status} -> {reason}", code == http and rep["error"]["type"] == reason
              and err(h)["reason"] == reason and err(h)["seq"] == n and len(SEEN) == 1, str((code, rep, err(h), len(SEEN))))
    print("--- the background burst scales with the model's rate (N5) ---")
    ok_bg = 0
    for _ in range(8):
        code, rep = chat(op, slot=1)
        if code != 200:
            break
        ok_bg += 1
    check("Opus (1 background call a minute) bursts at most 3, not 20",
          1 <= ok_bg <= 3 and code == 429 and rep["error"]["type"] == "budget", str((ok_bg, code, rep)))
finally:
    for tag, (p, port, log) in procs.items():
        try:
            p.terminate()
            p.wait(timeout=10)
        except Exception:
            p.kill()
        log.close()
    if server:
        server.shutdown()
        server.server_close()
    shutil.rmtree(work, ignore_errors=True)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
