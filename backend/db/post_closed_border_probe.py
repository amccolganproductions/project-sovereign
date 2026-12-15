"""Post-closed-border probe (herlote Isabella, 11-04): THE POST RUNS THROUGH A WAR (user 11-04:
"there should be no delay getting letters out of a war torn county, because they need letters to
get out if they want to call allies or sue for peace"), and one failing daily-pass step cannot
starve dispatch.

  1. A fresh reply to the player at a war-closed border rides at once.
  2. The lord's own plain letter at a war-closed border rides at once.
  3. A mixed batch rides whole.
  4. daily_pass: a throw in the remote service step still lets dispatch run.

The road and the border are constructed (noble_travel._build_trip is stubbed to a closed-border
trip), so it passes on any world. Runs on a world copy:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe post_closed_border_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use the runner "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would
import tick_engine  # noqa: E402
from db import post_engine as pe, noble_travel  # noqa: E402

conn = main.conn
fails = []
TOTAL = 0


def check(label, ok, detail=""):
    global TOTAL
    TOTAL += 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f" ({detail})" if detail else ""))
    if not ok:
        fails.append(label)


pid = pe._player_id(conn)
npcs = [r[0] for r in pe._rows(
    conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
          "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id")][:3]
places = [r[0] for r in pe._rows(
    conn, "MATCH (l:LocationNode) WHERE l.type = 'Fort' OR l.type = 'Castle' "
          "RETURN l.id ORDER BY l.id")][:2]
if len(places) < 2:
    places = [r[0] for r in pe._rows(
        conn, "MATCH (l:LocationNode) RETURN l.id ORDER BY l.id")][:2]
sender, rider = npcs[0], npcs[1]
FROM, TO = places

# --- constructed road: a closed border on every trip, journeys registered nowhere ---------
_registered = []
noble_travel._build_trip = lambda *a, **k: {
    "char_id": a[0], "from": a[3], "to": a[4], "kind": a[5], "id": a[6], "party": a[7],
    "borders": [{"stance": "closed", "from_realm": "r0", "to_realm": "r1"}]}
tick_engine.register_journey = lambda row: _registered.append(row)
pe._rider_for = lambda conn_, place, away: rider
pe._post_stopped_word = lambda *a, **k: None

NOW = pe._now_abs(conn)
_n = [0]


def _queued(origin, sender_cid, rcid, sent):
    _n[0] += 1
    lid = pe.create_letter(conn, sender_cid, rcid, "A few words.", origin=origin,
                           sent_minute=sent - _n[0])
    lt = pe.load_letter(conn, lid)
    lt["from_place"], lt["to_place"] = FROM, TO
    lt["sent_minute"] = sent
    pe.save_letter(conn, lt)
    pe.set_state(conn, pe.load_letter(conn, lid), "queued", courier_cid="")
    return lid


def _state(lid):
    return pe.load_letter(conn, lid)["state"]


fresh_reply = _queued("reply", sender, pid, NOW - 60)
mine = _queued("player", pid, sender, NOW - 60)
other = _queued("reply", sender, pid, NOW - 30)

# 1: a fresh reply rides at once
went = pe._dispatch_rider(conn, FROM, TO, rider, [pe.load_letter(conn, fresh_reply)], NOW, [])
check("a fresh reply at a war-closed border rides at once",
      went and _state(fresh_reply) == "in_transit" and len(_registered) == 1, f"{_state(fresh_reply)}")

# 2: the lord's own letter rides at once
_registered.clear()
went = pe._dispatch_rider(conn, FROM, TO, rider, [pe.load_letter(conn, mine)], NOW, [])
check("the lord's own letter at a war-closed border rides at once",
      went and _state(mine) == "in_transit", f"{_state(mine)}")

# 3: a batch rides whole
for x in (fresh_reply, mine):
    pe.set_state(conn, pe.load_letter(conn, x), "queued", courier_cid="")
_registered.clear()
b = [pe.load_letter(conn, x) for x in (fresh_reply, mine, other)]
went = pe._dispatch_rider(conn, FROM, TO, rider, b, NOW, [])
check("a mixed batch rides whole",
      went and all(_state(x) == "in_transit" for x in (fresh_reply, mine, other)))

# 4: a throwing step does not starve dispatch
called = []
pe._remote_service = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
pe._requeue_dead_couriers = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
pe._dispatch_all = lambda *a, **k: called.append(1)
st = pe._load_state(conn)
st["cursor_day"] = NOW // 1440 - 1
pe._save_state(conn, st)
pe.daily_pass(conn, NOW // 1440, [])
check("daily_pass: dispatch still runs when the earlier steps throw", called == [1])

print(f"\n{TOTAL - len(fails)}/{TOTAL} checks passed")
if fails:
    print("FAILED:", "; ".join(fails))
    sys.exit(1)
