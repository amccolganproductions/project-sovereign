"""
lord_away_probe.py — The Word W8a verification probe: a family/succession
milestone reaches the lord at mint only if he stands in the deed's fort/place,
else by household word from his steward.

Checks:
  1. `birth` (player as bound father, via `life_deeds.on_birth`):
     (a) Player located AWAY from the deed's fort: he does NOT hold the deed
         after mint; a queued word record names `deed_id` with the steward as
         bearer; after `word._learn_reported_deed(conn, pid, rec, minute,
         source=bearer)`, he holds it via `'told'`.
     (b) Player PRESENT at the deed's fort: he holds it via `'did'` at once
         and no word is queued for that `deed_id`.
  2. `succession` (player as heir, via `life_deeds.on_death`):
     (a) Player located AWAY from the deed's fort: he does NOT hold the deed
         after mint; a queued word record names `deed_id` with the steward as
         bearer; after `word._learn_reported_deed(conn, pid, rec, minute,
         source=bearer)`, he holds it via `'told'`.
     (b) Player PRESENT at the deed's fort: he holds it via `'did'` at once
         and no word is queued for that `deed_id`.
  3. `widowed` (via `life_deeds.on_death` with the player away):
     He does NOT hold `w_did` after mint, and no extra word is queued by
     `life_deeds` for it (and when the spouse's death report lands via
     `word._learn_reported_deed`, he learns `w_did` via `'told'`).

    backend\\.venv\\Scripts\\python.exe backend\\db\\lord_away_probe.py
"""
import datetime
import json
import os
import sys
import tempfile
import traceback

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


def _edge_count(conn, cid, did):
    r = ph.rows(
        conn,
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
        "RETURN count(r)",
        {"c": cid, "d": did})
    return int(r[0][0]) if r else 0


def _move_to(conn, cid, loc_id):
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
        {"c": cid})
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
        "CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": cid, "l": loc_id})


def _word_records_for_deed(conn, did):
    out = []
    rows = ph.rows(
        conn,
        "MATCH (e:EventNode) WHERE e.type IN ['word', 'life_event'] "
        "RETURN e.id, e.detail ORDER BY e.abs_minute DESC, e.id DESC")
    for eid, det_s in rows:
        try:
            det = json.loads(det_s or "{}")
        except (TypeError, ValueError):
            continue
        w = det.get("word") or {}
        if w.get("deed_id") == did:
            out.append((eid, w))
    return out


