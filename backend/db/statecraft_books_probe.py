"""statecraft_books_probe.py — Epic 2.5 Wave 3a Slice S1 verification:
physical Ledger/Muster Roll mint/reconcile/retire + Law #10 non-null strings,
room_items visual_kind + hidden_by filter, non-live Book Balance vs silent theft,
treasury_chest.compare_and_count discovery, bounced-bill discovery, and honest vs
dishonest steward monthly chest reconciliation."""
import json
import os
import shutil
import sys
import tempfile

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import council_engine as ce, finance_engine as fe, officer_missions as om  # noqa: E402
from db import probe_fixtures as pf, probe_harness as ph, purse, room_items as ri  # noqa: E402
from db import statecraft_books as sb, treasury_chest as tc  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


def _one(conn, q, p=None):
    r = ph.rows(conn, q, p)
    return r[0] if r else None


def _ensure_keep_rooms(conn, fort_id):
    rooms = tc._fort_rooms(conn, fort_id)
    roles = {(b.get("room_role") or b.get("plan_key") or "") for _r, _n, b in rooms}
    if "steward_room" not in roles or "war_room" not in roles or "treasury" not in roles:
        pf.create_cypher(conn, "CREATE (k:LocationNode {id: 'sb_keep', name: 'Probe Keep', type: 'Structure', blob: '{}'})")
        pf.create_cypher(conn, "CREATE (r1:LocationNode {id: 'sb_steward', name: 'Steward Room', type: 'Room', blob: '{\"room_role\":\"steward_room\"}'})")
        pf.create_cypher(conn, "CREATE (r2:LocationNode {id: 'sb_war', name: 'War Room', type: 'Room', blob: '{\"room_role\":\"war_room\"}'})")
        pf.create_cypher(conn, "CREATE (r3:LocationNode {id: 'sb_treas', name: 'Treasury', type: 'Room', blob: '{\"room_role\":\"treasury\"}'})")
        conn.execute(
            "MATCH (f:LocationNode {id: $f}), (k:LocationNode {id: 'sb_keep'}), "
            "(r1:LocationNode {id: 'sb_steward'}), (r2:LocationNode {id: 'sb_war'}), (r3:LocationNode {id: 'sb_treas'}) "
            "CREATE (f)-[:CONTAINS]->(k), (k)-[:CONTAINS]->(r1), (k)-[:CONTAINS]->(r2), (k)-[:CONTAINS]->(r3)",
            {"f": fort_id},
        )
    return tc._fort_rooms(conn, fort_id)


