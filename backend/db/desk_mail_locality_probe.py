"""
desk_mail_locality_probe.py - regression probe for bug #12:
  A  10-letter carry cap across gather_desk, take_item, room_items.pickup_items,
     post_house.collect, take_from_desk, and courier hand-delivery overflow fallback.
  B  store_desk & organize_letters move mail between satchel and desk folders,
     preserving read state and allowing subsequent gathers up to the cap.
  C  Physical desk locality: scope="desk" at a foreign desk hides home-desk mail
     and shows only carried + that desk's mail; two desks in one room isolate stored
     mail; omitted scope preserves exact 5-key diplomacy_probe contract.
  D  inventory_api.get_inventory attaches letter_meta with masked unknown/unsigned senders.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

import inventory_api  # noqa: E402
import main as m  # noqa: E402
import post_api  # noqa: E402
import statecraft_api as sa  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from db import name_knowledge, post_engine as pe, post_house, probe_harness, room_items  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _book_ids(book):
    return {l["id"] for th in book.get("threads") or [] for l in th.get("letters") or []}


def main_():
    probe_harness.assert_single_identity()
    conn = m.conn
    pid = pe._player_id(conn)
    locs = m.character_locations
    if post_api._conn is None:
        post_api.configure(conn, get_room=locs.get)
    if inventory_api._conn is None:
        inventory_api.configure(conn)

    # Clear existing carried/desk letters for deterministic count
    for l in pe.all_letters(conn):
        pe._detach_item(conn, l["id"])
        conn.execute("MATCH (i:ItemNode {id: $i}) DELETE i", {"i": l["id"]})

    def _add_desk(aid, nm, room_id):
        conn.execute(
            "CREATE (a:LocationNode {id: $id, name: $nm, type: 'AssetPoint', "
            "polygon: '', footprint: '', blob: '', visual_buildings: '', visual_roads: '', title: ''})",
            {"id": aid, "nm": nm})
        conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) CREATE (r)-[:CONTAINS]->(a)",
                     {"r": room_id, "a": aid})

    home_room = pe.desk_room_of(conn, pid)
    sender = rows(conn, "MATCH (c:Character) WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
                        "RETURN c.id ORDER BY c.id LIMIT 1", {"p": pid})[0][0]
    home_desk = pe.desk_in_room(conn, home_room)
    if not home_desk:
        home_desk = "ap_probe_home_desk"
        _add_desk(home_desk, "Writing Desk", home_room)
    locs[pid] = home_room
    now = pe._now_abs(conn)

    # ---- A: 10-letter carry cap
    lids = []
    for i in range(12):
        lid = pe.create_letter(conn, sender, pid, f"Letter body {i}", sent_minute=now + i, signed=(i > 0))
        pe._deliver_room(conn, pe.load_letter(conn, lid), home_room, [])
        lids.append(lid)

    g1 = post_api.letters_gather_desk(post_api.GatherDeskBody(desk_id=home_desk))
    check("A.1 gather_desk takes 10 of 12 letters and reports partial",
          g1.get("ok") is True and g1.get("count") == 10 and g1.get("left_on_desk") == 2
          and g1.get("partial") is True and len(pe.carried_letters(conn, pid)) == 10, str(g1))

    g2 = post_api.letters_gather_desk(post_api.GatherDeskBody(desk_id=home_desk))
    check("A.2 second gather_desk refuses with satchel_full",
          g2.get("ok") is False and g2.get("reason") == "satchel_full", str(g2))

    left_ids = [lid for lid in lids if lid not in set(g1["gathered"])]
    tf = post_api.letters_take_from_desk(post_api.TakeFromDeskBody(letter_id=left_ids[0], desk_id=home_desk))
    check("A.3 take_from_desk refuses when 10 carried",
          tf.get("ok") is False and tf.get("reason") == "satchel_full", str(tf))

    ti = m.take_item(m.TakeItemRequest(item_id=left_ids[0]))
    check("A.4 take_item refuses ltr_ when 10 carried", ti.get("refused") is True, str(ti))

    placed_lid = pe.create_letter(conn, sender, pid, "Placed letter", sent_minute=now + 50)
    pe._give_item(conn, placed_lid, sender)
    room_items.place_item(conn, placed_lid, home_room, by_cid=sender, now_min=now + 50)
    pu = room_items.pickup_items(conn, pid, home_room, [placed_lid], now + 51)
    check("A.5 room_items.pickup_items refuses ltr_ when 10 carried", pu.get("ok") is False, str(pu))

    orig_counter = post_house.counter_of
    orig_wait = post_house.waiting_for
    post_house.counter_of = lambda c, r: ({"town_id": "t_probe", "town_name": "ProbeTown"}, "")
    post_house.waiting_for = lambda c, p, tid: [pe.load_letter(conn, left_ids[0])]
    try:
        pc = post_house.collect(conn, pid, home_room)
    finally:
        post_house.counter_of = orig_counter
        post_house.waiting_for = orig_wait
    check("A.6 post_house.collect refuses when 10 carried", pc.get("ok") is False and pc.get("count") == 0, str(pc))

    cour_lid = pe.create_letter(conn, sender, pid, "Urgent courier", sent_minute=now + 60)
    pe.deliver_courier_hand(conn, cour_lid, pid, now + 61, [])
    check("A.7 courier hand-delivery overflows to desk when satchel full",
          len(pe.carried_letters(conn, pid)) == 10 and (pe.load_letter(conn, cour_lid) or {}).get("drop_room") == home_room)

    # ---- B: store_desk & organize_letters
    carried_ids = [x[0] for x in pe.carried_letters(conn, pid)]
    pe.set_state(conn, pe.load_letter(conn, carried_ids[0]), "read")
    st_res = post_api.letters_store_desk(post_api.StoreDeskBody(
        letter_ids=carried_ids[:3], desk_id=home_desk, folder="diplomacy"))
    check("B.1 store_desk moves 3 carried letters onto desk and preserves read state",
          st_res.get("ok") is True and st_res.get("count") == 3
          and len(pe.carried_letters(conn, pid)) == 7
          and (pe.load_letter(conn, carried_ids[0]) or {}).get("state") == "read"
          and (pe.load_letter(conn, carried_ids[0]) or {}).get("folder") == "diplomacy"
          and (pe.load_letter(conn, carried_ids[0]) or {}).get("desk_id") == home_desk, str(st_res))

    g3 = post_api.letters_gather_desk(post_api.GatherDeskBody(desk_id=home_desk, letter_ids=left_ids))
    check("B.2 gather_desk can take remaining 2 after storing 3",
          g3.get("ok") is True and g3.get("count") == 2 and len(pe.carried_letters(conn, pid)) == 9, str(g3))

    org = post_api.letters_organize(post_api.OrganizeLettersBody(letter_ids=[carried_ids[1]], folder="archive"))
    check("B.3 organize_letters updates folder on desk letter",
          org.get("ok") is True and (pe.load_letter(conn, carried_ids[1]) or {}).get("folder") == "archive", str(org))

    # ---- C: Physical desk locality + 5-key contract
    raw_book = sa.build_letters_book(conn)
    check("C.1 omitted scope preserves exact 5 top-level keys",
          set(raw_book) == {"threads", "pending", "on_the_road", "me", "me_name"}, str(set(raw_book)))

    foreign_room = rows(conn, "MATCH (r:LocationNode {type: 'Room'}) WHERE r.id <> $h "
                              "RETURN r.id ORDER BY r.id LIMIT 1", {"h": home_room})[0][0]
    foreign_desk = pe.desk_in_room(conn, foreign_room)
    if not foreign_desk:
        foreign_desk = "ap_probe_foreign_desk"
        _add_desk(foreign_desk, "Writing Desk", foreign_room)
    locs[pid] = foreign_room
    f_book = sa.build_letters_book(conn, scope="desk", desk_id=foreign_desk, here_room=foreign_room)
    f_ids = _book_ids(f_book)
    home_stored_id = carried_ids[0]
    check("C.2 foreign desk includes carried mail, excludes home-desk stored mail",
          f_book.get("at_own_desk") is False and carried_ids[3] in f_ids and home_stored_id not in f_ids, str(f_book))
    try:
        post_api.read_letter(home_stored_id, desk_id=foreign_desk)
        home_read_blocked = False
    except HTTPException as exc:
        home_read_blocked = exc.status_code in (403, 409)
    check("C.3 read_letter refuses home-desk letter from foreign room", home_read_blocked)
    n_before_foreign = len(pe.carried_letters(conn, pid))
    st_foreign = post_api.letters_store_desk(post_api.StoreDeskBody(letter_ids=[carried_ids[3]], desk_id=foreign_desk))
    check("C.3b store_desk refuses foreign desk and preserves carried count",
          st_foreign.get("ok") is False and st_foreign.get("reason") == "not_own_desk"
          and len(pe.carried_letters(conn, pid)) == n_before_foreign, str(st_foreign))

    locs[pid] = home_room
    desk_2 = "ap_probe_home_desk_2"
    _add_desk(desk_2, "Writing Table", home_room)
    post_api.letters_store_desk(post_api.StoreDeskBody(letter_ids=[carried_ids[3]], desk_id=desk_2, folder="matters"))
    b1 = _book_ids(sa.build_letters_book(conn, scope="desk", desk_id=home_desk, here_room=home_room))
    b2 = _book_ids(sa.build_letters_book(conn, scope="desk", desk_id=desk_2, here_room=home_room))
    check("C.4 second desk in same room isolates its stored letter from first desk",
          carried_ids[3] in b2 and carried_ids[3] not in b1 and home_stored_id in b1)
    try:
        post_api.read_letter(carried_ids[3], desk_id=home_desk)
        wrong_desk_blocked = False
    except HTTPException as exc:
        wrong_desk_blocked = exc.status_code == 403
    check("C.5 read_letter with desk_1 refuses letter stored in desk_2", wrong_desk_blocked)

    sat_ids = _book_ids(sa.build_letters_book(conn, scope="satchel"))
    check("C.6 scope=satchel returns only carried letters",
          carried_ids[4] in sat_ids and home_stored_id not in sat_ids and carried_ids[3] not in sat_ids)

    # ---- D: Satchel letter_meta with masked unknown/unsigned sender
    unk_sender = rows(conn, "MATCH (c:Character) WHERE c.id <> $p AND c.id <> $s "
                            "RETURN c.id ORDER BY c.id LIMIT 1", {"p": pid, "s": sender})[0][0]
    conn.execute("MATCH (p:Character {id: $p})-[r:KNOWS_NAME]->(c:Character {id: $u}) DELETE r",
                 {"p": pid, "u": unk_sender})
    unk_lid = pe.create_letter(conn, unk_sender, pid, "Secret", sent_minute=now + 70, signed=False)
    pe._give_item(conn, unk_lid, pid)
    inv = inventory_api.get_inventory("player")
    meta_map = {it["id"]: it.get("letter_meta") for it in inv.get("items") or [] if it.get("letter_meta")}
    check("D.1 get_inventory attaches letter_meta with masked unsigned sender and letter_cap",
          inv.get("letter_cap") == 10 and (meta_map.get(unk_lid) or {}).get("sender") == "an unsigned hand"
          and (meta_map.get(unk_lid) or {}).get("sealed") is True, str(meta_map.get(unk_lid)))

    from fastapi.testclient import TestClient  # noqa: E402
    client = TestClient(m.app)

    # ---- E: Iteration 2 regressions
    check("E.1 organize_letters returns count and store_desk rejects empty letter_ids",
          org.get("count") == 1
          and (r_emp := client.post("/api/letters/store_desk", json={"desk_id": home_desk, "folder": "diplomacy"}).json()).get("ok") is False
          and r_emp.get("reason") == "no_letters" and r_emp.get("cap") == 10 and "carried" in r_emp, str(r_emp))

    check("E.2 letter_room_flags marks replied and ignored unsealed",
          pe.letter_room_flags(pe.json.dumps({"kind": "letter", "state": "replied", "recipient_cid": pid}), pid) == {"sealed": False, "to_you": True, "urgent": False}
          and pe.letter_room_flags(pe.json.dumps({"kind": "letter", "state": "ignored", "recipient_cid": pid}), pid) == {"sealed": False, "to_you": True, "urgent": False})

    rep_lid = pe.create_letter(conn, sender, pid, "Replied body", sent_minute=now + 71)
    out_lid = pe.create_letter(conn, pid, sender, "Outgoing body", sent_minute=now + 72)
    for lid in (rep_lid, out_lid):
        pe._give_item(conn, lid, pid)
    pe.set_state(conn, pe.load_letter(conn, rep_lid), "replied")
    # Park surplus carried mail on desk_2 so home_desk + carried <= 10
    cur_c = [x[0] for x in pe.carried_letters(conn, pid) if x[0] not in (rep_lid, out_lid)]
    if len(cur_c) > 3:
        post_api.letters_store_desk(post_api.StoreDeskBody(letter_ids=cur_c[:len(cur_c) - 3], desk_id=desk_2))
    post_api.letters_store_desk(post_api.StoreDeskBody(letter_ids=[rep_lid, out_lid], desk_id=home_desk))
    g_bad = client.post("/api/letters/gather_desk", json={"desk_id": "nonexistent_desk_xyz"}).json()
    g_sfx = client.post("/api/letters/gather_desk", json={"desk_id": f"{home_desk}:a"}).json()
    check("E.3 gather_desk rejects bogus desk_id, strips :a suffix, and takes home replied/outgoing",
          g_bad.get("ok") is False and g_bad.get("reason") == "not_at_desk"
          and g_sfx.get("ok") is True and rep_lid in (g_sfx.get("gathered") or []) and out_lid in (g_sfx.get("gathered") or []),
          f"bad={g_bad} sfx={g_sfx}")

    post_api.letters_store_desk(post_api.StoreDeskBody(letter_ids=[rep_lid], desk_id=home_desk))
    pe.set_state(conn, pe.load_letter(conn, rep_lid), "read")
    client.post("/api/item/take", json={"item_id": rep_lid})
    lt_taken = pe.load_letter(conn, rep_lid) or {}
    check("E.4 take_item clears drop_room and desk_id on read letter",
          lt_taken.get("state") == "read" and not lt_taken.get("drop_room") and not lt_taken.get("desk_id"), str(lt_taken))

    # Top up to 10 carried, then drop 1 own letter onto floor
    n_fill = 0
    while len(pe.carried_letters(conn, pid)) < 10:
        n_fill += 1
        fl = pe.create_letter(conn, sender, pid, f"Fill {n_fill}", sent_minute=now + 80 + n_fill)
        pe._give_item(conn, fl, pid)
    own_placed = pe.carried_letters(conn, pid)[0][0]
    room_items.drop_items(conn, pid, home_room, [own_placed], now + 95)
    inv_pl = client.get("/api/inventory/player").json()
    inv_ltr_ids = [it["id"] for it in inv_pl.get("items") or [] if str(it.get("id", "")).startswith("ltr_")]
    r_read_pl = client.get(f"/api/letter/{own_placed}")
    check("E.5 placed ltr_ excluded from /api/inventory/player and readable in same room",
          own_placed not in inv_ltr_ids and len(inv_ltr_ids) == 9 and r_read_pl.status_code == 200,
          f"ltrs={len(inv_ltr_ids)} read={r_read_pl.status_code}")

    cap_lid = pe.create_letter(conn, sender, pid, "Cap filler", sent_minute=now + 96)
    pe._give_item(conn, cap_lid, pid)
    pu_own = room_items.pickup_items(conn, pid, home_room, [own_placed], now + 97)
    xf_lid = pe.create_letter(conn, sender, pid, "Transfer cap", sent_minute=now + 98)
    pe._give_item(conn, xf_lid, sender)
    r_xf = client.post("/api/inventory/transfer", json={"from_id": sender, "to_id": pid, "item_id": xf_lid})
    check("E.6 pickup_items own placed letter and /api/inventory/transfer enforce 10-cap",
          pu_own.get("ok") is False and r_xf.status_code == 400 and len(pe.carried_letters(conn, pid)) == 10,
          f"pu={pu_own} xf={r_xf.status_code} carried={len(pe.carried_letters(conn, pid))}")

    for l in pe.all_letters(conn):
        pe._detach_item(conn, l["id"])
        conn.execute("MATCH (i:ItemNode {id: $i}) DELETE i", {"i": l["id"]})
    for i in range(12):
        lid = pe.create_letter(conn, sender, pid, f"Desk12 {i}", sent_minute=now + 100 + i)
        pe._place_item(conn, lid, home_room)
        pe.set_state(conn, pe.load_letter(conn, lid), "delivered_room", drop_room=home_room, desk_id=home_desk)
    g12_1 = client.post("/api/letters/gather_desk", json={"desk_id": f"{home_desk}:a"}).json()
    g12_2 = client.post("/api/letters/gather_desk", json={"desk_id": f"{home_desk}:a"}).json()
    check("E.7 gather_desk with :a suffix reports left_on_desk=2, partial=True then satchel_full",
          g12_1.get("ok") is True and g12_1.get("count") == 10 and g12_1.get("left_on_desk") == 2
          and g12_1.get("partial") is True
          and g12_2.get("ok") is False and g12_2.get("reason") == "satchel_full" and g12_2.get("left_on_desk") == 2,
          f"g1={g12_1} g2={g12_2}")

    orig_id = pe.create_letter(conn, sender, unk_sender, "Spy copy", origin="instrument", sent_minute=now + 120)
    cp_id = pe.copy_letter_for(conn, pe.load_letter(conn, orig_id), pid, sender, now + 121)
    cp_ltr = pe.load_letter(conn, cp_id) or {}
    cp_owns = rows(conn, "MATCH (c:Character {id: $p})-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN count(r)",
                   {"p": pid, "i": cp_id})[0][0]
    cp_at = rows(conn, "MATCH (i:ItemNode {id: $i})-[:ITEM_AT]->(r:LocationNode) RETURN r.id", {"i": cp_id})
    want_room = pe.desk_room_of(conn, pid) or pe._bed_of(conn, pid)
    check("E.8 copy_letter_for overflows to desk at 10-cap and preserves purloined state",
          bool(cp_id) and len(pe.carried_letters(conn, pid)) == 10 and cp_owns == 0
          and bool(cp_at) and cp_at[0][0] == want_room
          and cp_ltr.get("state") == "purloined" and cp_ltr.get("desk_id") == "",
          f"cp={cp_id} owns={cp_owns} at={cp_at} want={want_room} ltr={cp_ltr}")

    m.conn.close()
    m.db.close()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:", FAILED)
        sys.exit(1)


if __name__ == "__main__":
    main_()
