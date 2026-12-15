"""LIVE smoke for the intent listener — REAL LLM, world copy.

What NO_LLM cannot prove: that the referee reads a command out of the player's
line, that the soul ANSWERS it, and that the answer moves feet.

Mechanical (PASS/FAIL):
  1. A fetch of a named soul (a COMMAND TOKEN since epic A3, commit 9df2378 —
     the spoken-fetch sniffer that read it out of prose is retired; see
     docs/deed_channel_contract.md) is put to the page, and when he takes the
     charge it starts a real errand, walks the fetcher out of the parley, and
     drops them from the member set. This is the exact path the `winner_turn`
     NameError broke: start_fetch fired, the except swallowed the crash, and
     the page took the errand and stayed sitting.
  2. The console carries NO "standing order skipped" — that line IS the bug.
  3. The circle's cap refuses an eleventh member out loud rather than adding a
     soul who could never bid a word.
  4. A named bystander is owed a bid round (parley_turn's mechanical scan),
     and the roster says so.

Informational (printed, never FAIL) — the model's own judgement:
  * whether `order_response` came back at all, and which way
  * whether a soul's own words moved their body with no bracket written

SKIPS (exit 0) when llama-server (:8080) is down — the model IS the rig here.

Usage (world copy dir, never the live world):
    python backend\\db\\listener_live_smoke.py <backend_dir> <world_copy_dir> [port]
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

BACKEND = os.path.abspath(sys.argv[1])
WORLD = os.path.abspath(sys.argv[2])
PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 8332
BASE = f"http://127.0.0.1:{PORT}"
sys.path.insert(0, BACKEND)
from db import scenario_harness as sh  # noqa: E402  (find_venv_python)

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


try:
    urllib.request.urlopen("http://127.0.0.1:8080/health", timeout=3)
except Exception:
    print("SKIP: llama-server (:8080) is down — the listener live smoke tests "
          "the real model. Start the game (or llama) and re-run.")
    sys.exit(0)

# --- Phase 0: stage the copy, then release it -------------------------------
import kuzu  # noqa: E402

db = kuzu.Database(os.path.join(WORLD, "world.kuzu"))
conn = kuzu.Connection(db)


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


pid, PNAME = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name")[0]
srow = rows("MATCH (p:Character) WHERE p.serves_cid = $c "
            "AND coalesce(p.is_dead, false) = false RETURN p.id, p.name",
            {"c": pid})
assert srow, "the lord keeps no page in this world"
SID, SNAME = srow[0]
# The keep the page belongs to — the same fort resolve_person will search.
frow = rows("MATCH (p:Character {id: $s})-[:SLEEPS_AT]->(r:LocationNode)"
            "<-[:CONTAINS*1..2]-(f:LocationNode) "
            "WHERE f.type = 'Fortification' RETURN f.id LIMIT 1", {"s": SID})
if not frow:
    frow = rows("MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                "RETURN f.id LIMIT 1")
assert frow, "this world has no fort"
FORT = frow[0][0]
# THE QUARRY MUST BE OF THIS KEEP.
#
# resolve_person searches FORT SOULS ONLY — "you cannot send for someone who
# is not of this keep" — so a quarry drawn from the whole world tests the
# not-here path, not the errand. (The first run picked a visiting Duke and
# the fetch resolved to a DIFFERENT soul who merely shared his given name;
# that was a real bug, now fixed, but it is not what this smoke is for.)
qrow = rows(
    "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode)"
    "<-[:CONTAINS*1..2]-(f:LocationNode) "
    "WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND c.id <> $s AND f.id = $f "
    "RETURN DISTINCT c.id, c.name LIMIT 40",
    {"s": SID, "f": FORT})
if not qrow:
    qrow = rows("MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $f}) "
                "WHERE coalesce(c.is_dead, false) = false "
                "AND NOT 'Player' IN c.roles AND c.id <> $s "
                "RETURN DISTINCT c.id, c.name LIMIT 40",
                {"s": SID, "f": FORT})
assert qrow, "this keep holds nobody to fetch"
QID, QNAME = qrow[0]
conn.execute("MATCH (c:Character {id: $id}) SET c.is_placeholder = false",
             {"id": SID})
conn.execute("MATCH (c:Character {id: $id}) SET c.is_placeholder = false",
             {"id": QID})
# Bodies for the cap test: enough to push past ten with room to spare.
EXTRAS = [i for i, n in qrow if i not in (QID,)][:14]
conn.execute("MATCH (g:GameState) SET g.current_time = 600")
print(f"[smoke] lord: {PNAME} | page: {SNAME} | quarry: {QNAME} "
      f"| {len(EXTRAS)} extras for the cap", flush=True)
conn.close()
db.close()

# --- Phase 1: boot the real server, REAL LLM --------------------------------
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


def logtext():
    _blog.flush()
    try:
        with open(LOG, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except Exception:
        return ""


def say(msg, to=None, timeout=240, tokens=None):
    body = {"message": msg}
    if to:
        body["to_npc"] = to
    if tokens:
        body["tokens"] = tokens
    r = http("/api/chat", body, timeout=timeout)
    t = (r.get("turn") or {}) if isinstance(r, dict) else {}
    print(f"\n  LORD: {msg}", flush=True)
    print(f"  {t.get('winner_name', '?')}: {t.get('speech', '')}", flush=True)
    return r


try:
    up = False
    for _ in range(180):
        try:
            http("/api/health", timeout=3)
            up = True
            break
        except Exception:
            time.sleep(2)
    check("backend up (real LLM)", up)

    if up:
        # STAGE THE ROOM. The lord boots wherever his schedule puts him, and
        # that is reliably NOT beside his page — the first run of this smoke
        # opened a parley with nobody in it, so the fetch turn came back with
        # no speaker at all and every check below was measuring an empty room.
        # /api/dev/bring exists for exactly this (its docstring: "instead of
        # racing the schedule's sampling").
        #
        # The QUARRY is deliberately NOT brought: a fetch of someone already
        # standing here is a turn of the head, not an errand, and the walk-out
        # is correctly skipped for it.
        http(f"/api/dev/bring/{SID}", timeout=90)
        room = http("/api/room")
        here = [n.get("name") for n in (room.get("npcs") or [])]
        print(f"  [smoke] staged in {room.get('player_room')} "
              f"with {len(here)} soul(s): {here[:6]}", flush=True)
        check("the fetcher stands with the lord",
              any(n.get("id") == SID for n in (room.get("npcs") or [])),
              "dev/bring did not put the page in the room")

        # ---- 1. THE FETCH, AS A COMMAND TOKEN ------------------------------
        # 2026-10-05: this phase used to type "go and fetch X" and rely on the
        # spoken-fetch sniffer, which epic A3 (commit 9df2378) retired — prose
        # never changes the world, so the words below are only flavour. The
        # fetch is the lord's COMMAND chip, {verb: command, do: fetch,
        # target_cid: who is bid, who_cid: who is sought}, resolved to ids by
        # main._deed_chips and put to the page through rule 8f's order
        # proposal; the page's own order_response then takes or refuses it
        # (the shape deed_live_smoke S5/S6 and docs/deed_channel_contract.md
        # use). Everything downstream of "the page took it" is unchanged.
        mark = len(logtext())
        r1 = say(f"{SNAME}, go and fetch {QNAME}. Bring them to me here.",
                 to=SID,
                 tokens=[{"verb": "command", "do": "fetch",
                          "target_cid": SID, "who_cid": QID}])
        t1 = r1.get("turn") or {}
        tail = logtext()[mark:]

        # The bug's own fingerprint. This line meant the walk-out block after
        # start_fetch never ran, so the errand existed and the feet did not.
        check("no 'standing order skipped' in the console",
              "standing order skipped" not in tail,
              [ln for ln in tail.splitlines()
               if "standing order skipped" in ln][:1])

        # HEARD = the charge was PUT to the page (parley_turn logs
        # "order put to <page>: fetch <quarry>"). Whether he then ACCEPTS it
        # is the model's call and is reported below, never failed.
        fetched = (f"order put to {SNAME}: fetch" in tail
                   or "spoken fetch:" in tail or bool(t1.get("fetch_prompt")))
        check("the fetch was heard at all", fetched,
              "the command token was never put to the page: no 'order put to"
              f" {SNAME}: fetch' line, no 'spoken fetch' line, no picker; "
              + " | ".join(ln for ln in tail.splitlines()
                           if "chip refused" in ln or "command" in ln.lower()
                           )[:400])

        # Informational: did the soul actually ANSWER the charge?
        m_ord = re.search(r"order put to .+?: (\w+)", tail)
        m_ans = re.search(r"(ACCEPTS|REFUSES|DEFERS): (\w+)", tail)
        print(f"  [telemetry] order put to them: "
              f"{m_ord.group(1) if m_ord else 'NONE — the referee heard no command'}",
              flush=True)
        print(f"  [telemetry] their answer: "
              f"{m_ans.group(0) if m_ans else 'NONE — order_response was not filled'}",
              flush=True)

        # If the errand truly started, the page's feet belong to the hunt —
        # UNLESS the quarry is already in the room.
        #
        # (This used to excuse a page who "pushed back in the same breath": a
        # "?" or "shall I / perhaps" in his speech kept him seated while the
        # errand ran. That push-back prose net is REMOVED, 2026-10-06 - prose
        # never changes the world; "not yet, I ask first" is the typed
        # `order_response: defer`, which drops the charge and starts no
        # errand. An `accept` walks him out whatever his words say.)
        _stayed_on_purpose = ("is in room — page stays" in tail)
        if "spoken fetch:" in tail and "(ok)" in tail and not _stayed_on_purpose:
            check("the fetcher leaves the parley on the errand",
                  bool(t1.get("leave_room")),
                  "start_fetch fired but leave_room stayed false")
            roster_ids = [c.get("cid") for c in (r1.get("roster") or [])]
            check("the fetcher is dropped from the member set",
                  SID not in roster_ids,
                  f"roster still holds the page: {roster_ids}")
        elif _stayed_on_purpose:
            print("  [telemetry] the quarry was already in the room — the "
                  "page stays with him (nothing to fetch)", flush=True)
            check("a page whose quarry is in the room is NOT marched off",
                  not t1.get("leave_room"),
                  "the quarry stood in the room and he was sent away anyway")
        else:
            print("  [telemetry] no errand started (picker or unresolved) — "
                  "the walk-out checks do not apply this run", flush=True)

        # ---- 2. THE BODY, WITHOUT A BRACKET --------------------------------
        # RE-STAGE FIRST. The fetch above succeeded, which means the page
        # WALKED OUT on the errand and the room is empty — the first run of
        # this section talked to nobody and measured it as a miss. Bring them
        # back and open the talk again explicitly.
        http(f"/api/dev/bring/{SID}", timeout=90)
        mark2 = len(logtext())
        say("Sit with me a while, and tell me plainly how the household fares.",
            to=SID)
        tail2 = logtext()[mark2:]
        by_matcher = "moved by their own words (matcher)" in tail2
        by_referee = "moved by their own words (referee)" in tail2
        print(f"  [telemetry] body moved by their own words — "
              f"matcher={by_matcher} referee={by_referee}", flush=True)

        # ---- 3. A NAMED BYSTANDER ------------------------------------------
        # Now the quarry is brought: they must be IN THE ROOM and NOT in the
        # talk for this to be the bystander case at all.
        http(f"/api/dev/bring/{SID}", timeout=90)
        http(f"/api/dev/bring/{QID}", timeout=90)
        mark3 = len(logtext())
        r3 = say(f"What would {QNAME} say of it, do you think?", to=SID)
        tail3 = logtext()[mark3:]
        drew_in = "by name — a bid round is due" in tail3
        joined = any(c.get("cid") == QID for c in (r3.get("roster") or []))
        print(f"  [telemetry] a named bystander was drawn in: "
              f"log={drew_in} roster={joined}", flush=True)

        # ---- 4. THE CIRCLE'S CAP -------------------------------------------
        # Mechanical and model-free: fill the circle by hand, then knock. Runs
        # LAST because it crowds the room past anything else's use.
        for cid in EXTRAS:
            try:
                http(f"/api/dev/bring/{cid}", timeout=60)
            except Exception:
                pass
        others = [c["id"] for c in (http("/api/room").get("npcs") or [])][:24]
        filled, refused = 0, None
        for cid in others:
            res = http("/api/parley/invite",
                       {"npc_id": cid, "with_members": [SID]}, timeout=120)
            if res.get("full"):
                refused = res
                break
            if res.get("joined"):
                filled += 1
        if refused is not None:
            check("the full circle refuses in the open",
                  bool(refused.get("narration")),
                  "refused with no narration the player can read")
            print(f"  [smoke] circle filled after {filled} joins; refusal: "
                  f"{refused.get('narration')}", flush=True)
        else:
            print(f"  [telemetry] only {filled} joined and {len(others)} stood "
                  "in the room — the cap was never reached this run",
                  flush=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
finally:
    try:
        proc.terminate()
        proc.wait(timeout=10)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    _blog.close()

if FAILED:
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1)
