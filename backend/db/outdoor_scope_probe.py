"""
ONE OUTDOOR SCOPE probe (on-foot Wave 3 / P3.1).

Pins:
  O1  earshot.scene_of over every node kind:
        * town (Settlement) -> itself
        * village (Village) -> itself
        * rule-1 keep (Settlement with castle_grounds layout) -> itself
        * lone castle (Fortification, no link) -> itself
        * estate castle (Fortification, estate link) -> itself
        * drawn castle (Fortification, non-estate town link) -> its town
        * estate hamlet (Hamlet) -> its estate fort
        * keep courtyard Room / indoor Room -> None
        * threshold talk (npc_scene._street_town with threshold=True) -> None
  O2  S4.6 (3) placements on a lone castle's grounds:
        * two NPCs walking together (hand in hand) stand side by side
        * attending page stands in the lord's moving ring
        * lord's hand-in-hand partner stands beside him (and exempt from stands_on)
        * meeting pair on lone castle grounds get `face: [x, z]` pointing at each other
  O3  OI-777 fallback mirror in npc_scene.street_spots (when spot_map returns None):
        * hidden sneaker (world_api._sneak_hidden) gets NO spot (None)
        * drawing budget (street_crowd.budget) in /life's turn order cuts souls past budget
  O4  OI-777 warm timing: npc_scene.street_spots on the testbed's largest city <= 150 ms
      (OI-780's budget); prints the measured figure.
  O5  earshot.lord_scope(cold=False) on a cold spot map runs NO /life and fails closed.

No LLM. Runs on a COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe outdoor_scope_probe
"""
import json
import math
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ["SOVEREIGN_NO_LLM"] = "1"

import main  # noqa: E402
import move_engine  # noqa: E402
import world_api  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import earshot  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import lieges  # noqa: E402
from db import npc_scene  # noqa: E402
from db import pose_store  # noqa: E402
from db import street_crowd as scw  # noqa: E402
from db import valet_engine  # noqa: E402

PASSED, FAILED = [], []
conn = main.conn
L = main.character_locations
main.ai_client = None


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""),
          flush=True)


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def finish():
    print(f"\n  {len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)


def _mint_loc(loc_id, name, ntype, blob=""):
    if rows("MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": loc_id}):
        return
    conn.execute(
        "CREATE (:LocationNode {id: $id, name: $nm, type: $t, "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: 0.0, local_y: 0.0, "
        "width: 10.0, height: 10.0, z_level: 0, polygon: '', footprint: '', "
        "blob: $b, visual_buildings: '', visual_roads: ''})",
        {"id": loc_id, "nm": name, "t": ntype, "b": blob})


