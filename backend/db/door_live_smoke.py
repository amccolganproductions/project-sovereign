"""LIVE smoke for the door epic — the real backend, the real model.

Boots uvicorn on a world COPY, puts the lord in a real parley (busy), then
nudges a noble to seek him. Asserts the whole play through the real
endpoints: the page-ask feed line, the model-spoken urgency, the directed
relay consumed by /api/parley/interject, the lord's typed answer caught by
/api/chat (the page's ack + exit), the carried refusal, and the seeker's
reaction — all on the idle log's door lane.

Phase 7 (doors epic WP5): THE KNOCK, live. The lord stands in a passage and
knocks at a chamber with a soul inside; the REAL model decides (open /
through_door / silent), and on an answer the soul's FIRST WORD comes from the
dialogue model through /api/parley/interject {opener} — never a canned line —
and a line of his through the door is answered by them.

Usage (GPU free or a llama already up on :8080):
    python backend\\db\\door_live_smoke.py <backend_dir> <world_copy_dir> <port>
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


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
prow = rows("MATCH (p:Character) WHERE p.serves_cid = $c "
            "AND coalesce(p.is_dead, false) = false RETURN p.id, p.name",
            {"c": pid})
assert prow, "the player keeps no page in this world"
PAGE, PAGE_NAME = prow[0]

# Two enriched, met souls: one to busy the lord in a parley, one to knock.
#
# 2026-10-05: this picker was `LIMIT 4` with no ORDER BY (Kuzu's insertion order
# is arbitrary and differs per world), and on the testbed it landed on souls
# carrying STANDING ORDERS — `goto Council Hall` — so the nudged seeker's word
# was refused ("word refused: under_orders", order_engine.set_self_order) and
# the page-at-the-door play never started. A soul under a standing order is
# order_engine.active_order(...) (GameState.orders_state, a live `until`): skip
# every such soul, whoever gave the order, and take the first two by id.
from db import drama_engine as _de          # noqa: E402
from db import order_engine as _oe          # noqa: E402

_now = int(_de.now_abs(conn))
_met = rows(
    "MATCH (a:Character)-[:HAS_MET]-(p:Character {id: $p}) "
    "WHERE coalesce(a.is_placeholder, false) = false "
    "AND coalesce(a.is_dead, false) = false AND a.id <> $pg "
    "AND NOT 'Player' IN a.roles RETURN DISTINCT a.id, a.name ORDER BY a.id",
    {"p": pid, "pg": PAGE})
_ordered = [(i, n) for i, n in _met if _oe.active_order(conn, i, _now)]
cand = [(i, n) for i, n in _met if not _oe.active_order(conn, i, _now)][:4]
print(f"[smoke] {len(_met)} met enriched souls; {len(_ordered)} under standing "
      f"orders skipped: {[n for _i, n in _ordered][:6]}", flush=True)
assert len(cand) >= 2, "not enough met, enriched souls free of standing orders"
PARTNER, PARTNER_NAME = cand[0]
SEEKER, SEEKER_NAME = cand[1]
print(f"[smoke] page: {PAGE_NAME}; partner: {PARTNER_NAME}; "
      f"seeker: {SEEKER_NAME}", flush=True)

# Phase 7's stage: a chamber with exactly one door to a same-level room.
KNOCK_A = KNOCK_B = None
for _rid, _blob, _z in rows(
        "MATCH (r:LocationNode) WHERE r.type = 'Room' "
        "RETURN r.id, r.blob, r.z_level ORDER BY r.id"):
    try:
        _role = (json.loads(_blob) if isinstance(_blob, str) and _blob
                 else (_blob or {})).get("room_role")
    except (TypeError, ValueError, AttributeError):
        _role = None
    if _role not in ("officer_chamber", "family_chamber", "lodging",
                     "guest_chamber"):
        continue
    _nb = rows("MATCH (r:LocationNode {id: $r})-[:CONNECTS_TO]-"
               "(o:LocationNode) WHERE o.type = 'Room' "
               "AND coalesce(o.z_level, 0) = $z RETURN DISTINCT o.id",
               {"r": _rid, "z": _z or 0})
    if len(_nb) == 1:
        KNOCK_A, KNOCK_B = _nb[0][0], _rid
        break
print(f"[smoke] knock stage: {KNOCK_A} -> {KNOCK_B}", flush=True)
conn.close()
db.close()

# --- Phase 1: boot the real server on the copy -----------------------------
env = dict(os.environ)
env["SOVEREIGN_WORLD_DIR"] = WORLD
env["SOVEREIGN_PROBE"] = "1"
env.pop("SOVEREIGN_NO_LLM", None)
_blog = open(os.path.join(WORLD, "backend.log"), "w", encoding="utf-8",
             errors="replace")
proc = subprocess.Popen(
    # The interpreter running this smoke: a worktree has no .venv of its own
    # (it must never be junctioned in), so BACKEND/.venv would not exist.
    [sys.executable,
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

    llama_up = False
    for _ in range(150):
        try:
            with urllib.request.urlopen("http://127.0.0.1:8080/v1/models",
                                        timeout=3) as r:
                if r.status == 200:
                    llama_up = True
                    break
        except Exception:
            pass
        time.sleep(2)
    check("the model itself is up (llama /v1/models)", llama_up)

    # --- Phase 2: busy the lord — a real parley with the partner ----------
    http("/api/room", timeout=90)
    http(f"/api/dev/bring/{PARTNER}", timeout=60)
    http(f"/api/dev/bring/{SEEKER}", timeout=60)
    http(f"/api/dev/bring/{PAGE}", timeout=60)   # the doorman must be AT the door
    t = http("/api/chat", {"message": "A word with you, if I may.",
                           "to_npc": PARTNER}, timeout=180)
    check("the lord holds an audience (a live parley)",
          bool(t.get("turn")), f"keys={sorted(t)[:6]}")

    # --- Phase 3: the seeker knocks; the page holds them ------------------
    since = 0
    saw_held = saw_seeker_line = saw_relayed = False
    interject_ready = False
    deadline = time.monotonic() + 420
    nudged_at = 0.0
    while time.monotonic() < deadline and not interject_ready:
        if time.monotonic() - nudged_at > 25:
            nudged_at = time.monotonic()
            try:
                http("/api/idle/pulse", {"nudge_cid": SEEKER,
                                         "nudge_intent": "seek_person"},
                     timeout=120)
            except Exception as exc:
                print(f"[smoke] nudge failed: {exc}", flush=True)
        try:
            p = http("/api/idle/pulse", {}, timeout=120)
            interject_ready = bool(p.get("interject_ready"))
        except Exception:
            pass
        try:
            log = http(f"/api/idle/log?since={since}", timeout=30)
            since = log.get("seq", since)
            for e in log.get("entries", []):
                if e.get("kind") != "door":
                    continue
                ap = e.get("applied") or ""
                print(f"[smoke]   door: {e.get('name')} {ap} — "
                      f"{e.get('doing')}", flush=True)
                saw_held = saw_held or ap == "door:held"
                saw_seeker_line = saw_seeker_line or ap == "door:line"
                saw_relayed = saw_relayed or ap == "door:relay"
        except Exception:
            pass
        time.sleep(3)
    check("the page holds the seeker at the door", saw_held)
    check("the seeker answers the page in the model's own words",
          saw_seeker_line)
    check("the relay waits on the lord's open parley",
          saw_relayed and interject_ready,
          f"relayed={saw_relayed}, ready={interject_ready}")

    # --- Phase 4: the page slips in with word ------------------------------
    itj = http("/api/parley/interject", {}, timeout=60)
    check("the interject carries the page, not a bidder",
          itj.get("spoke") and (itj.get("turn") or {}).get("winner_id")
          == PAGE
          and SEEKER_NAME.split(" ")[0]
          in ((itj.get("turn") or {}).get("speech") or ""),
          f"spoke={itj.get('spoke')}, "
          f"winner={(itj.get('turn') or {}).get('winner_name')}")

    # --- Phase 5: the lord speaks; the page carries the phrasing ----------
    ans = http("/api/chat",
               {"message": "Tell them to come back after supper."},
               timeout=120)
    turn = ans.get("turn") or {}
    check("the lord's words are caught — the page acknowledges and goes",
          turn.get("winner_id") == PAGE
          and "As you say" in (turn.get("speech") or "")
          and any(ev.get("kind") == "left"
                  for ev in ans.get("roster_events") or []),
          f"winner={turn.get('winner_name')}, speech={turn.get('speech')}")

    # --- Phase 6: the answer lands at the threshold; the seeker reacts ----
    saw_answer = saw_react = False
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline and not (saw_answer and saw_react):
        try:
            http("/api/idle/pulse", {}, timeout=120)
            log = http(f"/api/idle/log?since={since}", timeout=30)
            since = log.get("seq", since)
            for e in log.get("entries", []):
                if e.get("kind") != "door":
                    continue
                ap = e.get("applied") or ""
                print(f"[smoke]   door: {e.get('name')} {ap} — "
                      f"{e.get('doing')}", flush=True)
                saw_answer = saw_answer or ap == "door:answered"
                saw_react = saw_react or ap in ("door:left", "door:waits",
                                                "door:storm",
                                                "door:deferred")
        except Exception:
            pass
        time.sleep(3)
    check("the lord's answer reaches the play", saw_answer)
    check("...and the seeker makes their choice of it", saw_react)

    # --- Phase 7: THE KNOCK (doors epic WP5) --------------------------------
    # The old knock's canned lines, which must never come back.
    CANNED = ("At this hour? Well", "in with you, before the draught",
              "Hold there. What business", "THIEF! Stop, thief")
    try:
        http("/api/parley/leave", {}, timeout=60)
    except Exception:
        pass
    check("a chamber off a passage to knock at", bool(KNOCK_B))
    if KNOCK_B:
        http(f"/api/dev/teleport/{KNOCK_A}", timeout=60)
        http(f"/api/dev/place/{PARTNER}/{KNOCK_B}?pin_minutes=60",
             timeout=60)
        kn = None
        for _try in range(3):
            kn = http("/api/door/knock", {"room_id": KNOCK_B}, timeout=180)
            print(f"[smoke] knock {_try + 1}: answer={kn.get('answer')} "
                  f"narration={kn.get('narration')!r}", flush=True)
            if kn.get("answer") != "silent":
                break
            time.sleep(2)
        check("the knock is answered one of three ways",
              kn and kn.get("answer") in ("open", "through_door", "silent"),
              str(kn)[:200])
        if kn and kn.get("answer") == "silent":
            check("...a silence is the no-answer narration, no parley",
                  kn.get("narration") == "You knock. No one answers."
                  and not kn.get("partner"))
        elif kn:
            partner = (kn.get("partner") or {}).get("id")
            check("...an answer names ONE partner and a one-soul roster",
                  bool(partner) and [m.get("cid") for m in
                                     kn.get("roster") or []] == [partner],
                  str(kn.get("roster")))
            check("...and says how the door stands",
                  isinstance(kn.get("door_parley"), dict)
                  and kn["door_parley"].get("door_open")
                  == (kn.get("answer") == "open"),
                  str(kn.get("door_parley")))
            op = http("/api/parley/interject", {"opener": partner},
                      timeout=180)
            said = ((op.get("turn") or {}).get("speech") or "").strip()
            print(f"[smoke] first word: {said!r}", flush=True)
            check("the answerer speaks FIRST, in the model's own words",
                  op.get("spoke") and said and said != "…"
                  and not any(c in said for c in CANNED),
                  str(op)[:200])
            ch = http("/api/chat", {"message": "It is I. Who is within?",
                                    "to_npc": partner}, timeout=240)
            said2 = ((ch.get("turn") or {}).get("speech") or "").strip()
            print(f"[smoke] answer through the door: {said2!r}", flush=True)
            check("...and answers his line through the door",
                  (ch.get("turn") or {}).get("winner_id") == partner
                  and bool(said2), str(ch)[:200])
            check("...the reply carries the door's state",
                  "door_parley" in ch, str(sorted(ch))[:200])
            http("/api/parley/leave", {}, timeout=60)
        try:
            with open(os.path.join(WORLD, "backend.log"), encoding="utf-8",
                      errors="replace") as _bl:
                _kl = [ln.rstrip() for ln in _bl
                       if ln.startswith("[knock]")
                       or ln.startswith("[door-parley]")]
            for ln in _kl[-12:]:
                print(f"[smoke]   log: {ln}", flush=True)
            check("the log carries the knock's decision line",
                  any("answerer=" in ln for ln in _kl))
        except Exception as exc:
            print(f"[smoke] backend.log unread: {exc}", flush=True)
finally:
    proc.terminate()
    try:
        proc.wait(timeout=20)
    except Exception:
        proc.kill()
    time.sleep(2)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
sys.exit(1 if FAILED else 0)
