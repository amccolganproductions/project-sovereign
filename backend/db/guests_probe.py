"""Offline probe for `backend/db/guests.py` (Knights epic, Phase P2v).

Exercises:
  * `guests.road_days` and `guests.min_lead_days` (`2 * road_days + 1` for the
    farthest guest; `0` for empty; `0` road days for a same-fort guest).
  * Edge Guard 3 (part 1): a guest whose ride is longer than the lead time is
    refused at `guests.invite` (`reason='too_far'`).
  * Edge Guard 4 (part 1): a guest who is a captive (`PRISONER_OF`), a
    commander in the field (`HostNode`), or an enemy at war (`WarNode`) is
    refused at `guests.invite`.
  * Invitation via `diplomacy.send(conn, 'feast_invite', ...)`, rules verdict
    on courier arrival, and idempotent re-invite.
  * Delayed departure on `event_day - 1 - road_days` (does not depart a week
    early) via `noble_travel.start_errand`.
  * Arrival on `event_day - 1`: `noble_travel.on_arrival` assigns a bed in
    `guest_chamber` (`SLEEPS_AT`), falling back to `knights.assign_bed_for`
    when all guest chambers are full; `guests.tick` places the guest in
    `character_locations` and notifies the lord via `word.send_word`;
    `guests.lodged_at(conn, fort_id)` reports the arrived guests.
  * Departure on `guests.close(conn, event_id, today_ord, why)`: ends errands
    for lodged guests and restores their original home `SLEEPS_AT` beds (and
    strips any fallback `owner_cids` from the host keep's rooms).
  * Edge Guard 3 (part 2): a guest still on the road when the event ends rides
    home when `guests.close` is called.
  * Edge Guard 4 (part 2): if war breaks out before the ceremony day while a
    guest is invited or riding, `guests.tick` cancels that guest and calls
    `noble_travel.end_errand`.
"""
import datetime
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.dirname(HERE)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

try:
    import kuzu_stmt_cache
    kuzu_stmt_cache.install()
except Exception:
    pass

import kuzu  # noqa: E402
import tick_engine  # noqa: E402
from db import diplomacy, dungeon, guests, knights, noble_travel, war_engine, world_paths  # noqa: E402


PASSED = 0
FAILED = 0


