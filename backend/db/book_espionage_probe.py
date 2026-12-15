"""book_espionage_probe.py - Epic 2.5 Wave 3a Slice S3 verification probe.

Tests:
  A. Silent Spy Chest Theft (spy_staff._do_steal on player-held title):
     deducts TitleNode.gold silently, credits agent purse (coin conserved), writes ZERO
     'Silver missing from the chest' LedgerNode, records 'theft' deed + case_trail.
  B. Rare Insider / Stolen-Key Chest Pilfering (book_espionage.step_insider_pilfer):
     honest steward NEVER pilfers; deceitful smith-copied key-holder silently pilfers
     within 5-12% / <=240d / floor>=120d, zero LedgerNode, records 'theft' deed with
     ('treasury_pilfer', tid) + case_trail naming key-holder clues; weekly idempotent.
  C. Rival Book Copying & Carrier Delivery (copy_rival_book + spy_staff 'copy_book'):
     zero instant telepathy before delivery; after carrier commit + sync, mints physical
     rival_copy ItemNode (Law #10 non-null strings) and lifts realm_knowledge.report_of;
     keep_book_defense hardens odds/catch risk with captain watch + locked doors.
  D. In-Person Room Copy & Steal (steal_or_copy_in_room):
     unseen copy mints rival_copy without stealing original; steal runs sneak_state
     theft_witness_check, records 'theft' deed with ('statecraft_book', book_type, tid),
     lays case_trail when caught, moves book to satchel and lifts realm_knowledge.
  E. Optional Road-Carry Leak Risk (cutpurse, travel_events bandit loss, dungeon.capture):
     market cutpurse lifts carried book unnoticed & writes stolen_notice (consumed once);
     bandit ambush defeat strips carried book; dungeon.capture seizes carried book to
     captor and feeds realm_knowledge.report_of intel snapshot of the player's title.

Run through the runner:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe book_espionage_probe
"""
import datetime
import json
import os
import shutil
import sys
import tempfile

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""), flush=True)


def _gold_title(conn, tid):
    r = ph.rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": tid})
    return int(r[0][0]) if r else 0


def _gold_char(conn, cid):
    r = ph.rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})
    return int(r[0][0]) if r else 0


def _ledger_count(conn, tid, needle=""):
    rows = ph.rows(conn, "MATCH (l:LedgerNode) WHERE l.title_id = $t RETURN l.id, l.lines", {"t": tid})
    if not needle:
        return len(rows)
    return sum(1 for _i, lines in rows if needle in str(lines or ""))


def _mint_carried_book(conn, owner_cid, tid, book_type, iid, name):
    vk = "muster_roll" if book_type == "muster_roll" else "ledger_book"
    blob = {"kind": "statecraft_book", "book_type": book_type, "visual_kind": vk,
            "unsellable": True, "title_id": tid, "kept": "carried", "carrier": owner_cid}
    conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": iid})
    conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: 0, bonus: 'statecraft_book', blob: $b})",
                 {"id": iid, "n": name, "b": json.dumps(blob)})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)",
                 {"c": owner_cid, "i": iid})
    return iid


def _mint_placed_book(conn, owner_cid, tid, room_id, book_type, iid, name):
    vk = "muster_roll" if book_type == "muster_roll" else "ledger_book"
    blob = {"kind": "statecraft_book", "book_type": book_type, "visual_kind": vk,
            "unsellable": True, "title_id": tid, "kept": room_id,
            "placed": {"room": room_id, "spot": "table", "x": None, "z": None, "by_cid": owner_cid, "at_min": 0}}
    conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": iid})
    conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: 0, bonus: 'statecraft_book', blob: $b})",
                 {"id": iid, "n": name, "b": json.dumps(blob)})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)",
                 {"c": owner_cid, "i": iid})
    conn.execute("MATCH (i:ItemNode {id: $i}), (r:LocationNode {id: $r}) CREATE (i)-[:ITEM_AT]->(r)",
                 {"i": iid, "r": room_id})
    return iid


