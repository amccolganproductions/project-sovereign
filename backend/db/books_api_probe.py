"""Probe for Epic 2.5 Wave 3b Slice S4: Books HTTP API, Treasury Chest compare,
Economy/Ledger book-balance forwarding, bounced-bill discovery, Satchel enrichment,
stolen notices, and non-blocked Economy/Military/Realms access."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset"); sys.exit(2)
for _k, _v in (("SOVEREIGN_NO_LLM", "1"), ("SOVEREIGN_ACCOST_P", "0"), ("SOVEREIGN_INTRO_DONE", "1")):
    os.environ.setdefault(_k, _v)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""), flush=True)


def _rows(conn, q, p=None):
    res, out = conn.execute(q, p or {}), []
    while res.has_next():
        out.append(res.get_next())
    return out


def _move_char(conn, locs, cid, room_id):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $r}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": cid, "r": room_id})
    locs[cid] = room_id


def run():
    import main as m
    import tick_engine
    from fastapi.testclient import TestClient
    from db import (
        book_espionage as be,
        cooked_books as cb,
        council_engine as ce,
        deeds,
        finance_audit as fa,
        finance_engine as fe,
        lieges,
        officer_missions as om,
        realm_knowledge as rk,
        statecraft_books as sb,
        treasury_chest as tc,
        word,
    )

    conn, client, locs = m.conn, TestClient(m.app), m.character_locations
    pid = _rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
    ce.ensure_player_council(conn)
    tid = lieges.top_title(conn, pid)
    seat = word.seat_of(conn, pid)
    stw = om.seat_holder(conn, pid, "steward") or ""
    today = sb._today_ord(conn)

    # Ensure core books exist and inspect boot reconcile
    sb.reconcile_all(conn)
    lid = sb.book_id("ledger", tid)
    mid = sb.book_id("muster_roll", tid)

    # 1. GET /api/books/state lists core books placed in seat keep rooms
    st0 = client.get("/api/books/state").json()
    bmap0 = {b["item_id"]: b for b in st0.get("books") or []}
    led0, mus0 = bmap0.get(lid) or {}, bmap0.get(mid) or {}
    req_keys = {"item_id", "name", "book_type", "visual_kind", "title_id", "title_name",
                "where", "room_id", "room_name", "carried", "lost", "copied_day"}
    check("1a /api/books/state returns ledger & muster_roll placed in room with full schema",
          st0.get("ok") is True and req_keys.issubset(led0) and req_keys.issubset(mus0)
          and led0.get("where") == "room" and led0.get("carried") is False and led0.get("lost") is False
          and led0.get("visual_kind") == "ledger_book" and mus0.get("visual_kind") == "muster_roll"
          and bool(led0.get("room_id")) and bool(led0.get("room_name")),
          str((led0, mus0)))

    # Pick a distinct room (away from ledger room) for live-room refusal checks
    all_rooms = [r[0] for r in _rows(conn, "MATCH (l:LocationNode) WHERE l.type = 'Room' RETURN l.id ORDER BY l.id")]
    led_room = led0["room_id"]
    other_room = next((r for r in all_rooms if r != led_room), led_room)
    away_room = next((r for r in all_rooms if r != led_room and word.place_of(conn, r) != seat), other_room)

    # 2. POST /api/books/take enforces live room check, then succeeds in book's room
    _move_char(conn, locs, pid, other_room)
    tk_far = client.post("/api/books/take", json={"item_id": lid}).json()
    _move_char(conn, locs, pid, led_room)
    tk_ok = client.post("/api/books/take", json={"item_id": lid}).json()
    tk_dup = client.post("/api/books/take", json={"item_id": lid}).json()
    st1 = {b["item_id"]: b for b in client.get("/api/books/state").json()["books"]}
    check("2a /api/books/take refuses wrong room, succeeds in book room, refuses already carried",
          tk_far.get("ok") is False and tk_far.get("reason") == "not_in_room"
          and tk_ok.get("ok") is True and tk_ok.get("item_id") == lid and bool(tk_ok.get("message"))
          and tk_dup.get("ok") is False and tk_dup.get("reason") == "already_carried"
          and st1[lid]["where"] == "satchel" and st1[lid]["carried"] is True,
          str((tk_far, tk_ok, tk_dup, st1.get(lid))))

    # 3. Satchel enrichment (/api/inventory/player) + unnoticed stolen book notice pop
    sb.add_stolen_notice(conn, pid, "Your Ledger was lifted in the press of the market.")
    inv1 = client.get("/api/inventory/player").json()
    inv2 = client.get("/api/inventory/player").json()
    sat_led = next((it for it in inv1.get("items") or [] if it.get("id") == lid), None)
    check("3a /api/inventory/player enriches statecraft_book items & pops stolen_notices once",
          sat_led is not None and sat_led.get("book_type") == "ledger"
          and sat_led.get("visual_kind") == "ledger_book" and sat_led.get("title_id") == tid
          and "source_tid" in sat_led and "copy_kind" in sat_led
          and len(inv1.get("stolen_notices") or []) == 1
          and "lifted in the press" in (inv1.get("notice") or "")
          and not (inv2.get("stolen_notices") or []),
          str((sat_led, inv1.get("stolen_notices"), inv1.get("notice"), inv2.get("stolen_notices"))))

    # 4. POST /api/books/leave refuses mismatch room, sets carried book back on desk in live room
    lv_far = client.post("/api/books/leave", json={"item_id": lid, "room_id": other_room}).json()
    lv_ok = client.post("/api/books/leave", json={"item_id": lid}).json()
    st2 = {b["item_id"]: b for b in client.get("/api/books/state").json()["books"]}
    rm_led = {it.get("id"): it for it in (client.get("/api/room").json().get("room_items") or [])}.get(lid) or {}
    check("4a /api/books/leave enforces live room, places book back & /api/room emits visual_kind=ledger_book",
          lv_far.get("ok") is False and lv_far.get("reason") == "not_in_room"
          and lv_ok.get("ok") is True and lv_ok.get("room_id") == led_room and bool(lv_ok.get("message"))
          and st2[lid]["where"] == "room" and st2[lid]["room_id"] == led_room and st2[lid]["carried"] is False
          and rm_led.get("visual_kind") == "ledger_book" and lid in (rm_led.get("item_ids") or []),
          str((lv_far, lv_ok, st2.get(lid), rm_led)))

    # 5. Non-live Book Balance + Treasury Chest compare_and_count + Economy/Ledger forwarding
    tr = tc.treasury_room_for_title(conn, pid, tid)
    t_room = tr["room_id"]
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1000", {"t": tid})
    sb.save_state(conn, {"book_bal": {}, "discovered_recent": [], "stolen_notice": {}})
    sb.book_balance_of(conn, tid, now_day=today)  # seed book_bal=1000
    # Silent theft drops actual TitleNode.gold to 650 (350d shortfall); player takes Ledger into satchel
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 650", {"t": tid})
    _move_char(conn, locs, pid, led_room)
    client.post("/api/books/take", json={"item_id": lid})

    econ_pre = client.get("/api/finance/economy").json()
    ledg_pre = client.get("/api/finance/ledger").json()
    t_econ_pre = next(t for t in econ_pre["titles"] if t["id"] == tid)
    t_ledg_pre = next(t for t in ledg_pre["titles"] if t["id"] == tid)
    insp_led = client.get(f"/api/books/inspect/{lid}").json()
    check("5a /api/finance/economy, /ledger, /books/inspect report non-live book_balance_d (1000 != actual 650)",
          t_econ_pre["book_balance_d"] == 1000 and t_econ_pre["treasury_d"] == 1000
          and t_ledg_pre["book_balance_d"] == 1000 and econ_pre.get("book_balance_d") == 1000
          and "book_reconciled_day" in t_econ_pre and "shortfall_known_d" in t_econ_pre and "shortfall_note" in t_econ_pre
          and insp_led.get("ok") is True and insp_led.get("kind") == "ledger" and insp_led.get("book_balance_d") == 1000,
          str((t_econ_pre.get("book_balance_d"), econ_pre.get("book_balance_d"), insp_led)))

    # Prefetch /api/finance/treasury_chest without count=1 must stay strictly read-only!
    _move_char(conn, locs, pid, t_room)
    tc_peek = client.get(f"/api/finance/treasury_chest?room_id={t_room}").json()
    bb_after_peek = sb.book_balance_of(conn, tid, now_day=today)
    tc_cnt1 = client.get(f"/api/finance/treasury_chest?room_id={t_room}&count=1").json()
    tc_cnt2 = client.get(f"/api/finance/treasury_chest?room_id={t_room}&count=1").json()
    econ_post = client.get("/api/finance/economy").json()
    t_econ_post = next(t for t in econ_post["titles"] if t["id"] == tid)
    cmp1, cmp2 = tc_cnt1.get("chest_compare") or {}, tc_cnt2.get("chest_compare") or {}
    check("5b treasury_chest prefetch is read-only; count=1 discovers 350d shortfall, reconciles & is idempotent",
          tc_peek.get("has_treasury_chest") is True and "chest_compare" not in tc_peek and bb_after_peek["bal_d"] == 1000
          and cmp1.get("actual_d") == 650 and cmp1.get("book_d_before") == 1000 and cmp1.get("book_d_after") == 650
          and cmp1.get("shortfall_d") == 350 and cmp1.get("discovered_now") is True and "short" in (cmp1.get("summary") or "").lower()
          and cmp2.get("shortfall_d") == 0 and cmp2.get("discovered_now") is False
          and t_econ_post["book_balance_d"] == 650 and t_econ_post["shortfall_known_d"] == 350 and bool(t_econ_post["shortfall_note"]),
          str((tc_peek, cmp1, cmp2, {k: t_econ_post.get(k) for k in ("book_balance_d", "shortfall_known_d", "shortfall_note")})))

    # 6. Bounced-bill discovery over HTTP returns 200 with vivid discovery error (never 500)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 300", {"t": tid})  # book=650, actual=300 (350d short)
    r_bounce = client.post("/api/finance/treasury", json={"title_id": tid, "op": "draw", "amount_d": 500})
    bj = r_bounce.json()
    check("6a bounced-bill draw surfaces discovery message cleanly (HTTP 200, shortfall_discovered=True)",
          r_bounce.status_code == 200 and bj.get("ok") is False and bj.get("shortfall_discovered") is True
          and bj.get("shortfall_d") == 350 and "short of the silver" in (bj.get("error") or "").lower(),
          str((r_bounce.status_code, bj)))

    # 7. Hidden tally inspection: blocked remote AND in-room while hidden_by is set (strictly read-only GET);
    #    after search/uncover clears hidden_by, inspect returns diff + title_name and /api/room emits visual_kind
    if not stw:
        stw = _rows(conn, "MATCH (c:Character) WHERE c.id <> $p AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1", {"p": pid})[0][0]
    deeds.record(conn, "embezzlement", stw, victim_id=pid, place_id=t_room, fort_id=seat or "",
                 minute=today * 1440 + 100, ref_id=f"skim_{tid}_1066_05", facts=("skim", tid),
                 text="Steward skimmed the May render", deed_id=f"deed_api_probe_skim_{tid}", teach_doers=True)
    t_rec = cb.record_hidden_tally(conn, tid, stw, "1066-05", 500, 400, 100, today, fort_id=seat or "")
    tally_iid, tally_room = t_rec["item_id"], t_rec["room_id"] or t_room
    far_from_tally = next((r for r in all_rooms if r != tally_room), other_room)
    _move_char(conn, locs, pid, far_from_tally)
    st_pre_tally = {b["item_id"] for b in client.get("/api/books/state").json()["books"]}
    insp_far = client.get(f"/api/books/inspect/{tally_iid}").json()
    _move_char(conn, locs, pid, tally_room)
    room_hidden = client.get("/api/room").json()
    insp_room_pre = client.get(f"/api/books/inspect/{tally_iid}").json()
    still_hidden = bool((cb.compare_tally(conn, tally_iid) or {}).get("hidden"))
    from db import search as _srch
    _srch.search_room(conn, pid, tally_room)
    insp_tally = client.get(f"/api/books/inspect/{tally_iid}").json()
    room_uncovered = client.get("/api/room").json()
    st_post_tally = client.get("/api/books/state").json()
    rm_hid_ids = {it.get("id") for it in (room_hidden.get("room_items") or [])}
    rm_unc_map = {it.get("id"): it for it in (room_uncovered.get("room_items") or [])}
    unc_item = rm_unc_map.get(tally_iid) or {}
    check("7a hidden_tally blocked remote & in-room before search (no GET mutation); after search_room, inspect returns diff+title_name & /api/room emits visual_kind",
          tally_iid not in st_pre_tally and tally_iid not in rm_hid_ids
          and insp_far.get("ok") is False and insp_far.get("reason") == "not_accessible"
          and insp_room_pre.get("ok") is False and insp_room_pre.get("reason") == "not_accessible"
          and still_hidden is True
          and insp_tally.get("ok") is True and insp_tally.get("kind") == "hidden_tally"
          and bool(insp_tally.get("title_name"))
          and insp_tally.get("steward_cid") == stw and insp_tally.get("total_real_d") == 500
          and insp_tally.get("total_reported_d") == 400 and insp_tally.get("total_skim_d") == 100
          and len(insp_tally.get("rows") or []) == 1
          and unc_item.get("visual_kind") == "hidden_tally" and tally_iid in (unc_item.get("item_ids") or [])
          and any(d.get("kind") == "hidden_tally" for d in st_post_tally.get("recent_discoveries") or []),
          str((insp_far, insp_room_pre, still_hidden, insp_tally, unc_item, st_post_tally.get("recent_discoveries"))))

    # 8. Rival book copy & steal via POST /api/books/copy + GET /api/books/inspect/{copy_id}
    rival_row = _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                            "WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
                            "RETURN c.id, t.id ORDER BY t.id LIMIT 1", {"p": pid})[0]
    rival_cid, rival_tid = rival_row[0], rival_row[1]
    rival_lid = sb.book_id("ledger", rival_tid)
    r_room = away_room
    if not _rows(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id", {"i": rival_lid}):
        sb._mint_book(conn, rival_lid, "ledger", rival_tid, tc._name_of(conn, rival_tid), "", r_room, rival_cid)
    else:
        r_row = _rows(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": rival_lid})[0]
        rb = json.loads(r_row[0] or "{}")
        r_room = ((rb.get("placed") or {}).get("room")) or r_room
        if not (rb.get("placed") or {}).get("room"):
            rb["placed"] = {"room": r_room, "spot": "table", "x": None, "z": None, "by_cid": rival_cid, "at_min": 0}
            conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": rival_lid, "b": json.dumps(rb)})
    far_rival = next((r for r in all_rooms if r != r_room), t_room)
    _move_char(conn, locs, pid, far_rival)
    cp_far = client.post("/api/books/copy", json={"item_id": rival_lid, "mode": "copy"}).json()
    insp_rival_raw = client.get(f"/api/books/inspect/{rival_lid}").json()
    _move_char(conn, locs, pid, r_room)
    cp_ok = client.post("/api/books/copy", json={"item_id": rival_lid, "mode": "copy"}).json()
    copy_id = cp_ok.get("copy_item_id") or ""
    insp_copy = client.get(f"/api/books/inspect/{copy_id}").json() if copy_id else {}
    inv_copy = client.get("/api/inventory/player").json()
    sat_copy = next((it for it in inv_copy.get("items") or [] if it.get("id") == copy_id), None)
    st_with_copy = {b["item_id"]: b for b in client.get("/api/books/state").json()["books"]}
    # Place a witness in r_room and test mode='steal'
    _move_char(conn, locs, rival_cid, r_room)
    st_ok = client.post("/api/books/copy", json={"item_id": rival_lid, "mode": "steal"}).json()
    check("8a /api/books/copy enforces live room, mints inspectable rival_copy, enriches satchel, & supports steal",
          cp_far.get("ok") is False and cp_far.get("reason") == "not_in_room"
          and insp_rival_raw.get("ok") is False and insp_rival_raw.get("reason") == "not_yours"
          and cp_ok.get("ok") is True and cp_ok.get("mode") == "copy" and bool(copy_id)
          and insp_copy.get("ok") is True and insp_copy.get("kind") == "rival_copy"
          and insp_copy.get("source_tid") == rival_tid and insp_copy.get("copy_kind") == "ledger"
          and isinstance(insp_copy.get("figures"), dict)
          and sat_copy is not None and sat_copy.get("book_type") == "rival_copy" and sat_copy.get("source_tid") == rival_tid
          and copy_id in st_with_copy and st_with_copy[copy_id]["where"] == "satchel"
          and st_ok.get("ok") is True and st_ok.get("mode") == "steal" and st_ok.get("copy_item_id") == rival_lid,
          str((cp_far, cp_ok, insp_copy, sat_copy, st_ok)))

    # 9. POST /api/books/replace refuses when not lost, replaces after bandit deletion
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 500", {"t": tid})
    sb.sync_counted_chest(conn, tid, 500, day_ord=today)
    rep_not_lost = client.post("/api/books/replace", json={"title_id": tid, "book_type": "ledger"}).json()
    conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": lid})
    st_missing = {b["item_id"]: b for b in client.get("/api/books/state").json()["books"]}
    rep_ok = client.post("/api/books/replace", json={"title_id": tid, "book_type": "ledger"}).json()
    st_replaced = {b["item_id"]: b for b in client.get("/api/books/state").json()["books"]}
    check("9a /api/books/replace refuses not_lost; detects missing in /state and replaces for 24d",
          rep_not_lost.get("ok") is False and rep_not_lost.get("reason") == "not_lost"
          and st_missing[lid]["where"] == "missing" and st_missing[lid]["lost"] is True
          and rep_ok.get("ok") is True and rep_ok.get("item_id") == lid and rep_ok.get("fee_d") == sb.REPLACE_COST_D
          and st_replaced[lid]["where"] == "room" and st_replaced[lid]["lost"] is False,
          str((rep_not_lost, st_missing.get(lid), rep_ok, st_replaced.get(lid))))

    # 10. LOCKED USER RULE: Economy, Military, and Realms remain 100% openable & NOT blocked when away without books!
    _move_char(conn, locs, pid, away_room)
    r_econ = client.get("/api/finance/economy")
    r_mil = client.get("/api/military/book")
    r_rul = client.get("/api/rulers/index")
    r_tax = client.post("/api/finance/tax", json={"title_id": tid, "rate": "customary"})
    r_pol = client.post("/api/finance/policy", json={"title_id": tid, "alms": "customary"})
    r_arm = client.post("/api/finance/arms", json={"title_id": tid, "drill": "some"})
    check("10a Economy/Military/Realms reads & writes NOT blocked when away without carrying books",
          r_econ.status_code == 200 and r_mil.status_code == 200 and r_rul.status_code == 200
          and r_tax.status_code == 200 and r_tax.json().get("ok") is True
          and r_pol.status_code == 200 and r_pol.json().get("ok") is True
          and r_arm.status_code == 200 and r_arm.json().get("ok") is True,
          str((r_econ.status_code, r_mil.status_code, r_rul.status_code, r_tax.json(), r_pol.json(), r_arm.json())))

    # 11. Daily pass hook smoke check (reconcile_all + step_insider_pilfer wired in tick_engine)
    import inspect
    src = inspect.getsource(tick_engine._run_day_passes_impl)
    pilf = be.step_insider_pilfer(conn, today + 14)
    check("11a tick_engine._run_day_passes_impl calls statecraft_books.reconcile_all & book_espionage.step_insider_pilfer",
          "statecraft_books.reconcile_all" in src and "book_espionage.step_insider_pilfer" in src
          and isinstance(pilf, dict) and "pilfered" in pilf,
          str(pilf))

    # 12. Epic 2.5 polish: rival keep lazy materialization immediately places Ledger & Muster Roll
    from db import generate_on_demand as god, knights, spy_staff as ss
    god_src = inspect.getsource(god._reconcile_chests_after_keep)
    unmat_rival = None
    for r_cid, r_tid in _rows(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, t.id ORDER BY t.id, c.id",
        {"p": pid},
    ):
        r_fort = knights.seat_fort_of(conn, r_tid, holder_cid=r_cid)
        if not r_fort:
            continue
        has_struct = bool(_rows(
            conn,
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
            "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1",
            {"f": r_fort},
        ))
        if not has_struct:
            unmat_rival = (r_cid, r_tid, r_fort)
            break
    if unmat_rival:
        _rcid, _rtid, _rfort = unmat_rival
        for _bt in sb.BOOK_TYPES:
            conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": sb.book_id(_bt, _rtid)})
        pre_rbooks = sb.books_for_title(conn, _rtid)
        god.ensure_poi_structures(conn, _rfort)
        post_rbooks = {b["book_type"]: b for b in sb.books_for_title(conn, _rtid)}
        check("12a rival keep lazy materialization places Ledger & Muster Roll immediately before midnight",
              "statecraft_books.reconcile_all" in god_src and not pre_rbooks
              and set(post_rbooks) == {"ledger", "muster_roll"}
              and all(b.get("status") == "placed" and bool(b.get("room_id")) for b in post_rbooks.values()),
              str((_rfort, _rtid, post_rbooks)))
    else:
        # Fallback if every rival keep is already materialized: clear a rival's books and invoke hook directly
        for _bt in sb.BOOK_TYPES:
            conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": sb.book_id(_bt, rival_tid)})
        god._reconcile_chests_after_keep(conn)
        post_rbooks = {b["book_type"]: b for b in sb.books_for_title(conn, rival_tid)}
        check("12a _reconcile_chests_after_keep reconciles rival statecraft books",
              "statecraft_books.reconcile_all" in god_src and set(post_rbooks) == {"ledger", "muster_roll"},
              str(post_rbooks))

    # 13. Epic 2.5 polish: spy copy_book task_target ('ledger' | 'muster_roll') round-trip
    spy_cands = ss.agent_candidates(conn, pid)
    if spy_cands:
        spy_cid = spy_cands[0]["cid"]
    else:
        from db.placeholder_generator import insert_placeholder_char
        import datetime as _dt
        spy_cid = "ch_books_spy_probe"
        insert_placeholder_char(conn, spy_cid, "Wat Listener", _dt.date(1035, 3, 1), "Male",
                                is_noble=False, roles=["Resident", "Courtier"])
        _move_char(conn, locs, spy_cid, led_room)
    st_spy = fe._load_state(conn)
    ss._ensure(st_spy)
    ag_rec = ss._roster_rec(conn, st_spy, pid, spy_cid, today)
    ag_id = ag_rec["id"]
    fe._save_state(conn, st_spy)
    # Ensure treasury can bear stipend and pick a valid foreign realm top title
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1000", {"t": tid})
    bv0 = ss.book_view(conn, pid, today)
    spy_court = (bv0.get("courts") or [{}])[0].get("id") or rival_tid
    pl_def = ss.place_agent(conn, pid, ag_id, spy_court, "copy_book", today)
    bv_def = ss.book_view(conn, pid, today)
    av_def = next((a for a in bv_def["agents"] if a["id"] == ag_id), {})
    st_mid = fe._load_state(conn)
    ag_mid = st_mid["spy_agents"][ag_id]
    _f_led, _pl_led = ss._do_copy_book(conn, st_mid, ag_mid, "success", today + 1, om._graph(conn), rival_cid)
    copy_led_kind = (ag_mid.get("copy_pending") or {}).get("copy_kind")
    # Order switch via HTTP-forwarded task_target_cid='muster_roll' (statecraft_api shape)
    ag_mid["state"] = "running"
    ag_mid["order_inst"] = ""
    ag_mid["order"] = {}
    fe._save_state(conn, st_mid)
    ord_mr = ss.order_agent(conn, pid, ag_id, "copy_book", today + 2, task_target_cid="muster_roll")
    st_ord = fe._load_state(conn)
    ag_ord = st_ord["spy_agents"][ag_id]
    if ag_ord.get("order"):
        ss._apply_order(conn, st_ord, ag_ord, ag_ord["order"], today + 3)
        fe._save_state(conn, st_ord)
    bv_mr = ss.book_view(conn, pid, today + 3)
    av_mr = next((a for a in bv_mr["agents"] if a["id"] == ag_id), {})
    st_mr = fe._load_state(conn)
    ag_mr = st_mr["spy_agents"][ag_id]
    mr_tgt, mr_tcid = ag_mr.get("task_target"), ag_mr.get("task_target_cid")
    f_mr, _pl_mr = ss._do_copy_book(conn, st_mr, ag_mr, "success", today + 4, om._graph(conn), rival_cid)
    copy_mr_kind = (ag_mr.get("copy_pending") or {}).get("copy_kind")
    # Switching to non-copy task clears task_target and restores plain label
    ss._apply_order(conn, st_mr, ag_mr, {"task": "watch"}, today + 5)
    fe._save_state(conn, st_mr)
    bv_w = ss.book_view(conn, pid, today + 5)
    av_w = next((a for a in bv_w["agents"] if a["id"] == ag_id), {})
    check("13a spy_staff copy_book defaults to 'ledger', accepts 'muster_roll' via task_target/task_target_cid, surfaces task_target & task_label in book_view, and _do_copy_book respects target",
          pl_def.get("ok") is True and av_def.get("task_target") == "ledger"
          and av_def.get("task_label") == "Copy books (Ledger)" and copy_led_kind == "ledger"
          and ord_mr.get("ok") is True and mr_tgt == "muster_roll"
          and mr_tcid == ""
          and av_mr.get("task_target") == "muster_roll"
          and av_mr.get("task_label") == "Copy books (Muster Roll)"
          and copy_mr_kind == "muster_roll" and any("muster roll" in ln.lower() for ln in f_mr)
          and av_w.get("task") == "watch" and av_w.get("task_target") == ""
          and av_w.get("task_label") == "Keep watch",
          str((pl_def, av_def, copy_led_kind, ord_mr, mr_tgt, mr_tcid, av_mr, copy_mr_kind, av_w)))


run()
print(f"{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
