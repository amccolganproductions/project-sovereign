"""LIVE smoke for the fetch errand — the player's use case, end to end.

Reproduces the live-play use case: the lord right-clicks a soul across
the keep, sends the page, and goes about his day (each loop iteration
ticks one game minute — the design: the world moves when the player
acts; only the errand's FIRST step is instant). The page must leave at
once, cross the keep as the minutes pass, deliver a grounded summons,
walk the accepted soul home on the follow tail, and SPEAK the outcome
— "as you bade" / "will not come" / "could not find".

Runs headless-model (SOVEREIGN_NO_LLM=1): the mechanics under test are
server-driven; the understudy answers the summons. The live llama (the
player's running game) is never touched.

Usage:
    python backend\\db\\errand_live_smoke.py <backend_dir> <world_copy_dir> [port]
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BACKEND = os.path.abspath(sys.argv[1])
WORLD = os.path.abspath(sys.argv[2])
PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 8321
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


# --- Phase 0: pre-read and warm the copy (then RELEASE it) ------------------
import kuzu  # noqa: E402

db = kuzu.Database(os.path.join(WORLD, "world.kuzu"))
conn = kuzu.Connection(db)


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
prow = rows("MATCH (p:Character) WHERE p.serves_cid = $c "
            "AND coalesce(p.is_dead, false) = false RETURN p.id, p.name",
            {"c": pid})
assert prow, "the player keeps no page in this world"
PAGE, PAGE_NAME = prow[0]
CANDS = rows(
    "MATCH (a:Character)-[:HAS_MET]-(p:Character {id: $p}) "
    "WHERE coalesce(a.is_placeholder, false) = false "
    "AND coalesce(a.is_dead, false) = false AND a.id <> $pg "
    "AND NOT 'Player' IN a.roles RETURN DISTINCT a.id, a.name LIMIT 10",
    {"p": pid, "pg": PAGE})
assert CANDS, "no met, enriched souls to fetch"
# Warm hearts say yes (the understudy's summons answer is mechanical),
# and a mid-morning clock keeps the page out of his bed.
for cid_w, _n in CANDS:
    for table in ("OPINION_OF", "TRUST_OF", "FEAR_OF"):
        try:
            conn.execute(
                f"MATCH (a:Character {{id: $a}})-[r:{table}]->"
                f"(b:Character {{id: $b}}) SET r.score = 100",
                {"a": cid_w, "b": pid})
        except Exception:
            pass
try:
    conn.execute("MATCH (g:GameState) SET g.current_time = 600")
except Exception:
    pass
print(f"[smoke] page: {PAGE_NAME}; {len(CANDS)} candidate quarries",
      flush=True)
conn.close()
db.close()

# --- Phase 1: boot the real server on the copy ------------------------------
env = dict(os.environ)
env["SOVEREIGN_WORLD_DIR"] = WORLD
env["SOVEREIGN_PROBE"] = "1"
env["SOVEREIGN_NO_LLM"] = "1"
_blog = open(os.path.join(WORLD, "backend.log"), "w", encoding="utf-8",
             errors="replace")
proc = subprocess.Popen(
    [find_venv_python(BACKEND),
     "-m", "uvicorn", "main:app", "--port", str(PORT)],
    cwd=BACKEND, env=env,
    stdout=_blog, stderr=subprocess.STDOUT)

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

    # --- Phase 2: stand in the keep; the page attends -----------------------
    room0 = http("/api/room", timeout=90)
    http(f"/api/dev/bring/{PAGE}", timeout=60)  # the page attends his lord

    st0 = http("/api/errand/state", timeout=30)
    clock0 = None
    try:
        clock0 = http("/api/room", timeout=60).get("time")
    except Exception:
        pass

    # --- Phase 3: the use case — order the fetch, then STAND STILL ----------
    # The page may be mid-morning-valet right after boot (he seeks his
    # lord to attend him) — a real player would simply wait for him.
    r = None
    TARGET = TARGET_NAME = None
    wait_until = time.monotonic() + 120
    while time.monotonic() < wait_until and r is None:
        for cid_c, name_c in CANDS:
            try:
                r = http("/api/errand/fetch", {"target_cid": cid_c},
                         timeout=60)
                TARGET, TARGET_NAME = cid_c, name_c
                break
            except urllib.error.HTTPError as he:
                detail = he.read().decode()[:80]
                if "page_busy" in detail or "page_away" in detail:
                    break  # the page himself is occupied — pulse and retry
                print(f"[smoke] {name_c}: refused ({detail})", flush=True)
        if r is None:
            # The page is at his morning duties: live like a player —
            # stroll a couple of minutes, then ask again. (Only BEFORE
            # the fetch: after it, the lord stands perfectly still.)
            try:
                http("/api/tick", {"minutes": 2}, timeout=90)
                http("/api/idle/pulse", {}, timeout=60)
            except Exception:
                pass
            time.sleep(2)
    check("the fetch is accepted by the court",
          bool(r and r.get("errand")), f"resp={r}")
    if not TARGET:
        raise SystemExit(1)
    try:
        who = http(f"/api/dev/who?q="
                   + urllib.parse.quote(TARGET_NAME.split()[-1].lower()),
                   timeout=30)
        t_room = next((s.get("room") for s in who.get("souls", [])
                       if s.get("cid") == TARGET), None)
        print(f"[smoke] quarry {TARGET_NAME} stands in {t_room}", flush=True)
    except Exception:
        pass
    t0 = time.monotonic()

    stages_seen = set()
    events_seen = []
    outcome = None
    done = False
    while time.monotonic() - t0 < 240 and not done:
        time.sleep(1.5)
        try:
            # The lord goes about his day (walking passes game time —
            # the design: the world moves when the player acts). Tick
            # responses carry feed lines of their own — the report may
            # ride either channel.
            tk = http("/api/tick", {"minutes": 1}, timeout=90)
            for e in tk.get("events") or []:
                if e not in events_seen:
                    events_seen.append(e)
                    print(f"[feed] {e}", flush=True)
        except Exception:
            pass
        try:
            p = http("/api/idle/pulse", {}, timeout=60)
            for e in p.get("events") or []:
                if e not in events_seen:
                    events_seen.append(e)
                    print(f"[feed] {e}", flush=True)
        except Exception as exc:
            print(f"[pulse] {exc}", flush=True)
        try:
            st = http("/api/errand/state", timeout=30)
            rec = st.get("errand") or {}
            if rec.get("stage"):
                stages_seen.add(rec["stage"])
            outcome = rec.get("outcome") or outcome
            done = rec.get("stage") == "done"
        except Exception as exc:
            print(f"[state] {exc}", flush=True)

    took = time.monotonic() - t0
    print(f"[smoke] stages={sorted(stages_seen)} outcome={outcome} "
          f"took={took:.0f}s real", flush=True)
    check("the hunt truly ran (hunt stage seen)", "hunt" in stages_seen)
    check("the errand resolved in an afternoon's stroll", done,
          f"stages={sorted(stages_seen)} after {took:.0f}s")
    check("the outcome is a real answer",
          outcome in ("accepted", "refused", "not_found"),
          f"outcome={outcome}")
    spoken = [e for e in events_seen
              if ("as you bade" in e or "will not come" in e
                  or "could not find" in e or "attending" in e
                  or "returns alone" in e or "has word for you" in e)]
    check("the outcome was SPOKEN to the lord", bool(spoken),
          f"events={events_seen[-6:]}")
    clock1 = None
    try:
        clock1 = http("/api/room", timeout=60).get("time")
    except Exception:
        pass
    print(f"[smoke] game clock: {clock0} -> {clock1}", flush=True)
finally:
    try:
        proc.terminate()
        proc.wait(timeout=15)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    _blog.close()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print(f"  FAILED: {f}")
sys.exit(1 if FAILED else 0)
