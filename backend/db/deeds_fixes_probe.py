"""
deeds_fixes_probe.py - Deeds Book review fixes: player belief carry-over when
an unknown doer is named, word party/expiry guards, and public_record wording.

Pins:
  B1 player holds told_unknown marked disbelieved -> told with doer named -> still disbelieved
  B2 same starting from believed -> still believed
  B3 same starting from heard (undecided) -> resolved afresh (valid belief, via == 'told')
  B4 marked disbelieved, then player SEES it ('saw') -> certain
  B5 NPC marked disbelieved, then told the doer -> NOT forced to stay disbelieved
  W1 word._word_parties({'kind': 'grievance_lapsing', 'subjects': ['a', 'b']}) == {'a'};
     other kinds give an empty set
  W2 FAR pending word whose until has passed -> lapsed by word._far_scan and no draft started;
     one whose until is in the future is not lapsed by that rule
  R1 deeds_api.public_record on a judgement minted via town_court.witness_judgement for a
     doom key in deeds_api._RECORD_DOOM -> line ends with that table's phrase, not the raw key
  R2 a mercy reading gives a line starting 'Pardoned of '
  R3 a doom at a moot of the lord's own county spoken with the CHANCELLOR as actor still reads
     'at your moot'

Runs on a COPY of the world, through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe deeds_fixes_probe
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import kuzu  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def main():
    if not os.environ.get("SOVEREIGN_WORLD_DIR"):
        print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
              "(the live world must never be opened by a probe).")
        sys.exit(2)
    os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
    from db import world_paths
    from db import deeds
    from db import drama_engine as de
    from db import justice_engine as je
    from db import moot_probe as mp
    from db import moot_session as ms
    from db import name_knowledge as nk
    from db import officer_missions as om
    from db import schema
    from db import town_court as tc
    from db import word

    print("=== deeds fixes probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        schema.ensure_migrations(conn)
        deeds.ensure_schema(conn)
        je.configure(conn)
        deeds.configure(conn)
        ms.ensure_schema(conn)
        pid, county, fort = mp._player_seat(conn)
        check("setup: player holds a county seat", bool(pid and county and fort),
              f"{pid} {county} {fort}")
        if not (pid and county and fort):
            return finish()

        import deeds_api
        import justice_api
        import player_api
        justice_api.configure(conn)
        player_api._conn = conn

        now_abs = int(de.now_abs(conn))
        t0 = now_abs - 3 * 1440

        def set_score(frm, to, table, val):
            cur = deeds._score(conn, frm, to, table)
            if int(val) != cur:
                de._bump_edge(conn, frm, to, table, int(val) - cur)

        def edge_info(cid, did):
            rs = _rows(
                conn,
                "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                "RETURN coalesce(r.via, ''), coalesce(r.belief, '')",
                {"c": cid, "d": did})
            if not rs:
                return None
            return {"via": rs[0][0], "belief": rs[0][1]}

        fort_cids = [r[0] for r in _rows(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS*1..4]->(loc:LocationNode) "
            "MATCH (c:Character)-[:LOCATED_IN]->(loc) "
            "WHERE coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "AND NOT 'Player' IN c.roles "
            "RETURN DISTINCT c.id ORDER BY c.id", {"fid": fort})]
        world_cids = [r[0] for r in _rows(
            conn,
            "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "AND NOT 'Player' IN c.roles "
            "RETURN c.id ORDER BY c.id LIMIT 60")]
        pool = list(dict.fromkeys(fort_cids + world_cids))
        named_pool = []
        for cid in pool:
            nm_r = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
            nm_s = (nm_r[0][0] if nm_r else "") or ""
            if nm_s and not nm_s.lower().startswith(("a ", "an ", "the ")):
                named_pool.append(cid)
        check("setup: at least 8 living named NPCs", len(named_pool) >= 8,
              str(len(named_pool)))
        if len(named_pool) < 8:
            return finish()

        T1, T2, A, V, N1, R_A1, R_A2, R_A3 = named_pool[:8]
        for c in (T1, T2, A, V, N1, R_A1, R_A2, R_A3):
            nk.ensure_knows_name(conn, pid, c, "met", now_abs)

        # ---- B1-B5: belief carry-over when an unknown doer is named --------
        print("\nB. Belief carry-over on unknown-doer upgrade")
        set_score(pid, T1, "TRUST_OF", 85)
        set_score(pid, T2, "TRUST_OF", 85)

        def _mk_unk(tag, offset):
            return deeds.record(
                conn, "theft", A, victim_id=V, fort_id=fort, county_id=county,
                minute=t0 + offset, crime_key="theft", deed_id=f"deed_df_{tag}")

        # B1: told_unknown -> disbelieved -> told -> still disbelieved
        d_b1 = _mk_unk("b1", 1)
        deeds.learn(conn, pid, d_b1, "told_unknown", t0 + 1, source=T1,
                    feel=False, queue=False)
        deeds.set_belief(conn, pid, d_b1, "disbelieved", feel=False)
        deeds.learn(conn, pid, d_b1, "told", t0 + 2, source=T2,
                    feel=False, queue=False)
        e_b1 = edge_info(pid, d_b1)
        check("B1 player told_unknown marked disbelieved -> told doer -> still disbelieved",
              bool(e_b1) and e_b1["via"] == "told" and e_b1["belief"] == "disbelieved",
              str(e_b1))

        # B2: told_unknown -> believed -> told -> still believed
        d_b2 = _mk_unk("b2", 3)
        deeds.learn(conn, pid, d_b2, "told_unknown", t0 + 3, source=T1,
                    feel=False, queue=False)
        deeds.set_belief(conn, pid, d_b2, "believed", feel=False)
        deeds.learn(conn, pid, d_b2, "told", t0 + 4, source=T2,
                    feel=False, queue=False)
        e_b2 = edge_info(pid, d_b2)
        check("B2 player told_unknown marked believed -> told doer -> still believed",
              bool(e_b2) and e_b2["via"] == "told" and e_b2["belief"] == "believed",
              str(e_b2))

        # B3: told_unknown undecided (heard) -> told -> resolved afresh, via == 'told'
        d_b3 = _mk_unk("b3", 5)
        deeds.learn(conn, pid, d_b3, "told_unknown", t0 + 5, source=T1,
                    feel=False, queue=False)
        e_b3_pre = edge_info(pid, d_b3)
        deeds.learn(conn, pid, d_b3, "told", t0 + 6, source=T2,
                    feel=False, queue=False)
        e_b3 = edge_info(pid, d_b3)
        check("B3 player told_unknown undecided (heard) -> told -> resolved afresh, via is told",
              bool(e_b3_pre) and e_b3_pre["belief"] == "heard"
              and bool(e_b3) and e_b3["via"] == "told"
              and e_b3["belief"] in deeds.BELIEF_W,
              f"pre={e_b3_pre} post={e_b3}")

        # B4: marked disbelieved -> player SEES it ('saw') -> certain
        d_b4 = _mk_unk("b4", 7)
        deeds.learn(conn, pid, d_b4, "told_unknown", t0 + 7, source=T1,
                    feel=False, queue=False)
        deeds.set_belief(conn, pid, d_b4, "disbelieved", feel=False)
        deeds.learn(conn, pid, d_b4, "saw", t0 + 8, feel=False, queue=False)
        e_b4 = edge_info(pid, d_b4)
        check("B4 player marked disbelieved -> saw -> certain",
              bool(e_b4) and e_b4["via"] == "saw" and e_b4["belief"] == "certain",
              str(e_b4))

        # B5: NPC disbelieved -> told doer -> NOT forced to stay disbelieved
        d_b5 = _mk_unk("b5", 9)
        set_score(N1, T2, "TRUST_OF", 90)
        deeds.learn(conn, N1, d_b5, "told_unknown", t0 + 9, source=T1,
                    feel=False, queue=False)
        deeds.set_belief(conn, N1, d_b5, "disbelieved", feel=False)
        e_b5_pre = edge_info(N1, d_b5)
        deeds.learn(conn, N1, d_b5, "told", t0 + 10, source=T2,
                    feel=False, queue=False)
        e_b5 = edge_info(N1, d_b5)
        check("B5 NPC marked disbelieved -> told doer -> not forced to stay disbelieved",
              bool(e_b5_pre) and e_b5_pre["belief"] == "disbelieved"
              and bool(e_b5) and e_b5["via"] == "told"
              and e_b5["belief"] != "disbelieved",
              f"pre={e_b5_pre} post={e_b5}")

        # ---- W1-W2: word parties and FAR until expiry ----------------------
        print("\nW. Word parties and FAR expiry")
        check("W1 _word_parties returns first subject for grievance_lapsing and empty set for other kinds",
              word._word_parties({"kind": "grievance_lapsing", "subjects": ["a", "b"]}) == {"a"}
              and word._word_parties({"kind": "inquiry_cold", "subjects": ["a", "b"]}) == set()
              and word._word_parties({"kind": "deed_report", "subjects": ["a", "b"]}) == set()
              and word._word_parties({"kind": "", "subjects": ["a", "b"]}) == set())

        at_far = now_abs - word.FAR_WRITE_DELAY_MIN - 60
        ev_past = word.send_word(
            conn, facts=["A matter past its hour."], subjects=[A],
            origin_id=fort, scope=word.FAR, kind="grievance_lapsing",
            sender=T1, at_minute=at_far, until=now_abs - 10)
        ev_fut = word.send_word(
            conn, facts=["A matter still before its hour."], subjects=[V],
            origin_id=fort, scope=word.FAR, kind="grievance_lapsing",
            sender=T1, at_minute=at_far, until=now_abs + 1440)
        with word._LOCK:
            draft_before = set(word._drafting)
            queue_before = len(word._to_draft)
        word._far_scan(conn, pid, now_abs)
        with word._LOCK:
            draft_after = set(word._drafting)
            queue_after = list(word._to_draft[queue_before:])
            # Clean any queued draft entries created by this check
            del word._to_draft[queue_before:]
            word._drafting.difference_update(draft_after - draft_before)
        st_past = ((word._load(conn, ev_past) or {}).get("word") or {}).get("state") if ev_past else ""
        st_fut = ((word._load(conn, ev_fut) or {}).get("word") or {}).get("state") if ev_fut else ""
        past_drafted = (ev_past in draft_after) or any(ev_past in evs for _s, evs, _p in queue_after)
        check("W2 FAR pending word past until is lapsed with no draft; future until is not lapsed",
              bool(ev_past) and bool(ev_fut)
              and st_past == "lapsed" and not past_drafted
              and st_fut == "pending",
              f"ev_past={ev_past}({st_past},drafted={past_drafted}) ev_fut={ev_fut}({st_fut})")

        # ---- R1-R3: public_record doom phrasing, mercy, and chancellor moot -
        print("\nR. Public record phrasing and own moot")
        hall_r = _rows(
            conn,
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..3]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1",
            {"f": fort})
        hall_room = hall_r[0][0] if hall_r else ""

        # R1: doom key in _RECORD_DOOM -> line ends with that table's phrase, not raw key
        doom_key = "gaol"
        want_phrase = deeds_api._RECORD_DOOM[doom_key]
        k_r1_id = je.mint_case(
            conn, "df_r1_case", "theft", R_A1, accuser_id=V, victim_id=V,
            fort_id=fort, county_id=county, minted_minute=t0 + 20,
            court="hall", state="accused")
        w_r1 = tc.witness_judgement(
            conn, "ev_moot_df_r1", je.case_of(conn, k_r1_id), doom_key,
            pid, now_abs - 300, {pid: hall_room} if hall_room else {}, hall_room)
        rec_r1 = deeds_api.public_record(conn, pid, R_A1)
        hit_r1 = next((r for r in rec_r1 if w_r1 and r["deed_id"] == w_r1["deed"]), None)
        check("R1 public_record ends with _RECORD_DOOM phrase, not the raw key",
              bool(hit_r1)
              and hit_r1["line"].endswith(f": {want_phrase}.")
              and not hit_r1["line"].endswith(f": {doom_key}."),
              f"hit={hit_r1} want={want_phrase}")

        # R2: mercy reading -> line starting 'Pardoned of '
        k_r2_id = je.mint_case(
            conn, "df_r2_case", "theft", R_A2, accuser_id=V, victim_id=V,
            fort_id=fort, county_id=county, minted_minute=t0 + 21,
            court="hall", state="accused")
        w_r2 = tc.witness_judgement(
            conn, "ev_moot_df_r2", je.case_of(conn, k_r2_id), "pardon",
            pid, now_abs - 200, {pid: hall_room} if hall_room else {}, hall_room)
        rec_r2 = deeds_api.public_record(conn, pid, R_A2)
        hit_r2 = next((r for r in rec_r2 if w_r2 and r["deed_id"] == w_r2["deed"]), None)
        check("R2 mercy reading gives a line starting 'Pardoned of '",
              bool(hit_r2) and hit_r2["line"].startswith("Pardoned of "),
              str(hit_r2))

        # R3: doom at a moot of the lord's own county spoken with the CHANCELLOR as actor -> 'at your moot'
        chan = om.seat_holder(conn, pid, "chancellor")
        if not chan or chan in (pid, R_A3):
            chan = next((c for c in named_pool if c not in (pid, R_A3)), T1)
        nk.ensure_knows_name(conn, pid, chan, "met", now_abs)
        k_r3_id = je.mint_case(
            conn, "df_r3_case", "assault", R_A3, accuser_id=V, victim_id=V,
            fort_id=fort, county_id=county, minted_minute=t0 + 22,
            court="hall", state="accused")
        w_r3 = tc.witness_judgement(
            conn, "ev_moot_df_r3", je.case_of(conn, k_r3_id), "stocks",
            chan, now_abs - 100, {pid: hall_room} if hall_room else {}, hall_room)
        if w_r3 and not deeds.via_of(conn, pid, w_r3["deed"]):
            deeds.learn(conn, pid, w_r3["deed"], "moot", now_abs - 100,
                        feel=False, queue=False)
        rec_r3 = deeds_api.public_record(conn, pid, R_A3)
        hit_r3 = next((r for r in rec_r3 if w_r3 and r["deed_id"] == w_r3["deed"]), None)
        check("R3 own-county moot doom spoken by the chancellor still reads 'at your moot'",
              bool(hit_r3) and "at your moot" in hit_r3["line"],
              str(hit_r3))
    finally:
        del conn
        db.close()
    finish()


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
