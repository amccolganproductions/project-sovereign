"""
Bed-privacy probe (bed-council BC, user 2026-12-02: "just have him wait
outside. The room mustn't magically unbar at the end of a fade to black").

The player barred his solar (three doors) and lay with Ragna; after the fade
his page walked in by a side door the bar had not fastened. Pins:

  1. THE BAR GOES ROUND EVERY DOOR HE CAN REACH: one bolt_door in the lord's
     bed chamber fastens every door that carries a bar - its own side and the
     far side (a room bar) alike, inner chambers included - when the rooms
     beyond are empty.
  2. NEVER ACROSS A LIVING SOUL: a far-side door with someone in the room
     beyond is left unbarred, and the bar's narration and `door.unbarred`
     name it.
  3. THE PAGE WAITS OUTSIDE: with the bar up, door_locks.attendant_held_out
     says "barred", the serves_cid bypass no longer opens the door to him,
     and after an hour passed as a fade passes it (world_clock.advance, 60,
     reason "intimacy") he is NOT in the room, the lord is, and every door
     barred before the hour is barred after it.
  4. THE BYPASS STAYS FOR DAYTIME SERVICE: bar drawn, hour not private -> the
     page's door opens again; an intimate hour (intimacy_begun_with) or an
     intimate hold alone shuts it ("private").
  5. BAR, UNBAR, BAR: the same doors each time.
  6. A RELOAD DOES NOT UNBAR: the orphan sweep with the lord not yet in the
     live map (a boot's castle pass) keeps his room bars.

Runs on a COPY of the world, through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe bed_privacy_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


import main  # noqa: E402
import move_engine  # noqa: E402
import act_engine  # noqa: E402
import world_clock  # noqa: E402
from db import door_locks as dl  # noqa: E402
from db import door_state as ds  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import valet_engine as ve  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import noble_travel  # noqa: E402
from db.household_generator import ensure_page  # noqa: E402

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


probe_fixtures.step_to_ordinary_day(conn, "bed_privacy")
conn.execute("MATCH (g:GameState) SET g.current_time = $t", {"t": 13 * 60})

pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id")[0]
PLAYER = {"id": pid, "name": pname, "roles": ["Player"]}
fort = noble_travel._fort_of(pid)
bed = rows("MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) "
           "RETURN r.id", {"id": pid})
SOLAR = bed[0][0] if bed else None
check("0. the lord has a bed chamber", bool(SOLAR))
if not SOLAR:
    sys.exit(1)
EXITS = [o for o, is_room, _lk in dl._room_exits(conn, SOLAR) if is_room]
BARRED = [o for o in EXITS if dl.bar_side(conn, SOLAR, o) is not None]
FAR = [o for o in BARRED if dl.bar_side(conn, SOLAR, o) != SOLAR]
print(f"NOTE solar {SOLAR}: {len(EXITS)} doors, {len(BARRED)} carry a bar, "
      f"{len(FAR)} on the far side")
check("0b. the chamber has a barrable door", bool(BARRED))

# A room far from the solar to stand souls aside in.
ROOMS = [r[0] for r in rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
    "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id "
    "ORDER BY r.id", {"f": fort})]
ASIDE = next((r for r in ROOMS if r != SOLAR and r not in EXITS), None)


def clear_neighbours():
    for c, r in list(LOCS.items()):
        if r in EXITS and c != pid:
            LOCS[c] = ASIDE


def act(verb, to_id):
    move_engine._write_both(pid, SOLAR)
    return act_engine.perform_act(conn, PLAYER, verb,
                                  door={"room_id": to_id, "room_name": None},
                                  in_parley=True, source="click")


def bolted(o):
    e = ds.get(conn, SOLAR, o, now())
    return bool(e and e.get("state") == "bolted")


move_engine._write_both(pid, SOLAR)
clear_neighbours()

# --- 1. the bar goes round every door ---------------------------------------
r = act("bolt_door", BARRED[0])
check("1. bar: the act lands", r.get("ok"), r.get("narration"))
check("1. bar: EVERY door that carries a bar is barred (far side included)",
      all(bolted(o) for o in BARRED), [o for o in BARRED if not bolted(o)])
check("1. bar: nothing named unbarred when the rooms beyond are empty",
      not (r.get("door") or {}).get("unbarred"))
act("unbolt_door", BARRED[0])
check("5. unbar: every bolt drawn", not any(bolted(o) for o in BARRED))
r = act("bolt_door", BARRED[-1])
check("5. bar again: the same doors", all(bolted(o) for o in BARRED))
act("unbolt_door", BARRED[0])

# --- 2. never across a living soul --------------------------------------------
if FAR:
    who = rows("MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
               "AND coalesce(c.is_dead, false) = false RETURN c.id "
               "ORDER BY c.id LIMIT 1")[0][0]
    was = LOCS.get(who)
    LOCS[who] = FAR[0]
    r = act("bolt_door", next((o for o in BARRED if o != FAR[0]), FAR[0]))
    check("2. a bar never fastens a door with someone living on its far side",
          not bolted(FAR[0]))
    names = [u.get("to_room_id")
             for u in ((r.get("door") or {}).get("unbarred") or [])]
    check("2. the bar names the door it left unbarred",
          FAR[0] in names and "unbarred" in (r.get("narration") or ""),
          r.get("narration"))
    check("2. the menu agrees (player_may_room_bar is False there)",
          not act_engine.player_may_room_bar(conn, SOLAR, FAR[0]))
    act("unbolt_door", BARRED[0])
    # clicking the very door it may not fasten is refused in fiction (the
    # named door's law, as for every door verb) - nothing is barred
    r = act("bolt_door", FAR[0])
    check("2. barring BY the occupied chamber's door: refused, nothing barred",
          r.get("refused") and not any(bolted(o) for o in BARRED),
          r.get("narration"))
    act("unbolt_door", BARRED[0] if BARRED[0] != FAR[0] else BARRED[-1])
    LOCS[who] = was if was not in EXITS else ASIDE
    check("2. with the room beyond empty again, the menu offers the bar",
          act_engine.player_may_room_bar(conn, SOLAR, FAR[0]))
else:
    print("NOTE no far-side door off the lord's chamber; section 2 skipped")

# --- 3. the page waits outside, through a fade's hour -----------------------
pg = ensure_page(conn, fort, pid)
ve._SERVES_CACHE.update(t=0.0, map={})
check("3. the lord has a page", bool(pg))
# he waits in a room off the solar on its own side of a bar (a corridor),
# not in an inner chamber - a soul in one keeps its door unbarred (2)
outside = next((o for o in EXITS if dl.bar_side(conn, SOLAR, o) == SOLAR),
               EXITS[0])
LOCS[pg] = outside
ve.end_respite(conn, pg)
_vb = ve._load(conn)
_vb["wait"] = None
_vb["dismissed_until"] = 0
ve._save(conn, _vb)
from db import order_engine as _oe  # noqa: E402
_oe.clear(conn, pg)
clear_neighbours()
LOCS[pg] = outside
r = act("bolt_door", BARRED[0])
before = [o for o in EXITS if bolted(o)]
check("3. the bar stands on every barrable door", set(before) == set(BARRED),
      f"{r.get('narration')} {before} vs {BARRED} page in {outside[-8:]}")
check("3. attendant_held_out: barred",
      dl.attendant_held_out(conn, SOLAR, now(), LOCS) == "barred")
ok, _n, _k = dl.door_state(conn, {"id": pg}, SOLAR, now(), locations=LOCS,
                           from_room=outside)
check("3. the page's bond does not open a barred door", not ok)
# ...and his door play's relay does not carry him in either (gaps swarm G#2:
# a refused walk fell through to a directed line with room=lord_at, which
# the interject placed him by).
from db import door_engine as _deng  # noqa: E402
_rel_rec = {"id": "probe-relay", "page": pg, "page_name": "the page",
            "lord_room": SOLAR, "fort": fort, "seeker": pg,
            "seeker_name": "someone", "seeker_shown": "someone",
            "directed_queued": False, "stage": "relay"}
_n_dir = len(_deng._directed)
try:
    _deng._step_relay(conn, _rel_rec, LOCS, pid, [], now())
except Exception as _e_rel:
    print(f"NOTE relay step raised: {_e_rel}")
check("3. a door play's relay leaves the page outside the barred room",
      LOCS.get(pg) == outside and len(_deng._directed) == _n_dir
      and not _rel_rec.get("directed_queued"),
      f"page at {str(LOCS.get(pg))[-8:]} queued={_rel_rec.get('directed_queued')}")
for o in EXITS:
    if o == outside:
        continue
    ok2, _n2, _k2 = dl.door_state(conn, {"id": pg}, SOLAR, now(),
                                  locations=LOCS, from_room=o)
    check(f"3. nor a side door ({o[-8:]})",
          not ok2 or dl.bar_side(conn, SOLAR, o) is None)
world_clock.advance(conn, 60, reason="intimacy", dispatch_idle=False)
check("3. after the hour the lord is still in his chamber",
      LOCS.get(pid) == SOLAR)
check("3. after the hour NO attendant has walked in",
      LOCS.get(pg) != SOLAR, LOCS.get(pg))
check("3. after the hour every door barred before it is still barred",
      all(bolted(o) for o in before), [o for o in before if not bolted(o)])

# a reload's boot castle pass runs before the lord's own entry is seeded: his
# absence from the map is not his leaving the room
_was = LOCS.pop(pid, None)
ds.lift_orphan_bars(conn, LOCS, now())
check("3. a boot pass with the lord not yet seeded leaves his bars standing",
      all(bolted(o) for o in before))
if _was:
    LOCS[pid] = _was

# --- 4. the bypass stays for daytime service --------------------------------
act("unbolt_door", BARRED[0])
LOCS[pg] = outside
check("4. bar drawn, hour not private: nothing holds the page out",
      dl.attendant_held_out(conn, SOLAR, now(), LOCS) is None)
_priv = int(((dl._room_row(conn, SOLAR) or {}).get("blob") or {})
            .get("privacy") or 0)
if _priv >= 3:
    ok3, _n3, _k3 = dl.door_state(conn, {"id": pg}, SOLAR, now(),
                                  locations=LOCS, from_room=outside)
    check("4. by day his bond opens his lord's door again", ok3)
key = "|".join(sorted((pid, "probe_partner")))
main.intimacy_begun_with.add(key)
check("4. an intimate hour holds him out: private",
      dl.attendant_held_out(conn, SOLAR, now(), LOCS) == "private")
if _priv >= 3:
    ok4, _n4, _k4 = dl.door_state(conn, {"id": pg}, SOLAR, now(),
                                  locations=LOCS, from_room=outside)
    check("4. ...and his bond no longer opens the door", not ok4)
main.intimacy_begun_with.discard(key)
ie._held_poses[pid] = {"verb": "lie_beside", "nature": "intimate",
                       "partners": [pid, "probe_partner"], "room": SOLAR,
                       "since_min": now()}
check("4. an intimate hold alone is private too (a reload keeps it)",
      dl.attendant_held_out(conn, SOLAR, now(), LOCS) == "private"
      and ie._lord_parley_private(main, pid) == "the hour has turned private")
ie._held_poses.pop(pid, None)

# --- 7. answering a knock himself, he rises (BC B4.7) -----------------------
from db import pose_book as pb  # noqa: E402
_npc = rows("MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
            "AND coalesce(c.is_dead, false) = false RETURN c.id "
            "ORDER BY c.id SKIP 1 LIMIT 1")[0][0]
LOCS[_npc] = SOLAR
ie._held_poses[pid] = {"verb": "embrace", "nature": "tender",
                       "partners": [pid, _npc], "room": SOLAR,
                       "since_min": now()}
ie._held_poses[_npc] = {"verb": "embrace", "nature": "tender",
                        "partners": [_npc, pid], "room": SOLAR,
                        "since_min": now()}
rose = ie._lord_rises_to_door(conn, pid, SOLAR, now())
check("7. answering the door himself ends his hold",
      pid not in ie._held_poses and _npc not in ie._held_poses, rose)
_rec = pb.peek(conn, pid, now()) or {}
check("7. ...and he stands on the floor",
      bool(rose and rose.get("rose")) and not _rec.get("station")
      and _rec.get("verb") == "stand", _rec)
LOCS[_npc] = ASIDE

# --- 8. morning leaves the bed (BC B4.6) ------------------------------------
_assets = act_engine.affordances_for(conn, SOLAR)["assets"]
from db import posture as _po  # noqa: E402
_bed = next((a for a in _assets
             if _po.furniture_kind(a.get("name")) == "rest"), None)
if _bed:
    LOCS[_npc] = SOLAR
    pb.release(conn, _npc)
    got = pb.claim(conn, _npc, SOLAR, _bed, None, now(), src="assigned",
                   assets=_assets)
    check("8. setup: an assigned sleeper on the bed", got.get("ok"), got)
    out = pb.resolve_room(conn, SOLAR, [_npc], now(), assets=_assets,
                          activity_of={_npc: "Asleep"}, write=True)
    check("8. still asleep: she keeps the bed",
          (out.get(_npc) or {}).get("source") == "bound")
    out = pb.resolve_room(conn, SOLAR, [_npc], now(), assets=_assets,
                          activity_of={_npc: "At leisure"}, write=True)
    check("8. up and about in the same chamber: she leaves the bed",
          (out.get(_npc) or {}).get("kind") != "rest"
          and ((pb.peek(conn, _npc, now()) or {}).get("name") or "")
          != _bed.get("name"), out.get(_npc))
    pb.release(conn, _npc)
    LOCS[_npc] = ASIDE
else:
    print("NOTE no bed in the lord's chamber; section 8 skipped")

# --- 9. AT NIGHT HE SLEEPS OUTSIDE (BC night) --------------------------------
# The shadow stands aside at night and the rota sends the page to his pallet
# in the barred chamber: the castle pass must send him to the room outside,
# arm no walk toward the chamber, and a settle (world_clock.advance's span)
# must not place him inside a private-but-unbarred room.
import random  # noqa: E402
import tick_engine  # noqa: E402
_pal = rows("MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) "
            "RETURN r.id", {"id": pg})
if not _pal or _pal[0][0] != SOLAR:
    ve.ensure_pallets(conn, fort)
_pal = rows("MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) "
            "RETURN r.id", {"id": pg})
check("9. setup: the page's pallet is in the lord's chamber",
      bool(_pal) and _pal[0][0] == SOLAR, _pal)
conn.execute("MATCH (g:GameState) SET g.current_time = $t", {"t": 23 * 60})
_dk = de.date_of_abs(now()).isoformat()


def night_pass(walk, salt):
    for _rec in ie._live_approaches.values():
        _rec["deadline"] = 0.0
    tick_engine._castle_pass(fort, 23, _dk, LOCS, set(), [],
                             random.Random(4471 + salt), walk=walk)


move_engine._write_both(pid, SOLAR)
clear_neighbours()
LOCS[pg] = outside
ve.end_respite(conn, pg)
act("bolt_door", BARRED[0])
check("9. setup: night, the bar stands",
      dl.attendant_held_out(conn, SOLAR, now(), LOCS) == "barred"
      and world_clock.household_night_hour(_dk, 23))
ie._barred_cd.pop(pg, None)
(ie._notes.get(pg) or {}).pop("goto", None)
night_pass(True, 1)
check("9. night, bar up: after a live pass the page is outside, not in",
      LOCS.get(pg) == outside, str(LOCS.get(pg))[-8:])
check("9. ...and no walk toward the chamber is armed",
      ie.goto_dest_of(pg) != SOLAR, ie.goto_dest_of(pg))
ie._barred_cd[pg] = (SOLAR, now() + 30)     # a stall stamped before the bar
night_pass(True, 8)
check("9. ...and the old barred cooldown toward it is gone",
      (ie._barred_cd.get(pg) or (None,))[0] != SOLAR)
LOCS[pg] = ASIDE
night_pass(False, 2)
check("9. a settle with the bar up does not place him inside",
      LOCS.get(pg) != SOLAR, str(LOCS.get(pg))[-8:])
# a private hour with the bar drawn: the span settle must not place him in
act("unbolt_door", BARRED[0])
main.intimacy_begun_with.add(key)
LOCS[pg] = ASIDE
(ie._notes.get(pg) or {}).pop("goto", None)
check("9. setup: bar drawn, the hour private",
      dl.attendant_held_out(conn, SOLAR, now(), LOCS) == "private")
night_pass(False, 3)
check("9. a span settle in a private unbarred hour does not place him "
      "inside", LOCS.get(pg) != SOLAR, str(LOCS.get(pg))[-8:])
main.intimacy_begun_with.discard(key)
# the bar lifted and the hour over: the next pass sends him to his pallet
LOCS[pg] = outside
ie._barred_cd.pop(pg, None)
night_pass(True, 4)
check("9. bar lifted: the next pass sends him to his pallet",
      LOCS.get(pg) == SOLAR or ie.goto_dest_of(pg) == SOLAR,
      f"at {str(LOCS.get(pg))[-8:]} goto {ie.goto_dest_of(pg)}")
# bar, a stall stamped, unbar within the hour: no half-hour lag
(ie._notes.get(pg) or {}).pop("goto", None)
LOCS[pg] = outside
act("bolt_door", BARRED[0])
night_pass(True, 5)
ie._barred_cd[pg] = (SOLAR, now() + 30)     # a stall stamped at the bar
(ie._notes.get(pg) or {}).pop("goto", None)
night_pass(True, 6)
act("unbolt_door", BARRED[0])
night_pass(True, 7)
check("9. bar, unbar within the hour: he goes in with no cooldown lag",
      LOCS.get(pg) == SOLAR or ie.goto_dest_of(pg) == SOLAR,
      f"at {str(LOCS.get(pg))[-8:]} goto {ie.goto_dest_of(pg)}")
# asleep outside: the floor or a free place, never another's own bed
_oa = act_engine.affordances_for(conn, outside)["assets"]
_res = pb.resolve_room(conn, outside, [pg], now(), assets=_oa,
                       activity_of={pg: "Asleep"}, write=False)
_got = _res.get(pg) or {}
check("9. asleep outside: he lies down there, never in another's own bed",
      _got.get("kind") == "rest"
      and (not _got.get("asset_id") or not pb._beds_of_others(conn, pg,
                                                              outside)),
      _got)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
