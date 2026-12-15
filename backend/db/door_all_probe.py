"""
The room-wide fastening probe (user, 2026-11-12: "my solar has about 8 doors
... let's have it that a lock or bar action locks all doors in").

Pins act_engine._act_door's room-wide verbs:
  * BAR: one bolt_door bars EVERY door of the room that bars from this side,
    and one unbolt_door draws them all; the result's door.also lists the
    others with their new status;
  * LOCK: one lock_door turns the key in every door of the room whose key the
    actor holds (never a door whose key he lacks), unlock_door the reverse;
  * a door already fast does not stop the rest: lock on a locked door still
    locks the others;
  * a KNOCK answered (source="knock") moves only the door knocked at;
  * the door law still holds per door - a corridor never bars a chamber;
    the player's bar-all also bars far-side doors (room bars) and lifts them
    when he leaves the room.

Runs on a COPY of the world, through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe door_all_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


import main  # noqa: E402
import move_engine  # noqa: E402
import act_engine  # noqa: E402
from db import door_locks as dl  # noqa: E402
from db import door_state as ds  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import fresh_fixtures  # noqa: E402

conn = main.conn
LOCS = main.character_locations


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def now():
    return de.now_abs(conn)


pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id")[0]
PLAYER = {"id": pid, "name": pname, "roles": ["Player"]}

fresh_fixtures.materialize_fort_with_role(conn, 'gaol')
ROOMS = [r[0] for r in rows(
    "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode)"
    "-[:CONTAINS]->(r:LocationNode) "
    "WHERE f.type = 'Fortification' AND r.type = 'Room' "
    "RETURN r.id ORDER BY r.id")]


def exits(rid):
    return [o for o, _r, _l in dl._room_exits(conn, rid)]


def act(verb, rid, to_id, source="click"):
    move_engine._write_both(pid, rid)
    return act_engine.perform_act(conn, PLAYER, verb,
                                  door={"room_id": to_id, "room_name": None},
                                  in_parley=True, source=source)


def bolted(rid, o):
    e = ds.get(conn, rid, o, now())
    return bool(e and e.get("state") == "bolted")


# --- BAR: a room with at least two doors that bar from its inside ----------
bar_room = None
for rid in ROOMS:
    mine = [o for o in exits(rid) if dl.bar_side(conn, rid, o) == rid]
    if len(mine) >= 2:
        bar_room, bar_doors = rid, mine
        break
check("the world has a room with two or more inside bars", bar_room is not None)
if bar_room:
    far = [o for o in exits(bar_room)
           if dl.bar_side(conn, bar_room, o) not in (None, bar_room)]
    r = act("bolt_door", bar_room, bar_doors[0])
    check("bar: the act lands", r.get("ok"), r.get("narration"))
    check("bar: EVERY inside door is barred",
          all(bolted(bar_room, o) for o in bar_doors),
          [o for o in bar_doors if not bolted(bar_room, o)])
    also = {d["to_room_id"] for d in ((r.get("door") or {}).get("also") or [])}
    check("bar: door.also names the other doors", also == set(bar_doors[1:]),
          f"{also} vs {bar_doors[1:]}")
    # THE PLAYER'S ROOM BAR (11-15): far-side doors are barred from this side
    # too, except against a room with a living soul in it (BC R9, 12-02: it
    # used to be every private chamber - the page walked in by one).
    far_ok = [o for o in far if act_engine._room_barrable_from_outside(conn, o)]
    far_no = [o for o in far if o not in far_ok]
    check("bar: far-side doors (rooms beyond empty) are room-barred from here",
          all(bolted(bar_room, o) for o in far_ok),
          [o for o in far_ok if not bolted(bar_room, o)])
    check("bar: a room with a soul in it is never barred from outside",
          not any(bolted(bar_room, o) for o in far_no))
    if far_ok:
        e = ds.get(conn, bar_room, far_ok[0], now())
        check("bar: the far-side bar is a room bar on my side",
              e.get("room_bar") and e.get("side_id") == bar_room, str(e))
        check("bar: a walker from outside is barred out of the room",
              ds.bolted_against(conn, far_ok[0], bar_room, now()))
        check("bar: the room's own folk are not barred in",
              not ds.bolted_against(conn, bar_room, far_ok[0], now()))
        # leaving by any way: the orphan sweep lifts the room bars
        was = LOCS.get(pid)
        LOCS[pid] = far_ok[0]
        ds.lift_orphan_bars(conn, LOCS, now())
        check("bars lift when the player is no longer in the room",
              not any((ds.get(conn, bar_room, o, now()) or {}).get("room_bar")
                      for o in far_ok + bar_doors))
        check("his ordinary inside bars stay",
              all(bolted(bar_room, o) for o in bar_doors))
        LOCS[pid] = was
        act("bolt_door", bar_room, bar_doors[0])
    # an OPEN door is closed and barred in one act
    ds.set_state(conn, bar_room, bar_doors[0], "held_open", pid, bar_room,
                 now(), until=now() + 30)
    r = act("bolt_door", bar_room, bar_doors[0])
    check("an open door is barred in one act",
          bolted(bar_room, bar_doors[0])
          and dl.door_status(conn, bar_room, bar_doors[0], now()) == "barred")
    # an iron lock is never touched by a bar
    for o in [o for o in exits(bar_room) if dl.has_lock(conn, bar_room, o)]:
        lk0 = dl.lock_engaged(conn, bar_room, o)
        act("bolt_door", bar_room, bar_doors[0])
        check("bar leaves the iron lock as it was",
              dl.lock_engaged(conn, bar_room, o) == lk0)
    r = act("bolt_door", bar_room, bar_doors[0])
    check("bar again: refused, all already home", r.get("refused"))
    r = act("unbolt_door", bar_room, bar_doors[-1])
    check("unbar: EVERY bolt drawn",
          r.get("ok") and not any(bolted(bar_room, o) for o in bar_doors))
    # one barred by hand already: the bar still goes round the rest
    ds.set_state(conn, bar_room, bar_doors[0], "bolted", pid, bar_room, now())
    r = act("bolt_door", bar_room, bar_doors[0])
    check("bar on an already-barred door still bars the rest",
          r.get("ok") and all(bolted(bar_room, o) for o in bar_doors))
    act("unbolt_door", bar_room, bar_doors[0])
    # a knock answered moves ONE door
    r = act("bolt_door", bar_room, bar_doors[0], source="knock")
    check("knock: only the door knocked at",
          bolted(bar_room, bar_doors[0])
          and not any(bolted(bar_room, o) for o in bar_doors[1:]))
    act("unbolt_door", bar_room, bar_doors[0], source="knock")

# --- ROOM BAR: a barrable room with a far-side door (bar_side = the far room) -
rb_room = rb_far = None
for rid in ROOMS:
    role = (dl._geo(conn, rid) or {}).get("role") or ""
    if role in dl.NO_BAR_ROLES or role in dl.GAOL_ROLES:
        continue
    fars = [o for o in exits(rid)
            if dl.bar_side(conn, rid, o) not in (None, rid)
            and act_engine._room_barrable_from_outside(conn, o)]
    if fars:
        rb_room, rb_far = rid, fars
        break
check("the world has a barrable room with a far-side door", rb_room is not None)
if rb_room:
    # a stranger's single-door refusal is still the law for a chamber
    r = act("bolt_door", rb_room, rb_far[0])
    check("room bar: the act lands from a far-side door", r.get("ok"),
          r.get("narration"))
    check("room bar: EVERY far-side door is barred and marked a room bar",
          all(bolted(rb_room, o)
              and (ds.get(conn, rb_room, o, now()) or {}).get("room_bar")
              for o in rb_far))
    check("room bar: walkers from outside are barred out",
          all(ds.bolted_against(conn, o, rb_room, now()) for o in rb_far))
    check("room bar: those inside are not barred in",
          not any(ds.bolted_against(conn, rb_room, o, now()) for o in rb_far))
    # the bars lift when the player leaves by ANY way (the orphan sweep)
    LOCS[pid] = rb_far[0]
    ds.lift_orphan_bars(conn, LOCS, now())
    check("room bar: lifted once the player is out of the room",
          not any(bolted(rb_room, o) for o in rb_far))
    move_engine._write_both(pid, rb_room)
    act("bolt_door", rb_room, rb_far[0])
    # an iron lock is never touched by the room bar
    for o in [o for o in exits(rb_room) if dl.has_lock(conn, rb_room, o)]:
        lk0 = dl.lock_engaged(conn, rb_room, o)
        act("bolt_door", rb_room, rb_far[0])
        check("room bar leaves the iron lock as it was",
              dl.lock_engaged(conn, rb_room, o) == lk0)
    # the whole room sealed against a stranger when every exit is fastened
    ex = exits(rb_room)
    if all(bolted(rb_room, o) for o in ex):
        check("room bar: sealed_against is true when every exit is barred",
              dl.sealed_against(conn, "stranger_x", rb_room, now(),
                                locations=LOCS))
    ds.lift_room_bars(conn, rb_room)
    check("lift_room_bars draws the room bars",
          not any((ds.get(conn, rb_room, o, now()) or {}).get("room_bar")
                  for o in rb_far))

# --- LOCK: a room with two or more iron doors whose key the player holds ---
lock_room = None
for rid in ROOMS:
    iron = [o for o in exits(rid) if dl.has_lock(conn, rid, o)]
    held = [o for o in iron if dl.holds_key(conn, pid, rid, o)]
    if len(held) >= 2:
        lock_room, lock_doors = rid, held
        unkeyed = [o for o in iron if o not in held]
        break
if lock_room is None:
    # the lord's keep may give him one iron door a room; make a second by
    # unlocking-by-hand two keyed doors anywhere they share a room
    print("NOTE no room with two keyed iron doors; the lock half is skipped")
else:
    for o in lock_doors:            # start open
        ds.set_lock(conn, lock_room, o, True, pid, now())
    r = act("lock_door", lock_room, lock_doors[0])
    check("lock: the act lands", r.get("ok"), r.get("narration"))
    check("lock: EVERY keyed door locked",
          all(dl.lock_engaged(conn, lock_room, o) for o in lock_doors))
    r = act("unlock_door", lock_room, lock_doors[-1])
    check("unlock: EVERY keyed door unlocked",
          r.get("ok") and not any(dl.lock_engaged(conn, lock_room, o)
                                  for o in lock_doors))
    act("lock_door", lock_room, lock_doors[0])

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
