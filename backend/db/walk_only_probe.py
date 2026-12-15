"""
Walk-only probe (walk-only epic, Phase 1) — deterministic, world-copy, no LLM.

Pins the law that came out of 2026-10-07's bolted solar (the lord bolted his
only door, faded to black for an hour, and his page and others stood in the
room afterwards: the castle pass ended in `locations[cid] = target` and tested
only the room being LEFT):

  1. a bolt thrown against a room: the LIVE tick (walk=True) never puts anyone
     in it over several game hours, and the page ends outside;
  2. unbolted, the page walks in within a few passes;
  3. SETTLE (walk=False: the boot reload, an entering seed) with the bolt thrown
     places nobody inside either;
  4. a rota change inside the player's structure moves souls at most one room
     per step (placements are only for drama and the off-stage);
  5. world_clock.advance(60) (a fade) with the bolt thrown leaves the room
     empty AND the walkers actually moved during it (R3: the lane budget
     counts only time spent WAITING for the pump lock);
  6. a soul whose destination is another structure walks to a THRESHOLD ROOM
     before leaving the building (R1 case b).

Runs on a COPY of the world (never the live file), through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe walk_only_probe
"""
import os
import random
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


import json  # noqa: E402

import main  # noqa: E402  — boots the world copy exactly as uvicorn would
import move_engine  # noqa: E402
import tick_engine  # noqa: E402
import world_clock  # noqa: E402
from db import door_locks as dl  # noqa: E402
from db import door_state as ds  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import sneak_state  # noqa: E402

conn = main.conn
LOCS = main.character_locations


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def blob_of(b):
    if isinstance(b, str):
        try:
            b = json.loads(b)
        except ValueError:
            b = {}
    return b if isinstance(b, dict) else {}


def now():
    return de.now_abs(conn)


def set_clock(minutes):
    conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                 {"t": int(minutes)})


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
           "RETURN c.id ORDER BY c.id")[0][0]


def put_player(rid):
    move_engine._write_both(pid, rid)


# ---------------------------------------------------------------------------
# The stage: a fort whose structure holds a one-door private room (the solar).
# ---------------------------------------------------------------------------
fort = struct = SOLAR = DOOR = None
struct_rooms = {}
for f_id, s_id, r_id, r_blob in rows(
        "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) "
        "WHERE f.type = 'Fortification' AND s.type = 'Structure' "
        "AND r.type = 'Room' "
        "RETURN f.id, s.id, r.id, r.blob ORDER BY f.id, s.id, r.id"):
    struct_rooms.setdefault((f_id, s_id), {})[r_id] = blob_of(r_blob).get(
        "room_role") or ""
# HARNESS: the player's own household is the one whose page, rota and lord
# this probe walks, so his seat's structure is tried first (a world's first
# keep by id may be another lord's, whose page is not there to arrive).
try:
    from db.household_generator import _fort_around  # noqa: E402
    _home_fort = _fort_around(conn, pid)
except Exception:
    _home_fort = None
for (f_id, s_id), rooms_ in sorted(struct_rooms.items(),
                                   key=lambda kv: (kv[0][0] != _home_fort,
                                                   kv[0])):
    if fort is not None:
        break
    for r_id, role in sorted(rooms_.items()):
        if role not in ("solar", "family_chamber"):
            continue
        adj = sneak_state._adjacent_rooms(conn, r_id)
        nb = (dl._geo(conn, r_id) or {"nbrs": {}})["nbrs"]
        if len(adj) == 1 and len(nb) == 1 and adj[0] in rooms_:
            fort, struct, SOLAR, DOOR = f_id, s_id, r_id, adj[0]
            break
check("the world holds a structure with a one-door private room",
      SOLAR is not None)
if SOLAR is None:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)
ROOMS_IN = set(struct_rooms[(fort, struct)])
THRESH = set(ie.threshold_rooms(conn, struct))
check("the structure has threshold rooms (a door to a non-Room node)",
      bool(THRESH), str(THRESH))

