"""
war_news_probe.py — W5-KNOW verification probe for war deeds, death deeds,
road/homecoming deed news, and dungeon torture deed confession.

Checks:
  (a) the five war deed kinds (`battle`, `siege`, `fall_of_place`, `assault`,
      `peace_made`) are in `deed_catalog.CATALOG`;
  (b) `war_engine._mint_event` mints a `Deed` row and `news_for_player` passes
      its `deed_id` into `word.send_word`, and once the lord learns it
      `war_deeds.knows_war(conn, pid, war_id)` is `True`;
  (c) summons delivery teaches `declared_war` via `'letter'` and battle
      eyewitness (`war_field._eyewitness_pin`) teaches the `battle` deed via
      `'saw'`;
  (d) a death's kin learn the death deed, the dossier shows `cause_of_death`
      only once the lord knows it (and hedges when belief is `'heard'`), and
      the lord's `widowed` deed comes with his spouse's death deed via
      `word._learn_reported_deed`;
  (e) trader road news (`travel_events._destination_news`) and steward
      homecoming (`travel_api.homecoming_briefing`) both route through deeds;
  (f) dungeon `_torture_yield` teaches a prisoner's deed to the captor via
      `'confessed'`.

    backend\\.venv\\Scripts\\python.exe backend\\db\\war_news_probe.py
"""
import json
import os
import sys
import tempfile

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f"  [{detail}]" if detail and not cond else ""), flush=True)


def _detail(conn, ev_id):
    r = ph.rows(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
                {"id": ev_id})
    if not r:
        return {}
    try:
        return json.loads(r[0][0] or "{}")
    except (TypeError, ValueError):
        return {}


