"""A scripted OpenAI-compatible model for HTTP scenarios (crime-flow R9).

Point the server at it with SOVEREIGN_LLM_BASE_URL=<stub.base_url> (main.ai_client reads it):
the scenario never touches the user's llama-server on :8080, up or not.

    stub = LLMStub().start()          # a free port, a daemon thread in THIS process
    ... ScenarioServer(..., extra_env={"SOVEREIGN_LLM_BASE_URL": stub.base_url}) ...
    stub.calls                        # every request seen (prompt text, schema keys, answer)
    stub.stop()

THE ANSWER. A structured turn arrives with response_format json_schema (deed_menu.
response_format): the stub fills the schema's REQUIRED keys with the first legal value of
each, so the grammar the server built is the grammar answered - and when the schema offers
`testify` (cases C5c: the ids of the testimony menu, an ask_matter turn), it chooses the
first id that is not a refusal. A plain json_object call gets {"speech": ..., "thought": ...}.
Streaming (stream=true, /api/chat/stream) is answered as SSE in one content chunk.
The speech is a fixed marker line: scenarios assert STATES, never words.
"""
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional

STUB_LINE = "Stub line, my lord."
REFUSALS = {"refuse", "none", "decline", "nothing"}


def _first_legal(schema: Dict[str, Any], key: str = "") -> Any:
    """The first legal value of a JSON-schema node (a strict fence's own shape)."""
    if not isinstance(schema, dict):
        return None
    if "enum" in schema:
        vals = list(schema["enum"])
        if key == "testify":
            pick = next((v for v in vals if str(v).lower() not in REFUSALS), None)
            return pick if pick is not None else (vals[0] if vals else None)
        return vals[0] if vals else None
    if "const" in schema:
        return schema["const"]
    for alt in ("anyOf", "oneOf"):
        if alt in schema and schema[alt]:
            # prefer a null branch (an optional key left empty) over inventing an act
            nul = next((s for s in schema[alt] if isinstance(s, dict) and s.get("type") == "null"), None)
            return None if nul is not None else _first_legal(schema[alt][0], key)
    t = schema.get("type")
    if isinstance(t, list):
        if "null" in t:
            return None
        t = t[0] if t else None
    if t == "object":
        out = {}
        props = schema.get("properties") or {}
        for k in schema.get("required") or list(props):
            out[k] = _first_legal(props.get(k) or {}, k)
        return out
    if t == "array":
        return []
    if t == "string":
        return STUB_LINE if key in ("speech", "text", "line", "body") else ""
    if t == "integer":
        return int(schema.get("minimum", 0) or 0) if schema.get("minimum", 0) > 0 else 0
    if t == "number":
        return 0
    if t == "boolean":
        return False
    if t == "null":
        return None
    return None


def answer_for(body: Dict[str, Any]) -> Dict[str, Any]:
    rf = body.get("response_format") or {}
    if rf.get("type") == "json_schema":
        schema = ((rf.get("json_schema") or {}).get("schema")) or {}
        out = _first_legal(schema)
        if isinstance(out, dict):
            if "speech" in out and not out["speech"]:
                out["speech"] = STUB_LINE
            return out
    return {"thought": "stub", "action": "", "speech": STUB_LINE, "stated_facts": {},
            "leave_room": False, "whisper": False}


class LLMStub:
    def __init__(self, port: Optional[int] = None):
        self.port = port or self._free_port()
        self.base_url = f"http://127.0.0.1:{self.port}/v1"
        self.calls: List[Dict[str, Any]] = []
        self._lock = threading.Lock()
        self._srv: Optional[ThreadingHTTPServer] = None

    @staticmethod
    def _free_port() -> int:
        while True:
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                p = s.getsockname()[1]
            if p not in (8000, 8080):
                return p

    def start(self) -> "LLMStub":
        stub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, code, obj):
                data = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path.rstrip("/").endswith("/models"):
                    return self._json(200, {"object": "list", "data": [{"id": "default", "object": "model"}]})
                if self.path.endswith("/props"):
                    return self._json(200, {"stub": True})
                return self._json(404, {"error": "not found"})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(n) or b"{}")
                except ValueError:
                    body = {}
                if not self.path.rstrip("/").endswith("/chat/completions"):
                    return self._json(404, {"error": "not found"})
                ans = answer_for(body)
                content = json.dumps(ans)
                rf = body.get("response_format") or {}
                props = (((rf.get("json_schema") or {}).get("schema") or {}).get("properties") or {})
                prompt = "\n".join(str(m.get("content") or "") for m in body.get("messages") or [])
                with stub._lock:
                    stub.calls.append({"t": time.time(), "max_tokens": body.get("max_tokens"),
                                       "schema_keys": sorted(props), "testify_offered":
                                       list((props.get("testify") or {}).get("enum") or []),
                                       "answer": ans, "prompt": prompt[-6000:]})
                created = int(time.time())
                if body.get("stream"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    for delta, fin in (({"role": "assistant", "content": content}, None), ({}, "stop")):
                        chunk = {"id": "stub", "object": "chat.completion.chunk", "created": created,
                                 "model": "default",
                                 "choices": [{"index": 0, "delta": delta, "finish_reason": fin}]}
                        self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode("utf-8"))
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                    return
                return self._json(200, {
                    "id": "stub", "object": "chat.completion", "created": created, "model": "default",
                    "choices": [{"index": 0, "finish_reason": "stop",
                                 "message": {"role": "assistant", "content": content}}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})

        self._srv = ThreadingHTTPServer(("127.0.0.1", self.port), H)
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        if self._srv is not None:
            self._srv.shutdown()
            self._srv.server_close()
            self._srv = None

    def testified(self) -> List[Dict[str, Any]]:
        """The calls whose schema offered testimony, with the id chosen."""
        with self._lock:
            return [c for c in self.calls if c["testify_offered"]]