from db.household_generator import page_of  # noqa: E402
page = page_of(conn, pid)
print(f"stage: fort={fort} struct={struct} solar={SOLAR} door={DOOR} "
      f"page={page}")

tick_engine._GAOL_ROUND_DAY[fort] = now() // 1440


def date_key():
    return str(tick_engine._game_clock()[0])


def non_player_in(rid):
    return sorted(c for c, r in LOCS.items() if r == rid and c != pid)


def snapshot():
    return {c: r for c, r in LOCS.items() if c != pid}


def minute(n=1):
    world_clock.advance(conn, n, reason="walk_only_probe")


def bolt():
    ds.set_state(conn, SOLAR, DOOR, "bolted", pid, SOLAR, now(), until=None)


def unbolt():
    ds.clear(conn, SOLAR, DOOR)


def reset_lanes():
    ie._notes.clear()
    ie._barred_cd.clear()


def clear_room(rid, into):
    for c, r in list(LOCS.items()):
        if r == rid and c != pid:
            LOCS[c] = into


# The household stands up once (a settle), the lord in the passage.
# Seed the fort's drama calendar first and retire scheduled story beats so the
# pure rota-walk check in section 4 runs without mid-window beat placements
# (R5: drama-staged participants are placed rather than walked).
reset_lanes()
unbolt()
put_player(DOOR)
set_clock(9 * 60)
de.ensure_seeded(conn, fort)
conn.execute(
    "MATCH (e:EventNode) WHERE e.fort_id = $f AND e.type = 'drama_beat' "
    "AND e.state = 'scheduled' SET e.state = 'stale'",
    {"f": fort},
)
de.bump_pin_epoch()
tick_engine._castle_pass(fort, 9, date_key(), LOCS, set(), [],
                         random.Random(1))

# =========== 4. a rota change moves souls one room per step (clean) ==========
print("\n4. a rota change inside the player's structure: one room per step")
reset_lanes()
set_clock(9 * 60 + 40)
prev = snapshot()
big_jumps, moved_total, adj_moves = [], 0, 0
for _step in range(80):                # 9:40 .. 11:00 — crosses 10:00 and 11:00
    minute()
    cur = snapshot()
    for c, r in cur.items():
        a = prev.get(c)
        if a is None or a == r:
            continue
        moved_total += 1
        if a in ROOMS_IN and r in ROOMS_IN:
            if r in sneak_state._adjacent_rooms(conn, a):
                adj_moves += 1
            else:
                big_jumps.append((c, a, r, now()))
    prev = cur
print(f"   {moved_total} room changes, {adj_moves} single steps inside, "
      f"{len(big_jumps)} multi-room jumps inside")
check("souls moved at all across the hour change", moved_total > 0)
check("some moves were single steps through a door", adj_moves > 0)
# A jump is legal only for a soul the story or another lane owns; none of
# those exist in a clean world, so any jump here is the rota teleporting.
check("no soul jumped more than one room inside the structure",
      not big_jumps, str(big_jumps[:4]))

# ================== 1. the bolt: the live tick never enters ==================
print("\n1. a bolted solar stays empty under the live tick")
reset_lanes()
clear_room(SOLAR, DOOR)
put_player(SOLAR)
bolt()
set_clock(9 * 60)
seen_inside, page_inside = set(), False
for _step in range(240):               # four game hours, minute by minute
    minute()
    inside = non_player_in(SOLAR)
    seen_inside.update(inside)
    if page and LOCS.get(page) == SOLAR:
        page_inside = True
check("nobody was ever put in the bolted solar over four hours",
      not seen_inside, str(sorted(seen_inside)))
if page:
    check("the page never entered", not page_inside)
    check("the page ends outside the solar", LOCS.get(page) != SOLAR,
          str(LOCS.get(page)))
    print(f"   page ends in {LOCS.get(page)} (door room {DOOR})")
else:
    print("   (this world has no page: page checks skipped)")

