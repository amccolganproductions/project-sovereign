"""
nanogpt_portrait_probe.py - api-providers P6: portraits painted by NanoGPT's z-image-turbo.

Offline, on a COPY of the world, against a FAKE images + usage server on a free port
(SOVEREIGN_NANOGPT_UPSTREAM). No live NanoGPT call, no ComfyUI, no model:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe nanogpt_portrait_probe

  A  painter_kind() under each provider / key / ComfyUI / GPU-backend combination
  B  the prompt fitter: a long spec is cut to <= 1200 chars, the opening and the framing
     tail survive; a short spec is returned byte-for-byte (the ComfyUI prompt is unchanged)
  C  a paint writes portrait + avatar where the ComfyUI path does, at the canvas size, and
     the request carries z-image-turbo, b64_json, a portrait size and a Bearer key
  D  quota: subscribed with none left -> no request; unsubscribed without the opt-in -> no
     request; unsubscribed WITH the opt-in -> one request; usage unreadable -> no request
  E  twins: one request, two files, identical bytes; an already-painted anchor -> no request
  F  failures: a 500 and a 402 give "not painted" (None), no exception, and 402 halts the run
  G  the size spelling: a 400 on 'x' is retried once with '*'
"""
import base64
import http.server
import io
import json
import os
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)

