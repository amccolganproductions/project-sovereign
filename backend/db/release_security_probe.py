"""Release security & privacy probe — pure offline, never touches a live world."""
from __future__ import annotations

import ast, io, os, re, socket, sys, tempfile, threading, uuid, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
for _p in (str(_BACKEND), str(_BACKEND.parent / "tools")):
    if _p not in sys.path: sys.path.insert(0, _p)

import bug_report as BR, dialogue_prompts as DP, llm_providers as LP  # noqa: E401, E402

PASSED, FAILED = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASSED if ok else FAILED).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f" ({detail})" if detail and not ok else ""))


# 1. Prompt hygiene
dp_src = (_BACKEND / "dialogue_prompts.py").read_text(encoding="utf-8")
tail_low = DP.DLG_STATIC_RULES_TAIL.lower()
check("DLG_STATIC_RULES_TAIL removes red-flag terms",
      not any(b in tail_low for b in ("non-con", "hatespeech", "sexual glorification", "handicapped trans")))
check("DLG_STATIC_RULES_TAIL preserves <professional_legality> tag",
      "<professional_legality>" in DP.DLG_STATIC_RULES_TAIL and "</professional_legality>" in DP.DLG_STATIC_RULES_TAIL)
check("tracked dialogue_prompts.py contains no <adult_mode> block",
      "<adult_mode>" not in dp_src and "</adult_mode>" not in dp_src and "performing oral" not in dp_src.lower())

with tempfile.TemporaryDirectory(prefix="adultlocal_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.gettempdir()) as _atd:
    _af = Path(_atd) / "adult_mode.local.txt"
    _af.write_text("<adult_mode>\nLOCAL_ONLY_TEST\n</adult_mode>\n\n", encoding="utf-8")
    _saved_dist = os.environ.get("SOVEREIGN_DISTRIBUTABLE")
    try:
        os.environ.pop("SOVEREIGN_DISTRIBUTABLE", None)
        check("_load_adult_mode loads dev local file when not in dist",
              "LOCAL_ONLY_TEST" in DP._load_adult_mode(str(_af)))
        os.environ["SOVEREIGN_DISTRIBUTABLE"] = "1"
        check("_load_adult_mode returns '' in dist even if local file exists",
              DP._load_adult_mode(str(_af)) == "")
    finally:
        if _saved_dist is None:
            os.environ.pop("SOVEREIGN_DISTRIBUTABLE", None)
        else:
            os.environ["SOVEREIGN_DISTRIBUTABLE"] = _saved_dist

# 2. main.py AST checks: _rules_for_speaker, CORS, prompt_editor gating
main_tree = ast.parse((_BACKEND / "main.py").read_text(encoding="utf-8"))
ns: dict = {"re": re, "os": os, "read_intimacy_setting": lambda: "fade"}
for node in main_tree.body:
    if (isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in ("_ADULT_BLOCK_RE", "_ADULT_MODE_ONLY_RE", "_LAST_DLG_SYSTEM") for t in node.targets)) \
            or (isinstance(node, ast.FunctionDef) and node.name in ("_rules_for_speaker", "warm_llm_kv")):
        exec(compile(ast.Module([node], []), "main.py", "exec"), ns)

rules_fn = ns["_rules_for_speaker"]
sample_rules_with_adult = DP.DLG_STATIC_RULES_TAIL + "<adult_mode>\nSYNTHETIC_ADULT_TEST\n</adult_mode>\n\n"
fade_adult = rules_fn(sample_rules_with_adult, 25)
check("_rules_for_speaker strips <adult_mode> in fade mode (keeps legality)", "<adult_mode>" not in fade_adult and "<professional_legality>" in fade_adult)
ns["read_intimacy_setting"] = lambda: "play"
play_child, play_adult = rules_fn(sample_rules_with_adult, 14), rules_fn(sample_rules_with_adult, 25)
check("_rules_for_speaker strips BOTH blocks for age < 18", "<adult_mode>" not in play_child and "<professional_legality>" not in play_child)
check("_rules_for_speaker keeps BOTH blocks for adult in play mode", "<adult_mode>" in play_adult and "<professional_legality>" in play_adult)

