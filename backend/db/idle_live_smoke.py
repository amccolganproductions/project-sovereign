"""LIVE smoke for the idle-brain epic — the real backend, the real model.

Boots uvicorn on a world COPY (llama and all), nudges one soul to TALK via
the probe lever, and watches the idle monitor's own feed for the payoff:
a scene opens, REAL spoken lines land, the scene closes — and after
shutdown the familiarity ledger shows the pair truly spent the minutes
(SPOKE_WITH), proving the reckoning wiring end-to-end.

Usage (game server STOPPED; GPU free):
    python backend\\db\\idle_live_smoke.py <backend_dir> <world_copy_dir> <port>
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

BACKEND = os.path.abspath(sys.argv[1])
WORLD = os.path.abspath(sys.argv[2])
PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 8123
BASE = f"http://127.0.0.1:{PORT}"
sys.path.insert(0, BACKEND)

from db.scenario_harness import find_venv_python

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def http(path, payload=None, timeout=30):
    req = urllib.request.Request(
        BASE + path,
        data=(json.dumps(payload).encode() if payload is not None else None),
        headers={"Content-Type": "application/json"},
        method=("POST" if payload is not None else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


# --- Phase 0: pre-read the copy (then RELEASE it for the server) -----------
import kuzu  # noqa: E402

db = kuzu.Database(os.path.join(WORLD, "world.kuzu"))
conn = kuzu.Connection(db)


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


spoke_before = {}
for r in rows("MATCH (a:Character)-[s:SPOKE_WITH]->(b:Character) "
              "RETURN a.id, b.id, coalesce(s.minutes, 0)"):
    spoke_before[(r[0], r[1])] = int(r[2] or 0)
print(f"[smoke] SPOKE_WITH edges before: {len(spoke_before)}", flush=True)

# A MET pair of enriched souls — the player's saved room may stand empty
# (a night save, a private chamber), so the smoke stages its own scene via
# dev/bring. Met matters: the understudy only talks to known faces.
pair_rows = rows(
    "MATCH (a:Character)-[:HAS_MET]-(b:Character) "
    "WHERE coalesce(a.is_placeholder, false) = false "
    "AND coalesce(b.is_placeholder, false) = false "
    "AND coalesce(a.is_dead, false) = false "
    "AND coalesce(b.is_dead, false) = false "
    "AND NOT 'Player' IN a.roles AND NOT 'Player' IN b.roles "
    "AND a.id < b.id RETURN a.id, a.name, b.id, b.name LIMIT 1")
assert pair_rows, "no met pair of enriched souls in this world"
A_CID, A_NAME, B_CID, B_NAME = pair_rows[0]
print(f"[smoke] staging pair: {A_NAME} + {B_NAME}", flush=True)
conn.close()
db.close()

# --- Phase 1: boot the real server on the copy -----------------------------
env = dict(os.environ)
env["SOVEREIGN_WORLD_DIR"] = WORLD
env["SOVEREIGN_PROBE"] = "1"
env.pop("SOVEREIGN_NO_LLM", None)        # the model IS the point
proc = subprocess.Popen(
    [find_venv_python(BACKEND),
     "-m", "uvicorn", "main:app", "--port", str(PORT)],
    cwd=BACKEND, env=env,
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

try:
    up = False
    for _ in range(90):
        try:
            http("/api/health", timeout=3)
            up = True
            break
        except Exception:
            time.sleep(2)
    check("the realm answers on a world copy", up)
    if not up:
        raise SystemExit(1)

    # --- Phase 2: stage the pair at the lord's side -----------------------
    http("/api/room", timeout=60)          # let the world place everyone once
    b1 = http(f"/api/dev/bring/{A_CID}", timeout=60)
    b2 = http(f"/api/dev/bring/{B_CID}", timeout=60)
    check("the pair is brought to the lord's room",
          b1.get("ok") and b2.get("ok"), f"{b1} / {b2}")
    name_by_cid = {A_CID: A_NAME, B_CID: B_NAME}
    cands = [A_CID, B_CID]

    # --- Phase 3: wait for the MODEL itself (/v1/models — the same probe
    # the backend's own launch loop trusts; /health 404s on some builds) ---
    FALLBACK = "cannot find my words"
    llama_up = False
    for _ in range(150):                    # up to 5 minutes of model load
        try:
            with urllib.request.urlopen("http://127.0.0.1:8080/v1/models",
                                        timeout=3) as r:
                if r.status == 200:
                    llama_up = True
                    break
        except Exception:
            pass
        time.sleep(2)
    check("the model itself comes up (llama /v1/models)", llama_up)

    # --- Phase 4: a nudged TALK becomes truly SPOKEN lines ----------------
    since = 0
    scene_open = None
    lines = []
    closed = None
    real_lines = []
    deadline = time.monotonic() + 420
    tried = []
    while time.monotonic() < deadline \
            and (len(real_lines) < 2 or not closed):
        if scene_open is None and cands:
            nudge = cands[0]
            tried.append(nudge)
            cands = cands[1:] + [nudge]
            try:
                http("/api/idle/pulse", {"nudge_cid": nudge,
                                         "nudge_intent": "talk"}, timeout=90)
            except Exception as exc:
                print(f"[smoke] nudge pulse failed: {exc}", flush=True)
        else:
            try:
                http("/api/idle/pulse", {}, timeout=90)
            except Exception:
                pass
        try:
            log = http(f"/api/idle/log?since={since}", timeout=30)
        except Exception:
            time.sleep(3)
            continue
        since = log.get("seq", since)
        for e in log.get("entries", []):
            k, ap = e.get("kind"), e.get("applied") or ""
            if k == "scene" and ap == "scene:open" and scene_open is None:
                scene_open = e
                print(f"[smoke] scene opens: {e.get('name')} -> "
                      f"{e.get('target')} ({e.get('doing')})", flush=True)
            elif k == "scene" and ap == "scene:line":
                lines.append(e)
                if FALLBACK not in (e.get("doing") or ""):
                    real_lines.append(e)
                print(f"[smoke]   {e.get('name')}: {e.get('doing')}",
                      flush=True)
            elif k == "scene" and ap == "scene:close":
                closed = e
                print(f"[smoke] scene closes: {e.get('doing')}", flush=True)
                if len(real_lines) < 2:
                    # A fallback-only scene (the model choked): stage anew.
                    scene_open, closed, lines = None, None, []
                    time.sleep(6)
        time.sleep(4)

    check("a nudged talk OPENS a real scene", scene_open is not None,
          f"tried {len(tried)} nudges")
    check("REAL spoken lines land on the monitor — the model's own words, "
          "never the fallback",
          len(real_lines) >= 2,
          f"lines {len(lines)}, real {len(real_lines)}")
    check("the scene closes with a reason", closed is not None)

    pair = None
    if scene_open:
        a_cid = scene_open.get("cid")
        t_name = scene_open.get("target")
        b_cid = next((c for c, n in name_by_cid.items() if n == t_name), None)
        pair = (a_cid, b_cid)
finally:
    proc.terminate()
    try:
        proc.wait(timeout=20)
    except Exception:
        proc.kill()
    time.sleep(3)

# --- Phase 4: the ledger moved — the talk truly counted --------------------
db2 = kuzu.Database(os.path.join(WORLD, "world.kuzu"))
conn2 = kuzu.Connection(db2)


def rows2(q, p=None):
    res = conn2.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


moved = []
for r in rows2("MATCH (a:Character)-[s:SPOKE_WITH]->(b:Character) "
               "RETURN a.id, b.id, coalesce(s.minutes, 0)"):
    before = spoke_before.get((r[0], r[1]), 0)
    if int(r[2] or 0) > before:
        moved.append((r[0], r[1], before, int(r[2] or 0)))
check("the familiarity ledger moved — minutes were truly spent",
      bool(moved), "no SPOKE_WITH grew")
if pair and pair[1]:
    pm = [m for m in moved if {m[0], m[1]} <= {pair[0], pair[1]}
          or m[0] in pair or m[1] in pair]
    check("...and the scene's own pair is among the movers", bool(pm),
          f"pair {pair}, movers {[(m[0][:8], m[1][:8]) for m in moved[:4]]}")
conn2.close()
db2.close()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
sys.exit(1 if FAILED else 0)