def run():
    from db import (
        death_engine,
        deed_catalog,
        deeds,
        drama_engine as de,
        dungeon,
        post_engine as pe,
        travel_events,
        war_deeds,
        war_engine as we,
        war_field as wf,
        word,
    )
    import player_api
    import travel_api

    # --- (a) Catalogue check -------------------------------------------------
    for k in ("battle", "siege", "storming", "fall_of_place", "peace_made"):
        check(f"(a) '{k}' in deed_catalog.CATALOG",
              k in deed_catalog.CATALOG, str(deed_catalog.CATALOG.get(k)))

    src = ph.resolve_src_db(_BACKEND)
    base = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="war_news_probe_")
    print(f"source world: {src}")
    db = conn = None
    try:
        dst = ph.fresh_world(os.path.join(base, "war_news_tmp"), src, "warnews")
        db, conn = ph.open_world(dst)
        player_api._conn = conn   # the dossier reads its module connection
        locations = ph.wire(conn)
        de.ensure_schema(conn)
        pe.ensure_schema(conn)
        deeds.configure(conn)
        we.configure(conn)

        pid, seat = ph.world_ids(conn)
        check("world: player and seat present", bool(pid and seat))
        if not pid or not seat:
            return
        today = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        day_ord = today.toordinal()
        ph.set_clock(conn, 10 * 60)

        # Pick two non-player rulers and titles for a synthetic war
        t_rows = ph.rows(
            conn,
            "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
            "WHERE c.id <> $p AND NOT coalesce(c.is_dead, false) "
            "RETURN t.id, t.name, c.id ORDER BY t.id LIMIT 4",
            {"p": pid})
        check("world: at least two foreign titled rulers", len(t_rows) >= 2)
        if len(t_rows) < 2:
            return
        atk_t, atk_tname, atk_c = t_rows[0]
        def_t, def_tname, def_c = t_rows[1]

        # --- (b) _mint_event -> Deed + news_for_player -> word.send_word -----
        war_id = "war_probe_b"
        w_det = {"atk_name": atk_tname, "def_name": def_tname,
                 "cb_name": "a border raid"}
        conn.execute(
            "CREATE (:WarNode {id: $id, cb: 'cb_border_raid', "
            "attacker_title: $atk, defender_title: $def, goal_title: $def, "
            "claimant_cid: '', started_day: $d, ended_day: 0, "
            "status: 'raging', outcome: '', score: 0, tier: 'B', "
            "holy: false, detail: $det, private: false})",
            {"id": war_id, "atk": atk_t, "def": def_t, "d": day_ord,
             "det": json.dumps(w_det)})
        war_dict = {"id": war_id, "attacker_title": atk_t,
                    "defender_title": def_t, "detail": json.dumps(w_det),
                    "started_day": day_ord, "tier": "B"}
        ev_id = we._mint_event(
            conn, war_dict, "war_siege", day_ord,
            f"The banners of {atk_tname} have laid siege to {def_tname}.")
        expected_did = war_deeds.event_deed_id(war_id, "war_siege", day_ord)
        deed_row = deeds.get(conn, expected_did)
        check("(b) _mint_event mints the matching Deed row",
              deed_row is not None and deed_row.get("kind") == "siege"
              and deed_row.get("ref_id") == war_id,
              str(deed_row))
        check("(b) lord does not know the war before word arrives",
              not war_deeds.knows_war(conn, pid, war_id))
        ev_det = _detail(conn, ev_id)
        news_at = int(ev_det.get("news_at") or (day_ord * 1440 + 600))
        we.news_for_player(conn, now_min=news_at + 10)
        w_rec = _detail(conn, ev_id).get("word") or {}
        check("(b) news_for_player passes deed_id into word.send_word",
              w_rec.get("kind") == "war"
              and w_rec.get("deed_id") == expected_did,
              str(w_rec))
        word._learn_reported_deed(conn, pid, w_rec, news_at + 15)
        check("(b) once the lord learns the deed, war_deeds.knows_war is True",
              war_deeds.knows_war(conn, pid, war_id)
              and deeds.via_of(conn, pid, expected_did) == "told")

        # --- (c) Summons delivery ('letter') and battle eyewitness ('saw') ---
        war_c_id = "war_probe_c"
        conn.execute(
            "CREATE (:WarNode {id: $id, cb: 'cb_border_raid', "
            "attacker_title: $atk, defender_title: $def, goal_title: $def, "
            "claimant_cid: '', started_day: $d, ended_day: 0, "
            "status: 'raging', outcome: '', score: 0, tier: 'A', "
            "holy: false, detail: $det, private: false})",
            {"id": war_c_id, "atk": atk_t, "def": def_t, "d": day_ord,
             "det": json.dumps(w_det)})
        war_c = {"id": war_c_id, "attacker_title": atk_t,
                 "defender_title": def_t, "detail": json.dumps(w_det),
                 "started_day": day_ord, "tier": "A"}
        decl_did = war_deeds.learn_summons(
            conn, war_c, pid, day_ord, sender=atk_c)
        # The Word: the lord knows nothing until the herald's letter is READ.
        check("(c) learn_summons: the lord does NOT hold declared_war before the letter is read",
              bool(decl_did) and decl_did == war_deeds.deed_id_of(war_c_id)
              and deeds.via_of(conn, pid, decl_did) == ""
              and not war_deeds.knows_war(conn, pid, war_c_id),
              str((decl_did, deeds.via_of(conn, pid, decl_did))))
        c_ltr = next((l for l in pe.all_letters(conn)
                      if l.get("recipient_cid") == pid
                      and decl_did in (l.get("deed_ids") or [])), None)
        check("(c) learn_summons: a letter to the lord carries the declared_war deed id",
              c_ltr is not None and c_ltr.get("sender_cid") == atk_c,
              str(c_ltr))
        if c_ltr:
            import post_api
            post_api.configure(conn)
            pe._give_item(conn, c_ltr["id"], pid)
            post_api.read_letter(c_ltr["id"])
            n_edges = ph.rows(
                conn,
                "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                "RETURN count(r)", {"c": pid, "d": decl_did})
            check("(c) reading the summons letter teaches declared_war once via 'letter'",
                  deeds.via_of(conn, pid, decl_did) == "letter"
                  and war_deeds.knows_war(conn, pid, war_c_id)
                  and int(n_edges[0][0]) == 1,
                  str((deeds.via_of(conn, pid, decl_did), n_edges)))
        wf._eyewitness_pin(conn, war_c, day_ord)
        battle_did = war_deeds.event_deed_id(war_c_id, "war_battle", day_ord)
        check("(c) battle eyewitness teaches the battle deed via 'saw'",
              deeds.via_of(conn, pid, battle_did) == "saw",
              str(deeds.via_of(conn, pid, battle_did)))

        # --- (d) Death kin learn deed, dossier cause_of_death, widowed deed --
        # Find an NPC with at least one non-player living kin (never the seat's
        # steward, whom (e) needs alive for homecoming_briefing).
        seat_stw = word.steward_of(conn, seat) or ""
        kin_pair = ph.rows(
            conn,
            "MATCH (a:Character)-[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-"
            "(b:Character) "
            "WHERE a.id <> $p AND b.id <> $p AND a.id <> $stw "
            "AND NOT coalesce(a.is_dead, false) "
            "AND NOT coalesce(b.is_dead, false) "
            "AND NOT coalesce(a.is_placeholder, false) "
            "AND NOT coalesce(b.is_placeholder, false) "
            "RETURN a.id, b.id ORDER BY a.id, b.id LIMIT 1",
            {"p": pid, "stw": seat_stw})
        check("world: NPC pair with kinship", bool(kin_pair))
        if kin_pair:
            vic_cid, kin_cid = kin_pair[0]
            chain = ph.fort_room_chain(conn, seat, want=2)
            locations[pid] = chain[0]
            locations[vic_cid] = chain[-1]
            death_engine.kill(conn, vic_cid, "illness",
                              at_minute=de.now_abs(conn),
                              locations=locations, events_out=[])
            d_did = deeds.death_id(vic_cid)
            check("(d) deceased's kin learn the death deed",
                  bool(deeds.via_of(conn, kin_cid, d_did)),
                  str(deeds.via_of(conn, kin_cid, d_did)))
            # Ensure player does not know the death deed yet
            conn.execute(
                "MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->"
                "(d:Deed {id: $d}) DELETE r",
                {"p": pid, "d": d_did})
            dos_before = player_api.character_dossier(vic_cid)
            check("(d) dossier hides cause_of_death before lord knows death deed",
                  dos_before.get("cause_of_death") is None,
                  str(dos_before.get("cause_of_death")))
            deeds.learn(conn, pid, d_did, "told", de.now_abs(conn),
                        belief="heard", queue=False)
            dos_heard = player_api.character_dossier(vic_cid)
            check("(d) dossier shows hedged cause_of_death when belief is 'heard'",
                  dos_heard.get("cause_of_death") == "a fever - so it is said",
                  str(dos_heard.get("cause_of_death")))
            conn.execute(
                "MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->"
                "(d:Deed {id: $d}) SET r.belief = 'believed'",
                {"p": pid, "d": d_did})
            dos_bel = player_api.character_dossier(vic_cid)
            check("(d) dossier shows plain cause_of_death when believed",
                  dos_bel.get("cause_of_death") == "a sickness",
                  str(dos_bel.get("cause_of_death")))

            # Spouse death deed -> lord also learns matching widowed deed
            sp_rows = ph.rows(
                conn,
                "MATCH (p:Character {id: $p})-[:MARRIED_TO]-(s:Character) "
                "WHERE NOT coalesce(s.is_dead, false) "
                "RETURN s.id ORDER BY s.id LIMIT 1",
                {"p": pid})
            if sp_rows:
                sp_cid = sp_rows[0][0]
            else:
                sp_cid = kin_cid
                conn.execute(
                    "MATCH (p:Character {id: $p}), (s:Character {id: $s}) "
                    "CREATE (p)-[:MARRIED_TO]->(s)",
                    {"p": pid, "s": sp_cid})
            sp_ddid = deeds.death_id(sp_cid)
            w_did = f"deed_widowed_{deeds.h(pid + '|' + sp_cid)}"
            deeds.record(conn, "death_natural", sp_cid,
                         roles={sp_cid: "deceased"}, deed_id=sp_ddid,
                         minute=de.now_abs(conn), crime_key="",
                         teach_doers=False)
            deeds.record(conn, "widowed", pid,
                         roles={sp_cid: "deceased"}, deed_id=w_did,
                         minute=de.now_abs(conn), crime_key="",
                         teach_doers=False)
            conn.execute(
                "MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed) "
                "WHERE d.id IN $ids DELETE r",
                {"p": pid, "ids": [sp_ddid, w_did]})
            word._learn_reported_deed(
                conn, pid, {"deed_id": sp_ddid, "subjects": [sp_cid]},
                de.now_abs(conn), via="told")
            check("(d) learning spouse's death deed also teaches lord's widowed deed",
                  bool(deeds.via_of(conn, pid, sp_ddid))
                  and bool(deeds.via_of(conn, pid, w_did)),
                  str((deeds.via_of(conn, pid, sp_ddid),
                       deeds.via_of(conn, pid, w_did))))

        # --- (e) Trader road news and steward homecoming route through deeds -
        now_min = de.now_abs(conn)
        road_did = f"deed_feast_{deeds.h('probe_road_feast')}"
        deeds.record(conn, "feast", atk_c, deed_id=road_did, minute=now_min,
                     place_id=seat, fort_id=seat, crime_key="",
                     teach_doers=True)
        stw = word.steward_of(conn, seat) or atk_c
        deeds.learn(conn, stw, road_did, "saw", now_min, queue=False)
        conn.execute(
            "MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
            "DELETE r",
            {"p": pid, "d": road_did})
        def _lord_deeds():
            return {r[0] for r in ph.rows(
                conn, "MATCH (:Character {id: $p})-[:KNOWS_DEED]->(d:Deed) "
                      "RETURN d.id", {"p": pid})}
        held_before = _lord_deeds()
        line = travel_events._destination_news(
            conn, {"trip_id": "probe_trip_e", "char_id": pid,
                   "party": {"leader": pid}, "to": seat, "from": seat})
        # The trader tells ONE of the fresh public deeds his place knows - which
        # one is keyed on the trip, and a world may hold others beside ours - so
        # the rule is: the lord comes to hold a fresh public deed, by word of mouth.
        learned_now = _lord_deeds() - held_before
        check("(e) trader road news teaches a fresh public deed to the lord",
              bool(line) and bool(learned_now)
              and all(deeds.via_of(conn, pid, d) == "told" for d in learned_now),
              str((line, learned_now, deeds.via_of(conn, pid, road_did))))

        home_did = f"deed_tournament_{deeds.h('probe_homecoming')}"
        deeds.record(conn, "tournament", atk_c, roles={atk_c: "champion"},
                     deed_id=home_did, minute=now_min, place_id=seat,
                     fort_id=seat, crime_key="", teach_doers=False)
        deeds.learn(conn, stw, home_did, "saw", now_min, queue=False)
        travel_api._conn = conn
        # The real door is homecoming_briefing(journey, events): a journey
        # away at least two days that ends at his own bed.
        travel_api.homecoming_briefing(
            {"char_id": pid, "depart_day": max(1, day_ord - 2)}, [])
        hc_rows = ph.rows(
            conn,
            "MATCH (e:EventNode) WHERE e.id STARTS WITH 'word_homecoming_' "
            "AND e.detail CONTAINS $d RETURN e.id, e.detail ORDER BY e.id",
            {"d": home_did})
        check("(e) steward homecoming routes fresh seat deed through word.send_word",
              bool(hc_rows), str(hc_rows))

        # --- (f) Dungeon _torture_yield teaches prisoner's deed ('confessed')
        sec_did = f"deed_theft_{deeds.h('probe_torture_secret')}"
        deeds.record(conn, "theft", atk_c, victim_id=def_c, deed_id=sec_did,
                     minute=now_min, crime_key="theft", teach_doers=True)
        conn.execute(
            "MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed) DELETE r",
            {"p": def_c})
        conn.execute(
            "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed) "
            "WHERE d.id <> $d DELETE r",
            {"c": atk_c, "d": sec_did})
        yielded = dungeon._torture_yield(
            conn, def_c, atk_c, {"liege": ""}, day_ord)
        check("(f) dungeon _torture_yield teaches prisoner's deed via 'confessed'",
              yielded == "secret"
              and deeds.via_of(conn, def_c, sec_did) == "confessed",
              str((yielded, deeds.via_of(conn, def_c, sec_did))))
    finally:
        if conn is not None:
            ph.close_world(db, conn)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED: " + "; ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    run()