def _pick_rival(conn, om, P, Ptop, Pfort):
    g = om._graph(conn)
    mine = set(om._subtree(g, Ptop)) if Ptop else set()
    for tid in sorted(g["tier"]):
        h = g["holder"].get(tid) or ""
        if not h or h == P or tid in mine or om._realm_top(g, tid) != tid:
            continue
        f = om._seat_fort(conn, h) or ""
        if f and f != Pfort:
            return tid, h, f
    return "", "", ""


def _any_room_in_fort(conn, fort_id):
    r = ph.rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..4]->(rm:LocationNode) "
                      "WHERE rm.type = 'Room' RETURN rm.id ORDER BY rm.id LIMIT 1", {"f": fort_id})
    return r[0][0] if r else ""


def _mk_soul(conn, pg, fort, tag, *, traits=(), intrigue=10, roles=None):
    cid = f"ch_probe_be_{tag}"
    pg.insert_placeholder_chars(conn, [{"char_id": cid, "name": f"Probe {tag}",
                                        "dob": datetime.date(1036, 3, 3),
                                        "gender": "Male", "roles": list(roles or ["Courtier"])}])
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $t, c.hidden_traits = [], "
                 "c.is_dead = false, c.intrigue = $i", {"c": cid, "t": list(traits), "i": int(intrigue)})
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": cid, "l": fort})
    return cid


