"""The closed hall of a council sitting, and the listeners at its door
(council-absent D5 + D6).

THE LAW UNDER TEST
------------------
  H1 THE CLOSED HALL  while a council sits (parley_session.formal_is_council),
                      door_locks refuses the sitting's room to everyone but
                      the lord and the SEATED table (a late councillor still
                      walks in), as a door that answers no knock (kind
                      SITTING, can_knock); the moot / court is left alone; the
                      rising opens it again. close_the_hall draws the doors
                      to; release_the_hall lifts exactly those.
  H2 NO KNOCK ANSWERS a seeker of a councillor is left unanswered by
                      idle_engine._begin_knock (nobody opens), may be offered
                      listen_at_door, and is NEVER offered enter_uninvited.
  H3 THE LISTENER     with no knock at all, a soul in a room beside the hall
                      whose nature fits (Schemer / Paranoid / Deceitful, the
                      Spymaster, or a stake) is offered listen_at_door through
                      _door_offers; a plain soul, a seated one, the lord and
                      a child are not; not twice within the cooldown.
  H4 WHAT SHE HEARS   executing it writes her the sitting's real business
                      (council_absent.transcript: the motion and the verdict)
                      into her note; the corridor catch still runs on a full
                      failure; the prompt's moment line is the sitting's.
  H5 THE RISING       once the register closes, nothing is offered and the
                      hall is open.

Run on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe council_door_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

import parley_session as ps  # noqa: E402
from db import challenge  # noqa: E402
from db import council_absent as ca  # noqa: E402
from db import council_session as cs  # noqa: E402
from db import door_locks  # noqa: E402
from db import door_state  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import idle_render  # noqa: E402
from db import sneak_state  # noqa: E402
from db.drama_probe import pick_fort  # noqa: E402

_wd = os.environ.get("SOVEREIGN_WORLD_DIR")
if not _wd:
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
db = kuzu.Database(os.path.join(_wd, "world.kuzu"))
conn = kuzu.Connection(db)

from db import schema  # noqa: E402
schema.ensure_migrations(conn)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


from db import fresh_fixtures  # noqa: E402
fresh_fixtures.materialize_player_fort(conn)  # a fresh world's keep is a shell
fort, _staff = pick_fort(conn)
assert fort, "no staffed fort found"

# The hall: the keep's council room if it has one that touches another room,
# else any room that does.
HALL = NEAR = None
cr = cs.council_room(conn, fort)
cands = [cr[0]] if cr else []
cands += [r[0] for r in rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
    "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
    "RETURN r.id ORDER BY r.id", {"f": fort})]
for rid in cands:
    nb = sorted(sneak_state._adjacent_rooms(conn, rid))
    if nb:
        HALL, NEAR = rid, nb[0]
        break
assert HALL, "no two rooms joined by a door in the fort"
HALL_NAME = rows("MATCH (r:LocationNode {id: $i}) RETURN r.name", {"i": HALL})[0][0]

NOON = (600000 // 1440) * 1440 + 12 * 60
pid_row = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
               "RETURN c.id ORDER BY c.id")
LORD = pid_row[0][0] if pid_row else "door-lord"

people = [r[0] for r in rows(
    "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
    "RETURN c.id ORDER BY c.id LIMIT 60")]
assert len(people) >= 6, "need six souls"
COUNCILLOR, LATE, STRANGER, SCHEMER, PLAIN, WATCH = people[:6]


def name_of(c):
    return rows("MATCH (c:Character {id: $i}) RETURN c.name", {"i": c})[0][0]


def member(c, traits=(), age=30):
    return {"cid": c, "name": name_of(c), "age": age, "traits": set(traits)}


# --- pins: the dice, the main module, the light ------------------------------
BAND = {"v": "success"}
_real_roll = challenge.roll_challenge
challenge.roll_challenge = lambda *a, **kw: {"band": BAND["v"], "roll": 1,
                                             "mod": 0, "dc": 1}
_real_main = ie._main_live
ie._main_live = lambda: None
ie._light_level = lambda c, r, m, t: "lit"
plan_notes = {}
_real_wpn = ie._write_plan_note
ie._write_plan_note = lambda c, cid, text, now, kind="status": \
    plan_notes.__setitem__(cid, text)


def sit(mode=ps.MODE_COUNCIL):
    ps.set_formal(True, chair_id=COUNCILLOR, ev_id="", ends_abs=NOON + 120,
                  seated=[COUNCILLOR, LATE], room_id=HALL, mode=mode)


def rise():
    ps.set_formal(False)


def state(c, room=HALL, now=NOON):
    return door_locks.door_verdict(conn, {"id": c}, room, now,
                                   locations={c: NEAR})


try:
    # ------------------------------------------------------------ H1
    rise()
    base = state(STRANGER)
    check("H1 baseline: with no sitting the hall is not refused to a stranger "
          "on the sitting's account", base[3] != door_locks.SITTING, f"{base}")

    sit()
    v = state(STRANGER)
    check("H1a a stranger is refused at the sitting's door, can knock, kind "
          "SITTING", (v[0], v[2], v[3]) == (False, True, door_locks.SITTING),
          f"{v}")
    check("H1b a late councillor (seated, still walking) is let in",
          state(LATE)[0] is True)
    check("H1c the seated chair is let in", state(COUNCILLOR)[0] is True)
    if pid_row:
        check("H1d the lord is always let in", state(LORD)[0] is True)
    # a stale grant (a knock granted before the table convened) does not walk
    # a servant in
    door_locks._grant(STRANGER, HALL, NOON)
    check("H1e a stale grant does not beat the closed hall",
          state(STRANGER)[0] is False)
    door_locks._door_grants.clear()
    check("H1f a room that is not the hall is untouched",
          state(STRANGER, room=NEAR)[3] != door_locks.SITTING)

    rise()
    sit(mode=ps.MODE_COURT)
    check("H1g the moot's hall is left exactly as it was",
          state(STRANGER)[3] != door_locks.SITTING)
    rise()

    sit()
    drawn = cs.close_the_hall(conn, HALL, NOON, until_abs=NOON + 120)
    ent = door_state.peek(conn, HALL, NEAR, NOON + 1)
    check("H1h close_the_hall draws the hall's doors to (marked)",
          drawn >= 1 and bool(ent) and ent.get("by") == cs.HALL_DOOR_BY
          and ent.get("state") == "shut", f"{drawn} {ent}")
    cs.release_the_hall(conn, HALL)
    check("H1i release_the_hall lifts exactly those doors",
          door_state.peek(conn, HALL, NEAR, NOON + 1) is None)
    # a hand's own bar is never lifted by the rising
    # (every door of the hall is held by a hand: a hall may have several
    # neighbours, and close_the_hall draws only to those not already held)
    from db import sneak_state as _ss_h
    _hall_doors = sorted(o for o in (_ss_h._adjacent_rooms(conn, HALL) or [])
                         if o != HALL)
    for _o in _hall_doors:
        door_state.set_state(conn, HALL, _o, "bolted", STRANGER, _o, NOON)
    check("H1j a door someone else holds is not drawn over",
          cs.close_the_hall(conn, HALL, NOON, until_abs=NOON + 120) == 0)
    cs.release_the_hall(conn, HALL)
    check("H1k ...nor lifted at the rising",
          (door_state.peek(conn, HALL, NEAR, NOON + 1) or {}).get("state")
          == "bolted")
    for _o in _hall_doors:
        door_state.clear(conn, HALL, _o)
    rise()

    # ------------------------------------------------------------ H2
    sit()
    ie._notes.clear()
    loc = {STRANGER: NEAR, COUNCILLOR: HALL, LATE: HALL, LORD: "elsewhere"}
    s = {"t_cid": COUNCILLOR, "t_name": name_of(COUNCILLOR), "steps": 0,
         "rooms": [], "flags": {}}
    ie._note(STRANGER)["search"] = s
    res = ie._begin_knock(conn, fort, STRANGER, name_of(STRANGER), s, HALL,
                          HALL, NEAR, loc, [], LORD, [], NOON)
    ud = ie._note(STRANGER).get("unanswered_door")
    check("H2 a seeker of a councillor knocks and is left unanswered",
          res == "unanswered" and loc[STRANGER] == NEAR and bool(ud),
          f"{res} {ud}")
    check("H2a the unanswered door is the sitting's kind",
          (ud or {}).get("kind") == door_locks.SITTING, f"{ud}")
    o = ie._door_offers(conn, member(STRANGER), loc, NOON + 5)
    check("H2b she may be offered listen_at_door and NEVER enter_uninvited",
          o["choices"] == ["listen_at_door"], f"{o}")
    cx = {"age": 30, "door_offer": o}
    moment = "\n".join(idle_render._moment(cx))
    check("H2c a knock-born offer still words the knock",
          "You knocked at the door of" in moment, moment)

    # ------------------------------------------------------------ H3
    ie._notes.clear()
    loc = {SCHEMER: NEAR, PLAIN: NEAR, COUNCILLOR: HALL, LORD: "elsewhere"}
    o = ie._door_offers(conn, member(SCHEMER, {"Schemer"}), loc, NOON + 5)
    check("H3 a schemer beside the hall is offered listen_at_door, no knock",
          o["choices"] == ["listen_at_door"] and o["room_id"] == HALL
          and o["overhear"] is True, f"{o}")
    for t in ("Paranoid", "Deceitful"):
        check(f"H3a {t} fits too",
              ie._door_offers(conn, member(SCHEMER, {t}), loc, NOON + 5)
              ["choices"] == ["listen_at_door"])
    check("H3b a plain soul is offered nothing",
          ie._door_offers(conn, member(PLAIN), loc, NOON + 5)["choices"] == [])
    check("H3c a child is offered nothing",
          ie._door_offers(conn, member(SCHEMER, {"Schemer"}, age=9), loc,
                          NOON + 5)["choices"] == [])
    check("H3d a seated councillor (in a room beside) is offered nothing",
          ie._door_offers(conn, member(COUNCILLOR, {"Schemer"}),
                          {COUNCILLOR: NEAR}, NOON + 5)["choices"] == [])
    far = [r for r in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
        "RETURN r.id ORDER BY r.id", {"f": fort})
        if r[0] != HALL and r[0] not in sneak_state._adjacent_rooms(conn, HALL)]
    if far:
        check("H3e a schemer in a far room is offered nothing",
              ie._door_offers(conn, member(SCHEMER, {"Schemer"}),
                              {SCHEMER: far[0][0]}, NOON + 5)["choices"] == [])
    cx = {"age": 30, "door_offer": o}
    moment = "\n".join(idle_render._moment(cx))
    tail = "\n".join(idle_render._tail(cx, "", "", ""))
    check("H3f the moment line is the sitting's, not a knock",
          "The council is sitting behind the closed door of" in moment
          and "You knocked" not in moment, moment)
    check("H3g the tail offers listen_at_door and never enter_uninvited",
          "- listen_at_door: stand close at the door of" in tail
          and "enter_uninvited" not in tail)

    # ------------------------------------------------------------ H4
    ie._notes.clear()
    plan_notes.clear()
    cur = ca._cursor(NOON, seed=[])
    ca._add_line(cur, name_of(COUNCILLOR), "*puts the question to the table.* "
                 "That the levy of the east march be raised. Let us hear it "
                 "argued.", cid=COUNCILLOR)
    ca._add_line(cur, "", "*The chair counts the table.* The motion is "
                 "carried, three to one.")
    loc = {SCHEMER: NEAR, COUNCILLOR: HALL, LATE: HALL, LORD: "elsewhere"}
    dec = {}
    ctx = {"cid": SCHEMER, "name": name_of(SCHEMER), "age": 30,
           "trait_names": ["Schemer"]}
    BAND["v"] = "success"
    members = member(SCHEMER, {"Schemer"})
    orig_offers = ie._door_offers
    res = ie._execute_door(conn, fort, ctx, dec, "listen_at_door", loc, LORD,
                           [], NOON + 10)
    heard = plan_notes.get(SCHEMER, "")
    check("H4 she hears the motion and the verdict from the transcript",
          res == "listen_at_door:heard" and "levy of the east march" in heard
          and "carried" in heard, f"{res} {heard}")
    check("H4a the chronicle line is the fixed door line",
          dec.get("doing") == f"{name_of(SCHEMER)} stands close at the door "
                              f"of the {HALL_NAME}, listening."
          or "stands close at the door" in (dec.get("doing") or ""),
          f"{dec}")
    check("H4b she stays where she stood (a listener, not an entrant)",
          loc[SCHEMER] == NEAR)
    check("H4c she is not offered it again within the cooldown",
          orig_offers(conn, members, loc, NOON + 20)["choices"] == [])
    check("H4d ...but is again after it",
          orig_offers(conn, members, loc,
                      NOON + 10 + ie.SITTING_LISTEN_COOLDOWN_MIN + 1)
          ["choices"] == ["listen_at_door"])

    # a poor roll hears nothing of it; a full failure runs the corridor catch
    plan_notes.clear()
    ie._note(SCHEMER).pop("door_listened", None)
    BAND["v"] = "full_failure"
    loc[WATCH] = NEAR
    res = ie._execute_door(conn, fort, ctx, {}, "listen_at_door", loc, LORD,
                           [], NOON + 10)
    check("H4e a full failure is caught listening (the corridor check runs)",
          res == "listen_at_door:caught", f"{res}")
    BAND["v"] = "success"

    # ------------------------------------------------------------ H5
    rise()
    ie._notes.clear()
    check("H5 after the rising nothing is offered at the hall",
          ie._door_offers(conn, member(SCHEMER, {"Schemer"}), loc, NOON + 5)
          ["choices"] == [])
    check("H5a ...and the hall is open to a stranger again",
          state(STRANGER)[3] != door_locks.SITTING)
finally:
    rise()
    ie._write_plan_note = _real_wpn
    challenge.roll_challenge = _real_roll
    ie._main_live = _real_main

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
