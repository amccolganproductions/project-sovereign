"""Offline probe: the lord's own company is never told she is intruding when
she walks into a building WITH him (2026-11-15).

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe company_intrusion_probe

Covers bug report 20261109-201831-she-has-now-appeared-here-she-is-acting:
  T1  PUBLIC_BUILDING_RE matches civic buildings ('Town Hall', 'Guildhall',
      'Court House', 'Registry', 'Customs House', 'Toll House') as well as
      existing public houses, while leaving private houses and keeps unmatched.
  T2  Inside a Town Hall (even with a clerk sleeping on the premises),
      build_scene_context marks a public building with no intrusion, and
      scene_prompt_block emits no intrusion lines for a companion in the
      lord's tail or for the clerk.
  T3  Inside a private house, a companion in the lord's tail gets the guest
      line and NO intrusion lines (and the deed menu's intrusion flag is
      False), whereas the house's resident and a non-company bystander in the
      room still get the intrusion lines as before.
  T4  A companion who arrived with the lord on this trip (last_trip_company)
      with no active tail also suppresses intrusion in a building here, while
      a trip to a different town does not.
  T5  Player's eye: a companion walking with the lord into HER OWN home keeps
      today's host lines (not the guest line) while still suppressing the
      intrusion lines; another resident at home still gets intrusion.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)

os.environ["SOVEREIGN_NO_LLM"] = "1"

import dialogue_dynamic_ext as ddx  # noqa: E402
import main  # noqa: E402
import move_engine  # noqa: E402
import scene_context  # noqa: E402
import tick_engine  # noqa: E402
from db import deed_menu  # noqa: E402
from db import drama_engine  # noqa: E402
from db import familiarity  # noqa: E402
from db import fight_law  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import lieges  # noqa: E402
from db.generate_on_demand import ensure_layout_geometry, materialize_single_lot  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def q_rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def q_one(conn, query, params=None):
    rows = q_rows(conn, query, params)
    return rows[0] if rows else None


def player_kin_ids(conn, pid):
    kin = {pid}
    for rel in ("MARRIED_TO", "IS_PARENT_OF", "IS_CHILD_OF"):
        for (cid,) in q_rows(
            conn,
            f"MATCH (:Character {{id: $p}})-[:{rel}]-(k:Character) RETURN k.id",
            {"p": pid},
        ):
            kin.add(cid)
    return kin


def player_capital_ids(conn, pid):
    caps = set()
    for (lid,) in q_rows(
        conn,
        "MATCH (:Character {id: $p})-[:HOLDS_TITLE]->(:TitleNode)"
        "-[:CAPITAL_LOCATION]->(cap:LocationNode) RETURN cap.id",
        {"p": pid},
    ):
        caps.add(lid)
        for (sub,) in q_rows(
            conn,
            "MATCH (:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) RETURN s.id",
            {"c": lid},
        ):
            caps.add(sub)
    return caps


def has_intrusion_lines(block):
    return ("INTRUSION:" in block) or (ddx.DYN_SCENE_INTRUSION_TONE in block)


def has_host_line(block, npc_name):
    return any(
        ddx.fill(tpl, npc=npc_name) in block
        for tpl in (ddx.DYN_SCENE_YOU_HALL, ddx.DYN_SCENE_YOU_BEDCHAMBER, ddx.DYN_SCENE_YOU_ROOF)
    )


def run():
    # ---------------- T1: PUBLIC_BUILDING_RE ----------------
    for civic in (
        "Town Hall",
        "Town Hall [1]",
        "Guildhall",
        "Court House",
        "Registry",
        "Customs House",
        "Toll House",
        "Bridge Toll House",
        "Inn",
        "Tavern",
    ):
        check(
            f"T1 PUBLIC_BUILDING_RE matches {civic!r}",
            bool(scene_context.PUBLIC_BUILDING_RE.search(civic)),
        )
    for priv in ("Small House", "Cottage", "Manor House", "Frostholm Keep"):
        check(
            f"T1 PUBLIC_BUILDING_RE does not match {priv!r}",
            not scene_context.PUBLIC_BUILDING_RE.search(priv),
        )

    conn = main.conn
    main.ai_client = None
    tick_engine._save_journeys([])

    pid = lieges.player_id(conn)
    check("substrate: living player", bool(pid))
    if not pid:
        return finish()

    g_row = q_one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time, coalesce(g.last_trip, '')")
    today = g_row[0] if g_row else None
    orig_time = int(g_row[1] or 720) if g_row else 720
    orig_last_trip = g_row[2] if g_row else ""
    orig_locs = dict(main.character_locations)

    kin_ids = player_kin_ids(conn, pid)
    cap_ids = player_capital_ids(conn, pid)

    # Pick four grown, living, non-placeholder, non-kin NPCs so any roof they
    # sleep under is never treated as the player's own family home.
    grown_non_kin = []
    for cid, dob in q_rows(
        conn,
        "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
        "AND coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false "
        "RETURN c.id, c.dob ORDER BY c.id",
    ):
        if cid in kin_ids:
            continue
        if dob and today and (today.year - dob.year) < 18:
            continue
        grown_non_kin.append(cid)
        if len(grown_non_kin) >= 6:
            break

    check("substrate: at least four grown non-kin souls", len(grown_non_kin) >= 4, str(len(grown_non_kin)))
    if len(grown_non_kin) < 4:
        return finish()

    comp_id, clerk_id, resident_id, bystander_id = grown_non_kin[:4]
    host_comp_id = grown_non_kin[4] if len(grown_non_kin) >= 5 else bystander_id

    # fetch_characters returns (player, present_npcs), not a list (fixed by the
    # orchestrator 2026-11-15: the builder guessed its shape).
    _fc_player, _fc_npcs = main.fetch_characters(
        conn,
        scene_ids={pid, comp_id, clerk_id, resident_id, bystander_id, host_comp_id},
    )
    sheets = {c["id"]: c for c in ([_fc_player] if _fc_player else []) + list(_fc_npcs or [])
              if isinstance(c, dict) and c.get("id")}
    player = sheets.get(pid)
    comp_sheet = sheets.get(comp_id)
    clerk_sheet = sheets.get(clerk_id)
    resident_sheet = sheets.get(resident_id)
    bystander_sheet = sheets.get(bystander_id)
    host_comp_sheet = sheets.get(host_comp_id)
    check(
        "substrate: character sheets loaded",
        all([player, comp_sheet, clerk_sheet, resident_sheet, bystander_sheet, host_comp_sheet]),
    )
    if not all([player, comp_sheet, clerk_sheet, resident_sheet, bystander_sheet, host_comp_sheet]):
        return finish()

    # Pick a Settlement (preferring one that is not a direct capital structure).
    town = None
    other_town = None
    for (sid,) in q_rows(
        conn,
        "MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id",
    ):
        if town is None and sid not in cap_ids:
            town = sid
        elif other_town is None and sid != town:
            other_town = sid
    if town is None:
        r_any = q_one(
            conn,
            "MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id LIMIT 1",
        )
        town = r_any[0] if r_any else None
    check("substrate: a Settlement for the visit", bool(town))
    if not town:
        return finish()

    ensure_layout_geometry(conn, town)

    def _town_structures_with_rooms():
        out = []
        for sid, sname in q_rows(
            conn,
            "MATCH (:LocationNode {id: $t})-[:CONTAINS]->(s:LocationNode) "
            "WHERE s.type = 'Structure' RETURN s.id, coalesce(s.name, '') ORDER BY s.id",
            {"t": town},
        ):
            if sid in cap_ids:
                continue
            rm = move_engine.entrance_room_of(sid)
            if rm:
                out.append((sid, sname, rm))
        return out

    structs = _town_structures_with_rooms()
    for idx in range(24):
        if len(structs) >= 2:
            break
        try:
            materialize_single_lot(conn, town, idx)
        except (ValueError, LookupError):
            break
        except Exception:
            continue
        structs = _town_structures_with_rooms()

    check("substrate: two buildings with entrance rooms in the town", len(structs) >= 2, str(len(structs)))
    if len(structs) < 2:
        return finish()

    # Prefer an existing Town Hall if present; otherwise stage the first structure as 'Town Hall'
    # and the second as a private 'Small House' (restoring names and edges in finally).
    hall_entry = next((x for x in structs if "town hall" in x[1].lower()), None) or structs[0]
    house_entry = next(
        (x for x in structs if x[0] != hall_entry[0] and not scene_context.PUBLIC_BUILDING_RE.search(x[1])),
        None,
    ) or next(x for x in structs if x[0] != hall_entry[0])

    hall_sid, orig_hall_name, hall_room = hall_entry
    house_sid, orig_house_name, house_room = house_entry

    added_sleeps = []
    removed_sleeps = []
    added_met = []

    try:
        conn.execute("MATCH (g:GameState) SET g.current_time = 720, g.last_trip = ''")
        conn.execute("MATCH (s:LocationNode {id: $id}) SET s.name = 'Town Hall'", {"id": hall_sid})
        if scene_context.PUBLIC_BUILDING_RE.search(orig_house_name or "") or not (orig_house_name or "").strip():
            conn.execute("MATCH (s:LocationNode {id: $id}) SET s.name = 'Small House'", {"id": house_sid})

        # Ensure clerk sleeps in the Town Hall so residents is non-empty (the exact bug trigger).
        if not q_one(
            conn,
            "MATCH (:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode {id: $r}) "
            "RETURN r.id ORDER BY r.id LIMIT 1",
            {"c": clerk_id, "r": hall_room},
        ):
            conn.execute(
                "MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) CREATE (c)-[:SLEEPS_AT]->(r)",
                {"c": clerk_id, "r": hall_room},
            )
            added_sleeps.append((clerk_id, hall_room))

        # Ensure house_sid has only non-kin resident_id sleeping in it (never player or player's kin).
        for scid, srid in q_rows(
            conn,
            "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode)<-[:CONTAINS]-(:LocationNode {id: $s}) "
            "RETURN c.id, r.id ORDER BY c.id, r.id",
            {"s": house_sid},
        ):
            if scid in kin_ids or scid in (comp_id, bystander_id, host_comp_id):
                conn.execute(
                    "MATCH (:Character {id: $c})-[e:SLEEPS_AT]->(:LocationNode {id: $r}) DELETE e",
                    {"c": scid, "r": srid},
                )
                removed_sleeps.append((scid, srid))

        if not q_one(
            conn,
            "MATCH (:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode)"
            "<-[:CONTAINS]-(:LocationNode {id: $s}) RETURN r.id ORDER BY r.id LIMIT 1",
            {"c": resident_id, "s": house_sid},
        ):
            conn.execute(
                "MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) CREATE (c)-[:SLEEPS_AT]->(r)",
                {"c": resident_id, "r": house_room},
            )
            added_sleeps.append((resident_id, house_room))

        scene_context._OWNS_MEMO.clear()
        now_min = int(drama_engine.now_abs(conn))

        # ---------------- T2: Companion in lord's tail inside a Town Hall ----------------
        ie._notes.pop(comp_id, None)
        main.character_locations[pid] = hall_room
        main.character_locations[comp_id] = hall_room
        main.character_locations[clerk_id] = hall_room
        ie._begin_follow(
            conn,
            None,
            comp_id,
            comp_sheet["name"],
            {"cid": pid, "name": player["name"], "is_player": True},
            main.character_locations,
            None,
            pid,
            None,
            now_min,
            reason="probe: town hall",
        )
        check("T2 companion is in player_tails()", comp_id in ie.player_tails())
        scene_context.note_arrival(hall_room, 720)
        sc_hall = scene_context.build_scene_context(conn, player, main.character_locations)
        check(
            "T2 Town Hall with resident clerk is a public building, not a private home",
            sc_hall["is_public_building"] and not sc_hall["is_private_home"] and sc_hall["intrusion"] is None,
            f"public={sc_hall['is_public_building']} private={sc_hall['is_private_home']} intrusion={sc_hall['intrusion']}",
        )
        blk_comp_hall = scene_context.scene_prompt_block(sc_hall, player, comp_sheet)
        check(
            "T2 Town Hall companion prompt has public line and NO intrusion lines",
            ddx.DYN_SCENE_PUBLIC in blk_comp_hall and not has_intrusion_lines(blk_comp_hall),
            blk_comp_hall,
        )
        blk_clerk_hall = scene_context.scene_prompt_block(sc_hall, player, clerk_sheet)
        check(
            "T2 Town Hall clerk prompt has NO intrusion lines",
            not has_intrusion_lines(blk_clerk_hall),
            blk_clerk_hall,
        )

        # ---------------- T3: Private house: companion in tail vs resident & bystander ----------------
        main.character_locations[pid] = house_room
        main.character_locations[comp_id] = house_room
        main.character_locations[resident_id] = house_room
        main.character_locations[bystander_id] = house_room
        scene_context.note_arrival(house_room, 720)
        sc_house = scene_context.build_scene_context(conn, player, main.character_locations)
        check(
            "T3 private house sets scene['intrusion'] for non-resident player",
            sc_house["is_private_home"]
            and not sc_house["player_is_resident"]
            and sc_house["intrusion"] in ("home", "bedroom"),
            f"sc={sc_house['intrusion']} res={sc_house['player_is_resident']}",
        )
        check(
            "T3 intrusion_for is None for companion in player_tails()",
            scene_context.intrusion_for(sc_house, comp_sheet) is None,
        )
        blk_comp_house = scene_context.scene_prompt_block(sc_house, player, comp_sheet)
        check(
            "T3 companion in private house gets guest line and NO intrusion lines",
            ddx.fill(ddx.DYN_SCENE_YOU_GUEST, npc=comp_sheet["name"]) in blk_comp_house
            and not has_intrusion_lines(blk_comp_house),
            blk_comp_house,
        )
        check(
            "T3 intrusion_for keeps intrusion for resident of private house",
            scene_context.intrusion_for(sc_house, resident_sheet) == sc_house["intrusion"],
        )
        blk_res_house = scene_context.scene_prompt_block(sc_house, player, resident_sheet)
        check(
            "T3 resident of private house gets host line AND intrusion lines as before",
            has_host_line(blk_res_house, resident_sheet["name"]) and has_intrusion_lines(blk_res_house),
            blk_res_house,
        )
        check(
            "T3 intrusion_for keeps intrusion for unattached bystander in room",
            scene_context.intrusion_for(sc_house, bystander_sheet) == sc_house["intrusion"],
        )
        blk_bys_house = scene_context.scene_prompt_block(sc_house, player, bystander_sheet)
        check(
            "T3 bystander who merely happens to be in the room is not company (gets intrusion lines)",
            has_intrusion_lines(blk_bys_house),
            blk_bys_house,
        )

        # Deed menu's intrusion flag (main.py passes bool(scene_context.intrusion_for(scene, npc))).
        check(
            "T3 deed menu arm_ctx intrusion flag is False for companion and True for resident/bystander",
            bool(scene_context.intrusion_for(sc_house, comp_sheet)) is False
            and bool(scene_context.intrusion_for(sc_house, resident_sheet)) is True
            and bool(scene_context.intrusion_for(sc_house, bystander_sheet)) is True,
        )
        for who_id in (comp_id, resident_id):
            if not familiarity.has_met(conn, who_id, pid):
                conn.execute(
                    "MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:HAS_MET]->(b)",
                    {"a": who_id, "b": pid},
                )
                added_met.append((who_id, pid))

        arm_room = house_room
        if deed_menu._arm_room_barred(conn, arm_room):
            for (cand_rm,) in q_rows(
                conn,
                "MATCH (:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
                "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id",
                {"s": hall_sid},
            ):
                if not deed_menu._arm_room_barred(conn, cand_rm):
                    arm_room = cand_rm
                    break
        if not deed_menu._arm_room_barred(conn, arm_room) and not fight_law.arm_wrestle_barred(
            conn, comp_id, pid, now_min, check_cooldown=True
        ):
            main.character_locations[pid] = arm_room
            main.character_locations[comp_id] = arm_room
            menu_comp = deed_menu.build_deed_menu(
                conn,
                comp_sheet,
                [player, comp_sheet],
                locations=main.character_locations,
                now_min=now_min,
                room_id=arm_room,
                arm_ctx={
                    "formal": False,
                    "intrusion": bool(scene_context.intrusion_for(sc_house, comp_sheet)),
                    "mood": "calm",
                    "busy": False,
                    "player_offer": None,
                },
            )
            menu_res_flag = deed_menu.build_deed_menu(
                conn,
                comp_sheet,
                [player, comp_sheet],
                locations=main.character_locations,
                now_min=now_min,
                room_id=arm_room,
                arm_ctx={
                    "formal": False,
                    "intrusion": bool(scene_context.intrusion_for(sc_house, resident_sheet)),
                    "mood": "calm",
                    "busy": False,
                    "player_offer": None,
                },
            )
            check(
                "T3 deed menu intrusion flag suppressed for companion, kept for resident",
                pid in menu_comp["arm_wrestle_targets"] and menu_res_flag["arm_wrestle_targets"] == [],
                f"comp={menu_comp['arm_wrestle_targets']} res_flag={menu_res_flag['arm_wrestle_targets']}",
            )
            main.character_locations[pid] = house_room
            main.character_locations[comp_id] = house_room

        # ---------------- T4: Trip company (last_trip_company) without active tail ----------------
        ie._end_follow(conn, comp_id, now_min, note="probe: tail ended")
        check("T4 companion follow tail ended", comp_id not in ie.player_tails())
        conn.execute(
            "MATCH (g:GameState) SET g.last_trip = $t",
            {
                "t": json.dumps(
                    {
                        "trip_id": "probe_trip_here",
                        "from": hall_sid,
                        "to": town,
                        "mode": "horse",
                        "companions": [comp_id],
                        "knights": [],
                        "guards": [],
                    }
                )
            },
        )
        scene_context.note_arrival(house_room, 720)
        sc_trip = scene_context.build_scene_context(conn, player, main.character_locations)
        blk_trip_comp = scene_context.scene_prompt_block(sc_trip, player, comp_sheet)
        blk_trip_res = scene_context.scene_prompt_block(sc_trip, player, resident_sheet)
        check(
            "T4 last_trip_company companion at this settlement gets guest line and NO intrusion lines",
            scene_context.intrusion_for(sc_trip, comp_sheet) is None
            and ddx.fill(ddx.DYN_SCENE_YOU_GUEST, npc=comp_sheet["name"]) in blk_trip_comp
            and not has_intrusion_lines(blk_trip_comp),
            blk_trip_comp,
        )
        check(
            "T4 resident still gets intrusion lines while trip companion is present",
            has_intrusion_lines(blk_trip_res),
            blk_trip_res,
        )

        if other_town:
            conn.execute(
                "MATCH (g:GameState) SET g.last_trip = $t",
                {
                    "t": json.dumps(
                        {
                            "trip_id": "probe_trip_elsewhere",
                            "from": hall_sid,
                            "to": other_town,
                            "mode": "horse",
                            "companions": [comp_id],
                            "knights": [],
                            "guards": [],
                        }
                    )
                },
            )
            sc_other = scene_context.build_scene_context(conn, player, main.character_locations)
            check(
                "T4 trip that ended at another settlement does not make soul company here",
                scene_context.intrusion_for(sc_other, comp_sheet) == sc_other["intrusion"],
            )

        conn.execute("MATCH (g:GameState) SET g.last_trip = ''")

        # ---------------- T5: Companion walking into HER OWN home keeps host lines ----------------
        conn.execute(
            "MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) CREATE (c)-[:SLEEPS_AT]->(r)",
            {"c": host_comp_id, "r": house_room},
        )
        added_sleeps.append((host_comp_id, house_room))
        scene_context._OWNS_MEMO.clear()

        main.character_locations[host_comp_id] = house_room
        ie._notes.pop(host_comp_id, None)
        ie._begin_follow(
            conn,
            None,
            host_comp_id,
            host_comp_sheet["name"],
            {"cid": pid, "name": player["name"], "is_player": True},
            main.character_locations,
            None,
            pid,
            None,
            now_min,
            reason="probe: own home",
        )
        scene_context.note_arrival(house_room, 720)
        sc_own = scene_context.build_scene_context(conn, player, main.character_locations)
        blk_own_comp = scene_context.scene_prompt_block(sc_own, player, host_comp_sheet)
        blk_own_res = scene_context.scene_prompt_block(sc_own, player, resident_sheet)
        check(
            "T5 companion in her own home keeps host lines (not guest) and has NO intrusion lines",
            has_host_line(blk_own_comp, host_comp_sheet["name"])
            and ddx.fill(ddx.DYN_SCENE_YOU_GUEST, npc=host_comp_sheet["name"]) not in blk_own_comp
            and not has_intrusion_lines(blk_own_comp),
            blk_own_comp,
        )
        check(
            "T5 other resident of that home still gets intrusion lines",
            has_intrusion_lines(blk_own_res),
            blk_own_res,
        )
    finally:
        ie._notes.pop(comp_id, None)
        ie._notes.pop(host_comp_id, None)
        for cid_s, rid_s in added_sleeps:
            conn.execute(
                "MATCH (:Character {id: $c})-[e:SLEEPS_AT]->(:LocationNode {id: $r}) DELETE e",
                {"c": cid_s, "r": rid_s},
            )
        for cid_s, rid_s in removed_sleeps:
            conn.execute(
                "MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) CREATE (c)-[:SLEEPS_AT]->(r)",
                {"c": cid_s, "r": rid_s},
            )
        for a_id, b_id in added_met:
            conn.execute(
                "MATCH (:Character {id: $a})-[e:HAS_MET]->(:Character {id: $b}) DELETE e",
                {"a": a_id, "b": b_id},
            )
        conn.execute("MATCH (s:LocationNode {id: $id}) SET s.name = $nm", {"id": hall_sid, "nm": orig_hall_name or ""})
        conn.execute("MATCH (s:LocationNode {id: $id}) SET s.name = $nm", {"id": house_sid, "nm": orig_house_name or ""})
        conn.execute(
            "MATCH (g:GameState) SET g.current_time = $tm, g.last_trip = $lt",
            {"tm": orig_time, "lt": orig_last_trip or ""},
        )
        scene_context._OWNS_MEMO.clear()
        main.character_locations.clear()
        main.character_locations.update(orig_locs)

    return finish()


def finish():
    print(f"\n  {len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    run()