def run():
    from db import (
        alliances,
        death_engine,
        deeds,
        diplomacy as dp,
        drama_engine as de,
        dungeon,
        life_deeds as ld,
        post_engine as pe,
        realm_knowledge as rk,
        sleep_assign,
        war_engine as we,
        word,
    )
    import justice_api
    import player_api
    import post_api

    src = ph.resolve_src_db(_BACKEND)
    base = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="lord_away_probe_")
    print(f"source world: {src}")
    db = conn = None
    try:
        dst = ph.fresh_world(os.path.join(base, "lord_away_tmp"), src, "lordaway")
        db, conn = ph.open_world(dst)
        player_api._conn = conn
        post_api.configure(conn)
        justice_api.configure(conn)
        ph.wire(conn)
        de.ensure_schema(conn)
        pe.ensure_schema(conn)
        dp.ensure_schema(conn)
        alliances.ensure_schema(conn)
        dungeon.ensure_schema(conn)
        rk.ensure_schema(conn)
        death_engine.ensure_schema(conn)
        sleep_assign.ensure_schema(conn)
        deeds.configure(conn)
        we.configure(conn)

        pid, seat = ph.world_ids(conn)
        check("world: player and seat present", bool(pid and seat))
        if not pid or not seat:
            return
        today = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        day_ord = today.toordinal()
        ph.set_clock(conn, 10 * 60)
        t0 = day_ord * 1440 + 10 * 60

        # Ensure the player has a SLEEPS_AT bed inside `seat` so `word.seat_of`
        # stays `seat` when `LOCATED_IN` moves to another fort.
        bed_rows = ph.rows(
            conn,
            "MATCH (p:LocationNode {id: $seat})-[:CONTAINS]->(:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode)<-[:SLEEPS_AT]-(c:Character {id: $p}) "
            "RETURN r.id ORDER BY r.id LIMIT 1",
            {"seat": seat, "p": pid})
        if not bed_rows:
            room_rows = ph.rows(
                conn,
                "MATCH (p:LocationNode {id: $seat})-[:CONTAINS]->(:LocationNode)"
                "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                "RETURN r.id ORDER BY r.id LIMIT 1",
                {"seat": seat})
            if room_rows:
                conn.execute(
                    "MATCH (c:Character {id: $p})-[s:SLEEPS_AT]->(:LocationNode) "
                    "DELETE s",
                    {"p": pid})
                conn.execute(
                    "MATCH (c:Character {id: $p}), (r:LocationNode {id: $r}) "
                    "CREATE (c)-[:SLEEPS_AT]->(r)",
                    {"p": pid, "r": room_rows[0][0]})

        fort_rows = ph.rows(
            conn,
            "MATCH (f:LocationNode) WHERE f.type = 'Fortification' AND f.id <> $seat "
            "RETURN f.id ORDER BY f.id LIMIT 1",
            {"seat": seat})
        other_fort = fort_rows[0][0] if fort_rows else ""
        check("world: foreign fort present", bool(other_fort))
        if not other_fort:
            return

        stw = word.steward_of(conn, seat) or ""
        check("world: steward of seat present", bool(stw))

        check("0 AWAY_KINDS lists the 7 family/succession milestones",
              set(ld.AWAY_KINDS) == {
                  "widowed", "birth", "stillbirth", "miscarriage",
                  "succession", "investiture", "naming",
              },
              str(ld.AWAY_KINDS))

        # Gather distinct characters housed in the lord's seat fort.
        seat_chars = []
        for (cid,) in ph.rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN DISTINCT c.id ORDER BY c.id",
        ):
            if cid in (pid, stw):
                continue
            if ld.home_fort(conn, ld.location_of(conn, cid)) == seat:
                seat_chars.append(cid)

        check("world: seat has enough distinct NPCs", len(seat_chars) >= 7,
              f"count={len(seat_chars)}")
        if len(seat_chars) < 7:
            return
        (wife_away, child_away, wife_here, child_here,
         ruler_away, ruler_here, spouse_dead) = seat_chars[:7]

        t_rows = ph.rows(
            conn,
            "MATCH (t:TitleNode) RETURN t.id, t.name, t.tier ORDER BY t.id LIMIT 2")
        tid_away = t_rows[0][0] if t_rows else "title_test_1"
        tname_away = (t_rows[0][1] if t_rows else "County of Test") or "County of Test"
        ttier_away = (t_rows[0][2] if t_rows else "Count") or "Count"
        tid_here = t_rows[1][0] if len(t_rows) > 1 else tid_away
        tname_here = (t_rows[1][1] if len(t_rows) > 1 else tname_away) or tname_away
        ttier_here = (t_rows[1][2] if len(t_rows) > 1 else ttier_away) or ttier_away

        # ------------------------------------------------------------------
        # 1. BIRTH (player as bound father): (a) away vs (b) present
        # ------------------------------------------------------------------
        conn.execute(
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
            "CREATE (a)-[:MARRIED_TO]->(b)",
            {"a": pid, "b": wife_away})
        _move_to(conn, pid, other_fort)
        check("1a birth setup: player located away at other_fort",
              ld.home_fort(conn, ld.location_of(conn, pid)) == other_fort,
              str(ld.home_fort(conn, ld.location_of(conn, pid))))

        did_b_away = ld.on_birth(conn, wife_away, pid, child_away, day_ord)
        check("1a birth away: on_birth minted deed_birth_<child>",
              did_b_away == f"deed_birth_{child_away}", str(did_b_away))
        check("1a birth away: player does NOT hold deed after mint",
              deeds.via_of(conn, pid, did_b_away) == "",
              str(deeds.via_of(conn, pid, did_b_away)))
        check("1a birth away: mother present holds deed via 'did'",
              deeds.via_of(conn, wife_away, did_b_away) == "did",
              str(deeds.via_of(conn, wife_away, did_b_away)))

        recs_b_away = _word_records_for_deed(conn, did_b_away)
        check("1a birth away: 1 queued word record for deed_id",
              len(recs_b_away) == 1, f"count={len(recs_b_away)}")
        rec_b = recs_b_away[0][1] if recs_b_away else {}
        check("1a birth away: queued word names deed_id and steward as bearer",
              rec_b.get("deed_id") == did_b_away
              and rec_b.get("bearer") == stw
              and rec_b.get("scope") == word.HOUSEHOLD,
              f"rec={rec_b} stw={stw}")

        word._learn_reported_deed(
            conn, pid, rec_b, t0 + 30, source=rec_b.get("bearer") or stw)
        check("1a birth away: after _learn_reported_deed, player holds deed via 'told'",
              deeds.via_of(conn, pid, did_b_away) == "told"
              and _edge_count(conn, pid, did_b_away) == 1,
              str(deeds.via_of(conn, pid, did_b_away)))

        # (1b) Player PRESENT at seat fort
        conn.execute(
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
            "CREATE (a)-[:MARRIED_TO]->(b)",
            {"a": pid, "b": wife_here})
        _move_to(conn, pid, seat)
        check("1b birth setup: player located at seat fort",
              ld.home_fort(conn, ld.location_of(conn, pid)) == seat,
              str(ld.home_fort(conn, ld.location_of(conn, pid))))

        did_b_here = ld.on_birth(conn, wife_here, pid, child_here, day_ord + 1)
        check("1b birth present: player holds deed via 'did' at once",
              deeds.via_of(conn, pid, did_b_here) == "did"
              and _edge_count(conn, pid, did_b_here) == 1,
              str(deeds.via_of(conn, pid, did_b_here)))
        check("1b birth present: no word queued for deed_id",
              len(_word_records_for_deed(conn, did_b_here)) == 0,
              str(_word_records_for_deed(conn, did_b_here)))

        # ------------------------------------------------------------------
        # 2. SUCCESSION (player as heir): (a) away vs (b) present
        # ------------------------------------------------------------------
        _move_to(conn, pid, other_fort)
        out_s_away = ld.on_death(
            conn,
            ruler_away,
            "illness",
            t0 + 120,
            place_id=ld.location_of(conn, ruler_away) or seat,
            successions=[{
                "title_id": tid_away,
                "title_name": tname_away,
                "tier": ttier_away,
                "successor_id": pid,
                "successor_name": "Player",
                "via": "heir",
                "player_inherited": True,
            }],
            spouses=[])
        did_s_away = (out_s_away.get("succession") or [""])[0]
        check("2a succession away: on_death minted succession deed",
              bool(did_s_away), str(out_s_away))
        check("2a succession away: player does NOT hold deed after mint",
              deeds.via_of(conn, pid, did_s_away) == "",
              str(deeds.via_of(conn, pid, did_s_away)))

        recs_s_away = _word_records_for_deed(conn, did_s_away)
        check("2a succession away: 1 queued word record for deed_id",
              len(recs_s_away) == 1, f"count={len(recs_s_away)}")
        rec_s = recs_s_away[0][1] if recs_s_away else {}
        check("2a succession away: queued word names deed_id and steward as bearer",
              rec_s.get("deed_id") == did_s_away
              and rec_s.get("bearer") == stw
              and rec_s.get("scope") == word.HOUSEHOLD,
              f"rec={rec_s} stw={stw}")

        word._learn_reported_deed(
            conn, pid, rec_s, t0 + 180, source=rec_s.get("bearer") or stw)
        check("2a succession away: after _learn_reported_deed, player holds deed via 'told'",
              deeds.via_of(conn, pid, did_s_away) == "told"
              and _edge_count(conn, pid, did_s_away) == 1,
              str(deeds.via_of(conn, pid, did_s_away)))

        # (2b) Player PRESENT at seat fort
        _move_to(conn, pid, seat)
        out_s_here = ld.on_death(
            conn,
            ruler_here,
            "illness",
            t0 + 240,
            place_id=ld.location_of(conn, ruler_here) or seat,
            successions=[{
                "title_id": tid_here,
                "title_name": tname_here,
                "tier": ttier_here,
                "successor_id": pid,
                "successor_name": "Player",
                "via": "heir",
                "player_inherited": True,
            }],
            spouses=[])
        did_s_here = (out_s_here.get("succession") or [""])[0]
        check("2b succession present: player holds deed via 'did' at once",
              deeds.via_of(conn, pid, did_s_here) == "did"
              and _edge_count(conn, pid, did_s_here) == 1,
              str(deeds.via_of(conn, pid, did_s_here)))
        check("2b succession present: no word queued for deed_id",
              len(_word_records_for_deed(conn, did_s_here)) == 0,
              str(_word_records_for_deed(conn, did_s_here)))

        # ------------------------------------------------------------------
        # 3. WIDOWED (player away): withheld at mint, no extra word queued
        # ------------------------------------------------------------------
        _move_to(conn, pid, other_fort)
        if not ph.rows(
            conn,
            "MATCH (p:Character {id: $p})-[r:WIDOW_OF]->(s:Character {id: $s}) "
            "RETURN r LIMIT 1",
            {"p": pid, "s": spouse_dead},
        ):
            conn.execute(
                "MATCH (p:Character {id: $p}), (s:Character {id: $s}) "
                "CREATE (p)-[:WIDOW_OF]->(s)",
                {"p": pid, "s": spouse_dead})
        out_w = ld.on_death(
            conn,
            spouse_dead,
            "illness",
            t0 + 360,
            place_id=ld.location_of(conn, spouse_dead) or seat,
            successions=[],
            spouses=[pid])
        w_did = (out_w.get("widowed") or [""])[0]
        check("3 widowed away: on_death minted widowed deed for player",
              w_did == f"deed_widowed_{deeds.h(pid + '|' + spouse_dead)}",
              str(w_did))
        check("3 widowed away: player does NOT hold w_did after mint",
              deeds.via_of(conn, pid, w_did) == "",
              str(deeds.via_of(conn, pid, w_did)))
        check("3 widowed away: no extra word queued by life_deeds for w_did",
              len(_word_records_for_deed(conn, w_did)) == 0,
              str(_word_records_for_deed(conn, w_did)))

        death_did = out_w.get("death") or deeds.death_id(spouse_dead)
        word._learn_reported_deed(
            conn,
            pid,
            {"deed_id": death_did, "subjects": [spouse_dead]},
            t0 + 420,
            source=stw)
        check("3 widowed away: spouse death report teaches w_did via 'told'",
              deeds.via_of(conn, pid, w_did) == "told"
              and _edge_count(conn, pid, w_did) == 1,
              str(deeds.via_of(conn, pid, w_did)))

    except Exception as exc:
        traceback.print_exc()
        check("probe completed without crashing", False, str(exc))
    finally:
        if conn is not None:
            ph.close_world(db, conn)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED: " + "; ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    run()
