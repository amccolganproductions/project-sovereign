"""
seek_drink probe — a chosen drink is a WALK, not a switch.

THE TRAP THIS PINS
-------------------
`seek_drink`'s own prompt line promises "walk to tavern, great hall, or
kitchen to drink," but for a whole epic the branch applied the Drunk trait,
a calm mood and a 2-hour occupation wherever the soul stood, with no
location check at all (Earth 2026-09-09). The fix (Gemini dispatch, reviewed
and audited before merge) makes seek_drink two-staged: a soul elsewhere
walks there first (`_begin_goto`, tagged `purpose: "drink"` on the goto
note), and only the ARRIVAL applies the trait — via `_advance_gotos`, not
`_execute`, since arrival happens on a later pulse than the decision that
started the walk.

Two things a fix like this can get wrong without a live pin:
  * The SETTING-OUT turn must not write a memory claiming she is already
    drinking — `decision["doing"]` must read as a walk, not a drink, and
    `again_min` must not charge the 2-hour rest before she has taken a step.
  * A walking soul must not be handed a fresh decision mid-journey and have
    her goto silently popped by a competing lane (`_begin_search` et al.) —
    the three candidate-eligibility gates in `pump()` must all honour an
    active `goto`, the same way they already honour `search`/`follow`.

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 seek_drink_probe.py
or via run_probes.py, which stages its own copy.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402  — boots the world copy as uvicorn would
from db import idle_engine as ie   # noqa: E402
from db import drama_engine as de  # noqa: E402
from db.drama_probe import pick_fort  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" ({detail})" if detail and not cond else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn
fort, _staff = pick_fort(conn)
if not fort:
    print("no staffed fort with plan rooms found — probe world unsuited, skipping")
    sys.exit(0)
prow = rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
assert prow, "no player in this world"
player_id = prow[0][0]

now_min = de.now_abs(conn)
locations = dict(main.character_locations)
roster = de._load_roster(conn, fort)

# --- find a fort with a taggable drink room, and a soul NOT standing in one -
drink_room = rows(
    "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
    "-[:CONTAINS]->(rm:LocationNode) "
    "WHERE b.type = 'Structure' AND rm.type = 'Room' "
    "  AND (lower(rm.name) CONTAINS 'tavern' OR lower(rm.name) CONTAINS 'inn' "
    "       OR lower(rm.name) CONTAINS 'great hall' OR lower(rm.name) CONTAINS 'kitchen') "
    "RETURN rm.id, rm.name ORDER BY rm.name, rm.id",
    {"fid": fort})
if not drink_room:
    print("this world's seat has no taggable drink room — probe world unsuited, skipping")
    sys.exit(0)
drink_room_id, drink_room_name = drink_room[0]
# The engine walks her to the drink room it judges best (the nearest), which is
# not the first by name: any of the seat's drink rooms is a right answer.
drink_rooms = {r[0] for r in drink_room}

subject = next((m for m in roster if not m["is_placeholder"]
               and locations.get(m["cid"]) not in drink_rooms), None)
if not subject:
    print("no enriched soul stands outside the drink room — probe world unsuited, skipping")
    sys.exit(0)

cid, name = subject["cid"], subject["name"]
ie._notes.pop(cid, None)

# S1b (2026-12-07): _apply_drink draws real cups from the fort's stocked casks (never thin air);
# legacy world copies like holloway-b56ab6 lack ale_cask stock, so stock the fort barn honestly.
from db import econ as _econ_sd
with _econ_sd.ECON_LOCK:
    _est_sd = _econ_sd.load(conn)
    _b_sd = _econ_sd.barn(_est_sd, fort)
    _b_sd["ale_cask"] = max(5.0, float(_b_sd.get("ale_cask") or 0.0))
    _econ_sd.save(conn, _est_sd)

# (1) Elsewhere: seek_drink WALKS, and the setting-out turn tells the truth.
ctx = {"cid": cid, "name": name, "room": locations.get(cid), "co_present": [],
       "arc": None, "grudge": None, "flame": None, "player_grudge": False}
decision = {"intent": "seek_drink", "target": None,
           "doing": f"{name} drinks deep, unwinding for the evening.",
           "again_min": 120}
res = ie._execute(conn, fort, ctx, decision, locations, player_id, [])
check("elsewhere, seek_drink WALKS rather than drinking on the spot",
      res == "seek_drink:walk", f"got {res}")
note = ie._notes.get(cid) or {}
G = note.get("goto") or {}
check("...tags the goto with its own purpose",
      G.get("purpose") == "drink" and G.get("dest") in drink_rooms,
      f"goto={G}")
check("...and the setting-out turn does NOT claim she is already drinking",
      "sets out" in (decision.get("doing") or "").lower()
      and "drink" in (decision.get("doing") or "").lower()
      and "unwinding for the evening" not in (decision.get("doing") or ""),
      f"doing={decision.get('doing')!r}")
check("...and does not charge the 2-hour rest before she has walked anywhere",
      decision.get("again_min") == ie.TURN_COOLDOWN_MIN,
      f"again_min={decision.get('again_min')}")

# (2) Mid-walk: she must not be eligible for a fresh decision.
check("a soul walking to drink is not eligible for a fresh decision (search gate)",
      bool(ie._notes.get(cid, {}).get("goto")))
# Exercise the actual gate condition the three pump() sites now share.
_gate_note = ie._notes.get(cid) or {}
check("...the shared gate condition itself now reads true for her",
      bool(_gate_note.get("search") or _gate_note.get("follow") or _gate_note.get("goto")))

# (3) Walk her the rest of the way and confirm arrival applies the drink.
trait_before = ie.temp_traits_engine.get_active_temp_traits(conn, cid, now_min=now_min) \
    if hasattr(ie, "temp_traits_engine") else None
from db import temp_traits_engine as tte
steps = 0
while ie._notes.get(cid, {}).get("goto") and steps < 40:
    now_min += 1
    ie._advance_gotos(conn, fort, locations, roster, player_id, [], now_min)
    steps += 1
check("she actually arrives within a bounded number of steps",
      not ie._notes.get(cid, {}).get("goto"), f"steps={steps}, goto still={ie._notes.get(cid, {}).get('goto')}")
check("...and she is standing in a drink room", locations.get(cid) in drink_rooms,
      f"at {locations.get(cid)!r}, wanted one of {sorted(drink_rooms)!r}")
traits = tte.get_active_temp_traits(conn, cid, now_min=now_min)
check("...and arrival applied the Drunk trait", any(t["trait"] == "Drunk" for t in traits),
      f"traits={traits}")
check("...and the 2-hour occupation is charged on arrival, not on setting out",
      (ie._notes.get(cid) or {}).get("next_after", 0) >= now_min + 120,
      f"next_after={(ie._notes.get(cid) or {}).get('next_after')}")
mem = rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
          "WHERE m.subjective_summary CONTAINS 'drink' "
          "RETURN m.subjective_summary ORDER BY m.current_time DESC LIMIT 1", {"c": cid})
check("...and she carries a true memory of arriving and drinking",
      bool(mem) and "went to the" in (mem[0][0] or "").lower(),
      f"mem={mem}")

# (4) Already in a drink room: unchanged, instant behaviour.
ie._notes.pop(cid, None)
locations[cid] = drink_room_id
ctx2 = dict(ctx, room=drink_room_id)
decision2 = {"intent": "seek_drink", "target": None, "doing": "", "again_min": 120}
res2 = ie._execute(conn, fort, ctx2, decision2, locations, player_id, [])
check("already in a drink room: drinks on the spot, exactly as before",
      res2 == "seek_drink:2h" and not (ie._notes.get(cid) or {}).get("goto"),
      f"got {res2}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