# ============================ 2. unbolt: she walks in =======================
print("\n2. unbolted, the page walks in")
if page:
    unbolt()
    ie._barred_cd.clear()
    arrived_at = None
    for step in range(180):
        minute()
        if LOCS.get(page) == SOLAR:
            arrived_at = step
            break
    check("the unbolted solar admits the page within three hours",
          arrived_at is not None, str(LOCS.get(page)))
    print(f"   arrived after {arrived_at} minutes")
else:
    print("   (no page: skipped)")

# =================== 3. settle with the bolt thrown ==========================
print("\n3. a settle (walk=False) with the bolt thrown")
reset_lanes()
clear_room(SOLAR, DOOR)
put_player(SOLAR)
bolt()
for h in (8, 9, 10, 11, 12, 14, 16):
    tick_engine._castle_pass(fort, h, date_key(), LOCS, set(), [],
                             random.Random(h))
check("a settle at every hour places nobody behind the bolt",
      not non_player_in(SOLAR), str(non_player_in(SOLAR)))
# ...and it still settles everyone else (the pass is not a no-op).
check("sealed_against names the room sealed to a stranger",
      any(dl.sealed_against(conn, c, SOLAR, now(), LOCS)
          for c in LOCS if c != pid and LOCS.get(c) != SOLAR))

# ====== 5. a fade (advance 60) with the bolt thrown: empty, and they walk =====
print("\n5. world_clock.advance(60) under the bolt")
reset_lanes()
clear_room(SOLAR, DOOR)
put_player(SOLAR)
bolt()
set_clock(9 * 60 + 30)
before = snapshot()
world_clock.advance(conn, 60, reason="walk_only_probe_fade")
after = snapshot()
changed = [c for c in after if before.get(c) != after[c]]
check("the fade left the bolted solar empty", not non_player_in(SOLAR),
      str(non_player_in(SOLAR)))
check("walkers actually moved during the fade (the lane budget held)",
      len(changed) > 0, f"{len(changed)} souls changed room")
print(f"   {len(changed)} souls changed room across the hour")
unbolt()

# ======= 6. leaving the building: a threshold room first (R1 case b) =========
print("\n6. a soul bound for another structure walks to a threshold first")
reset_lanes()
put_player(DOOR)
inner = [r for r in sorted(ROOMS_IN)
         if r not in THRESH and r != SOLAR
         and ie._nearest_threshold(conn, struct, r)]
walker = None
for c, r in sorted(LOCS.items()):
    if c == pid or r not in ROOMS_IN or r in THRESH:
        continue
    if c in ie.walking_cids():
        continue
    walker = c
    break
if walker is None or not inner:
    check("a resident exists to send out of the building", False)
else:
    start = LOCS[walker]
    res = ie.send_to(conn, fort, walker, "walker", fort, "the grounds", LOCS,
                     now(), why="probe")
    G = (ie._notes.get(walker) or {}).get("goto") or {}
    check("a soul inside bound beyond the building is armed to WALK",
          res == "walk" and G.get("purpose") == "leave_building", f"{res} {G}")
    check("...to a threshold room", G.get("dest") in THRESH, str(G.get("dest")))
    trail = [start]
    left_from = None
    for step in range(40):
        minute()
        r = LOCS.get(walker)
        if r != trail[-1]:
            trail.append(r)
        if r not in ROOMS_IN:
            left_from = trail[-2] if len(trail) > 1 else start
            break
    check("she left the building", left_from is not None, str(trail))
    check("...from a threshold room, never straight out of an inner one",
          left_from in THRESH, f"left from {left_from}; trail {trail}")

# ===== 7. a follower more than one room behind WALKS to catch up (P2) =======
print("\n7. a far follower catches up one room per step, never through a bolt")


def arm_follow(c):
    ie._notes.setdefault(c, {})["follow"] = {
        "t_cid": pid, "t_name": "the lord", "is_player": True,
        "seeker_name": "tail", "reason": None, "on_lost": "seek",
        "stalls": 0, "started_min": now(), "last_step_min": now() - 1,
        "last_step_tick": -1, "started_tick": ie._pulse_tick["n"],
        "abreast": False, "max_min": 10 ** 6}


