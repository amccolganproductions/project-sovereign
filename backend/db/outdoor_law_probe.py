"""
THE LAW OUTDOORS probe (on-foot Wave 3 / P3.6, S5.4, R-W3 #8).

Pins:
  L1  set_player_sneak on a town street: succeeds with watcher 250 m off,
      refused with watcher at 20 m (SEEN_M bounded inside earshot.lord_scope).
  L2  town tick detection_pass: ignores a PLACEHOLDER watchman at 250 m,
      detects the sneaking lord when the PLACEHOLDER watchman is at 10 m,
      and /life surfaces the catch ONLY with consume=True (consume=False
      leaves it untouched).
  L3  cold spot map on a town tick runs NO /life (world_settlement_life call
      count stays 0, earshot.fresh_spots stays None, fails closed).
  L4  hue raised in the keep follows him onto the castle grounds; /life
      without consume (and with _TRAVEL_LOCK held) runs none of it; /life
      with consume=True seizes him when a guard is at_hand; on a town node a
      guard 250 m off does NOT seize him via /life.
  L5  location_chain non-strict law: crime_actions._fort_of_room and
      sneak_state._fort_of_room answer the fort on castle grounds (strict
      stays None); an outlawed lord on his own grounds is hunted and seized
      via /life.
  L6  deferred street door-swing: stepping out of a house sneaking with pose
      not yet pinned on the street is NOT judged at on_player_move even with
      a watcher at the door; judged on the first town tick after pose lands.

No LLM. Runs on a COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe outdoor_law_probe
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ["SOVEREIGN_NO_LLM"] = "1"

import main  # noqa: E402
import move_engine  # noqa: E402
import player_api  # noqa: E402
import tick_engine  # noqa: E402
import world_api  # noqa: E402
from db import crime_actions as ca  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import earshot  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import knights  # noqa: E402
from db import lieges  # noqa: E402
from db import location_chain as lc  # noqa: E402
from db import placeholder_generator as pg  # noqa: E402
from db import pose_store  # noqa: E402
from db import sneak_state as ss  # noqa: E402

PASSED, FAILED = [], []
conn = main.conn
L = main.character_locations
main.ai_client = None


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def finish():
    print(f"\n  {len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)


def _set_time(day_ord, minute_of_day):
    conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                 {"t": int(minute_of_day)})
    return day_ord * 1440 + int(minute_of_day)


def _mint_npc(cid, name, roles, loc_id, *, is_placeholder=True):
    knights._ensure_home_col(conn)
    if not rows("MATCH (c:Character {id: $id}) RETURN c.id", {"id": cid}):
        pg.insert_placeholder_char(
            conn, cid, name, datetime.date(1038, 5, 1), "Male",
            is_noble=False, roles=list(roles), dynasty="",
        )
        conn.execute(
            "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
            "CREATE (c)-[:LOCATED_IN]->(l)",
            {"c": cid, "l": loc_id},
        )
    conn.execute(
        "MATCH (c:Character {id: $c}) "
        "SET c.home_id = $h, c.is_placeholder = $ph, c.is_dead = false",
        {"c": cid, "h": loc_id, "ph": bool(is_placeholder)},
    )
    L[cid] = loc_id
    return cid


def _find_minute(day_ord, key_fn, threshold=0.02, start=600, step=1, count=420):
    for i in range(count):
        m = start + i * step
        if m >= 1020:
            break
        abs_m = day_ord * 1440 + m
        if de.h01(key_fn(abs_m)) < threshold:
            return m, abs_m
    return start, day_ord * 1440 + start


def run():
    pid = lieges.player_id(conn)
    ss.ensure_column(conn)
    today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
    day_ord = today.toordinal()
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'exploration'")
    main.active_parley_members.clear()
    ca.clear_hue(pid)
    ss.clear_sneaking(conn, pid, reason="probe")
    ss.clear_pending_challenges()
    earshot.clear()

    town = next((r[0] for r in rows(
        "MATCH (l:LocationNode) WHERE l.type = 'Settlement' RETURN l.id ORDER BY l.id")), None)
    fort = move_engine._home_fort(pid) if pid else None
    if fort is None:
        fort = next((r[0] for r in rows(
            "MATCH (l:LocationNode) WHERE l.type = 'Fortification' RETURN l.id ORDER BY l.id")), None)
    fort_rooms = [r[0] for r in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..3]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"f": fort})] if fort else []
    keep_room = next((r for r in fort_rooms if move_engine.grounds_of(r) is None), None)
    town_rooms = [r[0] for r in rows(
        "MATCH (t:LocationNode {id: $t})-[:CONTAINS*1..3]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"t": town})] if town else []
    house_room = next((r for r in town_rooms if move_engine.grounds_of(r) is None), None) or keep_room

    check("L0 substrate: lord, town, fort, keep room, house room",
          bool(pid and town and fort and keep_room and house_room),
          f"pid={pid} town={town} fort={fort} keep={keep_room} house={house_room}")
    if not (pid and town and fort and keep_room and house_room):
        return finish()

    # Clear every other soul off `town` and `fort` so only our probe fixtures act there.
    for c, loc in list(L.items()):
        if c != pid and loc in (town, fort):
            L[c] = keep_room

    watchman = _mint_npc("ch_probe_ol_watch", "Hal Watchman", ["Watchman"],
                         town, is_placeholder=True)
    guard_t = _mint_npc("ch_probe_ol_guard_t", "Wat Town Guard", ["Guard"],
                        town, is_placeholder=False)
    guard_f = _mint_npc("ch_probe_ol_guard_f", "Hob Bailey Guard", ["Guard"],
                        fort, is_placeholder=False)
    raiser = _mint_npc("ch_probe_ol_raiser", "Crier", ["Servant"],
                       keep_room, is_placeholder=False)

    # ---- L1: set_player_sneak on a town street (250 m succeeds, 20 m fails) ----
    move_engine._write_both(pid, town)
    L[watchman] = town
    L[guard_t] = keep_room  # keep only watchman on town for L1
    L[guard_f] = keep_room
    pose_store.set_pose(conn, pid, {"kind": "stand", "ref": town, "x": 0.0, "z": 0.0})
    # Daytime entry sight_chance is >= 0.08 even with stealth traits -> < 0.05 always hits.
    m_hit, _ = _find_minute(day_ord, lambda a: f"sneakstart|{watchman}|{pid}|{a}",
                            threshold=0.05, start=600, step=1, count=420)
    now = _set_time(day_ord, m_hit)
    earshot.clear()
    earshot.note_spots(town, now, [{"id": watchman, "x": 250.0, "z": 0.0}])
    res_far = player_api.set_player_sneak(player_api.SneakBody(on=True))
    check("L1a sneak-start on town street succeeds with watcher 250 m off",
          bool(res_far.get("sneaking")) and ss.is_sneaking(conn, pid),
          str(res_far))

    ss.clear_sneaking(conn, pid, reason="probe")
    earshot.clear()
    earshot.note_spots(town, now, [{"id": watchman, "x": 20.0, "z": 0.0}])
    res_near = player_api.set_player_sneak(player_api.SneakBody(on=True))
    check("L1b sneak-start on town street fails with watcher at 20 m",
          (not res_near.get("sneaking")) and (not ss.is_sneaking(conn, pid)),
          str(res_near))

    # ---- L2: town tick detects sneaking lord via PLACEHOLDER watchman at 10 m, not 250 m ----
    # detection_pass clamps positive p to >= 0.02 -> h01 < 0.02 always hits on any world.
    m_det, _ = _find_minute(day_ord, lambda a: f"sneaksee|{watchman}|{pid}|{a // 15}",
                            threshold=0.02, start=600, step=15, count=28)
    # Fallback across days if 28 buckets had no < 0.02 hash (still daytime)
    if de.h01(f"sneaksee|{watchman}|{pid}|{(day_ord * 1440 + m_det) // 15}") >= 0.02:
        for _d_off in range(1, 30):
            _try_m, _try_abs = _find_minute(
                day_ord + _d_off, lambda a: f"sneaksee|{watchman}|{pid}|{a // 15}",
                threshold=0.02, start=600, step=15, count=28)
            if de.h01(f"sneaksee|{watchman}|{pid}|{_try_abs // 15}") < 0.02:
                day_ord = day_ord + _d_off
                conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                             {"d": datetime.date.fromordinal(day_ord)})
                m_det = _try_m
                break
    day_ord_det = day_ord
    now = _set_time(day_ord, m_det)
    ss.dev_set(conn, pid, "on", now)
    ss.clear_pending_challenges()
    earshot.clear()
    earshot.note_spots(town, now, [{"id": watchman, "x": 250.0, "z": 0.0}])
    tick_engine._schedule_pass(30, [], dispatch_idle=False, heavy=False, ambience=False, walk=False)
    check("L2a town tick ignores placeholder watchman at 250 m",
          ss.is_sneaking(conn, pid) and ss.peek_pending_challenge() is None)

    earshot.clear()
    earshot.note_spots(town, now, [{"id": watchman, "x": 10.0, "z": 0.0}])
    tick_engine._schedule_pass(30, [], dispatch_idle=False, heavy=False, ambience=False, walk=False)
    pend = ss.peek_pending_challenge()
    check("L2b town tick detects sneaking lord via PLACEHOLDER watchman at 10 m",
          (not ss.is_sneaking(conn, pid)) and pend is not None
          and pend.get("observer") == watchman,
          f"sneaking={ss.is_sneaking(conn, pid)} pend={pend}")

    # /life without consume leaves the pending catch untouched; consume=True surfaces it.
    life_nc = world_api.world_settlement_life(town, consume=False)
    check("L2c /life(consume=False) does not consume pending sneak catch",
          life_nc.get("entry_event") is None and ss.peek_pending_challenge() is not None,
          f"ev={life_nc.get('entry_event')}")
    earshot.note_spots(town, now, [{"id": watchman, "x": 10.0, "z": 0.0}])
    life_c = world_api.world_settlement_life(town, consume=True)
    ev_c = life_c.get("entry_event") or {}
    check("L2d /life(consume=True) surfaces caught_sneaking witness reaction",
          ev_c.get("kind") == "caught_sneaking" and ev_c.get("npc_id") == watchman,
          str(ev_c))
    main.active_parley_members.clear()
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'exploration'")
    ss.clear_pending_challenges()
    ca.clear_hue(pid)

    # ---- L3: town tick with a cold spot map runs NO /life ----
    ss.dev_set(conn, pid, "on", now)
    earshot.clear()
    life_calls = [0]
    _orig_life = world_api.world_settlement_life

    def _counted_life(*args, **kwargs):
        life_calls[0] += 1
        return _orig_life(*args, **kwargs)

    world_api.world_settlement_life = _counted_life
    try:
        tick_engine._schedule_pass(30, [], dispatch_idle=False, heavy=False, ambience=False, walk=False)
    finally:
        world_api.world_settlement_life = _orig_life
    check("L3 town tick with cold spot map runs no /life and fails closed",
          life_calls[0] == 0 and earshot.fresh_spots(town, now) is None
          and ss.is_sneaking(conn, pid),
          f"calls={life_calls[0]} fresh={earshot.fresh_spots(town, now)} sn={ss.is_sneaking(conn, pid)}")
    ss.clear_sneaking(conn, pid, reason="probe")

    # ---- L4: hue raised in keep follows onto castle grounds; at_hand seizes via /life ----
    m_hue, _ = _find_minute(day_ord, lambda a: f"hue|{pid}|{a // 15}",
                            threshold=0.24, start=600, step=15, count=28)
    if de.h01(f"hue|{pid}|{(day_ord * 1440 + m_hue) // 15}") >= 0.24:
        for _d_off in range(1, 10):
            _try_m, _try_abs = _find_minute(
                day_ord + _d_off, lambda a: f"hue|{pid}|{a // 15}",
                threshold=0.24, start=600, step=15, count=28)
            if de.h01(f"hue|{pid}|{_try_abs // 15}") < 0.24:
                day_ord = day_ord + _d_off
                conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                             {"d": datetime.date.fromordinal(day_ord)})
                m_hue = _try_m
                break
    now = _set_time(day_ord, m_hue)
    fort_scene = earshot.scene_of(conn, fort)
    move_engine._write_both(pid, keep_room)
    ca.clear_hue(pid)
    ca.raise_hue(conn, pid, fort, "", raiser, now)
    move_engine._write_both(pid, fort)
    L[guard_f] = fort
    pose_store.set_pose(conn, pid, {"kind": "stand", "ref": fort_scene, "x": 0.0, "z": 0.0})
    earshot.clear()
    earshot.note_spots(fort_scene, now, [{"id": guard_f, "x": 10.0, "z": 0.0}])

    # consume=False runs nothing
    life_f_nc = world_api.world_settlement_life(fort_scene, consume=False)
    check("L4a /life(consume=False) does not run hue seizure",
          life_f_nc.get("entry_event") is None and ca.hue_on(pid, now) is not None,
          str(life_f_nc.get("entry_event")))

    # _TRAVEL_LOCK held runs nothing
    main._TRAVEL_LOCK.acquire()
    try:
        earshot.note_spots(fort_scene, now, [{"id": guard_f, "x": 10.0, "z": 0.0}])
        life_f_lk = world_api.world_settlement_life(fort_scene, consume=True)
    finally:
        main._TRAVEL_LOCK.release()
    check("L4b /life(consume=True) while _TRAVEL_LOCK held runs no seizure",
          life_f_lk.get("entry_event") is None and ca.hue_on(pid, now) is not None,
          str(life_f_lk.get("entry_event")))

    # consume=True with guard at_hand seizes him
    earshot.note_spots(fort_scene, now, [{"id": guard_f, "x": 10.0, "z": 0.0}])
    life_f_sz = world_api.world_settlement_life(fort_scene, consume=True)
    ev_sz = life_f_sz.get("entry_event") or {}
    check("L4c hue raised in keep follows onto grounds and guard at_hand seizes via /life",
          ev_sz.get("kind") == "seized" and ev_sz.get("npc_id") == guard_f
          and ca.hue_on(pid, now) is None,
          str(ev_sz))

    # Guard 250 m off on the same town node does NOT seize via /life
    move_engine._write_both(pid, town)
    L[watchman] = keep_room
    L[guard_f] = keep_room
    L[guard_t] = town
    pose_store.set_pose(conn, pid, {"kind": "stand", "ref": town, "x": 0.0, "z": 0.0})
    ca.raise_hue(conn, pid, "", "", raiser, now)
    earshot.clear()
    earshot.note_spots(town, now, [{"id": guard_t, "x": 250.0, "z": 0.0}])
    life_t_far = world_api.world_settlement_life(town, consume=True)
    check("L4d guard 250 m off on town node does NOT seize via /life",
          life_t_far.get("entry_event") is None and ca.hue_on(pid, now) is not None,
          str(life_t_far.get("entry_event")))
    ca.clear_hue(pid)

    # ---- L5: non-strict _fort_of_room + outlawed lord hunted on his own grounds ----
    check("L5a crime_actions and sneak_state _fort_of_room are non-strict on grounds (strict stays None)",
          ca._fort_of_room(conn, fort) == fort
          and ss._fort_of_room(conn, fort) == fort
          and lc.fort_of_location(conn, fort, strict=True) is None,
          f"ca={ca._fort_of_room(conn, fort)} ss={ss._fort_of_room(conn, fort)}")

    move_engine._write_both(pid, fort)
    L[guard_f] = fort
    pose_store.set_pose(conn, pid, {"kind": "stand", "ref": fort_scene, "x": 0.0, "z": 0.0})
    ca.clear_hue(pid)
    conn.execute("MATCH (c:Character {id: $id}) SET c.outlawed = true, c.outlawed_day = $d",
                 {"id": pid, "d": day_ord})
    try:
        earshot.clear()
        earshot.note_spots(fort_scene, now, [{"id": guard_f, "x": 10.0, "z": 0.0}])
        life_ol = world_api.world_settlement_life(fort_scene, consume=True)
        ev_ol = life_ol.get("entry_event") or {}
        check("L5b outlawed lord on his own grounds is hunted and seized via /life",
              je.is_outlawed(conn, pid) and ev_ol.get("kind") == "seized"
              and ev_ol.get("npc_id") == guard_f,
              str(ev_ol))
    finally:
        conn.execute("MATCH (c:Character {id: $id}) SET c.outlawed = false, c.outlawed_day = 0",
                     {"id": pid})
        ca.clear_hue(pid)

    # ---- L6: stepping out of a house sneaking -> deferred at door-swing, judged on tick after pose ----
    # +1 min stays in the same hitting 15-min bucket (m_det is a multiple of 15)
    # while giving catch_sneaker a distinct EventNode id from L2b.
    conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                 {"d": datetime.date.fromordinal(day_ord_det)})
    now = _set_time(day_ord_det, m_det + 1)
    ss.clear_pending_challenges()
    ss.dev_set(conn, pid, "on", now)
    move_engine._write_both(pid, town)
    L[watchman] = town
    L[guard_t] = keep_room
    # Pose is still on the house room (not yet pinned on `town` at the door-swing)
    pose_store.set_pose(conn, pid, {"kind": "stand", "ref": house_room, "x": 0.0, "z": 0.0})
    earshot.clear()
    earshot.note_spots(town, now, [{"id": watchman, "x": 5.0, "z": 0.0}])
    wm_roster = ss._members_in_rooms(conn, L, {town})
    ss.on_player_move(conn, None, L, wm_roster, pid, house_room, town, now, [])
    check("L6a stepping out of a house sneaking with unpinned street pose is NOT judged at door-swing",
          ss.is_sneaking(conn, pid) and ss.peek_pending_challenge() is None,
          f"sn={ss.is_sneaking(conn, pid)} pend={ss.peek_pending_challenge()}")

    # Client posts his street pose at the door -> first town tick judges him
    pose_store.set_pose(conn, pid, {"kind": "stand", "ref": town, "x": 0.0, "z": 0.0})
    earshot.note_spots(town, now, [{"id": watchman, "x": 5.0, "z": 0.0}])
    tick_engine._schedule_pass(30, [], dispatch_idle=False, heavy=False, ambience=False, walk=False)
    check("L6b judged on first town tick after street pose lands",
          (not ss.is_sneaking(conn, pid))
          and (ss.peek_pending_challenge() or {}).get("observer") == watchman,
          f"sn={ss.is_sneaking(conn, pid)} pend={ss.peek_pending_challenge()}")
    ss.clear_pending_challenges()

    finish()


if __name__ == "__main__":
    run()