def run():
    src = ph.resolve_src_db(_BACKEND)
    own_tmp = False
    work = os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
    if not work:
        work = tempfile.mkdtemp(prefix="book_espionage_probe_")
        own_tmp = True
    db = conn = None
    try:
        path = ph.fresh_world(work, src, "be_world")
        db, conn = ph.open_world(path)
        from db import (book_espionage as be, captain, carriers, case_trail, cutpurse as cp,
                        deeds, diplomacy, drama_engine, dungeon, finance_audit as fa,
                        finance_engine as fe, knights, officer_missions as om,
                        placeholder_generator as pg, post_engine as pe, realm_knowledge as rk,
                        sneak_state as sn, spy_staff as ss, travel_events as te,
                        treasury_chest as tc, war_engine as we)
        drama_engine.ensure_schema(conn)
        pe.ensure_schema(conn)
        deeds.ensure_schema(conn)
        rk.ensure_schema(conn)
        we.configure(conn)

        P, Pfort = ph.world_ids(conn)
        g = om._graph(conn)
        Ptop = om._top_title_of(g, P)
        T2, R2, F2 = _pick_rival(conn, om, P, Ptop, Pfort)
        check("setup: found player title and foreign rival with distinct seat fort",
              bool(P and Ptop and Pfort and T2 and R2 and F2), str((P, Ptop, Pfort, T2, R2, F2)))
        day0 = rk.today_ord(conn)
        day = day0 + 21  # past Week-1 quiet_seat window

        # Ensure player chest & known silver
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 2400", {"t": Ptop})
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1850", {"t": T2})
        tc.ensure_chest(conn, Ptop)
        tc.reconcile(conn, Ptop)

        # ============================================================== A. Silent Spy Chest Theft
        from db import statecraft_books as sb
        sb.save_state(conn, {"book_bal": {}, "discovered_recent": [], "stolen_notice": {}})
        sb.book_balance_of(conn, Ptop, now_day=day)
        spy_c = _mk_soul(conn, pg, F2, "foreign_thief", traits=["Deceitful"], intrigue=14)
        st = fe._load_state(conn)
        ss._ensure(st)
        gold_before = _gold_title(conn, Ptop)
        spy_g0 = _gold_char(conn, spy_c)
        led_before = _ledger_count(conn, Ptop)
        ag = {"id": "sag_probe_steal", "owner_pid": R2, "title_id": T2, "cid": spy_c,
              "target_tid": Ptop, "dest_fort": Pfort, "home_fort": F2, "task": "steal", "loot_d": 0}
        facts, _pl = ss._do_steal(conn, st, ag, "success", day, P, 14)
        loot = int(ag["loot_d"])
        check("A.1 _do_steal on player title deducts TitleNode.gold & conserves coin",
              loot > 0 and _gold_title(conn, Ptop) == gold_before - loot and _gold_char(conn, spy_c) == spy_g0 + loot,
              str((loot, gold_before, _gold_title(conn, Ptop), spy_g0, _gold_char(conn, spy_c))))
        check("A.2 _do_steal on player title writes ZERO 'Silver missing from the chest' LedgerNode",
              _ledger_count(conn, Ptop, "Silver missing from the chest") == 0 and _ledger_count(conn, Ptop) == led_before,
              str((_ledger_count(conn, Ptop), led_before)))
        drows = ph.rows(conn, "MATCH (d:Deed) WHERE d.ref_id = $r AND d.kind = 'theft' RETURN d.id ORDER BY d.id",
                        {"r": ag["id"]})
        steal_did = drows[0][0] if drows else ""
        tr_steal = case_trail.trail_of(conn, steal_did) if steal_did else {}
        check("A.3 _do_steal records 'theft' deed with chest_short case_trail",
              bool(steal_did) and tr_steal.get("spec") == "chest_short"
              and (tr_steal.get("means") or {}).get("title_id") == Ptop,
              str((steal_did, tr_steal)))
        orig_ss_h01 = ss.h01
        try:
            ss.h01 = lambda _k: 0.99  # deterministic catch (skip turn)
            caught_res = ss._catch_agent(conn, st, ag, g, day, P, [], {})
        finally:
            ss.h01 = orig_ss_h01
        bb_after_catch = sb.book_balance_of(conn, Ptop, now_day=day)
        check("A.4 caught spy returning unreconciled silent loot keeps book_balance_d == actual_gold (0 phantom shortfall)",
              caught_res == "caught" and _gold_title(conn, Ptop) == gold_before
              and bb_after_catch["bal_d"] == gold_before,
              str((caught_res, _gold_title(conn, Ptop), gold_before, bb_after_catch)))

        # ============================================================== B. Rare Insider Pilfering
        # Make seated steward strictly honest and remove any other key-holders first
        stw = om.seat_holder(conn, P, "steward") or ""
        if stw:
            conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Honest', 'Just', 'Pious'], "
                         "c.hidden_traits = []", {"c": stw})
            fst = fe._load_state(conn)
            fst.setdefault("steward", {})[Ptop] = {"cid": stw, "stw": 12, "honest": True, "honest_cid": stw}
            fe._save_state(conn, fst)
        # Also make chancellor honest if holding key
        ch = om.seat_holder(conn, P, "chancellor") or ""
        if ch:
            conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Honest', 'Just', 'Pious'], "
                         "c.hidden_traits = []", {"c": ch})
        orig_h01 = be.h01
        try:
            be.h01 = lambda _k: 0.001
            # Test 1: Only honest officers hold keys -> NEVER pilfers
            conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 2000", {"t": Ptop})
            g0 = _gold_title(conn, Ptop)
            res_honest = be.step_insider_pilfer(conn, day)
            check("B.1 honest steward/officers NEVER pilfer even on minimum roll",
                  len(res_honest.get("pilfered") or []) == 0 and _gold_title(conn, Ptop) == g0,
                  str(res_honest))
            # Test 2: Deceitful courtier with smith-copied chest key -> pilfers silently next week
            knave = _mk_soul(conn, pg, Pfort, "knave_key", traits=["Deceitful", "Greedy"], intrigue=12)
            key_id = tc.secret_copy(conn, Ptop, knave, now_min=day * 1440)
            check("B.2 secret smith-copied chest key minted for deceitful knave", bool(key_id), str(key_id))
            kg0 = _gold_char(conn, knave)
            led0 = _ledger_count(conn, Ptop)
            res_pilf = be.step_insider_pilfer(conn, day + 7)
            p_list = res_pilf.get("pilfered") or []
            p0 = p_list[0] if p_list else {}
            amt_p = int(p0.get("amount_d") or 0)
            check("B.3 deceitful stolen-key holder pilfers silently within cap/floor bounds",
                  len(p_list) == 1 and p0.get("thief_cid") == knave and 1 <= amt_p <= be.PILFER_MAX_D
                  and _gold_title(conn, Ptop) == g0 - amt_p and _gold_title(conn, Ptop) >= be.PILFER_FLOOR_D
                  and _gold_char(conn, knave) == kg0 + amt_p and _ledger_count(conn, Ptop) == led0,
                  str((p0, _gold_title(conn, Ptop), _gold_char(conn, knave), led0)))
            did_p = p0.get("deed_id") or ""
            deed_p = deeds.get(conn, did_p) if did_p else {}
            tr_p = case_trail.trail_of(conn, did_p) if did_p else {}
            check("B.4 pilfer mints theft deed with ('treasury_pilfer', tid) facts & key-holder case_trail",
                  bool(did_p) and "treasury_pilfer" in (deed_p.get("facts") or [])
                  and Ptop in (deed_p.get("facts") or [])
                  and tr_p.get("spec") == "chest_short"
                  and knave in ((tr_p.get("means") or {}).get("holders") or []),
                  str((deed_p, tr_p)))
            res_dup = be.step_insider_pilfer(conn, day + 8)
            check("B.5 step_insider_pilfer is idempotent within the same week",
                  res_dup.get("skipped") == "already_run" and not res_dup.get("pilfered"),
                  str(res_dup))
        finally:
            be.h01 = orig_h01

        # ============================================================== C. Rival Book Copying & Carrier Delivery
        conn.execute("MATCH (g:GameState) SET g.knowledge_state = ''")
        rk.invalidate()
        spy_src = _mk_soul(conn, pg, F2, "player_spy", traits=["Schemer"], intrigue=14)
        res_cp = be.copy_rival_book(conn, P, T2, "ledger", day + 10, via="spy",
                                    source_cid=spy_src, from_fort=F2, to_fort=Pfort)
        check("C.1 spy copy_rival_book dispatches via carrier with zero instant telepathy",
              bool(res_cp.get("ok")) and bool(res_cp.get("carrier_id")) and not res_cp.get("delivered")
              and rk.report_of(conn, P, T2, day + 10) is None,
              str((res_cp, rk.report_of(conn, P, T2, day + 10))))
        # Deliver carrier to player
        car_id = res_cp["carrier_id"]
        arr_day = int(res_cp.get("arrive_day") or (day + 15))
        carriers.daily_step(conn, arr_day)
        carriers.commit_carrier(conn, car_id, P, how="told", day_ord=arr_day)
        minted = be.sync_delivered_copies(conn, arr_day)
        rc_iid = minted[0]["item_id"] if minted else ""
        row_rc = ph.rows(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
                               "RETURN i.id, i.name, i.bonus, i.blob", {"c": P, "i": rc_iid}) if rc_iid else []
        rc_blob = json.loads(row_rc[0][3]) if row_rc else {}
        rep_after = rk.report_of(conn, P, T2, arr_day)
        check("C.2 after delivery, physical rival_copy minted (Law #10 non-null) & realm_knowledge lifted",
              bool(row_rc) and all(x is not None for x in row_rc[0])
              and row_rc[0][2] == "statecraft_book" and rc_blob.get("book_type") == "rival_copy"
              and rc_blob.get("visual_kind") == "rival_copy" and rc_blob.get("unsellable") is True
              and rc_blob.get("source_tid") == T2 and rc_blob.get("copy_kind") == "ledger"
              and isinstance(rep_after, dict) and rep_after.get("fresh")
              and int((rep_after.get("figures") or {}).get("gold", -1)) == _gold_title(conn, T2),
              str((row_rc, rep_after)))

        # Spy staff 'copy_book' task (muster_roll) + keep_book_defense
        st2 = fe._load_state(conn)
        ss._ensure(st2)
        ag_cb = {"id": "sag_probe_cb", "owner_pid": P, "title_id": Ptop, "cid": spy_src,
                 "target_tid": T2, "dest_fort": F2, "home_fort": Pfort, "task": "copy_book", "task_sub": "muster_roll"}
        st2["spy_agents"][ag_cb["id"]] = ag_cb
        _f_cb, pl_cb = ss._do_copy_book(conn, st2, ag_cb, "success", arr_day + 1, g, R2)
        car_cb = ss._agent_report(conn, st2, ag_cb, arr_day + 1, "success", _f_cb, pl_cb)
        carriers.commit_carrier(conn, car_cb["id"], P, how="told", day_ord=arr_day + 5)
        ss._sync_reports(conn, st2, arr_day + 5)
        mr_iid = f"rcopy_{P}_{T2}_muster_roll_{arr_day + 1}"
        mr_row = ph.rows(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.blob",
                         {"c": P, "i": mr_iid})
        rep_mr = rk.report_of(conn, P, T2, arr_day + 5)
        check("C.3 spy_staff copy_book (muster_roll) mints rival_copy on delivery & preserves ledger gold",
              bool(mr_row) and json.loads(mr_row[0][0]).get("copy_kind") == "muster_roll"
              and rep_mr is not None and "mil" in rep_mr["figures"] and "gold" in rep_mr["figures"],
              str((bool(mr_row), rep_mr)))

        # Keep defense: captain watch + locked doors contest foreign spy copying
        captain.set_watch(conn, Ptop, "lax")
        chest_room = fa.chest_room(conn, Ptop)
        if chest_room:
            conn.execute("MATCH (r:LocationNode {id: $r})-[e:CONNECTS_TO]->(o:LocationNode) SET e.locked = false",
                         {"r": chest_room})
            conn.execute("MATCH (o:LocationNode)-[e:CONNECTS_TO]->(r:LocationNode {id: $r}) SET e.locked = false",
                         {"r": chest_room})
        def_lax = be.keep_book_defense(conn, Ptop, "ledger")
        captain.set_watch(conn, Ptop, "hard")
        if chest_room:
            conn.execute("MATCH (r:LocationNode {id: $r})-[e:CONNECTS_TO]->(o:LocationNode) SET e.locked = true",
                         {"r": chest_room})
            conn.execute("MATCH (o:LocationNode)-[e:CONNECTS_TO]->(r:LocationNode {id: $r}) SET e.locked = true",
                         {"r": chest_room})
        def_hard = be.keep_book_defense(conn, Ptop, "ledger")
        check("C.4 keep_book_defense raises odds_penalty & catch_bonus under hard watch + locked door",
              def_hard["odds_penalty"] > def_lax["odds_penalty"] and def_hard["catch_bonus"] > def_lax["catch_bonus"],
              str((def_lax, def_hard)))

        # ============================================================== D. In-Person Room Copy & Steal
        room_t2 = _any_room_in_fort(conn, F2) or _any_room_in_fort(conn, Pfort)
        byst = _mk_soul(conn, pg, F2, "bystander_room", traits=["Brave"], intrigue=8)
        rival_book_id = _mint_placed_book(conn, R2, T2, room_t2, "ledger", f"ledger_{T2}", f"Ledger of {T2}")
        orig_sn_h01 = sn.h01
        try:
            sn.h01 = lambda _k: 0.0  # guarantee bystander sees theft!
            sn.clear_sneaking(conn, P, reason="probe")
            evs_out = []
            res_st = be.steal_or_copy_in_room(
                conn, P, rival_book_id, mode="steal", day_ord=arr_day + 6,
                room_id=room_t2, locations={byst: room_t2, P: room_t2},
                now_min=(arr_day + 6) * 1440 + 720, events_out=evs_out,
            )
            st_deed = deeds.get(conn, res_st.get("deed_id") or "") if res_st.get("deed_id") else {}
            owner_now = ph.rows(conn, "MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN c.id",
                                {"i": rival_book_id})
            at_now = ph.rows(conn, "MATCH (i:ItemNode {id: $i})-[:ITEM_AT]->(l:LocationNode) RETURN l.id",
                             {"i": rival_book_id})
            check("D.1 in-person room steal triggers theft_witness_check, records theft deed & transfers book",
                  bool(res_st.get("ok")) and bool(res_st.get("caught")) and bool(res_st.get("deed_id"))
                  and st_deed.get("kind") == "theft" and "statecraft_book" in (st_deed.get("facts") or [])
                  and T2 in (st_deed.get("facts") or [])
                  and owner_now and owner_now[0][0] == P and not at_now,
                  str((res_st, st_deed, owner_now, at_now)))
        finally:
            sn.h01 = orig_sn_h01

        # ============================================================== E. Road-Carry Leak Risk
        # E1. Cutpurse market lift (unnoticed -> stolen_notice)
        town_rows = ph.rows(conn, "MATCH (s:LocationNode) WHERE s.type IN ['Town', 'City'] RETURN s.id ORDER BY s.id LIMIT 1")
        sid = town_rows[0][0] if town_rows else Pfort
        cut_book = _mint_carried_book(conn, P, Ptop, "ledger", f"ledger_carry_cut_{Ptop}", "Lord's Ledger")
        crowd_locs = {P: sid}
        for idx in range(cp.CROWD_MIN):
            c_st = _mk_soul(conn, pg, F2, f"crowd_{idx}", roles=["Peasant"])
            crowd_locs[c_st] = sid
        orig_h01 = be.h01
        orig_wet = cp._wet
        try:
            be.h01 = lambda _k: 0.001
            cp._wet = lambda *_a, **_k: 0
            lift = be.cutpurse_book_lift(conn, sid, crowd_locs, P, (arr_day + 7) * 1440 + 660, arr_day + 7, 22)
            notices = be.pop_stolen_notices(conn, P)
            notices2 = be.pop_stolen_notices(conn, P)
            new_owner = ph.rows(conn, "MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN c.id", {"i": cut_book})
            check("E.1 crowd cutpurse lifts carried book unnoticed & records one-shot stolen_notice",
                  lift is not None and lift.get("item_id") == cut_book
                  and new_owner and new_owner[0][0] == lift["thief"] and new_owner[0][0] != P
                  and len(notices) >= 1 and "satchel" in notices[0].lower() and notices2 == [],
                  str((lift, notices, notices2, new_owner)))
        finally:
            be.h01 = orig_h01
            cp._wet = orig_wet

        # E2. Bandit ambush defeat strips carried book
        bandit_book = _mint_carried_book(conn, P, Ptop, "muster_roll", f"muster_carry_bandit_{Ptop}", "Lord's Muster Roll")
        orig_h01 = be.h01
        try:
            be.h01 = lambda _k: 0.001
            j_fake = {"kind": "party", "leader": P, "party": {"leader": P, "members": [P]},
                      "provisions": 20, "mode": "ride", "itinerary": [{"leg": 1, "from": Pfort, "to": F2}]}
            ev_fake = {"etype": "bandits", "key": "probe_bandit_book_1", "leg": 1, "band": 8, "win": False}
            res_b = te.resolve(conn, j_fake, ev_fake, "stand")
            still_there = ph.rows(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id", {"i": bandit_book})
            check("E.2 bandit ambush defeat strips carried statecraft book & narrates loss",
                  not still_there and any("Muster Roll" in str(e) for e in (res_b.get("effects") or [])),
                  str((still_there, res_b.get("effects"))))
        finally:
            be.h01 = orig_h01

        # E3. Dungeon capture seizes carried book & feeds captor realm_knowledge intel
        cap_book = _mint_carried_book(conn, P, Ptop, "ledger", f"ledger_carry_cap_{Ptop}", "Lord's Seat Ledger")
        conn.execute("MATCH (g:GameState) SET g.knowledge_state = ''")
        rk.invalidate()
        check("E.3a captor starts without report_of on player title",
              rk.report_of(conn, R2, Ptop, arr_day + 8) is None)
        ok_cap = dungeon.capture(conn, P, T2, arr_day + 8, "battle")
        cap_owner = ph.rows(conn, "MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN c.id", {"i": cap_book})
        cap_rep = rk.report_of(conn, R2, Ptop, arr_day + 8)
        check("E.3b dungeon.capture seizes carried book to captor & feeds captor realm_knowledge intel",
              bool(ok_cap) and cap_owner and cap_owner[0][0] == R2
              and isinstance(cap_rep, dict) and cap_rep.get("fresh")
              and int((cap_rep.get("figures") or {}).get("gold", -1)) == _gold_title(conn, Ptop),
              str((ok_cap, cap_owner, cap_rep, _gold_title(conn, Ptop))))

        ph.assert_single_identity()
        print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
        return 0 if not FAILED else 1
    finally:
        if db is not None and conn is not None:
            ph.close_world(db, conn)
        if own_tmp and work and os.path.isdir(work):
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(run())
