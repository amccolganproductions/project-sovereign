"""
knights_patrol_probe.py — offline probe for Knights II phase K4 (patrols ride the county).

Covers:
  1. Assigning patrol starts a `kind="knight_patrol"` journey from the knight's
     keep, looping over the county's settlements/villages (~10 days out, 4 days
     home, then out again), with his lance and squire riding with him.
  2. While out on patrol: he is not in the hall (`LOCATED_IN` severed), not
     seated at council (`council_session.attendees`), reads `duty="patrol"` and
     `out=True` on `knights.roster`, and his bed (`SLEEPS_AT`) is untouched
     both while away and upon arrival (`on_patrol_arrival`, no `noble_visits`).
  3. The `with_lord` fix: `knights._with_lord_cids` and `captain._with_lord_cids`
     count ONLY the player's own journey, so a patrolling knight is never read
     as `with_lord` and stays in `patrol_cids`.
  4. Bandits: `knight_patrol` journeys STAND against bandits (never pay),
     resolve by lance (`travel_events.strength_of`), call
     `knights.on_patrol_fight_survived` on survival, and when beaten lose lance
     men (`knights.set_lance_men`) and turn home early. Escorted merchant trains
     likewise stand and fight by lance.
  5. Recall, muster, and wall_holder: `finance_military.assign(..., "hall")` on
     a knight who is out gives him a `"recalled"` state and brings him home over
     days (never teleporting); while out or riding home he is excluded from
     `war_engine.muster_ids_of` and `captain.wall_holder`, and becomes `"hall"`
     (and eligible for muster/walls) once he arrives home.
  6. Meeting a patrol: `noble_travel.check_crossing` includes `knight_patrol`
     journeys, and `travel_events._crossing` / `describe` / `resolve` names the
     knight (as known to the player) and offers `"exchange_news"` (county road
     banditry and bandit fight news) and `"press_on"`.
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import captain  # noqa: E402
from db import council_session  # noqa: E402
from db import dungeon  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import finance_military as fmil  # noqa: E402
from db import journey_runtime  # noqa: E402
from db import knights  # noqa: E402
from db import name_knowledge  # noqa: E402
from db import noble_travel  # noqa: E402
from db import placeholder_generator as pg  # noqa: E402
from db import skills  # noqa: E402
from db import travel_events  # noqa: E402
from db import war_engine as we  # noqa: E402
from db import world_paths  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f" -- {detail}" if detail else ""))


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _mint_test_knight(conn, cid, name, home_id, loc_id=None, martial=12):
    knights._ensure_home_col(conn)
    pg.insert_placeholder_char(
        conn, cid, name, datetime.date(1040, 5, 10), "Male",
        is_noble=True,
        roles=["Resident", "Household", "Household Knight"],
        dynasty="of Patrolkeep",
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
        "CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": cid, "l": loc_id or home_id},
    )
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.home_id = $h, c.martial = $m",
        {"c": cid, "h": home_id, "m": int(martial)},
    )
    knights.assign_bed_for(conn, cid, home_id)
    return cid


def _mint_test_squire(conn, scid, name, knight_cid, home_id):
    from db.household_generator import _ensure_serves_column
    _ensure_serves_column(conn)
    pg.insert_placeholder_char(
        conn, scid, name, datetime.date(1050, 3, 15), "Male",
        is_noble=True,
        roles=["Resident", "Household", "Squire"],
        dynasty="of Patrolkeep",
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
        "CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": scid, "l": home_id},
    )
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.serves_cid = $k",
        {"c": scid, "k": knight_cid},
    )
    return scid


def _delete_char(conn, cid):
    conn.execute("MATCH (c:Character {id: $c}) DETACH DELETE c", {"c": cid})


def _bed_of(conn, cid):
    row = _one(
        conn,
        "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id",
        {"c": cid},
    )
    return row[0] if row else None


def _loc_of(conn, cid):
    row = _one(
        conn,
        "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id",
        {"c": cid},
    )
    return row[0] if row else None


def _open_world_copy():
    import shutil
    import tempfile
    src = (
        os.environ.get("SOVEREIGN_PROBE_SRC_DB")
        or os.environ.get("SOVEREIGN_PROBE_WORLD")
        or world_paths.db_file()
    )
    work_root = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="knights_patrol_probe_"
    )
    os.makedirs(work_root, exist_ok=True)
    dst_dir = os.path.join(work_root, "world_copy")
    if os.path.exists(dst_dir):
        shutil.rmtree(dst_dir)
    os.makedirs(dst_dir, exist_ok=True)
    if os.path.isdir(src):
        shutil.copytree(src, dst_dir, dirs_exist_ok=True)
        db_path = os.path.join(dst_dir, "world.kuzu")
    else:
        db_path = os.path.join(dst_dir, "world.kuzu")
        shutil.copy2(src, db_path)
        if os.path.exists(src + ".wal"):
            shutil.copy2(src + ".wal", db_path + ".wal")
    return db_path


def main():
    db_path = _open_world_copy()
    print(f"knights_patrol_probe against {db_path}")
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    fe.ensure_schema(conn)
    dungeon.ensure_schema(conn)
    we.ensure_schema(conn)

    pid = knights.player_id(conn)
    top_tid = knights.top_title_of(conn, pid)
    fort_id = knights.seat_fort_of(conn, top_tid, holder_cid=pid)
    keep_id = knights.keep_of_fort(conn, fort_id) or fort_id
    knights.backfill_fort_knight_homes(conn, fort_id)

    st0 = fe._load_state(conn)
    knights.migrate_player(conn, st0, top_tid)
    knights.sync(conn, st0, top_tid)
    fe._save_state(conn, st0)

    # Clear any pre-existing journeys on the testbed
    knights._save_journeys_any(conn, [])

    k_pat = "ch_k4_patrol_1"
    s_pat = "ch_k4_squire_1"
    k_hall = "ch_k4_hall_1"
    for cid_clean in (k_pat, s_pat, k_hall):
        _delete_char(conn, cid_clean)

    _mint_test_knight(conn, k_pat, "Sir Gawain of the Road", keep_id, martial=13)
    _mint_test_squire(conn, s_pat, "Wat the Squire", k_pat, keep_id)
    _mint_test_knight(conn, k_hall, "Sir Bedivere of the Hall", keep_id, martial=10)
    knights.set_lance_men(conn, k_pat, 4, why="probe_init")
    knights.sync_player_titles(conn)

    bed_before = _bed_of(conn, k_pat)
    loc_before = _loc_of(conn, k_pat)

    # =========================================================================
    # 1. Assigning patrol starts a knight_patrol journey from his keep
    # =========================================================================
    print("\n[1] Assigning patrol starts a kind='knight_patrol' journey")
    res_assign = fmil.assign(conn, pid, top_tid, 1, 0, patrol_cids=[k_pat], escort_cids=[])
    p_map = knights.patrol_out_map(conn)
    pj = p_map.get(k_pat)

    check(
        "assign(patrol) succeeds and starts a kind='knight_patrol' journey from his keep",
        res_assign.get("ok") is True
        and pj is not None
        and pj.get("kind") == "knight_patrol"
        and pj.get("from") == fort_id
        and pj.get("to") == fort_id
        and pj.get("home_keep") == keep_id
        and len(pj.get("itinerary") or []) == knights.PATROL_OUT_DAYS
        and len(pj.get("waypoints") or []) >= 1,
        f"res={res_assign} pj={pj.get('kind') if pj else None} legs={len((pj or {}).get('itinerary') or [])}",
    )

    party_members = journey_runtime.party_cids(pj) if pj else []
    check(
        "knight's lance and bound squire ride with him on the patrol journey",
        k_pat in party_members
        and s_pat in party_members
        and int((pj.get("party") or {}).get("lance_men") or 0) == 4,
        f"party={pj.get('party') if pj else None}",
    )

    # =========================================================================
    # 2. Away means away: not in hall, not at council, duty patrol/out, bed untouched
    # =========================================================================
    print("\n[2] Away means away (not in hall, not at council, duty patrol/out, SLEEPS_AT unchanged)")
    loc_while_out = _loc_of(conn, k_pat)
    squire_loc_while_out = _loc_of(conn, s_pat)
    bed_while_out = _bed_of(conn, k_pat)

    ros_out = {k["cid"]: k for k in knights.roster(conn, top_tid)}
    k_pat_entry = ros_out.get(k_pat) or {}

    # Even if given council_of=pid, council_session.attendees must exclude him while out
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p", {"c": k_pat, "p": pid})
    _seated_out, _ = council_session.attendees(conn, fort_id, pid)
    att_ids = {a["cid"] for a in _seated_out}
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": k_pat})

    check(
        "while out: LOCATED_IN is severed, not seated at council, roster reads duty='patrol' and out=True",
        loc_before == keep_id
        and loc_while_out is None
        and squire_loc_while_out is None
        and k_pat not in att_ids
        and k_pat_entry.get("duty") == "patrol"
        and k_pat_entry.get("out") is True
        and ros_out.get(k_hall, {}).get("out") is False,
        f"loc_out={loc_while_out} in_council={k_pat in att_ids} entry={k_pat_entry}",
    )

    check(
        "while out: bed (SLEEPS_AT) is untouched",
        bed_before is not None and bed_while_out == bed_before,
        f"bed_before={bed_before} bed_while_out={bed_while_out}",
    )

    # =========================================================================
    # 3. The with_lord bug: patrolling knight is NOT counted as with_lord
    # =========================================================================
    print("\n[3] with_lord counts ONLY the player's own journey; patrolling knight stays in patrol_cids")
    wl_knights = knights._with_lord_cids(conn)
    wl_captain = captain._with_lord_cids(conn)

    # Re-running assign/sync must NOT purge k_pat from patrol_cids
    res_reassign = fmil.assign(conn, pid, top_tid, 1, 0, patrol_cids=[k_pat], escort_cids=[])
    st_check = fe._load_state(conn)
    patrol_cids_now = list((st_check.get("military", {}).get(top_tid, {})).get("patrol_cids") or [])

    check(
        "patrolling knight is NOT in knights._with_lord_cids or captain._with_lord_cids and stays in patrol_cids",
        k_pat not in wl_knights
        and k_pat not in wl_captain
        and k_pat in patrol_cids_now
        and res_reassign.get("patrol_cids") == [k_pat],
        f"wl_kn={wl_knights} wl_cap={wl_captain} patrol_cids={patrol_cids_now}",
    )

    # =========================================================================
    # 4. Meeting one on the road: check_crossing & travel_events._crossing
    # =========================================================================
    print("\n[4] Player journey crossing a knight_patrol yields a crossing card naming him")
    knights.advance_patrols(conn, minutes=240)
    js_all = knights._load_journeys_any(conn)
    pj_live = next(x for x in js_all if x.get("kind") == "knight_patrol" and x.get("char_id") == k_pat)
    from position_model import road_point_at
    px, py = road_point_at(pj_live["path"], journey_runtime.party_frac(pj_live))

    player_journey = {
        "v": 2,
        "is_player": True,
        "auto": False,
        "state": "riding",
        "char_id": pid,
        "char_name": "The Lord",
        "from": fort_id,
        "to": fort_id,
        "path": [[px, py], [px + 10.0, py + 10.0]],
        "minutes_done": 120,
        "minutes_total": 480,
        "leg_index": 0,
        "itinerary": [{"leg": 1, "m0": 0, "m1": 480, "f0": 0.0, "f1": 1.0, "stop": {"type": "arrive"}}],
        "party": {"leader": pid, "companions": [], "knights": [], "guards": []},
        "pending_event": None,
        "resolved": [],
    }
    js_with_player = js_all + [player_journey]
    cross_events = []
    name_knowledge.ensure_knows_name(conn, pid, k_pat, "saw", 0)
    noble_travel.check_crossing(js_with_player, cross_events, conn=conn)
    pe = player_journey.get("pending_event")
    card = travel_events.describe(conn, player_journey, pe) if pe else {}
    choice_ids = [c.get("id") for c in (card.get("choices") or [])]

    check(
        "check_crossing fires on knight_patrol and crossing card names the knight with exchange_news / press_on",
        pe is not None
        and pe.get("etype") == "crossing"
        and (pe.get("data") or {}).get("kind") == "knight_patrol"
        and "Sir Gawain of the Road" in (card.get("title") or "")
        and choice_ids == ["exchange_news", "press_on"],
        f"pe={pe} card={card}",
    )

    news_res = travel_events.resolve(conn, player_journey, pe, "exchange_news") if pe else {}
    check(
        "resolving crossing with 'exchange_news' gives road and banditry news from the patrol",
        "Sir Gawain of the Road" in (news_res.get("narration") or "")
        and ("roads" in (news_res.get("narration") or "").lower() or "outlaws" in (news_res.get("narration") or "").lower()),
        f"news_res={news_res}",
    )

    # Remove synthetic player journey
    knights._save_journeys_any(conn, [x for x in js_with_player if not x.get("is_player")])

    # =========================================================================
    # 5. Bandits: patrol stands and fights by lance; win calls on_patrol_fight_survived;
    #    beaten patrol loses lance men and comes home early; escorted train stands
    # =========================================================================
    print("\n[5] Bandits: patrol stands & fights by lance, growth hook on win, lance loss & early return on defeat")
    js_cur = knights._load_journeys_any(conn)
    pj_cur = next(x for x in js_cur if x.get("kind") == "knight_patrol" and x.get("char_id") == k_pat)

    bandit_ev_win = {"etype": "bandits", "key": "patrol_bandit_win_test", "leg": 1, "minute": 300, "outcome": "win"}
    pol = travel_events.auto_policy(bandit_ev_win, pj_cur)
    s_patrol = travel_events.strength_of(conn, pj_cur)
    exp_lance_str = knights.lance_strength(conn, k_pat)

    # Pick a fight_key that triggers the 1-in-8 growth roll on k_pat
    win_key = None
    for i in range(200):
        cand_key = f"patrol_win_key_{i}"
        if knights._h01(f"knight_patrol|{k_pat}|{cand_key}") < knights.PATROL_FIGHT_GROWTH_P:
            win_key = cand_key
            break
    m_before = skills.skill_of(conn, k_pat, "martial")
    ev_win = {"etype": "bandits", "key": win_key, "leg": 1, "minute": 300, "outcome": "win"}
    res_win = travel_events.resolve(conn, pj_cur, ev_win, pol)
    m_after = skills.skill_of(conn, k_pat, "martial")

    check(
        "knight_patrol auto_policy is 'stand', strength_of uses lance_strength, and winning calls on_patrol_fight_survived",
        pol == "stand"
        and abs(s_patrol - (exp_lance_str + 2)) < 1e-6
        and m_after == m_before + 1
        and len(pj_cur.get("bandit_fights") or []) >= 1,
        f"pol={pol} s={s_patrol} exp_lance={exp_lance_str} m_before={m_before} m_after={m_after} res={res_win}",
    )

    # Now test a beaten patrol: loses lance men and turns home early
    men_before_loss = knights.lance_men(conn, k_pat)
    total_before_loss = int(pj_cur.get("minutes_total") or 0)
    ev_lose = {"etype": "bandits", "key": "patrol_bandit_lose_test", "leg": 2, "minute": 360, "outcome": "lose"}
    res_lose = travel_events.resolve(conn, pj_cur, ev_lose, travel_events.auto_policy(ev_lose, pj_cur))
    men_after_loss = knights.lance_men(conn, k_pat)
    total_after_loss = int(pj_cur.get("minutes_total") or 0)

    check(
        "beaten patrol loses lance men (set_lance_men) and turns home early",
        men_after_loss < men_before_loss
        and pj_cur.get("returning_early") is True
        and total_after_loss < total_before_loss,
        f"men: {men_before_loss}->{men_after_loss}, total_min: {total_before_loss}->{total_after_loss}, res={res_lose}",
    )

    # Escorted merchant train also stands against bandits
    esc_train = {
        "v": 2,
        "kind": "merchant_run",
        "trip_id": "mrun_escort_test",
        "char_id": k_hall,
        "cargo": {"escort": 1, "escort_cids": [k_hall], "good": "grain_sack", "lots": 2, "units": 20.0, "value_d": 200},
        "party": {"leader": k_hall, "knights": [k_hall], "guards": [], "companions": []},
        "itinerary": [{"leg": 1, "m0": 0, "m1": 480, "f0": 0.0, "f1": 1.0}],
        "leg_index": 0,
        "resolved": [],
    }
    esc_pol = travel_events.auto_policy({"etype": "bandits", "key": "m_bandit_1"}, esc_train)
    check(
        "escorted merchant train auto_policy is 'stand' and strength_of weighs escort lance",
        esc_pol == "stand" and travel_events.strength_of(conn, esc_train) > 2.0,
        f"esc_pol={esc_pol} strength={travel_events.strength_of(conn, esc_train)}",
    )

    # =========================================================================
    # 6. Arrival & 4-day home rest cycle (without recall)
    # =========================================================================
    print("\n[6] Normal arrival returns him to keep (bed untouched, no noble_visits) for 4 days rest, then out again")
    # Step until the beaten patrol arrives home
    for _ in range(5):
        arr = knights.advance_patrols(conn, minutes=1440)
        if arr:
            break
    loc_home = _loc_of(conn, k_pat)
    bed_home = _bed_of(conn, k_pat)
    ros_between = {k["cid"]: k for k in knights.roster(conn, top_tid)}
    vrow = _one(conn, "MATCH (g:GameState) RETURN g.noble_visits")
    visits_now = json.loads(vrow[0]) if vrow and vrow[0] else []
    patrol_visits = [v for v in visits_now if v.get("leader") == k_pat]

    check(
        "on arrival: LOCATED_IN restored to keep, SLEEPS_AT unchanged, no noble_visits, roster reads duty='patrol' and out=False",
        loc_home == keep_id
        and bed_home == bed_before
        and len(patrol_visits) == 0
        and ros_between.get(k_pat, {}).get("duty") == "patrol"
        and ros_between.get(k_pat, {}).get("out") is False,
        f"loc={loc_home} bed={bed_home} visits={patrol_visits} entry={ros_between.get(k_pat)}",
    )

    # During days 1..3 of rest, patrol_daily_pass keeps him at home; on day +4 he rides out again
    cur_day, _ = knights._current_day_ord_and_min(conn)
    launched_early = knights.patrol_daily_pass(conn, day_ord=cur_day + 2)
    launched_after_rest = knights.patrol_daily_pass(conn, day_ord=cur_day + knights.PATROL_REST_DAYS)
    check(
        "knight rests ~4 days at home between rounds, then patrol_daily_pass sends him out again",
        len(launched_early) == 0
        and len(launched_after_rest) == 1
        and k_pat in knights.patrol_out_map(conn),
        f"early={ len(launched_early)} after_rest={len(launched_after_rest)}",
    )

    # =========================================================================
    # 7. Recall, War Muster, and captain.wall_holder
    # =========================================================================
    print("\n[7] Recall brings him home over days (not at once); muster & wall_holder wait until he is home")
    # Advance 1 day into the new patrol circuit so he is out on the road
    knights.advance_patrols(conn, minutes=480)
    res_recall = fmil.assign(conn, pid, top_tid, k_pat, "hall")
    ros_recalled = {k["cid"]: k for k in knights.roster(conn, top_tid)}
    k_rec_entry = ros_recalled.get(k_pat) or {}
    muster_while_recalled = we.muster_ids_of(conn, top_tid)

    # Vacate any Captain of the Guard temporarily so wall_holder falls back to best hall knight
    cap_cid = captain.captain_of(conn, fort_id)
    saved_cap_roles = None
    if cap_cid:
        crow = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cap_cid})
        saved_cap_roles = list((crow[0] if crow else None) or [])
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Resident']", {"c": cap_cid})

    wh_while_out = captain.wall_holder(conn, fort_id=fort_id, title_id=top_tid)

    check(
        "assign(..., 'hall') on an out knight does NOT teleport him: he is 'recalled', still out, not in muster_ids_of, and not wall_holder",
        res_recall.get("ok") is True
        and k_pat in knights.patrol_out_map(conn)
        and k_rec_entry.get("recalled") is True
        and k_rec_entry.get("out") is True
        and k_rec_entry.get("duty") == "patrol"
        and _loc_of(conn, k_pat) is None
        and k_pat not in muster_while_recalled
        and wh_while_out.get("holder_cid") != k_pat,
        f"entry={k_rec_entry} muster={muster_while_recalled} wh={wh_while_out}",
    )

    # Step 1 day: he should STILL be riding home (recall takes multiple days, not 0 or 1 at once)
    for _ in range(6):
        knights.advance_patrols(conn, minutes=1440)
        if k_pat not in knights.patrol_out_map(conn):
            break

    # The wall is held by the keep's most martial man (captain.wall_holder): this world's garrison has
    # a veteran of 16, so make the returned knight the best sword in the keep, whatever the world
    # (the check is that a RETURNED knight is taken by muster and wall, not who out-fights whom).
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 40", {"c": k_pat})
    ros_arrived = {k["cid"]: k for k in knights.roster(conn, top_tid)}
    k_arr_entry = ros_arrived.get(k_pat) or {}
    muster_when_home = we.muster_ids_of(conn, top_tid)
    wh_when_home = captain.wall_holder(conn, fort_id=fort_id, title_id=top_tid)

    if cap_cid and saved_cap_roles is not None:
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.roles = $r",
            {"c": cap_cid, "r": saved_cap_roles},
        )

    check(
        "once the recalled knight rides home and arrives: LOCATED_IN is keep, duty is 'hall', and muster & wall_holder take him",
        k_pat not in knights.patrol_out_map(conn)
        and _loc_of(conn, k_pat) == keep_id
        and _bed_of(conn, k_pat) == bed_before
        and k_arr_entry.get("duty") == "hall"
        and k_arr_entry.get("out") is False
        and k_arr_entry.get("recalled") is False
        and k_pat in muster_when_home
        and wh_when_home.get("holder_cid") == k_pat,
        f"entry={k_arr_entry} muster={muster_when_home} wh={wh_when_home} out={k_pat in knights.patrol_out_map(conn)} loc={_loc_of(conn, k_pat)} keep={keep_id} bed={_bed_of(conn, k_pat)} bed0={bed_before} kpat={k_pat}",
    )

    # Clean up test souls
    for cid_clean in (k_pat, s_pat, k_hall):
        _delete_char(conn, cid_clean)
    knights.sync_player_titles(conn)

    conn.close()
    db.close()

    print(f"\nknights_patrol_probe: {PASS} passed, {FAIL} failed")
    if FAIL > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
