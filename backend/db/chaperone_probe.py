"""
Chaperone probe - the child's call for help (walk-only epic, 2026-10-07).

THE LAW THIS PINS
-----------------
Prose changes nothing, so a child must CALL for help with an act:

  a. The `chaperone` act (target null) is in the grammar of a speaker aged
     15 or under and never a grown one's; its description rides the people
     line (volatile side); a grown speaker's stray one is dropped at the parse.
  b. The Seduce chip is fenced client-side (folioDeeds.ts) and NPC-side
     (attempt_ctypes_for) - the grammar half is pinned here.
  c. WHO COMES: a living parent in the child's building before a nearer
     non-parent; else the nearest grown soul; never the offender or someone
     already in the room.
  d. HOW: placed in the room whatever the bolts say (sealed_against is never
     asked), admitted through the one door (a parley member).
  e. SPEAKS NEXT: the interject lane plays the chaperone as the next speaker
     with CHAPERONE_ENTRY_DIRECTIVE filled (no "{" left) as the outcome
     directive; the chaperone's own acts are dropped (speech only).
  f. SERVER-ARMED EXIT in that same call: both are out of the parley and
     walking (or already at the destination); the parley is NOT closed.

Offline: the model is a stub. Runs on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe chaperone_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import parley_turn as pt   # noqa: E402
import parley_session as ps  # noqa: E402
import dialogue_actions as dax  # noqa: E402
from db import deed_menu  # noqa: E402
from db import door_locks  # noqa: E402
from db import idle_engine  # noqa: E402
from db import sneak_state  # noqa: E402
from db import ages as ages_mod  # noqa: E402
from db import schedule_model  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  {detail}" if not cond and detail else ""))


conn = main.conn


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
from db import noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id", {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
room = main.character_locations.get(pid)
check("the player stands in a room of the keep", bool(room))
building = pt._structure_of(conn, room)
check("the room is in a building", bool(building))

def put(cid, where):
    # a Structure anchor, as in play: fort rosters enroll by it
    main.move_engine.place_npc(cid, where, anchor_id=building)


# the cast: grown souls, one of them standing in for the child
_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
from db import drama_engine as _de0  # noqa: E402
grown = [r["cid"] for r in _de0._load_roster(conn, fort_id)
         if r.get("dob") and (_today - r["dob"]).days >= 20 * 365
         and not r.get("is_placeholder")]
CHILD, PARENT, NEAR, OFFENDER = grown[:4]
rooms_b = [r[0] for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"s": building})]
adj = [r for r in sneak_state._adjacent_rooms(conn, room) if r in rooms_b]
check("the building has an adjacent room and another room",
      bool(adj) and len([r for r in rooms_b if r != room]) >= 2)
near_room = adj[0]
far_room = next(r for r in rooms_b if r not in (room, near_room))

for _c in (CHILD, PARENT, NEAR, OFFENDER):
    put(_c, room)
player, npcs = main.fetch_characters(conn)
nd = {n["id"]: n for n in npcs}
child_d = dict(nd[CHILD], age=12)
off_d = nd[OFFENDER]

# ===========================================================================
# a. the act is offered to a 15-year-old and not to a 16-year-old
# ===========================================================================
print("\n--- a. the grammar ---")
put(CHILD, room)
put(OFFENDER, room)
allc = [dict(player, age=30), off_d, child_d]


def _verbs(menu):
    return [v["properties"]["verb"].get("const")
            for v in deed_menu.act_variants(menu)]


m15 = deed_menu.build_deed_menu(conn, dict(nd[CHILD], age=15), allc, None,
                                locations=main.character_locations)
m16 = deed_menu.build_deed_menu(conn, dict(nd[CHILD], age=16), allc, None,
                                locations=main.character_locations)
check("a1 the chaperone act is offered to a 15-year-old speaker",
      "chaperone" in _verbs(m15))
check("a2 ...and not to a 16-year-old", "chaperone" not in _verbs(m16))
var = next(v for v in deed_menu.act_variants(m15)
           if v["properties"]["verb"].get("const") == "chaperone")
check("a3 its target is null", var["properties"]["target"] == {"type": "null"})
check("a4 the line rides the people line for the child only",
      deed_menu.CHAPERONE_ACT_LINE in deed_menu.menu_prompt_lines(m15)["people"]
      and deed_menu.CHAPERONE_ACT_LINE
      not in deed_menu.menu_prompt_lines(m16)["people"])
check("a5 the line is the orchestrator's, verbatim", deed_menu.CHAPERONE_ACT_LINE == (
    "- You are a child. A 'chaperone' act with 'target' null calls a "
    "grown-up of your household into the room at once, to take you out of "
    "it. Use it when what is said to you, or wanted of you, turns toward "
    "courtship, desire or the bed: a child does not stay for that.\n"))
ex = dax.execute_structured(conn, dict(nd[CHILD], age=15),
                            {"acts": [{"verb": "chaperone", "target": None}]},
                            m15, tag="probe")
check("a6 a child's parsed act is {chaperone, chaperone, ok}",
      any(r.get("verb") == "chaperone" and r.get("kind") == "chaperone"
          and r.get("ok") is True for r in ex), str(ex))
ex = dax.execute_structured(conn, dict(nd[CHILD], age=16),
                            {"acts": [{"verb": "chaperone", "target": None}]},
                            m16, tag="probe")
check("a7 a grown speaker's stray chaperone is dropped",
      not any(r.get("kind") == "chaperone" for r in ex), str(ex))
check("a8 CHILD_AGE_MAX agrees with ages.is_minor",
      ages_mod.is_minor(15) and not ages_mod.is_minor(16))
check("b1 NPC-side seduction is struck at a minor",
      "seduction" not in deed_menu.attempt_ctypes_for(False, 14, 30)
      and "seduction" not in deed_menu.attempt_ctypes_for(False, 30, 14)
      and "seduction" in deed_menu.attempt_ctypes_for(False, 30, 30))

# ===========================================================================
# c. who comes
# ===========================================================================
print("\n--- c. who comes ---")
conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) "
             "CREATE (p)-[:IS_PARENT_OF]->(c)", {"p": PARENT, "c": CHILD})
put(PARENT, far_room)
put(NEAR, near_room)
chap, pg = pt.pick_chaperone(main, conn, room, CHILD, exclude={pid, OFFENDER})
check("c1 a parent in the building comes before a nearer non-parent",
      chap is not None and chap["cid"] == PARENT,
      f"chap={chap and chap['cid']} parent={PARENT} far={far_room} "
      f"struct={pt._structure_of(conn, far_room)} bld={building} "
      f"parents={pt._living_parents(conn, CHILD)} "
      f"loc={main.character_locations.get(PARENT)}")
conn.execute("MATCH (p:Character {id: $p})-[r:IS_PARENT_OF]->"
             "(c:Character {id: $c}) DELETE r", {"p": PARENT, "c": CHILD})
chap, pg = pt.pick_chaperone(main, conn, room, CHILD, exclude={pid, OFFENDER})
locs = main.character_locations
from db import drama_engine as de  # noqa: E402
fort = idle_engine.fort_of_room(conn, room)
elig = [r for r in de._load_roster(conn, fort)
        if r["cid"] not in (CHILD, OFFENDER, pid)
        and not ages_mod.is_minor(r.get("age", 30))
        and locs.get(r["cid"]) and locs.get(r["cid"]) != room
        and pt._structure_of(conn, locs.get(r["cid"])) == building]
best = min(idle_engine._hops(conn, room, locs[r["cid"]]) for r in elig)
check("c2 with no parent, the nearest grown soul in the building",
      chap is not None and pg is None
      and idle_engine._hops(conn, room, locs[chap["cid"]]) == best,
      str(chap and chap["cid"]))
check("c3 never the offender, the child or someone already in the room",
      chap["cid"] not in (OFFENDER, CHILD, pid) and locs[chap["cid"]] != room)

# ===========================================================================
# d-f. the summon, the next speaker, the exit - end to end
# ===========================================================================
print("\n--- d-f. summon, speaks next, leaves ---")
conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) "
             "CREATE (p)-[:IS_PARENT_OF]->(c)", {"p": PARENT, "c": CHILD})
put(PARENT, far_room)
conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
main._clear_parley_state()
main.active_parley_members = {pid, CHILD}
main.turns_since_last_speech = {CHILD: 0}
main.session_history = [(player["name"], "Come, sit by me, pretty one."),
                        (nd[CHILD]["name"], "I do not like this.")]

_sealed = []
_orig_sealed = door_locks.sealed_against
door_locks.sealed_against = lambda *a, **k: (_sealed.append(a) or True)
sess = ps.PlayerParley(main, pid)
try:
    name = pt.summon_chaperone(main, conn, child_d, player, "probe",
                               sess=sess, player=player)
finally:
    door_locks.sealed_against = _orig_sealed
check("d1 the parent comes", name == nd[PARENT]["name"], str(name))
check("d2 placed in the room although every door reads sealed",
      main.character_locations.get(PARENT) == room and not _sealed)
check("d3 admitted through the one door: a parley member",
      PARENT in main.active_parley_members)
check("d4 the chaperone waits to speak", pt.chaperone_waiting())

_gen = []
_orig_gen = main.run_dialogue_generation


def _canned(*a, **kw):
    _gen.append(kw)
    npc = a[1] if len(a) > 1 else kw.get("npc")
    _p, _n = main.fetch_characters(conn)
    allc2 = [_p] + _n
    me = next(x for x in allc2 if x["id"] == npc["id"])
    menu = deed_menu.build_deed_menu(conn, me, allc2,
                                     pt._session_for(main, _p),
                                     locations=main.character_locations)
    acts = [{"verb": "stand", "target": None},
            {"verb": "farewell"}]
    will = {"deeds": {"structured": True, "acts": acts, "feelings": [],
                      "mood": None, "voice": "normal",
                      "reply_to_offer": None, "menu": menu, "strays": [],
                      "grammar": "json_schema"}}
    return ("t", "", "I heard that, and shame on you.", {}, None, False,
            False, None, "none", "probe prompt", None, will)


main.run_dialogue_generation = _canned
try:
    res = main.post_parley_interject()
finally:
    main.run_dialogue_generation = _orig_gen
turn = res.get("turn") or {}
check("e1 the chaperone is the next speaker, unprompted by the player",
      res.get("spoke") is True and turn.get("winner_id") == PARENT, str(res)[:300])
d = (_gen[0].get("outcome_directive") if _gen else None) or ""
_parent_rel = ("mother"
               if str(nd[PARENT].get("gender") or "").lower().startswith("f")
               else "father")
check("e2 the outcome directive is the entry directive, filled",
      "called for a grown-up" in d and "{" not in d and "}" not in d
      and nd[CHILD]["name"] in d and _parent_rel in d.lower()
      and "This is your one line here." in d, d)
check("e3 the chaperone's own acts were dropped (speech only)",
      not (turn.get("actions") or []), str(turn.get("actions")))
check("e4 the chaperone's farewell did not close the talk",
      res.get("ended") is False)
check("f1 neither the chaperone nor the child is a member now",
      PARENT not in main.active_parley_members
      and CHILD not in main.active_parley_members)
check("f2 the parley is NOT closed (the lord remains in it)",
      pid in main.active_parley_members and rows(
          "MATCH (g:GameState) RETURN g.current_mode")[0][0] == "parley")
bed = schedule_model._bed_of(conn, CHILD)
dest = bed["id"] if bed else None
walking = idle_engine.walking_cids()
for who in (PARENT, CHILD):
    check(f"f3 {who[:8]} is walking out or already at the destination",
          who in walking or (dest and main.character_locations.get(who) == dest)
          or main.character_locations.get(who) != room,
          f"{main.character_locations.get(who)} dest={dest}")
check("f4 the exit rode the response as two left events",
      sum(1 for e in res.get("roster_events") or []
          if e.get("kind") == "left") == 2, str(res.get("roster_events")))
check("f5 nothing is left waiting", not pt.chaperone_waiting())

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