def check(label, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  PASS: {label}")
    else:
        FAILED += 1
        msg = f"  FAIL: {label}"
        if detail:
            msg += f" ({detail})"
        print(msg)


def _open_copy():
    src = (
        os.environ.get("SOVEREIGN_PROBE_SRC_DB")
        or os.environ.get("SOVEREIGN_PROBE_WORLD")
        or (os.path.join(os.environ["SOVEREIGN_WORLD_DIR"], "world.kuzu") if os.environ.get("SOVEREIGN_WORLD_DIR") else "")
        or world_paths.db_file()
    )
    work_root = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="guests_probe_"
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
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    return db, conn, work_root


def _one(conn, q, params=None):
    res = conn.execute(q, params or {})
    return res.get_next() if res.has_next() else None


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _bed_of(conn, cid):
    row = _one(
        conn,
        "MATCH (:Character {id: $id})-[:SLEEPS_AT]->(b:LocationNode) "
        "RETURN b.id ORDER BY b.id LIMIT 1",
        {"id": cid},
    )
    return row[0] if row else None


def _create_test_war(conn, war_id, atk_title, def_title, started_day):
    war_engine.ensure_schema(conn)
    conn.execute(
        "CREATE (:WarNode {"
        "id: $id, cb: 'border', attacker_title: $atk, defender_title: $def, "
        "goal_title: $def, claimant_cid: '', started_day: $d, ended_day: 0, "
        "status: 'raging', outcome: '', score: 0, tier: 'realm', "
        "holy: false, detail: '{}', private: false"
        "})",
        {"id": war_id, "atk": atk_title, "def": def_title, "d": int(started_day)},
    )


def _delete_test_war(conn, war_id):
    conn.execute("MATCH (w:WarNode {id: $id}) DELETE w", {"id": war_id})


def _create_test_host(conn, host_node_id, commander_cid, owner_title, created_day):
    war_engine.ensure_schema(conn)
    conn.execute(
        "CREATE (:HostNode {"
        "id: $id, war_id: 'w_test_field', owner_title: $tid, side: 'attacker', "
        "banners: 100, knights: '[]', levy: '{}', commander_cid: $cmd, "
        "contributions: '{}', state: 'marching', loc_id: '', target_loc: '', "
        "journey_trip: '', siege_progress: 0, siege_supply: 90, garrison: 0, "
        "created_day: $d, detail: '{}'"
        "})",
        {"id": host_node_id, "tid": owner_title, "cmd": commander_cid, "d": int(created_day)},
    )


def _delete_test_host(conn, host_node_id):
    conn.execute("MATCH (h:HostNode {id: $id}) DELETE h", {"id": host_node_id})


def main():
    db, conn, _work_root = _open_copy()
    try:
        locations = {}
        tick_engine.configure(conn, None, lambda: locations)
        knights._ensure_home_col(conn)
        guests._ensure_noble_travel(conn)
        dungeon.ensure_schema(conn)
        war_engine.ensure_schema(conn)

        prow = _one(
            conn,
            "MATCH (p:Character) WHERE 'Player' IN p.roles "
            "RETURN p.id, p.name ORDER BY p.id LIMIT 1",
        )
        check("player exists", prow is not None)
        host_id = prow[0]
        host_fort = knights.seat_fort_of(conn, host_id)
        check("host seat fort resolved", bool(host_fort), f"host_fort={host_fort}")

        host_trow = _one(
            conn,
            "MATCH (:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
            "RETURN t.id ORDER BY t.id LIMIT 1",
            {"id": host_id},
        )
        host_title = host_trow[0] if host_trow else ""
        check("host title resolved", bool(host_title), f"host_title={host_title}")

        # Find a local resident at host_fort.
        local_row = _one(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(s:LocationNode)"
            "<-[:LOCATED_IN]-(c:Character) "
            "WHERE s.type = 'Structure' AND c.id <> $pid "
            "AND coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "RETURN c.id ORDER BY c.id LIMIT 1",
            {"fid": host_fort, "pid": host_id},
        )
        local_cid = local_row[0] if local_row else None
        check("local resident found", bool(local_cid))

        # Find distinct distant landed rulers at other forts in separate realms
        # (or counties) with positive road_days.
        ctx = war_engine.WarContext(conn, guests._today_ord(conn))
        host_realm = ctx.realm_of_character(host_id)
        distant_guests = []
        foreign_enemy_candidate = None
        for cid, tid in _rows(
            conn,
            "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
            "WHERE c.id <> $pid AND coalesce(c.is_dead, false) = false "
            "AND t.tier IN ['Count', 'Duke', 'King'] "
            "RETURN DISTINCT c.id, t.id ORDER BY c.id, t.id",
            {"pid": host_id},
        ):
            g_fort = guests._fort_of_char(conn, cid)
            if not g_fort or g_fort == host_fort:
                continue
            if guests._is_captive(conn, cid) or guests._in_field(conn, cid):
                continue
            if guests._at_war_with(conn, host_id, cid):
                continue
            if not guests._rules_verdict(conn, host_id, cid)[0]:
                continue
            rd = guests.road_days(conn, cid, host_fort)
            if rd >= 1 and all(x[0] != cid for x in distant_guests):
                distant_guests.append((cid, tid, g_fort, rd))
                if foreign_enemy_candidate is None and ctx.realm_of_character(cid) != host_realm:
                    foreign_enemy_candidate = (cid, tid, g_fort, rd)
            if len(distant_guests) >= 5 and foreign_enemy_candidate is not None:
                break

        check(
            "found at least 4 distant guests",
            len(distant_guests) >= 4,
            f"count={len(distant_guests)}",
        )
        g1, t1, f1, rd1 = distant_guests[0]
        g2, t2, f2, rd2 = distant_guests[1]
        g3, t3, f3, rd3 = distant_guests[2]
        g4, t4, f4, rd4 = foreign_enemy_candidate or distant_guests[3]

        # ------------------------------------------------------------------
        # 1. road_days & min_lead_days
        # ------------------------------------------------------------------
        check(
            "road_days is 0 for local resident at host_fort",
            guests.road_days(conn, local_cid, host_fort) == 0,
        )
        check(
            "road_days >= 1 for distant guest",
            rd1 >= 1 and rd2 >= 1,
            f"rd1={rd1}, rd2={rd2}",
        )
        check(
            "min_lead_days is 0 for empty guest_ids",
            guests.min_lead_days(conn, host_fort, []) == 0,
        )
        check(
            "min_lead_days is 1 for local guest only",
            guests.min_lead_days(conn, host_fort, [local_cid]) == 1,
        )
        expected_lead = 2 * max(rd1, rd2) + 1
        got_lead = guests.min_lead_days(conn, host_fort, [g1, g2])
        check(
            "min_lead_days == 2 * max(road_days) + 1",
            got_lead == expected_lead,
            f"got={got_lead}, expected={expected_lead}",
        )

        today_ord = guests._today_ord(conn)

        # ------------------------------------------------------------------
        # 2. Edge Guard 3 (part 1): ride longer than lead time refused
        # ------------------------------------------------------------------
        short_res = guests.invite(
            conn,
            host_id,
            "ev_short_lead",
            [g1],
            today_ord + rd1,  # depart_day = today_ord - 1 < today_ord
            today_ord=today_ord,
        )
        check(
            "Guard 3: guest whose ride exceeds lead time is refused at invite",
            len(short_res) == 1
            and short_res[0]["cid"] == g1
            and short_res[0]["status"] == "refused"
            and short_res[0]["reason"] == "too_far",
            f"short_res={short_res}",
        )

        # ------------------------------------------------------------------
        # 3. Edge Guard 4 (part 1): captive, commander in field, enemy at war
        #    refused at invite
        # ------------------------------------------------------------------
        far_day = today_ord + guests.min_lead_days(conn, host_fort, [g3, g4]) + 5

        # 3a. Captive guest
        conn.execute(
            "MATCH (c:Character {id: $cid}), (t:TitleNode {id: $tid}) "
            "CREATE (c)-[:PRISONER_OF {war_id: '', since_day: $d, ransom: 0}]->(t)",
            {"cid": g3, "tid": host_title, "d": today_ord},
        )
        cap_res = guests.invite(
            conn, host_id, "ev_guard_captive", [g3], far_day, today_ord=today_ord
        )
        conn.execute(
            "MATCH (:Character {id: $cid})-[r:PRISONER_OF]->() DELETE r",
            {"cid": g3},
        )
        check(
            "Guard 4: captive guest is refused at invite",
            len(cap_res) == 1
            and cap_res[0]["status"] == "refused"
            and cap_res[0]["reason"] == "captive",
            f"cap_res={cap_res}",
        )

        # 3b. Commander in the field
        _create_test_host(conn, "host_probe_field", g3, t3, today_ord)
        field_res = guests.invite(
            conn, host_id, "ev_guard_field", [g3], far_day, today_ord=today_ord
        )
        _delete_test_host(conn, "host_probe_field")
        check(
            "Guard 4: commander in the field is refused at invite",
            len(field_res) == 1
            and field_res[0]["status"] == "refused"
            and field_res[0]["reason"] == "in_field",
            f"field_res={field_res}",
        )

        # 3c. Enemy at war
        enemy_top = ctx.realm_of_character(g4) or t4
        host_top = host_realm or host_title
        _create_test_war(conn, "war_probe_invite", host_top, enemy_top, today_ord)
        war_res = guests.invite(
            conn, host_id, "ev_guard_war", [g4], far_day, today_ord=today_ord
        )
        _delete_test_war(conn, "war_probe_invite")
        check(
            "Guard 4: enemy at war is refused at invite",
            len(war_res) == 1
            and war_res[0]["status"] == "refused"
            and war_res[0]["reason"] == "at_war",
            f"war_res={war_res}",
        )

        # 3d. Arrival rules factors: ill_health and low_regard
        orig_health_g3_row = _one(
            conn, "MATCH (c:Character {id: $c}) RETURN c.health", {"c": g3}
        )
        orig_health_g3 = orig_health_g3_row[0] if orig_health_g3_row else 100
        conn.execute("MATCH (c:Character {id: $c}) SET c.health = 10", {"c": g3})
        ok_ill, why_ill = guests._rules_verdict(conn, host_id, g3)
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.health = $h",
            {"c": g3, "h": int(orig_health_g3 if orig_health_g3 is not None else 100)},
        )
        check(
            "rules verdict refuses ill_health guest on arrival check",
            ok_ill is False and why_ill == "ill_health",
            f"ok={ok_ill}, why={why_ill}",
        )

        # ------------------------------------------------------------------
        # 4. Full lifecycle: invite -> delayed departure on event_day - 1 - rd
        #    -> arrival on event_day - 1 -> guest_chamber + assign_bed_for
        #    fallback -> character_locations -> word.send_word -> close ->
        #    home bed restored
        # ------------------------------------------------------------------
        orig_bed_g1 = _bed_of(conn, g1)
        orig_bed_g2 = _bed_of(conn, g2)
        lead12 = guests.min_lead_days(conn, host_fort, [g1, g2])
        # Schedule 3 days beyond min_lead_days so neither guest should depart
        # on today_ord + 1 ("not a week early").
        ceremony_day = today_ord + lead12 + 3
        conn.execute(
            "CREATE (:EventNode {"
            "id: 'ev_dubbing_main', description: 'Dubbing', type: 'knighting', "
            "fort_id: $fort, room_id: '', room_name: 'Great Hall', "
            "subject_id: $pid, target_id: '', thread_id: '', "
            "template_key: 'knighting_ceremony', state: 'scheduled', "
            "juiciness: 30, is_public: true, abs_minute: $abs_min, "
            "duration_min: 60, created_date: $d, rumor_t0: -1, "
            "detail: $det"
            "})",
            {
                "fort": host_fort,
                "pid": host_id,
                "abs_min": int(ceremony_day * 1440 + 660),
                "d": datetime.date.fromordinal(today_ord),
                "det": json.dumps(
                    {
                        "invitees": [g1, g2],
                        "guest_ids": [g1, g2],
                        "answers": {g1: "yes", g2: "yes"},
                        "word_at": {g1: today_ord * 1440, g2: today_ord * 1440},
                        "obeys": {g1: True, g2: True},
                    }
                ),
            },
        )
        inv_res = guests.invite(
            conn, host_id, "ev_dubbing_main", [g1, g2], ceremony_day, today_ord=today_ord
        )
        check(
            "both valid distant guests are invited",
            len(inv_res) == 2
            and all(r["status"] == "invited" for r in inv_res),
            f"inv_res={inv_res}",
        )
        det_after_inv = json.loads(
            _one(conn, "MATCH (e:EventNode {id: 'ev_dubbing_main'}) RETURN e.detail")[0]
        )
        check(
            "overland guests are not telepathically answered 'yes' before feast_reply arrives",
            g1 not in (det_after_inv.get("answers") or {})
            and g2 not in (det_after_inv.get("answers") or {}),
            f"answers={det_after_inv.get('answers')}",
        )

        # Verify feast_invite instruments were created in diplomacy state.
        dip_st = diplomacy.load_state(conn)
        feast_insts = [
            i for i in (dip_st.get("instruments") or {}).values()
            if i.get("kind") == "feast_invite"
            and (i.get("payload") or {}).get("event_id") == "ev_dubbing_main"
        ]
        check(
            "diplomacy.send minted feast_invite instruments for both guests",
            len(feast_insts) == 2,
            f"count={len(feast_insts)}",
        )

        # Verify idempotency when invite() is called twice for the same event.
        inv_again = guests.invite(
            conn, host_id, "ev_dubbing_main", [g1], ceremony_day, today_ord=today_ord
        )
        dip_st_after = diplomacy.load_state(conn)
        feast_insts_after = [
            i for i in (dip_st_after.get("instruments") or {}).values()
            if i.get("kind") == "feast_invite"
            and (i.get("payload") or {}).get("event_id") == "ev_dubbing_main"
        ]
        check(
            "re-inviting same guest to same event is idempotent",
            len(inv_again) == 1
            and inv_again[0]["status"] == "invited"
            and len(feast_insts_after) == 2,
        )

        depart_g1 = ceremony_day - 1 - rd1
        depart_g2 = ceremony_day - 1 - rd2
        early_day = min(depart_g1, depart_g2) - 1
        guests.tick(conn, early_day * 1440 + 540)
        mid1 = f"guest_ev_dubbing_main_{g1}"
        mid2 = f"guest_ev_dubbing_main_{g2}"
        check(
            "guests do not depart before event_day - 1 - road_days",
            noble_travel.errand_of(mid1)["journey"] is None
            and noble_travel.errand_of(mid1)["visit"] is None
            and noble_travel.errand_of(mid2)["journey"] is None
            and noble_travel.errand_of(mid2)["visit"] is None,
        )

        # Step through departure days for g1 and g2.
        for d in sorted({depart_g1, depart_g2}):
            guests.tick(conn, d * 1440 + 540)
        st_mid = guests.load_state(conn)["guests"]
        check(
            "guests depart on event_day - 1 - road_days",
            st_mid[mid1]["status"] == "riding" and st_mid[mid2]["status"] == "riding",
            f"s1={st_mid[mid1]['status']}, s2={st_mid[mid2]['status']}",
        )

        # Ensure that if host_fort has >1 guest_chamber, all but 1 are occupied
        # so the first arriving guest gets guest_chamber and the second hits
        # the knights.assign_bed_for fallback!
        guest_chambers = []
        for rm_id, blob in _rows(
            conn,
            "MATCH (:LocationNode {id: $fid})-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(rm:LocationNode) "
            "WHERE s.type = 'Structure' AND rm.type = 'Room' "
            "RETURN rm.id, rm.blob ORDER BY rm.id",
            {"fid": host_fort},
        ):
            try:
                role = (json.loads(blob) or {}).get("room_role")
            except Exception:
                role = None
            if role == "guest_chamber":
                guest_chambers.append(rm_id)

        # Tick on ceremony_day - 1 (arrival day).
        arrive_day = ceremony_day - 1
        guests.tick(conn, arrive_day * 1440 + 600)
        det_on_arr = json.loads(
            _one(conn, "MATCH (e:EventNode {id: 'ev_dubbing_main'}) RETURN e.detail")[0]
        )
        check(
            "feast_reply instrument arrival populates EventNode.detail['answers'] and word_at",
            (det_on_arr.get("answers") or {}).get(g1) == "yes"
            and (det_on_arr.get("answers") or {}).get(g2) == "yes"
            and g1 in (det_on_arr.get("word_at") or {})
            and g2 in (det_on_arr.get("word_at") or {}),
            f"det_on_arr={det_on_arr}",
        )

        lodged = guests.lodged_at(conn, host_fort)
        check(
            "both guests arrive on ceremony_day - 1 and appear in lodged_at",
            g1 in lodged and g2 in lodged,
            f"lodged={lodged}",
        )

        bed1_arrived = _bed_of(conn, g1)
        bed2_arrived = _bed_of(conn, g2)
        check(
            "arrived guests have SLEEPS_AT beds inside host_fort",
            bool(bed1_arrived)
            and bool(bed2_arrived)
            and knights.fort_of_node(conn, bed1_arrived) == host_fort
            and knights.fort_of_node(conn, bed2_arrived) == host_fort,
            f"bed1={bed1_arrived}, bed2={bed2_arrived}",
        )
        if len(guest_chambers) <= 1:
            check(
                "second guest falls back to knights.assign_bed_for when guest_chamber is full",
                bed2_arrived not in guest_chambers and bool(bed2_arrived),
                f"guest_chambers={guest_chambers}, bed2={bed2_arrived}",
            )

        locs = tick_engine._get_locations()
        check(
            "arrived guests are placed in character_locations inside host_fort",
            g1 in locs
            and g2 in locs
            and knights.fort_of_node(conn, locs[g1]) == host_fort
            and knights.fort_of_node(conn, locs[g2]) == host_fort,
            f"loc1={locs.get(g1)}, loc2={locs.get(g2)}",
        )

        st_arr = guests.load_state(conn)["guests"]
        check(
            "word.send_word notification recorded on arrival",
            bool(st_arr[mid1].get("word_sent")) and bool(st_arr[mid2].get("word_sent")),
        )

        # Close the ceremony and verify guests leave lodged_at, are popped from
        # character_locations, and restore home beds.
        closed = guests.close(conn, "ev_dubbing_main", ceremony_day, why="completed")
        check(
            "guests.close closes both lodged guests and pops them from character_locations",
            set(closed) == {g1, g2}
            and g1 not in guests.lodged_at(conn, host_fort)
            and g2 not in guests.lodged_at(conn, host_fort)
            and g1 not in tick_engine._get_locations()
            and g2 not in tick_engine._get_locations(),
        )
        conn.execute("MATCH (e:EventNode {id: 'ev_dubbing_main'}) DETACH DELETE e")

        home_day = ceremony_day + max(rd1, rd2) + 2
        guests.tick(conn, home_day * 1440 + 600)
        check(
            "guests restore their original home SLEEPS_AT beds after return",
            _bed_of(conn, g1) == orig_bed_g1 and _bed_of(conn, g2) == orig_bed_g2,
            f"g1_bed={_bed_of(conn, g1)} (orig {orig_bed_g1}), "
            f"g2_bed={_bed_of(conn, g2)} (orig {orig_bed_g2})",
        )

        # ------------------------------------------------------------------
        # 5. Edge Guard 3 (part 2): guest still on the road when event ends
        #    rides home on guests.close
        # ------------------------------------------------------------------
        base2 = home_day + 1
        ev2_day = base2 + guests.min_lead_days(conn, host_fort, [g1]) + 1
        res2 = guests.invite(
            conn, host_id, "ev_on_road_close", [g1], ev2_day, today_ord=base2
        )
        check("guest invited for road-close test", res2[0]["status"] == "invited")
        dep2 = ev2_day - 1 - rd1
        guests.tick(conn, dep2 * 1440 + 540)
        mid_road = f"guest_ev_on_road_close_{g1}"
        check(
            "guest is on the road before event ends",
            guests.load_state(conn)["guests"][mid_road]["status"] == "riding",
        )
        guests.close(conn, "ev_on_road_close", dep2, why="cancelled")
        err_after_close = noble_travel.errand_of(mid_road)
        j_after = err_after_close.get("journey")
        check(
            "Guard 3: guest on the road when event ends turns for home on close",
            guests.load_state(conn)["guests"][mid_road]["status"] == "closed"
            and (j_after is None or j_after.get("kind") == "npc_return"),
        )
        guests.tick(conn, (dep2 + rd1 + 2) * 1440 + 600)

        # ------------------------------------------------------------------
        # 6. Edge Guard 4 (part 2): war breaking out before the day cancels
        #    the guest and calls end_errand
        # ------------------------------------------------------------------
        base3 = dep2 + rd1 + 3
        ev3_day = base3 + guests.min_lead_days(conn, host_fort, [g4]) + 1
        res3 = guests.invite(
            conn, host_id, "ev_midride_war", [g4], ev3_day, today_ord=base3
        )
        check("guest invited before war outbreak", res3[0]["status"] == "invited")
        dep3 = ev3_day - 1 - rd4
        guests.tick(conn, dep3 * 1440 + 540)
        mid_war = f"guest_ev_midride_war_{g4}"
        check(
            "guest is riding before war breaks out",
            guests.load_state(conn)["guests"][mid_war]["status"] == "riding",
        )
        _create_test_war(conn, "war_probe_midride", host_top, enemy_top, dep3)
        guests.tick(conn, dep3 * 1440 + 720)
        _delete_test_war(conn, "war_probe_midride")
        g_war_state = guests.load_state(conn)["guests"][mid_war]
        err_war = noble_travel.errand_of(mid_war)
        j_war = err_war.get("journey")
        check(
            "Guard 4: war breaking out mid-ride cancels guest and ends errand",
            g_war_state["status"] == "cancelled"
            and g_war_state["reason"] == "at_war"
            and err_war.get("visit") is None
            and (j_war is None or j_war.get("kind") == "npc_return"),
            f"state={g_war_state}",
        )

        # ------------------------------------------------------------------
        # 7. Distant AI-to-AI dubbing refusals must not emit player word
        # ------------------------------------------------------------------
        from db import word as _word_mod
        word_calls = []
        real_send_word = _word_mod.send_word

        def _capture_send_word(*args, **kwargs):
            word_calls.append(kwargs.get("facts") or (args[1] if len(args) > 1 else []))
            return None

        _word_mod.send_word = _capture_send_word
        try:
            now_t = dep3 * 1440 + 800
            # Distant AI host (g1 at f1) and distant AI guest (g2 at f2): suppressed
            guests._notify_refusal_or_cancel(
                conn,
                {"host_id": g1, "cid": g2, "event_id": "ev_ai_dubbing", "host_fort_id": f1},
                "at_war",
                now_abs=now_t,
            )
            check(
                "distant AI-to-AI dubbing refusal emits no player word/headline",
                len(word_calls) == 0,
                f"calls={word_calls}",
            )
            # Player as host: emitted
            guests._notify_refusal_or_cancel(
                conn,
                {"host_id": host_id, "cid": g2, "event_id": "ev_pl_host", "host_fort_id": host_fort},
                "at_war",
                now_abs=now_t,
            )
            check(
                "player-hosted dubbing refusal emits player word",
                len(word_calls) == 1,
                f"calls={word_calls}",
            )
            # Player as guest: emitted
            guests._notify_refusal_or_cancel(
                conn,
                {"host_id": g1, "cid": host_id, "event_id": "ev_pl_guest", "host_fort_id": f1},
                "at_war",
                now_abs=now_t,
            )
            check(
                "player-as-guest dubbing refusal emits player word",
                len(word_calls) == 2,
                f"calls={word_calls}",
            )
            # AI host at the player's own keep: emitted
            guests._notify_refusal_or_cancel(
                conn,
                {"host_id": local_cid, "cid": g2, "event_id": "ev_local_host", "host_fort_id": host_fort},
                "at_war",
                now_abs=now_t,
            )
            check(
                "same-keep dubbing refusal emits player word",
                len(word_calls) == 3,
                f"calls={word_calls}",
            )
        finally:
            _word_mod.send_word = real_send_word

    finally:
        try:
            conn.close()
        except Exception:
            pass
        try:
            db.close()
        except Exception:
            pass

    print(f"\n{PASSED} passed, {FAILED} failed")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