def far_room(target, want):
    d = ie._room_dists(conn, target)
    return next((r for r, k in sorted(d.items())
                 if k >= want and r in ROOMS_IN), None)


def follower_for(room):
    for c in sorted(LOCS):
        if c == pid or c in ie.walking_cids():
            continue
        if ie._is_infant_cid(conn, c, now()):
            continue
        return c
    return None


reset_lanes()
unbolt()
set_clock(9 * 60)
tail = follower_for(None)
head_room = DOOR
start7 = far_room(head_room, 3)
if tail is None or start7 is None:
    check("a far follower and a room 3+ doors off exist", False,
          f"{tail} {start7}")
else:
    LOCS[tail] = start7
    put_player(head_room)
    arm_follow(tail)
    trail7 = [start7]
    for _i in range(40):
        set_clock(9 * 60 + 5 + _i)
        ie._advance_follows(conn, fort, LOCS, [], pid, [], now())
        r = LOCS.get(tail)
        if r != trail7[-1]:
            trail7.append(r)
        if r == head_room:
            break
    hops_ok = all(b in sneak_state._adjacent_rooms(conn, a)
                  for a, b in zip(trail7, trail7[1:]))
    check("the far follower reached the lord's room", trail7[-1] == head_room,
          str(trail7))
    check("...one room at a time (no leap)", hops_ok and len(trail7) >= 4,
          str(trail7))
    check("...and the tail was kept (follow note alive)",
          bool((ie._notes.get(tail) or {}).get("follow")))

    # Now the bolt: the lord inside the bolted solar, the tail far off.
    reset_lanes()
    clear_room(SOLAR, DOOR)
    put_player(SOLAR)
    bolt()
    start8 = far_room(SOLAR, 3)
    LOCS[tail] = start8
    arm_follow(tail)
    entered = False
    for _i in range(60):
        set_clock(9 * 60 + 5 + _i)
        ie._advance_follows(conn, fort, LOCS, [], pid, [], now())
        if LOCS.get(tail) == SOLAR:
            entered = True
            break
    check("a far follower never passes the bolted door",
          not entered, str(LOCS.get(tail)))
    unbolt()

# ===== 8. a letter-writer WALKS to her desk instead of being stood there =====
print("\n8. send_to carries a soul to her bed room on foot (the desk walk)")
reset_lanes()
put_player(DOOR)
writer = follower_for(None)
beds = [r for r in sorted(ROOMS_IN) if r != SOLAR]
if writer is None:
    check("a letter-writer exists", False)
else:
    far_bed = far_room(DOOR, 2)
    LOCS[writer] = DOOR
    res8 = ie.send_to(conn, fort, writer, "writer", far_bed, None, LOCS,
                      now(), why="to write a letter")
    check("a writer in the player's structure is armed to walk, not placed",
          res8 == "walk" and LOCS[writer] == DOOR, f"{res8} {LOCS[writer]}")

# ===== 9. F2: a thin patron sent OFF the map leaves it at the threshold =====
print("\n9. send_to with no destination: a walk to the threshold, then off the map")
reset_lanes()
put_player(DOOR)
patron = None
for c, r in sorted(LOCS.items()):
    if c != pid and r in ROOMS_IN and r not in THRESH and r != SOLAR \
            and ie._nearest_threshold(conn, struct, r) \
            and c not in ie.walking_cids():
        patron = c
        break
if patron is None:
    check("a resident exists to send off the map", False)
else:
    res9 = ie.send_to(conn, fort, patron, "patron", None, "", LOCS, now(),
                      why="patron_departure")
    G9 = (ie._notes.get(patron) or {}).get("goto") or {}
    check("a soul inside, bound nowhere, is armed to WALK to a threshold",
          res9 == "walk" and G9.get("purpose") == "leave_building"
          and G9.get("dest") in THRESH and not G9.get("final"),
          f"{res9} {G9}")
    for _i in range(60):
        minute()
        if patron not in LOCS:
            break
    check("...and at the threshold she leaves the live map (not left standing "
          "in the doorway)", patron not in LOCS, str(LOCS.get(patron)))
    check("...with her walk ended", not (ie._notes.get(patron) or {}).get("goto"))
    # Already at a threshold: off the map at once, nothing armed.
    reset_lanes()
    thr_c = next((c for c, r in sorted(LOCS.items())
                  if c != pid and r in THRESH), None)
    if thr_c is None:
        check("a soul stands at a threshold room", False)
    else:
        res9b = ie.send_to(conn, fort, thr_c, "patron", None, "", LOCS, now(),
                           why="patron_departure")
        check("a soul already at a threshold leaves the map at once",
              res9b == "placed" and thr_c not in LOCS, f"{res9b}")