warm_msgs: list[str] = []
class _StubCompletions:
    def create(self, **kw):
        warm_msgs.append(kw["messages"][0]["content"])
class _StubChat:
    completions = _StubCompletions()
ns.update(
    read_intimacy_setting=lambda: "fade",
    llama_launch=type("LL", (), {"api_mode": staticmethod(lambda: False)})(),
    ai_client=type("AC", (), {"chat": _StubChat()})(),
    DLG_STATIC_CRITICAL=DP.DLG_STATIC_CRITICAL,
    DLG_STATIC_RULES=DP.DLG_STATIC_RULES,
    DLG_STATIC_SCHEMA=DP.DLG_STATIC_SCHEMA,
)
_saved_no_llm = os.environ.pop("SOVEREIGN_NO_LLM", None)
try:
    ns["warm_llm_kv"]()
finally:
    if _saved_no_llm is not None:
        os.environ["SOVEREIGN_NO_LLM"] = _saved_no_llm
check("warm_llm_kv strips <adult_mode> in fade mode (keeps legality)",
      bool(warm_msgs) and "<adult_mode>" not in warm_msgs[0] and "<professional_legality>" in warm_msgs[0])

cors_calls = [n for n in ast.walk(main_tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
              and n.func.attr == "add_middleware" and n.args and isinstance(n.args[0], ast.Name) and n.args[0].id == "CORSMiddleware"]
cors_kw = {kw.arg: ast.literal_eval(kw.value) for c in cors_calls for kw in c.keywords if kw.arg}
check("CORS allow_origins excludes '*'", isinstance(cors_kw.get("allow_origins"), list) and "*" not in cors_kw["allow_origins"])
check("CORS allow_origins excludes 'null'", isinstance(cors_kw.get("allow_origins"), list) and "null" not in cors_kw["allow_origins"])
check("CORS allow_origin_regex restricts to loopback",
      "127" in str(cors_kw.get("allow_origin_regex", "")) and "localhost" in str(cors_kw.get("allow_origin_regex", "")))
perf_fn = next(n for n in main_tree.body if isinstance(n, ast.FunctionDef) and n.name == "get_perf_mode")
check("GET /api/perf-mode formats custom_gguf via custom_gguf_display", "custom_gguf_display" in ast.unparse(perf_fn))
check("prompt_editor_api import/mount gated on SOVEREIGN_DISTRIBUTABLE", any(
    isinstance(n, ast.If) and "SOVEREIGN_DISTRIBUTABLE" in ast.unparse(n.test)
    and any(isinstance(s, ast.Import) and any(a.name == "prompt_editor_api" for a in s.names) for s in n.body)
    for n in main_tree.body
))
check("portrait_engine scrubs NanoGPT errors", "LP.scrub_secrets(str(e))" in (_BACKEND / "portrait_engine.py").read_text(encoding="utf-8"))

# 3. bug_report._grab and _scrub
check("_grab(SnapRequest()) zero rect -> None", BR._grab(BR.SnapRequest()) is None)
check("_grab sub-minimum rect -> None", BR._grab(BR.SnapRequest(outer_w=100, outer_h=100)) is None)
scrubbed = BR._scrub(
    'sk-ant-api03-SecretTest9999 x-api-key: hdr-secret-99999 Bearer tok_abcdefghijklmnop1234 '
    '{"token":"tok_json_secret99","secret":"sec_json_secret99"} C:\\Users\\alice\\Desktop\\foo'
)
check("_scrub redacts secrets and Windows user path",
      all(t not in scrubbed for t in ("SecretTest9999", "hdr-secret-99999", "abcdefghijklmnop", "tok_json_secret99", "sec_json_secret99", "alice"))
      and "<USER_DIR>" in scrubbed, scrubbed)

orig_scrub = LP.scrub_secrets
try:
    LP.scrub_secrets = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    closed = BR._scrub("sk-ant-api03-MUSTNOTLEAK")
    check("_scrub fails CLOSED on exception", closed == "[text withheld: scrub error]" and "MUSTNOTLEAK" not in closed, closed)
finally:
    LP.scrub_secrets = orig_scrub

# 4. bugs_submit: redaction, metadata, in-memory prompts, compressed ZIP upload, offline fallback
received: list[dict] = []


class _StubDropbox(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        received.append({"path": self.path, "ct": self.headers.get("Content-Type"), "build": self.headers.get("X-Sovereign-Build"), "body": body})
        self.send_response(201); self.end_headers(); self.wfile.write(b'{"ok":true,"id":"test-1"}')


with tempfile.TemporaryDirectory(prefix="relsec_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.gettempdir()) as td:
    tmp = Path(td)
    logs, gen_dir, worlds_dir, inbox_dir = tmp / "logs", tmp / "gen", tmp / "worlds", tmp / "bugs" / "inbox"
    logs.mkdir(); gen_dir.mkdir()
    (tmp / "VERSION.txt").write_text("Project Sovereign dist\ncode: deadbeef (test)\n", encoding="utf-8")
    (logs / "backend.log").write_text(
        "16:45:12.100 [boot] ok\n"
        "16:45:12.200 --- DEBUG: Dialogue Generator Combined Response ---\n"
        "16:45:12.201 {\"speech\":\"PRIVATE_NPC_LINE\"}\n"
        "16:45:12.345 ------------------------------------------\n"
        "16:45:12.400 [chat] end\n"
        "--- DEBUG: Dialogue Generator Combined Response (Perspective Retry) ---\n"
        "{\"speech\":\"PRIVATE_RETRY_LINE\"}\n"
        "------------------------------------------\n"
        "[chat] post_retry\n", encoding="utf-8")
    (gen_dir / "gen.log").write_text(
        "16:45:10.000 [gen] start\n"
        "16:45:10.100 [gen] the lord's tastes: {'hair': 'auburn'}\n"
        "[gen] the lord's tastes: {'eyes': 'green'}\n"
        "16:45:10.200 [gen] finished\n", encoding="utf-8")

    from db import world_paths as _wp
    from PIL import Image
    saved = (BR._ROOT, BR._LOGS, BR._INBOX, _wp.gen_dir,
             os.environ.get("SOVEREIGN_WORLDS_DIR"), os.environ.get("SOVEREIGN_BUG_UPLOAD_URL"), os.environ.get("SOVEREIGN_DISTRIBUTABLE"))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _StubDropbox)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    s_dead = socket.socket(); s_dead.bind(("127.0.0.1", 0)); dead_port = s_dead.getsockname()[1]; s_dead.close()
    try:
        BR._ROOT, BR._LOGS, BR._INBOX = tmp, logs, inbox_dir
        _wp.gen_dir = lambda wid=None: str(gen_dir)
        os.environ["SOVEREIGN_WORLDS_DIR"], os.environ["SOVEREIGN_DISTRIBUTABLE"] = str(worlds_dir), "1"
        BR.record_prompt("IN_MEM_PROMPT sk-ant-api03-PROMPTSECRET")
        snap_img = Image.new("RGB", (2400, 1200), (80, 120, 160))

        os.environ["SOVEREIGN_BUG_UPLOAD_URL"] = f"http://127.0.0.1:{dead_port}"
        with BR._snaps_lock:
            BR._snaps["s1"] = {"at": 1700000000.0, "img": snap_img, "marks": {}, "prompts": BR._newest_prompts()}
        r1 = BR.bugs_submit(BR.SubmitRequest(
            snap_id="s1", description="Test offline", include_prompts=False, include_screenshot=False,
            client={"calls": [{"url": "/api/chat", "method": "POST", "body": '{"msg":"SECRET_CHAT"}'}]},
        ))
        f1 = tmp / r1["path"]
        g1, b1, c1, m1 = ((f1 / n).read_text(encoding="utf-8") for n in ("gen.log.txt", "backend.log.txt", "client.json", "report.md"))
        iid = (worlds_dir / "install_id.txt").read_text(encoding="utf-8").strip()
        check("include_prompts=False strips lord's tastes (stamped & unstamped)",
              "the lord's tastes" not in g1 and "auburn" not in g1 and "green" not in g1 and "[gen] finished" in g1, g1)
        check("include_prompts=False strips dialogue response blocks and preserves post-block lines + hotkey divider",
              "PRIVATE_NPC_LINE" not in b1 and "PRIVATE_RETRY_LINE" not in b1
              and "[boot] ok" in b1 and "[chat] end" in b1 and "[chat] post_retry" in b1
              and "HOTKEY PRESSED HERE" in b1, b1)
        check("include_prompts=False strips /api/chat body", "SECRET_CHAT" not in c1)
        check("include_screenshot=False omits screen.png & prompts", not (f1 / "screen.png").exists() and not (f1 / "prompt_newest1.txt").exists())
        check("report.md embeds VERSION.txt & UUID4 install_id", "deadbeef" in m1 and iid in m1 and uuid.UUID(iid).version == 4)
        check("offline drop-box files locally with uploaded=False", r1["ok"] is True and r1["uploaded"] is False)

        os.environ["SOVEREIGN_BUG_UPLOAD_URL"] = f"http://127.0.0.1:{srv.server_address[1]}"
        with BR._snaps_lock:
            BR._snaps["s2"] = {"at": 1700000010.0, "img": snap_img, "marks": {}, "prompts": BR._newest_prompts()}
        r2 = BR.bugs_submit(BR.SubmitRequest(snap_id="s2", description="Test online", include_prompts=True, include_screenshot=True))
        p1 = (tmp / r2["path"] / "prompt_newest1.txt").read_text(encoding="utf-8")
        check("dist in-memory prompt ring writes scrubbed prompt", "IN_MEM_PROMPT" in p1 and "PROMPTSECRET" not in p1)
        check("online stub receives compressed ZIP & uploaded=True",
              r2["uploaded"] is True and len(received) == 1 and received[0]["path"] == "/submit"
              and received[0]["ct"] == "application/zip" and "deadbeef" in (received[0]["build"] or "")
              and received[0]["body"].startswith(b"PK\x03\x04"))
        if received:
            with zipfile.ZipFile(io.BytesIO(received[0]["body"])) as zf:
                names = set(zf.namelist())
                up_img = Image.open(io.BytesIO(zf.read("screen.jpg"))) if "screen.jpg" in names else None
            check("uploaded ZIP uses resized <=1920px screen.jpg (no PNG)",
                  "report.md" in names and "screen.jpg" in names and "screen.png" not in names and up_img is not None and up_img.width <= 1920)

        import pull_bugs as PB
        bad = io.BytesIO()
        with zipfile.ZipFile(bad, "w") as zf: zf.writestr("../escape.txt", "nope")
        slip = False
        try: PB.safe_extract(bad.getvalue(), tmp / "ext_bad")
        except ValueError: slip = True
        check("pull_bugs.safe_extract rejects zip-slip", slip and not (tmp / "escape.txt").exists())
    finally:
        srv.shutdown(); srv.server_close()
        BR._ROOT, BR._LOGS, BR._INBOX, _wp.gen_dir = saved[:4]
        for k, v in zip(("SOVEREIGN_WORLDS_DIR", "SOVEREIGN_BUG_UPLOAD_URL", "SOVEREIGN_DISTRIBUTABLE"), saved[4:]):
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED: print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
