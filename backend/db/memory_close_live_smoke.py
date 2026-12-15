"""LIVE smoke: does a soul REMEMBER a conversation the moment it closes?

The bug this exists to catch, in the player's own words: "I had a long
conversation with someone, but they had NO recollection of it when I went up to
them and tried to continue the conversation moments later."

The cause was that no close path wrote a memory. `check_and_summarize_leavers`
writes only for souls who have LEFT THE ROOM; `/api/parley/leave` wrote nothing
at all; the settle path called the leaver sweep with a roster of people who
were all still standing there, every one of whom the "has left" test filtered
back out. The only real writer was /api/end-scene — the SLEEP button.

So this drives the ordinary shape of play and then asks the graph:

    talk → talk → "I take my leave" → does the verbatim record exist YET?

"Yet" is the whole test. The subjective LTM summary is an LLM call and is
allowed to take its time; the short_term raw transcript must be on disk before
the leave response returns, because the player can walk straight back up to the
same person — which is precisely what they did.

Usage:
    python backend\\db\\memory_close_live_smoke.py <backend_dir> <world_copy_dir> [port]

:8080 is a single shared GPU. Never run two live smokes at once.
"""
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request

BACKEND = os.path.abspath(sys.argv[1])
WORLD = os.path.abspath(sys.argv[2])
PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 8347
BASE = f"http://127.0.0.1:{PORT}"
sys.path.insert(0, BACKEND)
from db import scenario_harness as sh  # noqa: E402  (find_venv_python)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def http(path, payload=None, timeout=180):
    req = urllib.request.Request(
        BASE + path,
        data=(json.dumps(payload).encode() if payload is not None else None),
        headers={"Content-Type": "application/json"},
        method=("POST" if payload is not None else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


env = dict(os.environ)
env["SOVEREIGN_WORLD_DIR"] = WORLD
env["SOVEREIGN_PROBE"] = "1"
env.pop("SOVEREIGN_NO_LLM", None)
LOG = os.path.join(WORLD, "backend.log")
_blog = open(LOG, "w", encoding="utf-8", errors="replace")
proc = subprocess.Popen(
    [sh.find_venv_python(BACKEND),
     "-m", "uvicorn", "main:app", "--port", str(PORT)],
    cwd=BACKEND, env=env, stdout=_blog, stderr=subprocess.STDOUT)

TARGET = None
try:
    up = False
    for _ in range(240):
        try:
            http("/api/health", timeout=3)
            up = True
            break
        except Exception:
            time.sleep(2)
    check("the realm answers on a world copy (LLM on)", up)
    if not up:
        raise SystemExit(1)

    room = http("/api/room", timeout=300)
    people = [c for c in (room.get("npcs") or [])
              if not c.get("is_placeholder")]
    if not people:
        # 2026-10-05: the testbed (blackwatergard-392a3f) starts the lord ALONE
        # in his solar, so there is nobody here to talk to — a world
        # precondition, not a fault of the close. Stage company through the
        # dev hooks the sibling smokes use (/api/dev/who for the cid, then
        # /api/dev/bring to stand the soul in the lord's room): his own
        # attendant first, then any living grown soul of the world.
        _me = room.get("player") or {}
        _cands = []
        try:
            _w = http("/api/dev/who?q=" + urllib.parse.quote(
                str(_me.get("name") or "").lower()), timeout=60)
            for _s in (_w.get("souls") or []):
                _att = (_s.get("attendant") or {}).get("cid")
                if _s.get("cid") == _me.get("id") and _att:
                    _cands.append(_att)
            _w = http("/api/dev/who", timeout=60)
            for _s in (_w.get("souls") or []):
                if (_s.get("cid") != _me.get("id") and not _s.get("player")
                        and _s.get("dob") and str(_s["dob"]) < "1046-01-01"
                        and _s.get("cid") not in _cands):
                    _cands.append(_s["cid"])
        except Exception as e:
            print(f"[smoke] could not look anyone up to stage: {e}",
                  flush=True)
        for _cid in _cands[:6]:
            try:
                http(f"/api/dev/bring/{_cid}", timeout=120)
            except Exception as e:
                print(f"[smoke] could not bring {_cid}: {e}", flush=True)
                continue
            room = http("/api/room", timeout=300)
            people = [c for c in (room.get("npcs") or [])
                      if not c.get("is_placeholder")]
            if people:
                print(f"[smoke] staged company: brought {_cid} to the lord",
                      flush=True)
                break
        if not people:
            print("[smoke] PRECONDITION NOT MET: this smoke needs the lord "
                  "to have someone enriched to talk to. It tried to bring "
                  "his attendant page and then any living grown soul "
                  "through /api/dev/bring and found none. Run it on a world "
                  "where the lord has a page (blackwatergard-392a3f, "
                  "e-a-t-7ede62) or stands with company.", flush=True)
    print(f"[smoke] the lord stands in {room.get('player_room')} "
          f"with {len(people)} enriched souls", flush=True)
    check("someone enriched is standing here to talk to", bool(people),
          f"{len(room.get('npcs') or [])} present, none enriched"
          if not people else "")
    if not people:
        raise SystemExit(1)
    TARGET = people[0]
    print(f"[smoke] talking to {TARGET.get('name')} ({TARGET.get('id')})",
          flush=True)

    # A world in play already holds memories — the ONLY honest question is
    # what this conversation added, so the baseline is taken first and every
    # assertion below is against ids that did not exist a moment ago.
    def mem_ids(kind):
        m = http(f"/api/dev/memories/{TARGET['id']}", timeout=60)
        return {r["id"]: r for r in (m.get("memories") or [])
                if r.get("memory_type") == kind}

    stm_before = mem_ids("short_term")
    ltm_before = mem_ids("long_term")
    print(f"[smoke] baseline: {len(stm_before)} short_term, "
          f"{len(ltm_before)} long_term", flush=True)

    # --- the conversation ---------------------------------------------------
    # Three exchanges: over the len(history) < 3 floor that (correctly) refuses
    # to mint a memory for a passing greeting.
    LINES = [
        "Good day to you. I would hear how the household fares.",
        "And the stores — will they carry us to the spring?",
        "You have my thanks. Speak plainly to me always.",
    ]
    said = 0
    for i, line in enumerate(LINES):
        try:
            t = http("/api/chat",
                     {"message": line,
                      **({"to_npc": TARGET["id"]} if i == 0 else {})},
                     timeout=300)
        except Exception as e:
            print(f"[smoke] chat {i} failed: {e}", flush=True)
            break
        turn = t.get("turn") or {}
        if turn.get("speech"):
            said += 1
            print(f"[smoke]   {turn.get('winner_name')}: "
                  f"{str(turn.get('speech'))[:110]}", flush=True)
        if t.get("settled") or t.get("ended"):
            print("[smoke]   (the talk closed itself)", flush=True)
            break
    check("the soul actually held a conversation", said >= 2,
          f"{said} spoken turns")

    # --- the close, and the question ---------------------------------------
    # No sleep, no grace period, no polling. The next thing the player does is
    # walk back up to this person, so the record has to be there NOW.
    left = http("/api/parley/leave", {}, timeout=180)
    print(f"[smoke] took leave: {left}", flush=True)

    stm_after = mem_ids("short_term")
    new_stm = [r for mid, r in stm_after.items() if mid not in stm_before]

    check("THE WORDS ARE ON DISK THE INSTANT THE PARLEY CLOSES",
          bool(new_stm),
          f"short_term went {len(stm_before)} → {len(stm_after)} — "
          f"no verbatim record was added by the close")
    if new_stm:
        body = new_stm[0].get("text") or ""
        print(f"[smoke] verbatim record:\n{body[:700]}", flush=True)
        check("...and it is the conversation we just had",
              any(w in body.lower()
                  for w in ("household", "stores", "spring", "thanks")),
              body[:300])
        check("...written as a transcript, not a summary",
              body.count("\n- ") >= 3,
              f"{body.count(chr(10) + '- ')} transcript lines")

    # The reflection is allowed to be slow — but it must ARRIVE. One LLM call
    # per witness, queued on the background slot.
    #
    # 2026-10-05 (commit 4f478c6): a reflection YIELDS while the lord's talk is
    # open ("[yield] N reflection(s) (leave) waits for the lord's talk to end")
    # and is drained by the idle pulse (main.py idle_pulse ->
    # parley_session.drain_deferred), which no browser drives here. So the wait
    # loop is the client's pulse: one /api/idle/pulse per round, paced past the
    # server's 5.0 s throttle, so the parked reflection actually starts.
    new_ltm = []
    for _ in range(60):
        try:
            http("/api/idle/pulse", {}, timeout=120)
        except Exception as e:
            print(f"[smoke] pulse failed: {e}", flush=True)
        after = mem_ids("long_term")
        new_ltm = [r for mid, r in after.items() if mid not in ltm_before]
        if new_ltm:
            print(f"[smoke] reflection landed: "
                  f"{str(new_ltm[0].get('text'))[:300]}", flush=True)
            break
        time.sleep(5.2)
    check("the subjective reflection follows behind it", bool(new_ltm),
          "no new long_term memory inside 5 minutes")

finally:
    proc.terminate()
    try:
        proc.wait(timeout=30)
    except Exception:
        proc.kill()
    _blog.close()

print("\n=== " + f"{len(PASSED)} passed, {len(FAILED)} failed ===", flush=True)
for f in FAILED:
    print("  FAILED: " + f, flush=True)
sys.exit(1 if FAILED else 0)
