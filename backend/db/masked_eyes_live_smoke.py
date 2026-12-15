"""LIVE smoke for masked eyes — REAL LLM, world copy.

Plays the playtest that motivated the change: the lord stands in a hall
with household staff about him — most of them LOD placeholders, wisps the
player can see and click but souls with no sheet yet — opens a parley, and
asks his companion who else is in the room.

Before the fix the answer was, honestly, "no one": `fetch_characters` and
`get_known_facts_about_others` both filter `is_placeholder = false`, so the
speaker's prompt held the two or three minted souls present and not one of
the servants standing at her elbow.

Hard checks are mechanical (the room really holds masked staff; the turn
answers). Whether the reply NAMES them is printed as a transcript and
checked softly — the model's words are the model's.

Usage:
    python backend\\db\\masked_eyes_live_smoke.py <backend_dir> <world_copy_dir> [port]
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

BACKEND = os.path.abspath(sys.argv[1])
WORLD = os.path.abspath(sys.argv[2])
PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 8331
BASE = f"http://127.0.0.1:{PORT}"
sys.path.insert(0, BACKEND)

from db.scenario_harness import find_venv_python

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def http(path, payload=None, timeout=60):
    req = urllib.request.Request(
        BASE + path,
        data=(json.dumps(payload).encode() if payload is not None else None),
        headers={"Content-Type": "application/json"},
        method=("POST" if payload is not None else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


# --- Phase 1: boot the real server, REAL LLM --------------------------------
env = dict(os.environ)
env["SOVEREIGN_WORLD_DIR"] = WORLD
env["SOVEREIGN_PROBE"] = "1"
env.pop("SOVEREIGN_NO_LLM", None)   # the model itself is under test
LOG = os.path.join(WORLD, "backend.log")
_blog = open(LOG, "w", encoding="utf-8", errors="replace")
proc = subprocess.Popen(
    [find_venv_python(BACKEND),
     "-m", "uvicorn", "main:app", "--port", str(PORT)],
    cwd=BACKEND, env=env, stdout=_blog, stderr=subprocess.STDOUT)

LIVERY = ("page", "handmaid", "maid", "servant", "guard", "physician",
          "steward", "cook", "baker", "groom", "chaplain", "sergeant",
          "usher", "lady-in-waiting", "chambermaid", "scullion", "porter",
          "marshal", "reeve", "clerk", "smith", "carter", "laundress")
SOLITUDE = ("no one", "no-one", "nobody", "none but", "we are alone",
            "quite alone", "only ourselves", "there is none")

try:
    up = False
    for _ in range(180):           # llama load can take a while
        try:
            http("/api/health", timeout=3)
            up = True
            break
        except Exception:
            time.sleep(2)
    check("the realm answers on a world copy (LLM on)", up)
    if not up:
        raise SystemExit(1)

    # --- Stand in the keep's Great Hall, where the household works ----------
    world = http("/api/world/overworld", timeout=120)
    fort = next(l for l in world["locations"] if l["type"] == "Fortification")
    http(f"/api/dev/plan_audit/{fort['id']}", timeout=180)
    s = http(f"/api/world/settlement/{fort['id']}", timeout=180)
    idx = next(i for i, b in enumerate(s["layout"]["buildings"])
               if b["name"] == "Keep")
    lot = http(f"/api/world/settlement/{fort['id']}/lot/{idx}", timeout=300)
    b = http(f"/api/world/building/{lot['structure_id']}", timeout=300)
    hall = next(r for r in b["rooms"] if r["name"] == "Great Hall")
    http(f"/api/dev/teleport/{hall['id']}", timeout=120)
    room = http("/api/room", timeout=180)

    masked = [n for n in room["npcs"] if n.get("named") is False]
    minted = [n for n in room["npcs"] if n.get("named") is True]
    print(f"\n[smoke] {room['current_time']} in the {hall['name']} — "
          f"{len(room['npcs'])} present: {len(minted)} known by name, "
          f"{len(masked)} known only by livery", flush=True)
    for n in masked[:8]:
        print(f"    · {n['name']} — {n.get('activity')}", flush=True)
    check("the hall holds staff the player can see but has no sheet for",
          len(masked) >= 2, f"masked={len(masked)}")
    if not masked:
        raise SystemExit(1)

    partner = (minted or room["npcs"])[0]
    print(f"[smoke] the lord speaks with {partner['name']}\n", flush=True)

    def say(msg, timeout=300):
        r = http("/api/chat", {"message": msg, "to_npc": partner["id"]},
                 timeout=timeout)
        t = (r.get("turn") or {}) if isinstance(r, dict) else {}
        print(f"  LORD: {msg}", flush=True)
        if (t.get("action") or "").strip() not in ("", "Says"):
            print(f"  [beat] {t['action']}", flush=True)
        print(f"  {t.get('winner_name', partner['name'])}: "
              f"{(t.get('speech') or '').strip()}\n", flush=True)
        return t

    # /api/health answers while llama is still pulling weights into VRAM —
    # the first line then comes back 503 "Loading model" and the turn reads
    # "I cannot find my words". Spend that on a greeting nobody scores.
    warm = False
    for _ in range(12):
        t0 = say("Good morrow to you.", timeout=300)
        if "cannot find my words" not in (t0.get("speech") or ""):
            warm = True
            break
        print("  [warm] the mind engine is still loading — waiting\n",
              flush=True)
        time.sleep(15)
    check("the mind engine is warm", warm)

    asks = [
        "A word aside. Tell me plainly — who else is in this room with us?",
        "The servants, I mean. Name what you see about us.",
    ]
    named_livery, claimed_alone, answered = set(), [], False
    for ask in asks:
        t = say(ask)
        answered = answered or bool(t.get("speech") or t.get("action"))
        prose = f"{t.get('action') or ''} {t.get('speech') or ''}".lower()
        found = sorted({w for w in LIVERY if w in prose})
        alone = [p for p in SOLITUDE if p in prose]
        print(f"  [read] livery named: {found or 'none'}", flush=True)
        print(f"  [read] solitude claimed: {alone or 'none'}", flush=True)
        named_livery.update(found)
        claimed_alone.extend(alone)
        if named_livery:
            break   # she has accounted for them; no need to press

    check("the turn answers", answered)
    check("she does not swear the room empty over the servants' heads",
          not claimed_alone, f"said {claimed_alone}")
    check("asked, she accounts for the household folk standing there",
          bool(named_livery), "no livery named in either reply")

    http("/api/parley/leave", {}, timeout=60)
finally:
    try:
        proc.terminate()
        proc.wait(timeout=20)
    except Exception:
        proc.kill()
    _blog.close()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
for f in FAILED:
    print("  FAILED: " + f, flush=True)
sys.exit(1 if FAILED else 0)