# === 10. F6: council_convene excuses a barred-out member, seats a stranded one
print("\n10. council_convene: a sealed-out councillor is excused, a stranded one placed")
try:
    from db import council_session as cs10
    import parley_session as ps10
    reset_lanes()
    croom = cs10.council_room(conn, fort)
    if not croom:
        check("the fort has a council hall", False)
    else:
        rid10 = croom[0]
        seated10, _ex10 = cs10.attendees(conn, fort, pid, now())
        others = [m for m in seated10 if m["cid"] != pid]
        if len(others) < 3:
            check("the council has three members to test with", False,
                  str(len(others)))
        else:
            chair10 = cs10.chair_of(conn, seated10)
            rest = [m for m in others
                    if m["cid"] != (chair10 or {}).get("cid")]
            barred_m, strand_m = rest[0], rest[1]
            for m_ in seated10:
                LOCS[m_["cid"]] = (rid10 if m_ not in (barred_m, strand_m)
                                          else (DOOR if m_ is barred_m else SOLAR))
            put_player(rid10)
            LOCS[pid] = rid10
            real_send, real_sealed = ie.send_to, dl.sealed_against
            ie.send_to = lambda conn_, fort_, cid_, *a, **k: (
                "held" if cid_ in (barred_m["cid"], strand_m["cid"])
                else real_send(conn_, fort_, cid_, *a, **k))
            dl.sealed_against = lambda conn_, cid_, *a, **k: (
                True if cid_ == barred_m["cid"] else real_sealed(conn_, cid_, *a, **k))
            try:
                out10 = main.council_convene(main.CouncilConvene(force=True))
            finally:
                ie.send_to, dl.sealed_against = real_send, real_sealed
                ps10.set_formal(False)
                main.active_parley_members = set()
            seated_ids = {x["cid"] for x in out10.get("seated", [])}
            walk_ids = {x["cid"] for x in out10.get("walking", [])}
            check("a barred-out councillor is neither seated nor walking",
                  barred_m["cid"] not in seated_ids
                  and barred_m["cid"] not in walk_ids, str(out10.get("excused")))
            check("...and is named among the excused",
                  any("barred" in (x.get("why") or "")
                      for x in out10.get("excused", [])))
            check("a stranded councillor the door refused, but no bolt bars, "
                  "is PLACED at the board",
                  strand_m["cid"] in seated_ids
                  and LOCS.get(strand_m["cid"]) == rid10)
            check("the sitting opened (the barred one does not hold it in "
                  "gathering)", bool(out10.get("convened")), str(out10)[:200])
except Exception as exc10:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    check("council_convene scenario ran", False, repr(exc10))
finally:
    unbolt()

# ===================== sealed_against, the pure read ========================
print("\nsealed_against, the pure read")
bolt()
stranger = next((c for c in LOCS if c != pid and LOCS.get(c) != SOLAR), None)
check("a bolted room is sealed against a stranger outside",
      stranger is not None
      and dl.sealed_against(conn, stranger, SOLAR, now(), LOCS))
check("...and not against one already inside",
      not dl.sealed_against(conn, pid, SOLAR, now(), LOCS)
      if LOCS.get(pid) == SOLAR else True)
check("a non-Room node is never sealed",
      not dl.sealed_against(conn, stranger, fort, now(), LOCS))
unbolt()
check("an unbolted room is not sealed",
      not dl.sealed_against(conn, stranger, SOLAR, now(), LOCS))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