def run(conn):
    fe.ensure_schema(conn)
    sb.ensure_schema(conn)
    sb.ensure_schema(conn)  # idempotent
    cols = {r[1] for r in ph.rows(conn, "CALL table_info('GameState') RETURN *")}
    check("1a GameState.statecraft_books column exists", "statecraft_books" in cols, str(sorted(cols)))

    # Discovery cap & stolen_notice round-trip
    for idx in range(12):
        sb.record_discovery(conn, "chest_shortfall", "t_cap", idx * 10, f"note {idx}", day_ord=732000 + idx)
    st_cap = sb.load_state(conn)
    check("1b discovered_recent capped to last 8 entries",
          len(st_cap["discovered_recent"]) == 8 and st_cap["discovered_recent"][0]["amount_d"] == 40
          and st_cap["discovered_recent"][-1]["amount_d"] == 110, str(len(st_cap["discovered_recent"])))
    sb.save_state(conn, {"book_bal": {}, "discovered_recent": [], "stolen_notice": {}})

    pid = _one(
        conn,
        "MATCH (p:Character) WHERE 'Player' IN p.roles "
        "RETURN p.id ORDER BY p.id LIMIT 1",
    )[0]
    tid = fe.top_title_id(conn, pid, is_player=True)
    sb.add_stolen_notice(conn, pid, "Your ledger was lifted in the crowd.")
    notes = sb.pop_stolen_notices(conn, pid)
    check("1c stolen_notice push/pop round-trip", notes == ["Your ledger was lifted in the crowd."] and sb.pop_stolen_notices(conn, pid) == [])

    fort_id = str(fe._seat_fort(conn, tid) or "")
    _ensure_keep_rooms(conn, fort_id)
    lid, mid = sb.book_id("ledger", tid), sb.book_id("muster_roll", tid)
    conn.execute("MATCH (i:ItemNode) WHERE i.id IN $ids DETACH DELETE i", {"ids": [lid, mid]})
    r1 = sb.reconcile_ruler(conn, pid)
    r2 = sb.reconcile_ruler(conn, pid)
    books = {b["id"]: b for b in sb.books_for_title(conn, tid)}
    check("2a reconcile_ruler mints ledger_<tid> & muster_<tid> idempotently",
          lid in (r1.get(tid) or {}).get("minted", []) and mid in (r1.get(tid) or {}).get("minted", [])
          and r2 == {} and set(books) == {lid, mid}
          and books[lid]["visual_kind"] == "ledger_book" and books[mid]["visual_kind"] == "muster_roll"
          and books[lid]["status"] == "placed" and books[mid]["status"] == "placed",
          str((r1, r2, books)))

    # Kuzu Law #10: every STRING column non-null on every minted statecraft book
    raw_rows = ph.rows(conn, "MATCH (i:ItemNode) WHERE i.id IN $ids RETURN i.id, i.name, i.bonus, i.blob ORDER BY i.id",
                       {"ids": [lid, mid]})
    check("2b Law #10: all ItemNode STRING columns non-null & unsellable/statecraft_book",
          len(raw_rows) == 2 and all(all(isinstance(col, str) and col != "" for col in row) for row in raw_rows)
          and all(json.loads(row[3]).get("unsellable") is True and row[2] == "statecraft_book" for row in raw_rows),
          str(raw_rows))

    # room_items visual_kind & hidden_by filter
    lroom, mroom = books[lid]["room_id"], books[mid]["room_id"]
    l_piles = {p["id"]: p for p in ri.items_in_room(conn, lroom, viewer_cid=pid)}
    m_piles = {p["id"]: p for p in ri.items_in_room(conn, mroom, viewer_cid=pid)}
    # Also test hidden_tally (hidden_by blocks glint, cleared exposes hidden_tally) & rival_copy
    ht_id, rc_id = "tally_probe_test", "copy_probe_test"
    ht_blob = {"kind": "statecraft_book", "book_type": "hidden_tally", "visual_kind": "hidden_tally",
               "unsellable": True, "title_id": tid, "hidden_by": "some_steward",
               "placed": {"room": lroom, "spot": "table", "x": None, "z": None, "by_cid": "some_steward", "at_min": 0}}
    rc_blob = {"kind": "statecraft_book", "book_type": "rival_copy", "visual_kind": "rival_copy",
               "unsellable": True, "title_id": tid,
               "placed": {"room": lroom, "spot": "table", "x": None, "z": None, "by_cid": pid, "at_min": 0}}
    conn.execute("CREATE (i:ItemNode {id: $id, name: 'Secret Tally', value: 0, bonus: 'statecraft_book', blob: $b})",
                 {"id": ht_id, "b": json.dumps(ht_blob)})
    conn.execute("CREATE (i:ItemNode {id: $id, name: 'Copied Roll', value: 0, bonus: 'statecraft_book', blob: $b})",
                 {"id": rc_id, "b": json.dumps(rc_blob)})
    piles_hidden = {p["id"]: p for p in ri.items_in_room(conn, lroom, viewer_cid=pid)}
    ht_blob.pop("hidden_by", None)
    conn.execute("MATCH (i:ItemNode {id: $id}) SET i.blob = $b", {"id": ht_id, "b": json.dumps(ht_blob)})
    piles_uncovered = {p["id"]: p for p in ri.items_in_room(conn, lroom, viewer_cid=pid)}
    check("2c room_items exposes ledger_book/muster_roll/rival_copy/hidden_tally & filters hidden_by",
          l_piles.get(lid, {}).get("visual_kind") == "ledger_book" and l_piles[lid]["spot"] == "table"
          and m_piles.get(mid, {}).get("visual_kind") == "muster_roll"
          and piles_hidden.get(rc_id, {}).get("visual_kind") == "rival_copy"
          and ht_id not in piles_hidden
          and piles_uncovered.get(ht_id, {}).get("visual_kind") == "hidden_tally",
          str((l_piles.get(lid), m_piles.get(mid), ht_id in piles_hidden, piles_uncovered.get(ht_id))))

    # take_book / leave_book / reconcile preserves carried book / replace_lost_book / retire_lost
    tk = sb.take_book(conn, pid, lid, room_id=lroom)
    sb.reconcile_ruler(conn, pid)  # must NOT snap carried book back to desk
    b_carried = {b["id"]: b for b in sb.books_for_title(conn, tid)}[lid]
    lv_res = sb.leave_book(conn, pid, lid, mroom, spot="table")
    b_moved = {b["id"]: b for b in sb.books_for_title(conn, tid)}[lid]
    check("2d take_book/leave_book work & reconcile does not teleport carried book",
          tk.get("ok") and b_carried["status"] == "carried" and lv_res.get("ok")
          and b_moved["status"] == "placed" and b_moved["room_id"] == mroom,
          str((tk, b_carried, lv_res, b_moved)))

    # Stolen book -> replace_lost_book preserves thief copy & restores canonical id
    thief = _one(conn, "MATCH (c:Character) WHERE c.id <> $p AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1", {"p": pid})[0]
    sb._set_owner(conn, mid, thief)
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {
        "i": mid,
        "b": json.dumps({"kind": "statecraft_book", "book_type": "muster_roll", "visual_kind": "muster_roll",
                         "title_id": tid, "unsellable": True, "stolen": True, "kept": "carried", "carrier": thief}),
    })
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1200", {"t": tid})
    sb.save_state(conn, {"book_bal": {}, "discovered_recent": [], "stolen_notice": {}})
    rep = sb.replace_lost_book(conn, pid, tid, "muster_roll", cost_d=24)
    thief_copies = ph.rows(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
                                 "WHERE i.bonus = 'statecraft_book' RETURN i.id, i.name, i.bonus, i.blob ORDER BY i.id", {"c": thief})
    check("2e replace_lost_book restores canonical book, charges fee & keeps thief copy non-null",
          rep.get("ok") and rep.get("item_id") == mid and rep.get("cost_d") == 24
          and len(thief_copies) == 1 and all(isinstance(x, str) and x != "" for x in thief_copies[0]),
          str((rep, thief_copies)))

    # retire_lost deletes unheld title books without deleting hidden_tally / rival_copy
    pf.create_cypher(conn, "CREATE (t:TitleNode {id: 'sb_orphan_t', name: 'County of Orphan', tier: 'Count', gold: 100})")
    sb._mint_book(conn, "ledger_sb_orphan_t", "ledger", "sb_orphan_t", "County of Orphan", fort_id, lroom, "")
    retired = sb.retire_lost(conn)
    rem_extra = ph.rows(conn, "MATCH (i:ItemNode) WHERE i.id IN $ids RETURN i.id ORDER BY i.id",
                        {"ids": [ht_id, rc_id, "ledger_sb_orphan_t"]})
    check("2f retire_lost retires unheld core book & spares hidden_tally/rival_copy",
          retired >= 1 and [r[0] for r in rem_extra] == sorted([ht_id, rc_id]),
          str((retired, rem_extra)))

    # 3. Non-live Book Balance vs silent TitleNode.gold drop
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1000", {"t": tid})
    sb.save_state(conn, {"book_bal": {}, "discovered_recent": [], "stolen_notice": {}})
    bb0 = sb.book_balance_of(conn, tid, now_day=732010)
    # Legitimate purse.transfer syncs book balance cleanly
    purse.transfer(conn, (purse.TITLE, tid), None, 100, "Probe legitimate upkeep", day_ord=732010)
    bb1 = sb.book_balance_of(conn, tid, now_day=732010)
    # Silent theft: deduct TitleNode.gold ONLY (no LedgerNode, no record_known_delta)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 600", {"t": tid})
    # Even taking the physical Ledger into satchel must NOT live-sync stolen home silver!
    sb.take_book(conn, pid, lid)
    bb2 = sb.book_balance_of(conn, tid, now_day=732011)
    lv = fe.ledger_view(conn, pid)
    t_lv = next(x for x in lv["titles"] if x["id"] == tid)
    check("3a silent TitleNode.gold drop keeps book_balance_d higher (non-live, even when carrying book)",
          bb0["bal_d"] == 1000 and bb1["bal_d"] == 900 and bb2["bal_d"] == 900
          and t_lv["treasury_d"] == 900 and t_lv["book_balance_d"] == 900 and t_lv["actual_gold_d"] == 600,
          str((bb0, bb1, bb2, {k: t_lv.get(k) for k in ("treasury_d", "book_balance_d", "actual_gold_d")})))

    # 4. Physical Treasury Chest count discovers & reconciles shortfall + logs discovered_recent
    tr = tc.treasury_room_for_title(conn, pid, tid)
    conn.execute("MATCH (c:Character {id: $p})-[e:LOCATED_IN]->(:LocationNode) DELETE e", {"p": pid})
    conn.execute("MATCH (c:Character {id: $p}), (r:LocationNode {id: $r}) CREATE (c)-[:LOCATED_IN]->(r)",
                 {"p": pid, "r": tr["room_id"]})
    # Read-only room_treasury_info (count=False) must NOT reconcile before inspection!
    info_ro = tc.room_treasury_info(conn, pid, tr["room_id"])
    bb_pre = sb.book_balance_of(conn, tid, now_day=732011)
    cnt1 = tc.compare_and_count(conn, tid, pid, day_ord=732011)
    cnt2 = tc.compare_and_count(conn, tid, pid, day_ord=732011)
    bb_post = sb.book_balance_of(conn, tid, now_day=732011)
    st_after_cnt = sb.load_state(conn)
    check("4a compare_and_count discovers 300d shortfall, reconciles book_bal & logs discovered_recent (idempotent)",
          info_ro.get("has_treasury_chest") is True and bb_pre["bal_d"] == 900
          and cnt1["discovered_now"] is True and cnt1["shortfall_d"] == 300
          and cnt1["book_d_before"] == 900 and cnt1["book_d_after"] == 600 and cnt1["actual_d"] == 600
          and "short" in cnt1["summary"].lower()
          and cnt2["discovered_now"] is False and cnt2["shortfall_d"] == 0
          and bb_post["bal_d"] == 600 and bb_post["shortfall_known_d"] == 300
          and any(d["kind"] == "chest_shortfall" and d["tid"] == tid and d["amount_d"] == 300
                  for d in st_after_cnt["discovered_recent"]),
          str((cnt1, cnt2, bb_post)))

    # 5. Bounced-bill shortfall discovery (actual < cost <= book_d)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 350", {"t": tid})  # silent theft of 250d (book=600, actual=350)
    bounced = fe.treasury_move(conn, pid, tid, "draw", 500)
    bb_bounced = sb.book_balance_of(conn, tid, now_day=732012)
    dry_short = fe.treasury_move(conn, pid, tid, "draw", 500)  # now book==actual==350 -> dry error, no false discovery
    check("5a bounced-bill draw discovers 250d shortfall with vivid error & reconciles; subsequent overdraw is dry",
          not bounced.get("ok") and bounced.get("shortfall_discovered") is True and bounced.get("shortfall_d") == 250
          and "short of the silver" in (bounced.get("error") or "").lower()
          and bb_bounced["bal_d"] == 350 and bb_bounced["shortfall_known_d"] == 250
          and not dry_short.get("ok") and not dry_short.get("shortfall_discovered")
          and dry_short.get("reason") == "the coffers do not hold it",
          str((bounced, bb_bounced, dry_short)))

    # 6. Monthly 1st-of-month chest reconciliation: dishonest steward conceals vs honest steward reports
    ce.ensure_player_council(conn)
    stw = om.seat_holder(conn, pid, "steward")
    check("6a setup: player has seated steward", bool(stw), str(stw))

    # 6b Dishonest steward conceals silent theft
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 800", {"t": tid})
    sb.save_state(conn, {"book_bal": {}, "discovered_recent": [], "stolen_notice": {}})
    sb.book_balance_of(conn, tid, now_day=732020)  # init book=800
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 550", {"t": tid})  # silent theft of 250d
    fstate = fe._load_state(conn)
    fstate.setdefault("steward", {})[tid] = {"cid": stw, "stw": 10, "honest": False, "honest_cid": stw}
    fe._save_state(conn, fstate)
    res_dish = sb.monthly_chest_reconcile(conn, tid, 732021, finance_state=fstate)
    bb_dish = sb.book_balance_of(conn, tid, now_day=732021)
    st_dish = sb.load_state(conn)
    check("6b dishonest steward conceals 250d shortfall at month-end (book unreconciled, no discovery)",
          res_dish.get("status") == "concealed" and res_dish.get("concealed") is True
          and res_dish.get("concealed_d") == 250 and bb_dish["bal_d"] == 800 and bb_dish["concealed_d"] == 250
          and len(st_dish["discovered_recent"]) == 0,
          str((res_dish, bb_dish, st_dish["discovered_recent"])))

    # 6c Honest steward discovers & reconciles at month-end and sends word
    fstate["steward"][tid]["honest"] = True
    fe._save_state(conn, fstate)
    res_hon = sb.monthly_chest_reconcile(conn, tid, 732051, finance_state=fstate)
    bb_hon = sb.book_balance_of(conn, tid, now_day=732051)
    st_hon = sb.load_state(conn)
    ev_row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.description ORDER BY e.id LIMIT 1",
                  {"id": res_hon.get("word_ev_id") or ""}) if res_hon.get("word_ev_id") else None
    check("6c honest steward discovers & reconciles 250d shortfall at month-end & sends word",
          res_hon.get("status") == "discovered" and res_hon.get("concealed") is False
          and res_hon.get("book_d_after") == 550 and bb_hon["bal_d"] == 550 and bb_hon["concealed_d"] == 0
          and bool(res_hon.get("word_ev_id")) and ev_row is not None
          and "short of the books" in str(ev_row[0] or "").lower()
          and any(d["kind"] == "chest_shortfall" and d["amount_d"] == 250 for d in st_hon["discovered_recent"]),
          str((res_hon, bb_hon, ev_row)))

    # 7. Verifier regression guards (mature purse history, audit sync, chest_short-only inquiry)
    # 7a. >45 historical kind='purse' rows + future-dated |opening_ row -> zero drift on init & re-reads
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1500", {"t": tid})
    for idx in range(48):
        conn.execute(
            "CREATE (l:LedgerNode {id: $id, title_id: $t, day: $d, kind: 'purse', net: -10, lines: '[]'})",
            {"id": f"led_hist_probe|{tid}|{idx}", "t": tid, "d": 732000 + idx},
        )
    conn.execute(
        "CREATE (l:LedgerNode {id: $id, title_id: $t, day: 732101, kind: 'purse', net: -360, lines: '[]'})",
        {"id": f"led_open|{tid}|732101|opening_chest_probe", "t": tid},
    )
    sb.save_state(conn, {"book_bal": {}, "discovered_recent": [], "stolen_notice": {}})
    bb_h0 = sb.book_balance_of(conn, tid, now_day=732100)
    bb_h1 = sb.book_balance_of(conn, tid, now_day=732100)
    bb_h2 = sb.book_balance_of(conn, tid, now_day=732102)
    check("7a >45 historical kind='purse' rows + future |opening_ row cause zero book_balance drift",
          bb_h0["bal_d"] == 1500 and bb_h1["bal_d"] == 1500 and bb_h2["bal_d"] == 1500,
          str((bb_h0, bb_h1, bb_h2)))

    # 7b. Legitimate purse.transfer spend followed directly by cooked_books.reconcile_audit_shortfall
    from db import case_trail, cooked_books as cb, deeds, finance_audit as fa
    purse.transfer(conn, (purse.TITLE, tid), None, 120, "Probe lawful spend", day_ord=732105)
    aud_sf = cb.reconcile_audit_shortfall(conn, tid, 732105)
    bb_after_aud = sb.book_balance_of(conn, tid, now_day=732105)
    actual_after_aud = sb.actual_title_gold(conn, tid)
    check("7b lawful purse.transfer before audit reconcile reports 0 shortfall & no double-deduction",
          (aud_sf is None or int(aud_sf.get("shortfall_d") or 0) == 0)
          and actual_after_aud == 1380 and bb_after_aud["bal_d"] == 1380,
          str((aud_sf, actual_after_aud, bb_after_aud)))

    # 7c. Chest shortfall opens inquiry ONLY on spec='chest_short', NEVER on undiscovered 'steward_skim'
    skim_did = deeds.record(conn, "embezzlement", stw, victim_id=pid, place_id=tr["room_id"], fort_id=fort_id,
                            minute=732105 * 1440 + 600, ref_id=f"treasury_{tid}", facts=("pence:90",),
                            text="Undiscovered monthly skim", deed_id=f"deed_probe_skim_guard_{tid}")
    case_trail.lay(conn, skim_did, "steward_skim", place=fort_id, room=tr["room_id"],
                   minute=732105 * 1440 + 600, means=fa.chest_means(conn, tid, pid))
    theft_did = deeds.record(conn, "theft", thief, victim_id=pid, place_id=tr["room_id"], fort_id=fort_id,
                             minute=732105 * 1440 + 700, ref_id=f"treasury_{tid}", facts=("pence:150",),
                             text="Silent spy chest theft", deed_id=f"deed_probe_chest_short_{tid}")
    case_trail.lay(conn, theft_did, "chest_short", place=fort_id, room=tr["room_id"],
                   minute=732105 * 1440 + 700, means=fa.chest_means(conn, tid, pid))
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g", {"t": tid, "g": actual_after_aud - 150})
    cnt_inq = tc.compare_and_count(conn, tid, pid, day_ord=732106)
    skim_cases = ph.rows(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id ORDER BY k.id", {"d": skim_did})
    theft_cases = ph.rows(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id ORDER BY k.id", {"d": theft_did})
    check("7c chest count opens inquiry on chest_short theft only, NEVER on undiscovered steward_skim",
          cnt_inq.get("discovered_now") is True and cnt_inq.get("shortfall_d") == 150
          and len(skim_cases) == 0 and len(theft_cases) >= 1,
          str((cnt_inq, skim_cases, theft_cases)))


def main():
    work = tempfile.mkdtemp(prefix="statecraft_books_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        db, conn = ph.open_world(ph.fresh_world(work, ph.resolve_src_db(), "statecraft_books_probe"))
        run(conn)
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