# ---- the environment, BEFORE the backend modules read it at import ---------------
TMP = tempfile.mkdtemp(prefix="nano_portrait_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
KEYS = os.path.join(TMP, "API_KEYS.json")
WORLDS = os.path.join(TMP, "worlds")
os.makedirs(WORLDS)
os.environ["SOVEREIGN_API_KEYS_FILE"] = KEYS
os.environ["SOVEREIGN_WORLDS_DIR"] = WORLDS
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
for _k in ("NANOGPT_API_KEY", "ANTHROPIC_API_KEY"):
    os.environ.pop(_k, None)

from PIL import Image  # noqa: E402
import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db import portrait as portrait_mod  # noqa: E402
import llama_launch  # noqa: E402
import portrait_engine as pe  # noqa: E402

PASS = FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


# ---- the fake NanoGPT -----------------------------------------------------------
def _png_b64():
    buf = io.BytesIO()
    Image.new("RGB", (64, 96), (120, 90, 60)).save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


CFG = {"status": 200, "reject_x": False,
       "usage": {"active": True, "state": "active", "limits": {"dailyImages": 100},
                 "dailyImages": {"used": 10, "remaining": 90, "degraded": False},
                 "routing": {"recommendedMode": "subscription"}},
       "usage_status": 200}
REQS = []


class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        raw = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/api/subscription/v1/usage":
            return self._send(CFG["usage_status"], CFG["usage"])
        self._send(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if self.path != "/api/v1/images/generations":
            return self._send(404, {})
        REQS.append({"body": body, "auth": self.headers.get("Authorization", "")})
        if CFG["reject_x"] and "x" in body.get("size", ""):
            return self._send(400, {"error": 400, "message": "bad size"})
        if CFG["status"] != 200:
            return self._send(CFG["status"], {"error": CFG["status"]})
        self._send(200, {"data": [{"b64_json": _png_b64()}], "cost": 0, "paymentSource": "subscription"})


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["SOVEREIGN_NANOGPT_UPSTREAM"] = f"http://127.0.0.1:{srv.server_address[1]}"


def setup(provider, key="nk-test-123456", comfy=False, gpu=None, paid=False):
    """One provider/key/ComfyUI/GPU combination, with every cache dropped."""
    os.environ["SOVEREIGN_LLM"] = provider
    llama_launch._reset_provider_cache()
    with open(KEYS, "w") as f:
        json.dump({"nanogpt": key} if key else {}, f)
    settings = {"nanogpt_paid_portraits": paid}
    if gpu:
        settings["gpu_backend"] = gpu
    with open(llama_launch.machine_settings_path(), "w") as f:
        json.dump(settings, f)
    fake = os.path.join(TMP, "ComfyUI")
    if comfy:
        os.makedirs(os.path.join(fake, ".venv", "Scripts"), exist_ok=True)
        for p in (os.path.join(fake, "main.py"), os.path.join(fake, ".venv", "Scripts", "python.exe")):
            open(p, "w").close()
    pe.COMFY_DIR = fake if comfy else os.path.join(TMP, "no-comfy")
    pe._NANO.update(at=0.0, subscribed=False, left=None, paints=0, fails=0, halt=False)
    del REQS[:]
    CFG.update(status=200, reject_x=False, usage_status=200)
    CFG["usage"]["dailyImages"]["remaining"] = 90
    CFG["usage"]["active"] = True
    CFG["usage"]["limits"] = {"dailyImages": 100}


def run(conn):
    pe.ensure_column(conn)
    pe._conn = conn
    ids = []
    res = conn.execute("MATCH (c:Character) RETURN c.id ORDER BY c.id")
    while res.has_next() and len(ids) < 40:
        ids.append(res.get_next()[0])
    souls = [i for i in ids if portrait_mod.load_soul(conn, i)]
    check("the world has souls to paint", len(souls) >= 3, str(len(ids)))
    a, b, c = souls[0], souls[1], souls[2]
    pdir = world_paths.portraits_dir()
    os.makedirs(pdir, exist_ok=True)

    def wipe():
        for i in souls[:6]:
            for p in (pe.portrait_path(i), pe.avatar_path(i)):
                if os.path.exists(p):
                    os.remove(p)

    # ---------------------------------------------------------------- A
    print("A. painter_kind")
    setup("nanogpt")
    check("nanogpt + key -> nanogpt", pe.painter_kind() == "nanogpt")
    setup("nanogpt", key="")
    check("nanogpt without a key, no ComfyUI -> none", pe.painter_kind() == "none")
    setup("nanogpt", key="", comfy=True)
    check("nanogpt without a key, ComfyUI installed -> comfy", pe.painter_kind() == "comfy")
    setup("claude", comfy=True)
    check("claude + ComfyUI installed -> comfy (a strong PC still paints)", pe.painter_kind() == "comfy")
    check("...and nothing is blocked", pe.gpu_blocks_painting() is False)
    setup("claude")
    check("claude, no ComfyUI -> none", pe.painter_kind() == "none" and pe.gpu_blocks_painting() is True)
    setup("claude", comfy=True, gpu="vulkan")
    check("claude + ComfyUI on the Vulkan build -> none", pe.painter_kind() == "none")
    setup("local")
    check("local dialogue keeps its old rule (comfy, installed or not)", pe.painter_kind() == "comfy")
    setup("local", gpu="vulkan")
    check("local on Vulkan -> none", pe.painter_kind() == "none")
    setup("nanogpt", gpu="vulkan")
    check("nanogpt on a Vulkan PC still paints (no card involved)", pe.painter_kind() == "nanogpt")

    # ---------------------------------------------------------------- B
    print("B. the prompt fitter")
    spec = portrait_mod.compose(portrait_mod.load_soul(conn, a)[0], 30, [])
    short = spec.to_text()
    check("a prompt already under the cap comes back unchanged",
          len(short) > 1200 or spec.to_text_fitted(1200) == short)
    big = portrait_mod.compose(portrait_mod.load_soul(conn, a)[0], 30, [])
    big.torso_desc = ", ".join(f"a heavy woollen garment number {i} trimmed with braid" for i in range(30))
    big.head_desc = ", ".join(f"a feature of the face, number {i}" for i in range(20))
    full = big.to_text()
    fitted = big.to_text_fitted(1200)
    check("an over-long prompt is cut to <= 1200", len(full) > 1200 and len(fitted) <= 1200,
          f"{len(full)} -> {len(fitted)}")
    tail = full[full.index(portrait_mod.LENS):]
    check("...the lens/framing/real-face tail is whole", fitted.endswith(tail))
    check("...the subject opening is whole", fitted.startswith(full[:60]))
    check("the ComfyUI prompt (to_text) is untouched by the fitter", big.to_text() == full)
    print(f"    (fitted {len(full)} -> {len(fitted)} chars; a real soul's prompt is {len(short)})")

    # ---------------------------------------------------------------- C
    print("C. a paint")
    setup("nanogpt")
    wipe()
    out = pe.paint(conn, a)
    check("paint returns the avatar path", out == pe.avatar_path(a), str(out))
    check("one request went out", len(REQS) == 1, str(len(REQS)))
    rq = REQS[0]["body"] if REQS else {}
    check("z-image-turbo, b64_json, n=1", rq.get("model") == "z-image-turbo"
          and rq.get("response_format") == "b64_json" and rq.get("n") == 1, str(rq)[:200])
    check("a listed portrait size", rq.get("size") in ("1024x1536", "1024*1536"), str(rq.get("size")))
    check("the prompt is <= 1200 chars and ends with the framing tail",
          len(rq.get("prompt", "")) <= 1200 and rq.get("prompt", "").endswith("unretouched."),
          str(len(rq.get("prompt", ""))))
    check("the Bearer key is sent", REQS and REQS[0]["auth"] == "Bearer nk-test-123456")
    def size_of(p):
        if not os.path.exists(p):
            return None
        with Image.open(p) as f:
            return f.size
    check("the portrait is written at the canvas size",
          size_of(pe.portrait_path(a)) == (portrait_mod.CANVAS_W, portrait_mod.CANVAS_H),
          str(size_of(pe.portrait_path(a))))
    check("the avatar is written at the avatar size",
          size_of(pe.avatar_path(a)) == (portrait_mod.AVATAR_PX,) * 2)
    check("is_painted sees it", pe.is_painted(a))

    # ---------------------------------------------------------------- D
    print("D. the quota")
    setup("nanogpt")
    wipe()
    CFG["usage"]["dailyImages"]["remaining"] = 0
    q = pe.nanogpt_quota(force=True)
    check("quota spent: subscribed, images_left 0", q["subscribed"] and q["images_left"] == 0, str(q))
    check("quota spent: paint sends nothing, returns None", pe.paint(conn, a) is None and not REQS)
    check("...and nothing is on disk", not pe.is_painted(a))
    setup("nanogpt")
    CFG["usage"]["active"] = False
    CFG["usage"]["limits"] = {"dailyImages": None}
    q = pe.nanogpt_quota(force=True)
    check("unsubscribed: subscribed False", q["subscribed"] is False and q["paid_ok"] is False, str(q))
    check("unsubscribed, no opt-in: nothing sent", pe.paint(conn, a) is None and not REQS)
    setup("nanogpt", paid=True)
    CFG["usage"]["active"] = False
    CFG["usage"]["limits"] = {"dailyImages": None}
    check("unsubscribed WITH the opt-in: one request", pe.paint(conn, a) and len(REQS) == 1)
    CFG["usage"]["limits"] = {"dailyImages": 100}
    CFG["usage"]["active"] = True
    setup("nanogpt")
    CFG["usage_status"] = 500
    wipe()
    q = pe.nanogpt_quota(force=True)
    check("usage unreadable: not treated as subscribed", q["subscribed"] is False and q["images_left"] is None, str(q))
    check("...so nothing is sent", pe.paint(conn, a) is None and not REQS)
    setup("nanogpt")
    CFG["usage"]["dailyImages"]["remaining"] = 1
    pe.nanogpt_quota(force=True)
    wipe()
    check("one image left: the first paint goes", bool(pe.paint(conn, a)))
    check("...the second does not (the count is kept between reads)", pe.paint(conn, b) is None and len(REQS) == 1)

    # ---------------------------------------------------------------- E
    print("E. twins")
    real_anchor = portrait_mod._twin_anchor
    portrait_mod._twin_anchor = lambda _c, cid: a if cid == b else None
    try:
        setup("nanogpt")
        wipe()
        check("twin, nobody painted: paints", bool(pe.paint(conn, b)))
        check("...ONE request, TWO files", len(REQS) == 1 and pe.is_painted(a) and pe.is_painted(b), str(len(REQS)))
        same = all(open(f(a), "rb").read() == open(f(b), "rb").read()
                   for f in (pe.portrait_path, pe.avatar_path))
        check("...the twin wears the anchor's face byte for byte", same)
        os.remove(pe.portrait_path(b))
        os.remove(pe.avatar_path(b))
        del REQS[:]
        check("anchor already painted: the twin is a copy", bool(pe.paint(conn, b)) and not REQS and pe.is_painted(b))
    finally:
        portrait_mod._twin_anchor = real_anchor

    # ---------------------------------------------------------------- F
    print("F. failures")
    setup("nanogpt")
    wipe()
    CFG["status"] = 500
    try:
        r = pe.paint(conn, a)
        raised = False
    except Exception as e:
        r, raised = None, e
    check("a 500 is 'not painted', no exception", r is None and not raised, str(raised))
    check("...nothing on disk", not pe.is_painted(a))
    setup("nanogpt")
    CFG["status"] = 402
    pe.paint(conn, a)
    n1 = len(REQS)
    pe.paint(conn, b)
    check("a 402 halts the run: no further request", n1 == 1 and len(REQS) == 1, f"{n1}, {len(REQS)}")
    check("...the halt reads as 'may not paint'", pe._nano_may_paint() is False)

    # ---------------------------------------------------------------- G
    print("G. the size spelling")
    setup("nanogpt")
    CFG["reject_x"] = True
    wipe()
    check("a 400 on 'x' is retried with '*' and paints", bool(pe.paint(conn, a)))
    check("...two requests, the second spelled with '*'",
          len(REQS) == 2 and "*" in REQS[1]["body"]["size"], str([r["body"]["size"] for r in REQS]))

    wipe()


def main():
    print("=== nanogpt portrait probe (api-providers P6) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        del conn
        db.close()
        srv.shutdown()
        import shutil
        shutil.rmtree(TMP, ignore_errors=True)
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


main()