def run():
    pid = lieges.player_id(conn)
    conn.execute("MATCH (g:GameState) SET g.current_time = 720")
    today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
    now = int(de.now_abs(conn))

    town = next((r[0] for r in rows(
        "MATCH (l:LocationNode) WHERE l.type = 'Settlement' RETURN l.id ORDER BY l.id")), None)
    village = next((r[0] for r in rows(
        "MATCH (l:LocationNode) WHERE l.type = 'Village' RETURN l.id ORDER BY l.id")), None)
    fort = move_engine._home_fort(pid) if pid else None
    if fort is None:
        fort = next((r[0] for r in rows(
            "MATCH (l:LocationNode) WHERE l.type = 'Fortification' RETURN l.id ORDER BY l.id")), None)
    fort_rooms = [r[0] for r in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..3]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"f": fort})] if fort else []
    keep_room = next((r for r in fort_rooms if move_engine.grounds_of(r) is None), None)
    courtyard_room = next((r for r in fort_rooms if move_engine.grounds_of(r) == fort), None)
    if courtyard_room is None and fort:
        courtyard_room = "loc_probe_courtyard_room"
        _mint_loc(courtyard_room, "Outer Bailey", "Room", json.dumps({"room_role": "courtyard"}))
        if not rows("MATCH (a:LocationNode {id: $a})-[:CONTAINS]->(b:LocationNode {id: $b}) RETURN a.id",
                    {"a": fort, "b": courtyard_room}):
            conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) "
                         "CREATE (a)-[:CONTAINS]->(b)", {"a": fort, "b": courtyard_room})
        move_engine._grounds_cache.pop(courtyard_room, None)

    # Synthetic nodes for kinds that may not exist on a given world copy
    if village is None:
        village = "loc_probe_village"
        _mint_loc(village, "Ashwick", "Village", "")
    rule1_keep = "loc_probe_rule1_keep"
    _mint_loc(rule1_keep, "Old Keep Grounds", "Settlement", "")
    hamlet = earshot._hamlet_id(fort) if fort else "loc_probe_hamlet"
    if fort:
        _mint_loc(hamlet, "Home Hamlet", "Hamlet", json.dumps({"fort_id": fort}))
        move_engine._grounds_cache.pop(hamlet, None)

    check("O0 substrate: lord, town, village, fort, keep room, courtyard room",
          bool(pid and town and village and fort and keep_room and courtyard_room),
          f"{pid} {town} {village} {fort} {keep_room} {courtyard_room}")
    if not (pid and town and village and fort and keep_room and courtyard_room):
        return finish()

    # ---- O1: earshot.scene_of over every node kind + threshold --------------------------------
    o_link = move_engine.castle_link
    try:
        # town, village, rule-1 keep (Settlement regardless of castle_grounds layout)
        check("O1 town -> itself", earshot.scene_of(conn, town) == town)
        check("O1 village -> itself", earshot.scene_of(conn, village) == village)
        check("O1 rule-1 keep (Settlement) -> itself", earshot.scene_of(conn, rule1_keep) == rule1_keep)
        # lone castle (no link)
        move_engine.castle_link = lambda n: None
        check("O1 lone castle -> itself", earshot.scene_of(conn, fort) == fort)
        # estate castle (estate link)
        move_engine.castle_link = lambda n: ({"town_id": fort, "fort_id": fort, "estate": True, "feat": {}}
                                             if n == fort else None)
        check("O1 estate castle -> itself", earshot.scene_of(conn, fort) == fort)
        # drawn castle (non-estate town draws it)
        move_engine.castle_link = lambda n: ({"town_id": town, "fort_id": fort, "feat": {}}
                                             if n in (town, fort) else None)
        check("O1 drawn castle -> its town", earshot.scene_of(conn, fort) == town,
              str(earshot.scene_of(conn, fort)))
        # hamlet -> its estate fort
        check("O1 hamlet -> its estate fort", earshot.scene_of(conn, hamlet) == fort,
              str(earshot.scene_of(conn, hamlet)))
        # courtyard Room and indoor Room -> None
        check("O1 courtyard Room -> None", earshot.scene_of(conn, courtyard_room) is None,
              str(earshot.scene_of(conn, courtyard_room)))
        check("O1 indoor Room -> None", earshot.scene_of(conn, keep_room) is None,
              str(earshot.scene_of(conn, keep_room)))
        # threshold -> None via _street_town
        check("O1 threshold talk -> None",
              npc_scene._street_town(conn, {"room": town, "threshold": True}) is None)
    finally:
        move_engine.castle_link = o_link
        npc_scene._STREET_TOWN.clear()

    # ---- O2: S4.6 (3) placements on a lone castle's grounds ------------------------------------
    grown = [c for c, dob in rows(
        "MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false RETURN c.id, c.dob ORDER BY c.id")
        if dob and today.year - dob.year >= 18][:6]
    check("O2 substrate: six grown written souls", len(grown) == 6, str(len(grown)))
    if len(grown) == 6:
        hand_p, page_p, npc_a, npc_b, meet_a, meet_b = grown
        o_seed = move_engine.seed_street
        o_serves = valet_engine.serves_pairs
        o_pstate = valet_engine.page_state_word
        o_clock, o_ss = npc_scene._clock, npc_scene.street_spots
        move_engine.castle_link = lambda n: None
        move_engine.seed_street = lambda *a, **k: 0
        valet_engine.serves_pairs = lambda _c: {page_p: pid}
        valet_engine.page_state_word = lambda _c, cid, now_min=None: "attending" if cid == page_p else "away"
        T = [4000.0]
        fake_m = {meet_a: (5.0, 5.0), meet_b: (35.0, 5.0)}
        npc_scene._clock = lambda: T[0]
        npc_scene.street_spots = lambda _c, _t, cids, _p, _l: ((40.0, 30.0), {c: fake_m.get(c) for c in cids})
        try:
            earshot.clear()
            npc_scene._MEETS.clear()
            npc_scene._STREET_TOWN.clear()
            main.active_parley_members.clear()
            for c in [pid, hand_p, page_p, npc_a, npc_b, meet_a, meet_b]:
                L[c] = fort
            pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": fort, "x": 40.0, "z": 30.0,
                                            "station": None, "walk_carry_m": 0})
            ie.begin_pose(conn, "hold_hands", [pid, hand_p], now, L)
            ie.begin_pose(conn, "hold_hands", [npc_a, npc_b], now, L)
            npc_scene.meet_first(conn, fort, meet_a, meet_b, L, pid)
            life = world_api.world_settlement_life(fort)
            by = {p["id"]: p for p in (life or {}).get("people") or []}
            check("O2 all six souls drawn on lone castle grounds",
                  all(c in by for c in (hand_p, page_p, npc_a, npc_b, meet_a, meet_b)),
                  f"missing={[c for c in (hand_p, page_p, npc_a, npc_b, meet_a, meet_b) if c not in by]}")
            if all(c in by for c in (hand_p, page_p, npc_a, npc_b, meet_a, meet_b)):
                d_pair = math.hypot(by[npc_a]["x"] - by[npc_b]["x"], by[npc_a]["z"] - by[npc_b]["z"])
                d_hand = math.hypot(by[hand_p]["x"] - 40.0, by[hand_p]["z"] - 30.0)
                d_page = math.hypot(by[page_p]["x"] - 40.0, by[page_p]["z"] - 30.0)
                check("O2 NPC hand-in-hand pair stand together", d_pair <= 1.2, f"d={d_pair:.2f}")
                check("O2 lord's hand partner stands beside him", d_hand <= 3.5, f"d={d_hand:.2f}")
                check("O2 attending page stands in the lord's ring", d_page <= 3.5, f"d={d_page:.2f}")
                fa, fb = by[meet_a].get("face"), by[meet_b].get("face")
                check("O2 meeting pair face each other on lone castle grounds",
                      isinstance(fa, list) and isinstance(fb, list)
                      and math.hypot(fa[0] - by[meet_b]["x"], fa[1] - by[meet_b]["z"]) < 1e-5
                      and math.hypot(fb[0] - by[meet_a]["x"], fb[1] - by[meet_a]["z"]) < 1e-5,
                      f"fa={fa} fb={fb}")
        finally:
            ie.end_pose(conn, pid, now)
            ie.end_pose(conn, npc_a, now)
            move_engine.castle_link = o_link
            move_engine.seed_street = o_seed
            valet_engine.serves_pairs = o_serves
            valet_engine.page_state_word = o_pstate
            npc_scene._clock, npc_scene.street_spots = o_clock, o_ss
            npc_scene._MEETS.clear()
            npc_scene._STREET_TOWN.clear()

    # ---- O3: OI-777 fallback mirror (hidden sneaker + drawing budget) --------------------------
    from db import sneak_state
    pool = [c for (c,) in rows(
        "MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false RETURN c.id ORDER BY c.id LIMIT 30")]
    if len(pool) < 20:
        pool = [c for (c,) in rows(
            "MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
            "RETURN c.id ORDER BY c.id LIMIT 30")]
    check("O3 substrate: at least 20 living NPCs for fallback mirror", len(pool) >= 20, str(len(pool)))
    if len(pool) >= 20:
        o_sm = earshot.spot_map
        o_bd = scw.budget
        sneaker = pool[0]
        try:
            earshot.spot_map = lambda *a, **k: None     # force fallback path
            npc_scene._STREET_MEMO["key"] = None
            sneak_state.set_sneaking(conn, sneaker, now, observers=())
            scw.budget = lambda *a, **k: 5              # tight budget to exercise turn-order cut
            locs_fb = {c: town for c in pool}
            locs_fb[pid] = town
            pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": town, "x": 50.0, "z": 50.0,
                                            "station": None, "walk_carry_m": 0})
            _lfb, sp_fb = npc_scene.street_spots(conn, town, pool, pid, locs_fb)
            placed_fb = [c for c, pt in sp_fb.items() if pt is not None]
            check("O3 fallback mirror: hidden sneaker gets NO spot", sp_fb.get(sneaker) is None,
                  str(sp_fb.get(sneaker)))
            check("O3 fallback mirror: drawing budget cuts souls past cap",
                  0 < len(placed_fb) <= 5, f"placed={len(placed_fb)} of {len(pool)}")
        finally:
            sneak_state.clear_sneaking(conn, sneaker)
            earshot.spot_map = o_sm
            scw.budget = o_bd
            npc_scene._STREET_MEMO["key"] = None

    # ---- O4: OI-777 warm timing on the testbed's largest city (<= 150 ms budget) ---------------
    towns = [r[0] for r in rows(
        "MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id")]
    best_city, best_n = town, -1
    for t in towns:
        try:
            rc = scw.resident_count(conn, t)
        except Exception:
            rc = 0
        if rc > best_n:
            best_city, best_n = t, rc
    earshot.clear()
    L[pid] = best_city
    pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": best_city, "x": 50.0, "z": 50.0,
                                    "station": None, "walk_carry_m": 0})
    life_city = world_api.world_settlement_life(best_city)
    city_cids = [p["id"] for p in (life_city or {}).get("people") or []]
    t0 = time.perf_counter()
    _lc, sp_city = npc_scene.street_spots(conn, best_city, city_cids, pid, L)
    warm_ms = (time.perf_counter() - t0) * 1000.0
    print(f"     (O4 largest city {best_city}: residents={best_n}, drawn={len(city_cids)}, "
          f"street_spots warm={warm_ms:.1f} ms)")
    check("O4 street_spots warm on largest city within 150 ms budget (OI-777 / OI-780)",
          warm_ms <= 150.0 and all(sp_city.get(c) is not None for c in city_cids[:10]),
          f"warm_ms={warm_ms:.1f} ms, drawn={len(city_cids)}")

    # ---- O5: lord_scope(cold=False) never runs cold /life and fails closed ---------------------
    earshot.clear()
    L[pid] = town
    pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": town, "x": 50.0, "z": 50.0,
                                    "station": None, "walk_carry_m": 0})
    life_calls = [0]
    o_life = world_api.world_settlement_life

    def _spy_life(*a, **k):
        life_calls[0] += 1
        return o_life(*a, **k)

    world_api.world_settlement_life = _spy_life
    try:
        with earshot.lord_scope(cold=False) as e_cold:
            check("O5 lord_scope(cold=False) on cold spot map runs NO /life and fails closed",
                  life_calls[0] == 0 and e_cold.mode == "street" and not e_cold.ids,
                  f"life_calls={life_calls[0]} mode={e_cold.mode} ids={e_cold.ids}")
    finally:
        world_api.world_settlement_life = o_life

    # ---- O6: cold _grounds_cache timing + full-world oracle parity on castle grounds -----------
    o6_saved_locs = dict(L)
    o6_saved_mem = set(main.active_parley_members)
    try:
        # Place souls on the fort, its bailey courtyard room, an indoor keep room, and its hamlet
        # while keeping the full world's character_locations intact so foreign rooms are present.
        L[pid] = fort
        if len(grown) >= 4:
            L[grown[0]] = fort
            L[grown[1]] = courtyard_room
            L[grown[2]] = keep_room
            L[grown[3]] = hamlet
            main.active_parley_members.clear()
            main.active_parley_members.update({pid, grown[3]})
        else:
            main.active_parley_members.clear()
        n_locs = len(L)
        n_rooms = len({r for r in L.values() if r})

        move_engine._grounds_cache.clear()
        t0 = time.perf_counter()
        aud_got = main._room_audience()
        t_aud_ms = (time.perf_counter() - t0) * 1000.0
        cached_after_aud = len(move_engine._grounds_cache)

        move_engine._grounds_cache.clear()
        t0 = time.perf_counter()
        scope_got = main.room_scope_ids(conn, pid=pid)
        t_scope_ms = (time.perf_counter() - t0) * 1000.0
        cached_after_scope = len(move_engine._grounds_cache)

        # Compute full-world co_present oracle once
        _lk_o6 = move_engine.castle_link(fort)
        oracle_aud = (
            {c for c in list(L) if earshot.co_present(fort, c, L, link=_lk_o6)}
            | set(main.active_parley_members) | {pid}
        )
        oracle_scope = (
            {pid}
            | {c for c in list(L) if earshot.co_present(fort, c, L, main.active_parley_members, link=_lk_o6)}
        )
        print(f"     (O6 cold _grounds_cache on castle grounds: {n_locs} souls / {n_rooms} distinct rooms; "
              f"_room_audience={t_aud_ms:.1f} ms [{cached_after_aud} cached], "
              f"room_scope_ids={t_scope_ms:.1f} ms [{cached_after_scope} cached])")
        check("O6 cold _room_audience on castle grounds runs under 150 ms",
              t_aud_ms < 150.0, f"{t_aud_ms:.1f} ms")
        check("O6 cold room_scope_ids on castle grounds runs under 150 ms",
              t_scope_ms < 150.0, f"{t_scope_ms:.1f} ms")
        check("O6 _room_audience matches full-world co_present oracle",
              aud_got == oracle_aud,
              f"diff={(aud_got or set()) ^ oracle_aud}")
        check("O6 room_scope_ids matches full-world co_present oracle",
              scope_got == oracle_scope,
              f"diff={(scope_got or set()) ^ oracle_scope}")
    finally:
        L.clear()
        L.update(o6_saved_locs)
        main.active_parley_members.clear()
        main.active_parley_members.update(o6_saved_mem)

    finish()


if __name__ == "__main__":
    run()
