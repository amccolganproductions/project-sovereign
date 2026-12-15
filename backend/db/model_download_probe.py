"""Offline probe for local runtime detection, custom GGUF launch, and HF downloader."""
import ast, contextlib, json, os, re, shutil, socket, sys, tempfile, threading, time, types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import httpx

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path: sys.path.insert(0, _BACKEND)
os.environ.setdefault("SOVEREIGN_PROBE", "1")

import llama_launch as L  # noqa: E402
import model_download as MD  # noqa: E402

passed = failed = 0
def check(name, ok, detail=""):
    global passed, failed
    passed += int(bool(ok)); failed += int(not ok)
    print(f"  {'PASS' if ok else 'FAIL'} {name}" + (f" {detail}" if not ok and detail else ""))
def flag(argv, f): return argv[argv.index(f) + 1] if f in argv else None
def wait_done(timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        st = MD.get_status()
        if st["state"] != "downloading": return st
        time.sleep(0.02)
    return MD.get_status()

work = tempfile.mkdtemp(prefix="model_download_probe_",
                        dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.gettempdir())
E4B, E4B_MTP = "gemma-4-E4B-it-qat-UD-Q4_K_XL.gguf", "mtp-gemma-4-E4B-it.gguf"
M26, M26_MTP = "gemma-4-26B-A4B-it-qat-UD-Q4_K_XL.gguf", "mtp-gemma-4-26B-A4B-it.gguf"
PAYLOADS = {E4B: bytes((i * 31) % 256 for i in range(65536)), E4B_MTP: bytes((i * 17) % 256 for i in range(16384)),
            M26: b"X" * 131072, M26_MTP: b"Y" * 4096}
SEEN_RANGES = []

class StubHandler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        fn = self.path.lstrip("/")
        data = PAYLOADS.get(fn)
        if data is None: self.send_response(404); return self.end_headers()
        rng = self.headers.get("Range")
        if rng: SEEN_RANGES.append((fn, rng))
        m = re.match(r"bytes=(\d+)-", rng or "")
        start = int(m.group(1)) if m else 0
        if start >= len(data):
            self.send_response(416); self.send_header("Content-Range", f"bytes */{len(data)}"); return self.end_headers()
        body = data[start:]
        self.send_response(206 if m else 200); self.send_header("Content-Length", str(len(body)))
        if m: self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
        self.end_headers()
        step = 1024 if fn == M26 else 16384
        for i in range(0, len(body), step):
            try: self.wfile.write(body[i:i + step]); self.wfile.flush()
            except OSError: return
            if fn == M26: time.sleep(0.015)

s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
srv = ThreadingHTTPServer(("127.0.0.1", port), StubHandler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
stub_url = f"http://127.0.0.1:{port}"

try:
    root = os.path.join(work, "inst"); models = os.path.join(root, "models"); os.makedirs(models)
    check("empty dir: runtime=False local=False", not L.local_runtime_available(root) and not L.local_available(root))
    os.makedirs(os.path.join(root, "ai")); open(os.path.join(root, "ai", "llama-server.exe"), "wb").close()
    check("exe without gguf: runtime=True local=False", L.local_runtime_available(root) and not L.local_available(root))

    for fn, sz in (("my-model.gguf", 123), ("mtp-gemma.gguf", 50), ("style-LoRA.gguf", 50), ("notes.txt", 10), ("p.gguf.part", 99)):
        open(os.path.join(models, fn), "wb").write(b"a" * sz)
    listed = L.list_local_ggufs(root)
    check("list_local_ggufs filters mtp/lora/non-gguf",
          len(listed) == 1 and listed[0]["name"] == "my-model.gguf" and listed[0]["size_bytes"] == 123, str(listed))
    for bad in ("missing.gguf", "notes.txt"):
        threw = False
        try: L.write_custom_gguf(bad, root)
        except ValueError: threw = True
        check(f"write_custom_gguf rejects {bad}", threw)
    check("write_custom_gguf stores basename + flips local_available",
          L.write_custom_gguf("my-model.gguf", root) == "my-model.gguf"
          and L.read_custom_gguf(root) == os.path.abspath(os.path.join(models, "my-model.gguf")) and L.local_available(root))
    argv, notes = L.build_argv("balanced", "custom", L.default_paths(root))
    check("custom build_argv flags",
          flag(argv, "-m") == L.read_custom_gguf(root) and flag(argv, "--fit") == "on" and flag(argv, "--fit-target") == "1200"
          and flag(argv, "--cache-ram") == "0" and flag(argv, "--load-mode") == "none" and flag(argv, "--reasoning") == "off"
          and flag(argv, "-c") == "49152" and flag(argv, "-np") == "2"
          and "--swa-full" not in argv and "-md" not in argv and "--n-gpu-layers" not in argv and len(notes) == 1, str((argv, notes)))
    ext = os.path.join(work, "external.gguf"); open(ext, "wb").write(b"gguf")
    L.write_custom_gguf(ext, root)
    ms_p = L.machine_settings_path(root)
    ms_d = json.load(open(ms_p, encoding="utf-8")); ms_d["dialogue_model"] = "custom"
    open(ms_p, "w", encoding="utf-8").write(json.dumps(ms_d))
    check("write_custom_gguf abs path + clear pops dialogue_model=='custom'",
          L.read_custom_gguf(root) == os.path.abspath(ext)
          and L.write_custom_gguf("", root) == "" and L.read_custom_gguf(root) == ""
          and "dialogue_model" not in json.load(open(ms_p, encoding="utf-8"))
          and not L.local_available(root))

    # Blocker 5 + NIT 7: saved="local" with no local models -> "unconfigured" (or "claude" if key); write_provider_setting creates dirs
    prov_work = os.path.join(work, "prov_test")
    prov_worlds = os.path.join(prov_work, "nested", "worlds")
    saved_env = {k: os.environ.get(k) for k in ("SOVEREIGN_PROBE", "SOVEREIGN_LLM", "SOVEREIGN_WORLDS_DIR",
                                                 "SOVEREIGN_API_KEYS_FILE", "SOVEREIGN_API_KEY_FILE", "ANTHROPIC_API_KEY")}
    orig_local_avail = L.local_available
    try:
        for k in ("SOVEREIGN_PROBE", "SOVEREIGN_LLM", "ANTHROPIC_API_KEY"): os.environ.pop(k, None)
        os.environ["SOVEREIGN_WORLDS_DIR"] = prov_worlds
        os.environ["SOVEREIGN_API_KEYS_FILE"] = os.path.join(prov_work, "API_KEYS.json")
        os.environ["SOVEREIGN_API_KEY_FILE"] = os.path.join(prov_work, "none.txt")
        L.write_provider_setting("local")
        L.local_available = lambda base=None: False
        L._reset_provider_cache()
        check("saved='local' + no local models + no key -> 'unconfigured' (and write_provider_setting mkdirs)",
              L.llm_provider() == "unconfigured", L.llm_provider())
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-probe-key"
        L._reset_provider_cache()
        check("saved='local' + no local models + claude key -> 'claude'",
              L.llm_provider() == "claude", L.llm_provider())
    finally:
        L.local_available = orig_local_avail
        for k, v in saved_env.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v
        L._reset_provider_cache()

    # Blocker 4: launched_model, argv_ctx_slots, start_ai_server & set_dialogue_model (ultra vs custom + fallback)
    e4b_path = os.path.join(models, E4B); open(e4b_path, "wb").write(b"e4b"); paths_e4b = L.default_paths(root)
    check("only e4b installed: default/resolve/build_argv fall back from 26b to e4b",
          L.default_model_for("balanced", paths_e4b) == "e4b" and L.resolve_dialogue_model_path("26b", root) == os.path.abspath(e4b_path)
          and flag(L.build_argv("balanced", "26b", paths_e4b)[0], "-m") == e4b_path)
    p31_root = os.path.join(work, "only31b"); os.makedirs(os.path.join(p31_root, "models")); os.makedirs(os.path.join(p31_root, "ai"))
    open(os.path.join(p31_root, "ai", "llama-server.exe"), "wb").close()
    open(os.path.join(p31_root, "models", L.FILE_31B), "wb").close()
    paths_31b = L.default_paths(p31_root)
    argv_31b, _ = L.build_argv("performance", "26b", paths_31b)
    check("only 31b installed: launched_model=='31b' & ctx==24576",
          L.launched_model(argv_31b, paths_31b, "26b") == "31b" and L.argv_ctx_slots(argv_31b) == (49152, 2))
    L.write_custom_gguf(ext, p31_root)
    paths_31b_c = L.default_paths(p31_root)
    argv_uc, _ = L.build_argv("ultra", "custom", paths_31b_c)
    check("ultra + custom: custom wins with -c 49152 -np 2 and launched_model=='custom'",
          flag(argv_uc, "-m") == os.path.abspath(ext) and L.launched_model(argv_uc, paths_31b_c, "custom") == "custom"
          and L.argv_ctx_slots(argv_uc, 73728, 2) == (49152, 2))

    # AST-lift start_ai_server & set_dialogue_model from main.py to verify runtime globals & ultra/custom relaunch
    _main_tree = ast.parse(open(os.path.join(_BACKEND, "main.py"), encoding="utf-8").read())
    _fn_map = {n.name: n for n in _main_tree.body if isinstance(n, ast.FunctionDef) and n.name in ("start_ai_server", "set_dialogue_model")}
    _popens = []
    _mns = {
        "os": os, "llama_launch": L, "PERF_MODES": L.TIERS, "llama_process": None,
        "CURRENT_PERF_MODE": "performance", "CURRENT_DIALOGUE_MODEL": "26b", "DIALOGUE_CTX_PER_SLOT": 24576,
        "LAST_LLAMA_ARGV": None, "PERF_DEGRADED_FROM": None,
        "read_dialogue_model_setting": lambda: "26b", "__file__": os.path.join(p31_root, "main.py"),
        "subprocess": types.SimpleNamespace(Popen=lambda argv, **kw: _popens.append(list(argv)) or types.SimpleNamespace(poll=lambda: None)),
        "_terminate_model_proc": lambda p: None,
    }
    exec(compile(ast.Module([_fn_map["start_ai_server"]], []), "main.py", "exec"), _mns)
    _mns["start_ai_server"]("", mode="ultra", model="custom")
    check("start_ai_server(ultra, custom) sets CURRENT_DIALOGUE_MODEL='custom' & DIALOGUE_CTX_PER_SLOT=24576",
          _mns["CURRENT_DIALOGUE_MODEL"] == "custom" and _mns["DIALOGUE_CTX_PER_SLOT"] == 24576,
          str((_mns["CURRENT_DIALOGUE_MODEL"], _mns["DIALOGUE_CTX_PER_SLOT"])))
    _mns["__file__"] = os.path.join(root, "main.py")
    _mns["start_ai_server"]("", mode="balanced", model="26b")
    check("start_ai_server(balanced, 26b) with only e4b sets CURRENT_DIALOGUE_MODEL='e4b'",
          _mns["CURRENT_DIALOGUE_MODEL"] == "e4b" and _mns["DIALOGUE_CTX_PER_SLOT"] == 24576,
          str((_mns["CURRENT_DIALOGUE_MODEL"], _mns["DIALOGUE_CTX_PER_SLOT"])))

    _relaunches, _written_models = [], []
    _running = ["31b"]
    _sdm_ns = {
        "os": os, "app": types.SimpleNamespace(post=lambda *a, **kw: (lambda fn: fn)),
        "threading": types.SimpleNamespace(Thread=lambda **kw: types.SimpleNamespace(start=lambda: None)),
        "llama_launch": types.SimpleNamespace(
            api_mode=lambda: False, LEGACY_MODELS={}, MODELS=L.MODELS,
            read_custom_gguf=lambda: os.path.abspath(ext),
            model_available=lambda m: True, default_paths=lambda: paths_31b_c,
        ),
        "HTTPException": RuntimeError, "DialogueModelRequest": types.SimpleNamespace,
        "read_perf_setting": lambda: "ultra", "_running_model": lambda: _running[0],
        "write_dialogue_model_setting": lambda m: _written_models.append(m),
        "read_dialogue_model_setting": lambda: _written_models[-1] if _written_models else "26b",
        "_dialogue_model_path": lambda: os.path.abspath(ext),
        "CURRENT_PERF_MODE": "ultra", "PERF_DEGRADED_FROM": None,
        "_MODEL_LIFECYCLE": contextlib.nullcontext(),
        "world_manager": types.SimpleNamespace(maintenance=types.SimpleNamespace(set=lambda: None, clear=lambda: None), wait_for_drain=lambda **kw: None),
        "launch_llama": lambda *a, **kw: _relaunches.append(kw.get("model")) or "ultra",
        "warm_llm_kv": lambda: None,
    }
    exec(compile(ast.Module([_fn_map["set_dialogue_model"]], []), "main.py", "exec"), _sdm_ns)
    _sdm_ns["set_dialogue_model"](types.SimpleNamespace(model="custom"))
    _running[0] = "custom"
    _sdm_ns["set_dialogue_model"](types.SimpleNamespace(model="26b"))
    _running[0] = "31b"
    _sdm_ns["set_dialogue_model"](types.SimpleNamespace(model="e4b"))
    check("set_dialogue_model under ultra relaunches custom and exit-from-custom, skips 31b->e4b",
          _relaunches == ["custom", "26b"], str(_relaunches))

    # Blocker 3: upstream size drift (+1984 B), HTTP 416 promote, existing dst >= 90%, reject < 90%
    drift_dir = os.path.join(work, "dl_drift"); os.makedirs(drift_dir)
    drift_dst = os.path.join(drift_dir, E4B)
    expected_drifted = len(PAYLOADS[E4B]) - 1984
    with httpx.Client(follow_redirects=True, trust_env=False, timeout=httpx.Timeout(10.0)) as _hc:
        sz_d1 = MD._download_one(_hc, f"{stub_url}/{E4B}", drift_dst, expected_drifted, False, 0, 0, [expected_drifted], {"t": time.monotonic(), "b": 0, "ewma": 0.0})
        check("size drift (+1984 B vs expected_bytes) succeeds against server_total",
              sz_d1 == len(PAYLOADS[E4B]) and open(drift_dst, "rb").read() == PAYLOADS[E4B], str(sz_d1))
        sz_d2 = MD._download_one(_hc, f"{stub_url}/{E4B}", drift_dst, expected_drifted, False, 0, 0, [expected_drifted], {"t": time.monotonic(), "b": 0, "ewma": 0.0})
        check("existing dst >= 90% of expected accepted without re-download", sz_d2 == len(PAYLOADS[E4B]), str(sz_d2))
        os.remove(drift_dst)
        open(drift_dst + ".part", "wb").write(PAYLOADS[E4B])
        sz_416 = MD._download_one(_hc, f"{stub_url}/{E4B}", drift_dst, expected_drifted, False, 0, 0, [expected_drifted], {"t": time.monotonic(), "b": 0, "ewma": 0.0})
        check("HTTP 416 promotes drifted .part (offset == server_total > expected)",
              sz_416 == len(PAYLOADS[E4B]) and os.path.isfile(drift_dst) and not os.path.exists(drift_dst + ".part"), str(sz_416))
        tiny_dst = os.path.join(drift_dir, M26_MTP)
        tiny_err = False
        try:
            MD._download_one(_hc, f"{stub_url}/{M26_MTP}", tiny_dst, 65536, False, 0, 0, [65536], {"t": time.monotonic(), "b": 0, "ewma": 0.0})
        except RuntimeError:
            tiny_err = True
        check("response below 90% sanity floor is rejected", tiny_err and not os.path.exists(tiny_dst))

    dl_root = os.path.join(work, "dl_full"); MD.start_download("e4b", base=dl_root, base_url_override=stub_url); st = wait_done()
    e4b_dst, mtp_dst = os.path.join(dl_root, "models", E4B), os.path.join(dl_root, "models", E4B_MTP)
    cat = {r["id"]: r["installed"] for r in MD.catalog_status(dl_root)}
    check("full download completes with exact bytes and no .part left",
          st["state"] == "done" and open(e4b_dst, "rb").read() == PAYLOADS[E4B] and open(mtp_dst, "rb").read() == PAYLOADS[E4B_MTP]
          and not os.path.exists(e4b_dst + ".part") and cat == {"e4b": True, "26b": False, "31b": False}, str((st, cat)))

    res_root = os.path.join(work, "dl_resume"); os.makedirs(os.path.join(res_root, "models"))
    open(os.path.join(res_root, "models", E4B + ".part"), "wb").write(PAYLOADS[E4B][:20000])
    SEEN_RANGES.clear(); MD.start_download("e4b", base=res_root, base_url_override=stub_url); st2 = wait_done()
    check("resume sends Range: bytes=20000- and matches full payload",
          st2["state"] == "done" and (E4B, "bytes=20000-") in SEEN_RANGES
          and open(os.path.join(res_root, "models", E4B), "rb").read() == PAYLOADS[E4B], str((st2, SEEN_RANGES)))

    can_root = os.path.join(work, "dl_cancel"); MD.start_download("26b", base=can_root, base_url_override=stub_url)
    conflict = False
    try: MD.start_download("31b", base=can_root, base_url_override=stub_url)
    except RuntimeError: conflict = True
    t0 = time.monotonic()
    while MD.get_status()["downloaded_bytes"] == 0 and time.monotonic() - t0 < 2.0: time.sleep(0.01)
    st3 = MD.cancel_download()
    c_dst = os.path.join(can_root, "models", M26)
    check("cancel preserves .part and blocks concurrent start",
          conflict and st3["state"] == "cancelled" and not os.path.exists(c_dst)
          and os.path.isfile(c_dst + ".part") and 0 < os.path.getsize(c_dst + ".part") < len(PAYLOADS[M26]), str(st3))

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import llm_api
    app = FastAPI(); app.include_router(llm_api.router); c = TestClient(app)
    s_resp = c.get("/api/llm/state").json()
    check("GET /api/llm/state exposes local/download/custom fields",
          all(k in s_resp for k in ("local_runtime_available", "local_models", "download", "custom_gguf", "available_ggufs"))
          and [m["id"] for m in s_resp["local_models"]] == ["e4b", "26b", "31b"], str(list(s_resp)))
    check("download/custom-gguf/status/apply routes",
          c.post("/api/llm/download", json={"model_id": "nope"}).status_code == 400
          and c.post("/api/llm/custom-gguf", json={"path": "bad.txt"}).status_code == 400
          and all(k in c.get("/api/llm/download/status").json() for k in ("download", "local_available", "local_models"))
          and (L.local_available() or c.post("/api/llm/apply", json={"provider": "local"}).status_code == 400))

    # NIT 6: POST /api/llm/apply {provider: "local", model: "e4b"} while on local relaunches via set_dialogue_model
    _applied_local = []
    _orig_lm, _orig_la, _orig_lmi = llm_api.mainref.live_main, L.local_available, L.local_model_installed
    try:
        L.local_available = lambda base=None: True
        L.local_model_installed = lambda m, base=None: m == "e4b"
        llm_api.mainref.live_main = lambda: types.SimpleNamespace(
            _running_model=lambda: "26b",
            DialogueModelRequest=lambda model: types.SimpleNamespace(model=model),
            set_dialogue_model=lambda req: _applied_local.append(req.model),
        )
        r_al = c.post("/api/llm/apply", json={"provider": "local", "model": "e4b"})
        check("POST /api/llm/apply local+e4b while on local relaunches via set_dialogue_model",
              r_al.status_code == 200 and r_al.json() == {"restart": False} and _applied_local == ["e4b"],
              str((r_al.status_code, r_al.text, _applied_local)))
    finally:
        llm_api.mainref.live_main, L.local_available, L.local_model_installed = _orig_lm, _orig_la, _orig_lmi
finally:
    srv.shutdown()
    shutil.rmtree(work, ignore_errors=True)

print(f"\nmodel_download_probe: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
