"""
order_post_probe.py - player justice orders BY LETTER (plan P8a, WP-F; db/matter_post.py).

Every player justice order routes through matter_post.order_gate: same room or at home with no
carrier acts at once; elsewhere returns by_letter with the lord's plain prefill, seals in
POST /api/letter/send `orders`, rides until on_delivered, and leaves nothing on the world until
it lands.

Runs offline on a COPY of the world (no server, no model):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe order_post_probe

  A  carrier in the lord's room -> order_gate is None (acts at once)
  B  carrier elsewhere in the keep -> by_letter with exact prefill and order key; no case yet
  C  chancellor is the accused -> steward carries the accuse order
  D  no carrier at home -> order_gate is None; no carrier away -> HTTP 409 refused
  E  sealed accuse leaves NO case and NO bound_over deed while riding; accusable_deeds marks it
     pressable: False; second identical order is refused; /api/deeds & /api/deed/{id} carry
     riding; letter read view lists orders
  F  on_delivered lands the accuse -> CaseNode + bound_over deed exist, record dropped, rows lose
     riding, letter marks order landed
  G  lost letter (returned / purloined) drops record, leaves no case, no bound_over, no failure
  H  carrier dead on arrival -> failure recorded in order_failures, no case, rows carry
     order_failed, cleared when a new order for the same key is sealed or acted
  I  mission double-booking refused (409), remaining order prefills match spec, unknown deed
     answers identically to missing deed (knowledge gate)
  R  (fix round 2) the lord AT HOME and his spymaster abroad -> "is away", nothing started; the lord
     away -> a by_letter note that WAITS; open country -> no post; a halted journey is not riding; a
     companion on the road with him -> "on the road with you"; search falls back to the free officer;
     the own-lands refusal; a soul order shows on the case file; per-soul entries stay off the deed's
     lists; a failed seal withdraws the letter before any other mark; an officer abroad as an ENVOY is
     never handed the order by the real post round (it waits on his bed and acts when he is home)
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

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


def cases_for_deed(conn, deed_id):
    return rows(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id, k.state ORDER BY k.id",
                {"d": deed_id})


def bound_over_count(conn, accused_cid):
    return len(rows(
        conn, "MATCH (c:Character {id: $a})-[:INVOLVED_IN]->(d:Deed) "
              "WHERE d.kind = 'bound_over' RETURN d.id ORDER BY d.id", {"a": accused_cid}))


def _find_rooms(conn, pid):
    import justice_api
    from db import justice_engine as je, word
    seat = word.seat_of(conn, pid)
    held_places, held_counties = justice_api._player_counties(pid, conn)
    held_set = set(held_places or ()) | set(held_counties or ())
    if seat:
        held_set.add(seat)
    home_rooms, away_room = [], ""
    for (rid,) in rows(conn, "MATCH (l:LocationNode) RETURN l.id ORDER BY l.id"):
        pl = word.place_of(conn, rid)
        if not pl:
            continue
        if seat and pl == seat:
            if len(home_rooms) < 2:
                home_rooms.append(rid)
        elif seat and pl not in held_set and not away_room:
            cty = je.county_of(conn, pl)
            if not cty or cty not in held_set:
                away_room = rid
        if len(home_rooms) >= 2 and away_room:
            break
    return seat, home_rooms, away_room


def main_():
    import main as m
    import cases_api
    import deeds_api
    import herald_api
    import justice_api
    import post_api
    from fastapi import HTTPException
    from post_api import SendRequest
    from db import (deeds, dungeon, justice_engine as je, matters, matter_post,
                    name_knowledge as nk, officer_missions as om,
                    post_engine as pe, word)

    conn = m.conn
    justice_api.configure(conn)
    cases_api.configure(conn)
    herald_api.configure(conn)
    pid = matters.player_id(conn)
    if not pid:
        check("0.1 a lord to give orders", False)
        return _end()
    post_api._too_dark = lambda _pid: False
    try:
        import line_editor
        line_editor.edit_if_needed = lambda *a, **k: {"changed": False, "line": ""}
    except Exception:
        pass
    locs = m.character_locations
    today = matters._today(conn)
    now = today * 1440 + 600

    seat, home_rooms, away_room = _find_rooms(conn, pid)
    check("0.1 seat with two rooms and an away room found",
          bool(seat) and len(home_rooms) >= 2 and bool(away_room),
          f"seat={seat} home={home_rooms} away={away_room}")
    if not seat or len(home_rooms) < 2 or not away_room:
        return _end()
    room_lord, room_other = home_rooms[0], home_rooms[1]
    locs[pid] = room_lord

    # Clean order state before starting
    ms = matters.load_matters_state(conn)
    ms.pop(matter_post.ORDER_KEY, None)
    ms.pop(matter_post.ORDER_FAILED_KEY, None)
    matters.save_matters_state(conn, ms)

    # Locate or seat chancellor, steward, marshal, spymaster + 2 living non-council subjects
    spare_all = [r[0] for r in rows(
        conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE c.id <> $p "
              "AND coalesce(c.is_dead, false) = false AND coalesce(c.council_of, '') = '' "
              "RETURN DISTINCT c.id ORDER BY c.id", {"p": pid})
        if pe.place_of_char(conn, r[0]) and not dungeon.edge_of(conn, r[0])]
    spare = ([c for c in spare_all if pe.place_of_char(conn, c) == seat]
             + [c for c in spare_all if pe.place_of_char(conn, c) != seat])

    def ensure_officer(seat_name, role_label, avoid=()):
        cid = om.seat_holder(conn, pid, seat_name)
        if cid and cid not in avoid and not dungeon.edge_of(conn, cid):
            return cid
        if cid and cid in avoid:
            old_r = rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
            kept = [r for r in ((old_r[0][0] if old_r else None) or [])
                    if str(r).strip().lower() != seat_name]
            conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": cid, "r": kept})
        elif cid:
            conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": cid})
        for c in list(spare):
            if c in avoid:
                continue
            spare.remove(c)
            conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p, c.roles = [$r]",
                         {"c": c, "p": pid, "r": role_label})
            return c
        return ""

    chan = ensure_officer("chancellor", "Chancellor")
    stew = ensure_officer("steward", "Steward", avoid=(chan,))
    mars = ensure_officer("marshal", "Marshal", avoid=(chan, stew))
    spy = ensure_officer("spymaster", "Spymaster", avoid=(chan, stew, mars))
    used = {pid, chan, stew, mars, spy}
    open_acc = {r[0] for r in rows(
        conn, "MATCH (k:CaseNode) WHERE k.state IN ['accused', 'bound_over', 'tried'] "
              "RETURN DISTINCT coalesce(k.accused_id, '')")}
    subjects = [c for c in spare if c not in used and c not in open_acc] or [c for c in spare if c not in used]
    check("0.2 officers and subjects available",
          bool(chan) and bool(stew) and bool(mars) and bool(spy) and len(subjects) >= 2,
          f"chan={chan} stew={stew} mars={mars} spy={spy} subj={len(subjects)}")
    if not (chan and stew and mars and spy and len(subjects) >= 2):
        return _end()
    V1, V2 = subjects[0], subjects[1]
    for c in (chan, stew, mars, spy, V1, V2):
        if c:
            nk.ensure_knows_name(conn, pid, c, "met", now)
    namer = deeds.viewer_namer(conn, pid)

    # the world may hand us an officer already about a matter of the world's own (the 11-25 testbed's spymaster
    # was): end it on the copy, so every refusal below is the one the section sets up
    _ost = om._fe()._load_state(conn)
    _busy = [x for x in om._missions(_ost) if x.get("officer_cid") in (chan, stew, mars, spy) and x.get("state") in om.ACTIVE]
    for x in _busy:
        x["state"] = "done"
    if _busy:
        om._fe()._save_state(conn, _ost)

    # Place officers in room_other by default (not face to face with lord)
    for c in (chan, stew, mars, spy):
        if c:
            locs[c] = room_other

    def make_crime(doer, tag_offset=0, kind="theft"):
        did = deeds.record(conn, kind, doer, victim_id=pid, fort_id=seat,
                           minute=now - 2000 - tag_offset)
        deeds.learn(conn, pid, did, "saw", now - 1500 - tag_offset, queue=False)
        return did

    def window_row(deed_id):
        w = deeds_api.window(conn, pid)
        for g in w["groups"]:
            for r in g["rows"]:
                if r["id"] == deed_id:
                    return r
        return None

    # ================================================================ A
    print("\n--- A: carrier in the lord's room -> gate is None (direct) ---")
    d_direct = make_crime(V1, 10)
    locs[chan] = room_lord
    g_a = matter_post.order_gate(conn, pid, "accuse", {"deed_id": d_direct, "doer_id": V1}, locs=locs)
    check("A.1 carrier in lord's room -> order_gate returns None", g_a is None, str(g_a))
    r_a = justice_api.post_accuse({"deed_id": d_direct, "doer_id": V1})
    check("A.2 post_accuse acts directly when face to face",
          r_a.get("ok") is True and bool(r_a.get("case_id")), str(r_a))
    locs[chan] = room_other

    # ================================================================ B
    print("\n--- B: carrier elsewhere in the keep -> by page; no page free -> by_letter with exact prefill ---")
    d_ride = make_crime(V2, 20, kind="assault")
    bo_v2_0 = bound_over_count(conn, V2)
    # crime-flow C2.5 (PLAN 11 Q2): an officer elsewhere in the SAME keep gets the order by the
    # lord's page at once (sealed, walked to him, acting on the page's arrival), not by letter
    r_pg = justice_api.post_accuse({"deed_id": d_ride, "doer_id": V2})
    _pg_key = f"order:accuse:{d_ride}:{V2}"
    _pg_rec = matter_post.riding_orders(conn).get(_pg_key) or {}
    check("B.0 in the keep the page carries it: by_page to the chancellor, the order riding on the page",
          r_pg.get("ok") is True and r_pg.get("reason") == "by_page"
          and (r_pg.get("order") or {}).get("key") == _pg_key
          and _pg_rec.get("to") == chan
          and str(_pg_rec.get("letter_id") or "").startswith(matter_post.PAGE_LID), str(r_pg))
    check("B.0b ...and nothing has happened yet: no case, no bound_over deed (the page is still walking)",
          not cases_for_deed(conn, d_ride) and bound_over_count(conn, V2) == bo_v2_0)
    # The rest of this probe proves the LETTER route, which an in-keep order still takes when
    # no page can go (abed, busy, away): recall the page's errand and keep the page unavailable.
    from db import errand_engine
    errand_engine._errands.pop(str(_pg_rec.get("letter_id") or "")[len(matter_post.PAGE_LID):], None)
    _orecs = matter_post.riding_orders(conn)
    _orecs.pop(_pg_key, None)
    matter_post._save_omap(conn, matter_post.ORDER_KEY, _orecs, matter_post.RECORDS_BOUND, "sealed_min")
    errand_engine.page_for_order = lambda officer_cid: (None, "your page cannot go")
    r_b = justice_api.post_accuse({"deed_id": d_ride, "doer_id": V2})
    want_prefill = f"Lay it before my court: {justice_api.matter_of('assault')}, against {namer(V2)}."
    check("B.1 post_accuse returns 200 by_letter to chancellor",
          r_b.get("ok") is False and r_b.get("reason") == "by_letter"
          and (r_b.get("letter_to") or {}).get("cid") == chan, str(r_b))
    check("B.2 exact prefill string and order key",
          r_b.get("prefill") == want_prefill
          and (r_b.get("order") or {}).get("key") == f"order:accuse:{d_ride}:{V2}"
          and (r_b.get("order") or {}).get("kind") == "accuse", str(r_b))
    check("B.3 nothing happened yet: no case and no bound_over deed",
          not cases_for_deed(conn, d_ride) and bound_over_count(conn, V2) == bo_v2_0)

    # ================================================================ C
    print("\n--- C: chancellor is the accused -> steward carries it ---")
    d_chan = make_crime(chan, 30)
    r_c = justice_api.post_accuse({"deed_id": d_chan, "doer_id": chan})
    check("C.1 chancellor accused -> steward carries the order",
          r_c.get("ok") is False and r_c.get("reason") == "by_letter"
          and (r_c.get("letter_to") or {}).get("cid") == stew, str(r_c))

    # ================================================================ D
    print("\n--- D: no carrier at home vs away ---")
    court_offs = [c for c in (chan, stew, mars) if c]
    for c in court_offs:
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": c})
    try:
        locs[pid] = room_lord
        g_home = matter_post.order_gate(conn, pid, "accuse", {"deed_id": d_ride, "doer_id": V2}, locs=locs)
        check("D.1 no carrier + at home -> order_gate returns None", g_home is None, str(g_home))
        locs[pid] = away_room
        try:
            matter_post.order_gate(conn, pid, "accuse", {"deed_id": d_ride, "doer_id": V2}, locs=locs)
            away_res = "allowed"
        except HTTPException as exc:
            away_res = f"{exc.status_code}:{exc.detail}"
        check("D.2 no carrier + away -> HTTP 409 refused",
              away_res == "409:There is no one to carry that order.", away_res)
    finally:
        locs[pid] = room_lord
        for c in court_offs:
            conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p", {"c": c, "p": pid})

    # ================================================================ E
    print("\n--- E: sealed accuse rides (no case, not pressable, row carries riding) ---")
    ord_spec = r_b["order"]
    res_s = post_api.send_letter(SendRequest(recipient_cid=chan, body="", orders=[ord_spec]))
    lid = res_s.get("letter_id") or ""
    lt = pe.load_letter(conn, lid) if lid else None
    check("E.1 letter sealed with empty body -> prefill fills body",
          res_s.get("status") == "ok" and bool(lt) and (lt or {}).get("body") == want_prefill,
          str(res_s)[:240])
    check("E.2 sealed accuse leaves NO case and NO bound_over deed while riding",
          not cases_for_deed(conn, d_ride) and bound_over_count(conn, V2) == bo_v2_0)
    check("E.3 riding_orders holds the record",
          (matter_post.riding_orders(conn).get(ord_spec["key"]) or {}).get("letter_id") == lid)
    acc_rows = justice_api.accusable_deeds(conn, pid, [V2], only_id=d_ride)
    check("E.4 accusable_deeds marks the deed pressable: False while riding",
          bool(acc_rows) and acc_rows[0].get("pressable") is False, str(acc_rows))
    try:
        justice_api.post_accuse({"deed_id": d_ride, "doer_id": V2})
        dup_route = "allowed"
    except HTTPException as exc:
        dup_route = f"{exc.status_code}:{exc.detail}"
    check("E.5 second identical post_accuse while riding is refused 409",
          dup_route.startswith("409:That order is already on its way to "), dup_route)
    try:
        post_api.send_letter(SendRequest(recipient_cid=chan, body="Again.", orders=[ord_spec]))
        dup_seal = "sealed"
    except HTTPException as exc:
        dup_seal = f"{exc.status_code}:{exc.detail}"
    check("E.6 second letter with identical order is refused 400",
          dup_seal.startswith("400:That order is already on its way to "), dup_seal)
    row_e = window_row(d_ride)
    det_e = deeds_api.detail(conn, pid, d_ride)
    check("E.7 /api/deeds row and /api/deed/{id} carry riding",
          (row_e or {}).get("riding") == {"kind": "accuse", "to_name": namer(chan), "doer_id": V2}
          and det_e.get("riding") == {"kind": "accuse", "to_name": namer(chan), "doer_id": V2},
          f"row={(row_e or {}).get('riding')} det={det_e.get('riding')}")
    # Letter view shows orders carried
    at_r = rows(conn, "MATCH (i:ItemNode {id: $i})-[:ITEM_AT]->(r:LocationNode) RETURN r.id ORDER BY r.id", {"i": lid})
    old_loc = locs.get(pid)
    if at_r:
        locs[pid] = at_r[0][0]
    try:
        rv = post_api.read_letter(lid)
        check("E.8 letter read view lists orders carried",
              len(rv.get("orders") or []) == 1 and rv["orders"][0].get("key") == ord_spec["key"],
              str(rv.get("orders")))
    finally:
        locs[pid] = old_loc

    # ================================================================ F
    print("\n--- F: on_delivered lands the accuse ---")
    pe._deliver_hand(conn, pe.load_letter(conn, lid), now + 60, [], to_player=False)
    check("F.1 on_delivered creates the CaseNode and bound_over deed",
          bool(cases_for_deed(conn, d_ride)) and bound_over_count(conn, V2) > bo_v2_0,
          f"cases={cases_for_deed(conn, d_ride)} bo={bound_over_count(conn, V2)} vs {bo_v2_0}")
    check("F.2 record dropped from riding_orders",
          ord_spec["key"] not in matter_post.riding_orders(conn))
    row_f = window_row(d_ride)
    det_f = deeds_api.detail(conn, pid, d_ride)
    check("F.3 rows lose riding after delivery",
          (row_f or {}).get("riding") is None and det_f.get("riding") is None,
          f"row={(row_f or {}).get('riding')} det={det_f.get('riding')}")
    lt_f = pe.load_letter(conn, lid) or {}
    check("F.4 letter marks order landed",
          any(a.get("order") and a.get("landed") is True for a in lt_f.get("matter_answers") or []),
          str(lt_f.get("matter_answers")))

    # ================================================================ G
    print("\n--- G: lost letter leaves nothing and no failure ---")
    d_lost = make_crime(V2, 40, kind="bribery")
    bo_g0 = bound_over_count(conn, V2)
    r_g = justice_api.post_accuse({"deed_id": d_lost, "doer_id": V2})
    res_g = post_api.send_letter(SendRequest(recipient_cid=chan, body="", orders=[r_g["order"]]))
    lg = pe.load_letter(conn, res_g.get("letter_id") or "")
    pe._return_to_sender(conn, lg)
    check("G.1 returned letter drops riding record, leaves no case, no bound_over, no failure",
          r_g["order"]["key"] not in matter_post.riding_orders(conn)
          and not cases_for_deed(conn, d_lost)
          and bound_over_count(conn, V2) == bo_g0
          and r_g["order"]["key"] not in matter_post.order_failures(conn))
    acc_g = justice_api.accusable_deeds(conn, pid, [V2], only_id=d_lost)
    check("G.2 deed is pressable again and row has no riding",
          bool(acc_g) and acc_g[0].get("pressable") is True
          and (window_row(d_lost) or {}).get("riding") is None)

    # ================================================================ H
    print("\n--- H: carrier dead on arrival -> failure and no case ---")
    bo_h0 = bound_over_count(conn, V2)
    res_h = post_api.send_letter(SendRequest(recipient_cid=chan, body="", orders=[r_g["order"]]))
    lh_id = res_h.get("letter_id") or ""
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": chan})
    try:
        pe._deliver_hand(conn, pe.load_letter(conn, lh_id), now + 120, [], to_player=False)
    finally:
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": chan})
    of_h = matter_post.order_failures(conn).get(r_g["order"]["key"]) or {}
    check("H.1 dead carrier on arrival leaves no case, no bound_over, and records failure",
          not cases_for_deed(conn, d_lost) and bound_over_count(conn, V2) == bo_h0
          and bool(of_h.get("reason")) and of_h.get("to_name") == namer(chan), str(of_h))
    row_h = window_row(d_lost)
    det_h = deeds_api.detail(conn, pid, d_lost)
    check("H.2 /api/deeds row and /api/deed/{id} show order_failed",
          bool((row_h or {}).get("order_failed")) and bool(det_h.get("order_failed"))
          and det_h["order_failed"].get("kind") == "accuse",
          f"row={(row_h or {}).get('order_failed')} det={det_h.get('order_failed')}")
    # Sealing a new order for the same key clears the failure
    res_h2 = post_api.send_letter(SendRequest(recipient_cid=chan, body="", orders=[r_g["order"]]))
    check("H.3 new seal for same key clears order_failed",
          bool(res_h2.get("letter_id"))
          and r_g["order"]["key"] not in matter_post.order_failures(conn)
          and (window_row(d_lost) or {}).get("order_failed") is None)
    pe._return_to_sender(conn, pe.load_letter(conn, res_h2["letter_id"]))

    # ================================================================ I
    print("\n--- I: mission double-booking, prefills, and knowledge gate ---")
    d_rum = deeds.record(conn, "theft", V1, victim_id=pid, fort_id=seat, minute=now - 3000)
    deeds.learn(conn, pid, d_rum, "told", now - 2500, queue=False)
    r_li = deeds_api.post_look_into({"deed_id": d_rum})
    check("I.1 look_into by_letter to spymaster with exact prefill",
          r_li.get("reason") == "by_letter"
          and (r_li.get("letter_to") or {}).get("cid") == spy
          and r_li.get("prefill") == "Look into this for me, and tell me what you find.", str(r_li))
    res_li = post_api.send_letter(SendRequest(recipient_cid=spy, body="", orders=[r_li["order"]]))
    try:
        cases_api.post_watch({"cid": V1})
        double_m = "allowed"
    except HTTPException as exc:
        double_m = f"{exc.status_code}:{exc.detail}"
    check("I.2 second mission order to spymaster while one rides is refused 409",
          double_m == f"409:{namer(spy)} already has an order of yours on the road.", double_m)
    pe._return_to_sender(conn, pe.load_letter(conn, res_li["letter_id"]))

    # Knowledge gate: unknown deed answers identically to missing deed
    d_secret = deeds.record(conn, "theft", V1, victim_id=V2, fort_id=seat, minute=now - 3500)
    def _acc_err(did):
        try:
            justice_api.post_accuse({"deed_id": did, "doer_id": V1})
            return "ok"
        except HTTPException as exc:
            return f"{exc.status_code}:{exc.detail}"
    check("I.3 unknown deed answers identically to missing deed on post_accuse",
          _acc_err(d_secret) == _acc_err("deed_does_not_exist_999"),
          f"{_acc_err(d_secret)} vs {_acc_err('deed_does_not_exist_999')}")

    # Exact prefill spot checks for remaining kinds
    check("I.4 watch/read_letters/search exact prefills",
          matter_post.order_prefill(conn, pid, "watch", {"cid": V1})
          == f"Have {namer(V1)} watched, and tell me what you see."
          and matter_post.order_prefill(conn, pid, "read_letters", {"cid": V1})
          == f"Have {namer(V1)}'s letters copied to me."
          and matter_post.order_prefill(conn, pid, "search", {"officer_cid": spy, "target_cid": V1})
          == f"Search {namer(V1)}'s chamber, and bring me what you find.")

    # ============================================================ Neon review fixes (S1-S11)
    import tick_engine

    def jr(leader, comps=()):
        return {"v": 2, "char_id": leader, "kind": "",
                "party": {"leader": leader, "companions": list(comps), "knights": [], "guards": []}}
    real_lj = tick_engine._load_journeys

    def journeys(*js):
        tick_engine._load_journeys = lambda: list(js)

    def gate_err(kind, args, at=None):
        old = locs.get(pid)
        if at:
            locs[pid] = at
        try:
            return matter_post.order_gate(conn, pid, kind, args, locs=locs)
        except HTTPException as exc:
            return f"{exc.status_code}:{exc.detail}"
        finally:
            locs[pid] = old

    acc_args = {"deed_id": d_ride, "doer_id": V2}

    # ================================================================ J  (S1: no orders by magic from the road)
    print("\n--- J: the road ---")
    try:
        locs[pid] = room_lord
        locs[chan] = room_lord          # the officer's record says: the lord's own room
        check("J.0 same recorded room, nobody riding -> face to face", matter_post.face_to_face(conn, pid, chan, locs))
        journeys(jr(pid))
        check("J.1 lord riding, officer in his recorded room -> NOT face to face",
              not matter_post.face_to_face(conn, pid, chan, locs))
        j2 = gate_err("accuse", acc_args)
        check("J.2 the gate refuses an order from the road, in words",
              isinstance(j2, str) and j2.startswith("409:You are on the road"), str(j2))
        journeys(jr(pid, [chan]))
        check("J.3 riding in the SAME party -> face to face, the gate acts at once",
              matter_post.face_to_face(conn, pid, chan, locs) and gate_err("accuse", acc_args) is None)
        journeys(jr(pid), jr(chan))
        check("J.4 both riding, different parties -> not face to face",
              not matter_post.face_to_face(conn, pid, chan, locs))
        journeys(jr(chan))
        check("J.5 officer riding, lord at a recorded room that matches -> not face to face",
              not matter_post.face_to_face(conn, pid, chan, locs))
    finally:
        tick_engine._load_journeys = real_lj
        locs[chan] = room_other
        locs[pid] = room_lord

    # ================================================================ K  (S3: an officer who is away does not carry it)
    print("\n--- K: officers abroad ---")
    try:
        journeys(jr(chan))
        k1 = gate_err("accuse", acc_args)
        check("K.1 chancellor abroad -> the order falls through to the steward",
              isinstance(k1, dict) and (k1.get("letter_to") or {}).get("cid") == stew, str(k1))
        journeys(jr(chan), jr(stew), jr(mars))
        check("K.2 every court officer abroad, lord in his hall -> acts at once (his to speak)",
              gate_err("accuse", acc_args) is None)
        k3 = gate_err("accuse", acc_args, at=away_room)
        check("K.3 ... and with the lord away too -> NOT refused 'is away' (a location oracle): a note to the first officer, that waits",
              isinstance(k3, dict) and k3.get("reason") == "by_letter" and (k3.get("letter_to") or {}).get("cid") == chan, str(k3))
        journeys(jr(spy))
        k4 = gate_err("look_into", {"deed_id": d_rum}, at=away_room)
        check("K.4 the spymaster abroad, lord away from home -> a by_letter body to him (it waits for his return)",
              isinstance(k4, dict) and (k4.get("letter_to") or {}).get("cid") == spy, str(k4))
        k4b = gate_err("look_into", {"deed_id": d_rum})
        check("K.4b the spymaster abroad, lord AT HOME -> refused 'is away', nothing offered",
              k4b == f"409:{namer(spy)} is away; the order must wait.", str(k4b))
        # an order that rides when the officer then goes abroad is not acted from his empty bed
        tick_engine._load_journeys = real_lj
        d_k = make_crime(V2, 70, kind="theft")
        r_k = justice_api.post_accuse({"deed_id": d_k, "doer_id": V2})
        res_k = post_api.send_letter(SendRequest(recipient_cid=chan, body="", orders=[r_k["order"]]))
        lk = pe.load_letter(conn, res_k["letter_id"])
        # crime-flow A2 item 9: an order letter left in its officer's room is taken up AT ONCE
        # (_deliver_room -> _collect), so he is abroad before it lands on his bed
        journeys(jr(chan))
        pe._deliver_room(conn, lk, room_other, [])           # on his bed
        pe._collect(conn, pe.load_letter(conn, lk["id"]), now + 800)
        lk2 = pe.load_letter(conn, lk["id"]) or {}
        check("K.5 the officer is abroad: the bed's letter is not collected, the order stays riding, no failure",
              lk2.get("state") == "delivered_room" and r_k["order"]["key"] in matter_post.riding_orders(conn)
              and r_k["order"]["key"] not in matter_post.order_failures(conn) and not cases_for_deed(conn, d_k),
              f"{lk2.get('state')}")
        tick_engine._load_journeys = real_lj
        pe._collect(conn, pe.load_letter(conn, lk["id"]), now + 900)
        check("K.6 home again: the order lands (a case stands, the record is dropped)",
              bool(cases_for_deed(conn, d_k)) and r_k["order"]["key"] not in matter_post.riding_orders(conn))
    finally:
        tick_engine._load_journeys = real_lj

    # ================================================================ L  (S4: nothing stuck on the road for ever)
    print("\n--- L: a record whose letter is gone ---")
    d_l = make_crime(V2, 80, kind="assault")
    r_l = justice_api.post_accuse({"deed_id": d_l, "doer_id": V2})
    res_l = post_api.send_letter(SendRequest(recipient_cid=chan, body="", orders=[r_l["order"]]))
    ll = pe.load_letter(conn, res_l["letter_id"])
    pe.set_state(conn, ll, "purloined")          # taken, and nobody told matter_post
    check("L.1 raw record lingers but the LIVE reader drops it",
          r_l["order"]["key"] in matter_post.riding_orders(conn)
          and r_l["order"]["key"] not in matter_post.live_riding_orders(conn))
    check("L.2 the deed is pressable again, its row carries no riding, and a fresh order is offered",
          (justice_api.accusable_deeds(conn, pid, [V2], only_id=d_l) or [{}])[0].get("pressable") is True
          and (window_row(d_l) or {}).get("riding") is None
          and isinstance(gate_err("accuse", {"deed_id": d_l, "doer_id": V2}), dict))
    res_l2 = post_api.send_letter(SendRequest(recipient_cid=chan, body="", orders=[r_l["order"]]))
    check("L.3 sealing again over the stale record works (it was never really riding)",
          bool(res_l2.get("letter_id")))
    l2 = pe.load_letter(conn, res_l2["letter_id"])
    old_p = pe.BORDER_INTERCEPT_P
    pe.BORDER_INTERCEPT_P = 1.0
    try:
        pe._slip_closed_border(conn, [l2], now + 1000)
    finally:
        pe.BORDER_INTERCEPT_P = old_p
    check("L.4 a border purloin frees the order (on_letter_lost is called there)",
          r_l["order"]["key"] not in matter_post.riding_orders(conn))

    # ================================================================ M  (S5, S6, S7: the book shows every order on the road)
    print("\n--- M: the sheet and the lists ---")
    d_m = make_crime(V2, 90, kind="theft")
    r_m = justice_api.post_accuse({"deed_id": d_m, "doer_id": V2})
    res_m = post_api.send_letter(SendRequest(recipient_cid=chan, body="", orders=[r_m["order"]]))
    det_m = deeds_api.detail(conn, pid, d_m)
    check("M.1 while a charge rides the sheet still names it, shut",
          (det_m.get("accuse") or {}).get("pressable") is False and (det_m.get("accuse") or {}).get("doer_id") == V2,
          str(det_m.get("accuse")))
    r_m2 = deeds_api.post_look_into({"deed_id": d_m})
    res_m2 = post_api.send_letter(SendRequest(recipient_cid=spy, body="", orders=[r_m2["order"]]))
    det_m = deeds_api.detail(conn, pid, d_m)
    row_m = window_row(d_m) or {}
    kinds = sorted(x["kind"] for x in det_m.get("ridings") or [])
    check("M.2 two orders on one deed: both on the sheet and the row, shape {kind, to_name} (+ an accusal's doer_id)",
          kinds == ["accuse", "look_into"] and sorted(x["kind"] for x in row_m.get("ridings") or []) == kinds
          and all(set(x) == ({"kind", "to_name", "doer_id"} if x["kind"] == "accuse" else {"kind", "to_name"})
                  for x in det_m["ridings"]), str(det_m.get("ridings")))
    check("M.3 the single riding is still the first of the list",
          det_m.get("riding") == det_m["ridings"][0] and row_m.get("riding") == row_m["ridings"][0])
    # a person's order, and the case's
    kc = (cases_for_deed(conn, d_ride) or [[""]])[0][0]
    pe._return_to_sender(conn, pe.load_letter(conn, res_m2["letter_id"]))       # frees the spymaster
    r_w = cases_api.post_watch({"cid": V2, "case_id": kc}) if kc else {}
    res_w = post_api.send_letter(SendRequest(recipient_cid=spy, body="", orders=[r_w["order"]])) if r_w else {}
    ppl = {x["cid"]: x for x in deeds_api.people(conn, pid)["people"]}
    check("M.4 /api/deeds/people: the person carries ridings (watch -> the spymaster)",
          bool(r_w) and [x["kind"] for x in (ppl.get(V2) or {}).get("ridings") or []] == ["watch"]
          and "orders_failed" in (ppl.get(V2) or {}), str((ppl.get(V2) or {}).get("ridings")))
    cf = cases_api.case_file(conn, pid, kc) if kc else {}
    check("M.5 the case file lists it, with the soul's cid",
          bool(kc) and (cf or {}).get("ridings") == [{"kind": "watch", "to_name": namer(spy), "cid": V2}]
          and (cf or {}).get("orders_failed") == [], str((cf or {}).get("ridings")))
    # S7: a withdraw order rides -> the Moot Roll row says so
    try:
        r_wd = justice_api.post_withdraw({"case_id": kc}) if kc else {}
    except HTTPException as exc:
        r_wd = {"err": f"{exc.status_code}:{exc.detail}"}
    if r_wd.get("order"):
        res_wd = post_api.send_letter(SendRequest(recipient_cid=chan, body="", orders=[r_wd["order"]]))
        roll = justice_api.get_cases()
        allrows = [r for k in ("heard", "read", "settled", "bound", "church", "against") for r in (roll.get(k) or [])] \
            + ([roll["mine"]] if roll.get("mine") else [])
        hit = next((r for r in allrows if r.get("id") == kc), None)
        check("M.6 the Moot Roll row carries riding {kind, to_name} while a withdraw rides",
              (hit or {}).get("riding") == {"kind": "withdraw", "to_name": namer(chan)}, str(hit and hit.get("riding")))
        check("M.7 the withdraw prefill (a charged case) names the accused",
              r_wd.get("prefill") == f"I withdraw the charge against {namer(V2)}. Let it rest.", str(r_wd.get("prefill")))
        pe._return_to_sender(conn, pe.load_letter(conn, res_wd["letter_id"]))
    else:
        check("M.6 a withdraw order was offered for the case (setup)", False, str(r_wd))
    if res_w:
        pe._return_to_sender(conn, pe.load_letter(conn, res_w["letter_id"]))
    pe._return_to_sender(conn, pe.load_letter(conn, res_m["letter_id"]))
    # an inquiry names no one: the withdraw line must not say 'against someone'
    d_inq = make_crime(V1, 95, kind="theft")
    ij = je.open_inquiry(conn, d_inq, investigator_cid=spy, opened_by=pid)
    # crime-flow E7: an inquiry is CLOSED (no fault found), not a charge withdrawn - and names no one
    _m8 = matter_post.order_prefill(conn, pid, "withdraw", {"case_id": ij.get("case_id") or "x"})
    check("M.8 withdraw prefill on an inquiry (no accused) closes the inquiry, naming no one",
          _m8.startswith("Close the inquiry into ")
          and _m8.endswith(": no fault is found, and no one is charged. Let it rest.")
          and " against " not in _m8 and namer(V1) not in _m8, str(_m8))

    # ================================================================ N  (S9a, S2: sealing is honest; a note rides from where he stands)
    print("\n--- N: sealing and the origin ---")
    d_n = make_crime(V2, 100, kind="bribery")
    old_so = matter_post.seal_orders
    r_n = justice_api.post_accuse({"deed_id": d_n, "doer_id": V2})
    matter_post.seal_orders = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk"))
    try:
        post_api.send_letter(SendRequest(recipient_cid=chan, body="", orders=[r_n["order"]]))
        n1 = "ok"
    except HTTPException as exc:
        n1 = f"{exc.status_code}:{exc.detail}"
    finally:
        matter_post.seal_orders = old_so
    check("N.1 an order that could not be recorded fails the request (500) and nothing rides",
          n1.startswith("500:") and r_n["order"]["key"] not in matter_post.riding_orders(conn)
          and not any(l.get("state") == "queued" and l.get("sender_cid") == pid
                      and (l.get("matter_answers") or [{}])[0].get("key") == r_n["order"]["key"]
                      for l in pe.all_letters(conn) if l.get("matter_answers")), n1)
    locs[pid] = away_room
    try:
        r_n2 = justice_api.post_accuse({"deed_id": d_n, "doer_id": V2})
        res_n2 = post_api.send_letter(SendRequest(recipient_cid=chan, body="", orders=[r_n2["order"]]))
        ln = pe.load_letter(conn, res_n2["letter_id"]) or {}
    finally:
        locs[pid] = room_lord
    check("N.2 sealed while a guest in another keep: the note leaves from THAT keep, to the officer's seat",
          ln.get("from_place") == word.place_of(conn, away_room) and ln.get("from_place") != seat
          and ln.get("to_place") == seat, f"{ln.get('from_place')} -> {ln.get('to_place')}")
    pe._return_to_sender(conn, ln)

    # ================================================================ O  (S8: his own hall is any hall of his)
    print("\n--- O: another hall of his own ---")
    held = [p for p in (justice_api._player_counties(pid, conn)[0] or []) if p != seat]
    other_room = next((r for (r,) in rows(conn, "MATCH (l:LocationNode) RETURN l.id ORDER BY l.id")
                       if word.place_of(conn, r) in held), "")
    if other_room:
        for c in court_offs:
            conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": c})
        try:
            check("O.1 no carrier, standing in another hall he holds -> speaks it at once",
                  gate_err("accuse", acc_args, at=other_room) is None)
        finally:
            for c in court_offs:
                conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p", {"c": c, "p": pid})
    else:
        print("SKIP O.1: the lord holds no second hall in this world", flush=True)

    # ================================================================ P  (S10: no letter for an order that cannot be done)
    print("\n--- P: dry checks ---")
    st_p = om._fe()._load_state(conn)
    busy = om.start_watch(conn, pid, V1, state=st_p)
    om._fe()._save_state(conn, st_p)
    p1 = gate_err("look_into", {"deed_id": d_rum})
    check("P.1 the spymaster already about another matter -> refused before any letter",
          busy.get("ok") and p1 == f"409:{namer(spy)} is already about another matter.", str(p1))
    st_p = om._fe()._load_state(conn)
    for m_ in om._missions(st_p):
        if m_.get("state") in om.ACTIVE and m_.get("officer_cid") == spy:
            m_["state"], m_["result"] = "cancelled", "probe"
    om._fe()._save_state(conn, st_p)
    check("P.2 free again -> the same order is offered", isinstance(gate_err("look_into", {"deed_id": d_rum}), dict))
    check("P.3 a search with no chamber in the keep is refused (the engine's own words)",
          matter_post._dry_refusal(conn, pid, "search", {"officer_cid": mars, "target_cid": "no_such_soul"}, mars, namer)
          == "There is no chamber of his to search.")

    # ================================================================ Q  (S11: the real lifecycles)
    print("\n--- Q: a dead carrier through the post; an unseated or imprisoned one at arrival ---")
    d_q = make_crime(V1, 110, kind="bribery")
    r_q = justice_api.post_accuse({"deed_id": d_q, "doer_id": V1})
    res_q = post_api.send_letter(SendRequest(recipient_cid=chan, body="", orders=[r_q["order"]]))
    lq = pe.load_letter(conn, res_q["letter_id"])
    pl_q = word.place_of(conn, away_room)
    lq["from_place"] = lq["to_place"] = pl_q     # local mail at a place the post (not the visible round) serves
    pe.save_letter(conn, lq)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": chan})
    try:
        if pl_q != pe._bubble_fort():
            pe._remote_service(conn, [pe.load_letter(conn, lq["id"])], now + 1500, today, [])
    finally:
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": chan})
    lq2 = pe.load_letter(conn, lq["id"]) or {}
    check("Q.1 carrier dead when the post tries: the letter comes back, the order is free, no failure line",
          pl_q != pe._bubble_fort() and lq2.get("returned") is True
          and r_q["order"]["key"] not in matter_post.riding_orders(conn)
          and r_q["order"]["key"] not in matter_post.order_failures(conn) and not cases_for_deed(conn, d_q),
          f"returned={lq2.get('returned')} state={lq2.get('state')}")
    check("Q.2 ... and he may give it again", isinstance(gate_err("accuse", {"deed_id": d_q, "doer_id": V1}), dict))
    # alive, but unseated at arrival
    res_q2 = post_api.send_letter(SendRequest(recipient_cid=chan, body="", orders=[r_q["order"]]))
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": chan})
    try:
        pe._deliver_hand(conn, pe.load_letter(conn, res_q2["letter_id"]), now + 1600, [], to_player=False)
    finally:
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p", {"c": chan, "p": pid})
    f_q = matter_post.order_failures(conn).get(r_q["order"]["key"]) or {}
    check("Q.3 carrier alive but unseated at arrival: an orders_failed line, nothing done",
          bool(f_q.get("reason")) and not cases_for_deed(conn, d_q), str(f_q))
    check("Q.4 the sheet shows it in orders_failed",
          [x["kind"] for x in deeds_api.detail(conn, pid, d_q).get("orders_failed") or []] == ["accuse"])
    # alive, in the cells at arrival
    res_q3 = post_api.send_letter(SendRequest(recipient_cid=chan, body="", orders=[r_q["order"]]))
    real_cells = matter_post._in_cells
    matter_post._in_cells = lambda c, cid: cid == chan
    try:
        pe._deliver_hand(conn, pe.load_letter(conn, res_q3["letter_id"]), now + 1700, [], to_player=False)
    finally:
        matter_post._in_cells = real_cells
    f_q3 = matter_post.order_failures(conn).get(r_q["order"]["key"]) or {}
    check("Q.5 carrier in the cells at arrival: a failure line, nothing done",
          "cells" in (f_q3.get("reason") or "") and not cases_for_deed(conn, d_q), str(f_q3))

    # ================================================================ R  (fix round 2: F1-F8)
    print("\n--- R: the fix round ---")
    from db import diplomacy
    d_r = make_crime(V1, 120, kind="theft")
    d_r_args = {"deed_id": d_r}
    order_state = lambda: om._fe()._load_state(conn)

    def spy_busy():
        return om.active_of(order_state(), spy) is not None

    # R.1 (F1) lord at home, spymaster abroad on a road journey: refused, nothing started
    try:
        locs[pid] = room_lord
        journeys(jr(spy))
        r1 = gate_err("look_into", d_r_args)
        check("R.1 lord at home + spymaster abroad -> 'is away', the order is not spoken",
              r1 == f"409:{namer(spy)} is away; the order must wait.", str(r1))
        check("R.1b ... and nothing started: no case, no mission, nothing riding",
              not cases_for_deed(conn, d_r) and not spy_busy()
              and matter_post.order_key("look_into", d_r_args) not in matter_post.riding_orders(conn))
        # the same through the watch route a player really uses
        try:
            cases_api.post_watch({"cid": V1})
            r1w = "allowed"
        except HTTPException as exc:
            r1w = f"{exc.status_code}:{exc.detail}"
        check("R.1c watch with the lord at home and the spymaster abroad is refused the same way, nothing started",
              r1w == f"409:{namer(spy)} is away; the order must wait." and not spy_busy(), r1w)
        # R.2 lord away + officer away: a by_letter body that check_orders accepts (it waits for his return)
        r2 = gate_err("look_into", d_r_args, at=away_room)
        check("R.2 lord away + spymaster away -> by_letter to the spymaster (no refusal, no location told)",
              isinstance(r2, dict) and r2.get("reason") == "by_letter" and (r2.get("letter_to") or {}).get("cid") == spy, str(r2))
        locs[pid] = away_room
        try:
            ok2, why2, rows2 = matter_post.check_orders(conn, pid, spy, [r2["order"]] if isinstance(r2, dict) else [])
        finally:
            locs[pid] = room_lord
        check("R.2b check_orders accepts exactly what order_gate offered", ok2 and len(rows2) == 1, f"{ok2} {why2}")
        # lord home + court orders with everyone abroad still speak (justice never deadlocks): K.2 above
    finally:
        tick_engine._load_journeys = real_lj
        locs[pid] = room_lord

    # R.3 (F3) no post from open country; face to face is unaffected; the composer's origin
    real_lp = word.lord_place
    try:
        word.lord_place = lambda *a, **k: None
        locs[chan] = room_other
        r3 = gate_err("accuse", acc_args)
        check("R.3 no place resolves under the lord (a hunt, a ruin) -> the gate refuses with _NO_POST_HERE",
              r3 == f"409:{matter_post._NO_POST_HERE}" and matter_post._NO_POST_HERE
              == "No post leaves this place. The order must wait until you are in a hall.", str(r3))
        okc, whyc, _rc = matter_post.check_orders(conn, pid, chan, [{"key": matter_post.order_key("accuse", acc_args), "kind": "accuse", "args": acc_args}])
        check("R.3b check_orders refuses it too", (not okc) and whyc == matter_post._NO_POST_HERE, f"{okc} {whyc}")
        locs[chan] = room_lord
        check("R.3c ... but an order spoken face to face is not touched", gate_err("accuse", acc_args) is None)
    finally:
        word.lord_place = real_lp
        locs[chan] = room_other
    locs[pid] = away_room
    try:
        check("R.3d the composer's origin: a guest in another keep stands in THAT place",
              post_api._stand_place(pid) == word.place_of(conn, away_room), str(post_api._stand_place(pid)))
    finally:
        locs[pid] = room_lord

    # R.4 (F4) a HALTED party stands in real rooms
    try:
        halted = jr(pid, [chan])
        halted["state"] = "at_stop"
        journeys(halted)
        locs[chan] = room_other
        check("R.4 a halted journey is not riding", pid not in matter_post._riders(conn) and chan not in matter_post._riders(conn))
        check("R.4b at a halt face_to_face reads the real rooms (apart -> not; same room -> yes)",
              not matter_post.face_to_face(conn, pid, chan, locs)
              and (locs.__setitem__(chan, room_lord) or matter_post.face_to_face(conn, pid, chan, locs)))
        locs[chan] = room_other
        locs[pid] = away_room
        check("R.4c a lord halted in a town is not 'on the road' for the post (stand place resolves)",
              post_api._stand_place(pid) == word.place_of(conn, away_room), str(post_api._stand_place(pid)))
        riding = jr(pid, [chan])
        journeys(riding)
        check("R.4d the same party riding is on the road", pid in matter_post._riders(conn)
              and post_api._stand_place(pid) is None)
    finally:
        tick_engine._load_journeys = real_lj
        locs[chan] = room_other
        locs[pid] = room_lord

    # R.5 (F5) an officer riding in the lord's own party is face to face: a keep-bound order waits
    try:
        journeys(jr(pid, [spy]))
        r5 = gate_err("look_into", d_r_args)
        check("R.5 spymaster rides in his own party: a keep-bound order is refused, in words",
              r5 == f"409:{namer(spy)} is on the road with you; the order must wait.", str(r5))
        journeys(jr(pid, [chan]))
        check("R.5b a court order spoken to a companion on the road still acts at once", gate_err("accuse", acc_args) is None)
    finally:
        tick_engine._load_journeys = real_lj

    # R.6 (F6a) search: the marshal first; the free spymaster when the marshal cannot go
    seen_off = []
    real_gate = matter_post.order_gate
    matter_post.order_gate = lambda c, p, kind, args, locs=None: (seen_off.append(args.get("officer_cid")) or {"ok": False, "reason": "by_letter"})
    try:
        if mars and om.seat_holder(conn, pid, "marshal") == mars and om.seat_holder(conn, pid, "spymaster") == spy:
            cases_api.post_search_order({"officer_cid": mars, "target_cid": V1})
            journeys(jr(mars))
            cases_api.post_search_order({"officer_cid": mars, "target_cid": V1})
            # AFK-1129: the swap is made only to a spymaster who stands before him (a note to him would name him)
            sv_spy6 = locs.get(spy)
            locs[spy] = locs.get(pid)
            try:
                cases_api.post_search_order({"officer_cid": mars, "target_cid": V1})
            finally:
                locs[spy] = sv_spy6
            tick_engine._load_journeys = real_lj
            check("R.6 the marshal asked for: he goes when free; abroad, the free spymaster goes instead - when before him",
                  seen_off == [mars, mars, spy], str(seen_off))
        else:
            print("SKIP R.6: could not seat distinct marshal and spymaster", flush=True)
    finally:
        matter_post.order_gate = real_gate
        tick_engine._load_journeys = real_lj

    # R.7 (F6b) a note is never offered for an order the engine refuses on arrival: outside his lands
    away_pl = word.place_of(conn, away_room)
    places_o, counties_o = justice_api._player_counties(pid, conn)
    d_out = deeds.record(conn, "theft", V1, victim_id=V2, fort_id=away_pl, minute=now - 2600)
    deeds.learn(conn, pid, d_out, "saw", now - 2400, queue=False)
    dd_out = deeds.get(conn, d_out) or {}
    outside = not ({dd_out.get("fort_id"), dd_out.get("county_id")} - {None, ""}) & (set(places_o) | set(counties_o))
    if outside:
        r7 = gate_err("look_into", {"deed_id": d_out})
        # crime-flow FR4 [1]: as deeds_api.look_into - an UNCASED deed is looked into the old way
        # wherever it lies (no lands refusal on arrival), so the note is offered
        check("R.7 look_into on an uncased matter outside his lands is offered by letter (the old look-into)",
              isinstance(r7, dict) and r7.get("reason") == "by_letter", str(r7))
    else:
        print("SKIP R.7: no foreign ground outside the lord's counties", flush=True)

    # R.8 (F7) a soul order given from the person's file shows on the case file; per-soul entries stay off a deed's lists
    kc2 = (cases_for_deed(conn, d_ride) or [[""]])[0][0]
    if not kc2:
        kc2 = je.mint_case(conn, "op_r8_case", "assault", V2, accuser_id=pid, victim_id=pid,
                           fort_id=seat, county_id=je.county_of(conn, seat) or "",
                           minted_minute=now - 400, court="hall", state="accused", deed_id=d_ride)
    r_ps = cases_api.post_watch({"cid": V2})
    res_ps = post_api.send_letter(SendRequest(recipient_cid=spy, body="", orders=[r_ps["order"]])) if r_ps.get("order") else {}
    cf2 = cases_api.case_file(conn, pid, kc2) if kc2 else {}
    sus_ids = [x.get("cid") for x in (cf2 or {}).get("suspects") or []]
    if kc2 and V2 in sus_ids:
        check("R.8 the case file shows the watch given from the person's file, with the soul's cid",
              {"kind": "watch", "to_name": namer(spy), "cid": V2} in ((cf2 or {}).get("ridings") or []), str((cf2 or {}).get("ridings")))
        try:
            cases_api.post_watch({"cid": V2, "case_id": kc2})
            dup8 = "allowed"
        except HTTPException as exc:
            dup8 = f"{exc.status_code}:{exc.detail}"
        check("R.8b ... and a second order on that soul from the case file is refused (it is the same order)",
              dup8.startswith("409:That order is already on its way to "), dup8)
    else:
        print(f"SKIP R.8: V2 not in suspects of case {kc2} (sus={sus_ids})", flush=True)
    if res_ps.get("letter_id"):
        pe._return_to_sender(conn, pe.load_letter(conn, res_ps["letter_id"]))
    bk8 = {"deed_r": {}, "deed_f": {}, "case_r": {"K": [{"kind": "watch", "to_name": "x", "cid": "c"}, {"kind": "withdraw", "to_name": "y"}]},
           "case_f": {"K": [{"kind": "search", "to_name": "x", "reason": "r", "cid": "c"}]}}
    check("R.9 lists_for_deed carries only whole-case entries (a per-soul one keeps to its soul's row)",
          matter_post.lists_for_deed(bk8, "D", "K") == ([{"kind": "withdraw", "to_name": "y"}], []),
          str(matter_post.lists_for_deed(bk8, "D", "K")))

    # R.10 (F8) a seal that fails withdraws the letter and tells matter_post (the order is sealed before the other marks)
    d_f8 = make_crime(V2, 130, kind="assault")
    r_f8 = justice_api.post_accuse({"deed_id": d_f8, "doer_id": V2})
    lost_calls = []
    real_lost, real_seal = matter_post.on_letter_lost, matter_post.seal_orders
    matter_post.on_letter_lost = lambda c, letter, why: lost_calls.append((letter.get("id"), why, letter.get("visit_id")))
    matter_post.seal_orders = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk"))
    try:
        post_api.send_letter(SendRequest(recipient_cid=chan, body="", orders=[r_f8["order"]]))
        f8 = "ok"
    except HTTPException as exc:
        f8 = f"{exc.status_code}"
    finally:
        matter_post.on_letter_lost, matter_post.seal_orders = real_lost, real_seal
    lt8 = pe.load_letter(conn, lost_calls[0][0]) if lost_calls else {}
    check("R.10 a failed seal: 500, on_letter_lost told, the letter ignored",
          f8 == "500" and len(lost_calls) == 1 and lost_calls[0][1] == "ignored"
          and (lt8 or {}).get("state") == "ignored",
          f"{f8} {lost_calls} {(lt8 or {}).get('state')}")

    # R.11 (F2) an officer away as an ENVOY (not a road journey): the REAL post round never hands him the order
    real_env, real_now, real_bed = diplomacy.envoy_cids, pe._now_abs, pe._bed_of
    lr_id = ""
    try:
        locs[pid] = room_lord
        locs[spy] = room_other
        r11 = deeds_api.post_look_into(d_r_args)
        check("R.11 (setup) the order is offered by letter to the spymaster", r11.get("reason") == "by_letter", str(r11))
        res11 = post_api.send_letter(SendRequest(recipient_cid=spy, body="", orders=[r11["order"]]))
        lr_id = res11.get("letter_id") or ""
        lr_l = pe.load_letter(conn, lr_id)
        if lr_l:
            lr_l["from_place"] = seat
            lr_l["to_place"] = seat
            lr_l["sent_minute"] = 1
            pe.save_letter(conn, lr_l)
        if not pe._bed_of(conn, spy):
            pe._bed_of = lambda c, cid: room_other if cid == spy else real_bed(c, cid)
        diplomacy.envoy_cids = lambda conn_, st=None: {spy}
        pe._now_abs = lambda conn_: now + 30
        check("R.11a the envoy is abroad to the order's eyes and NOT in post_engine's road list",
              matter_post._away_fn(conn, None, pid)(spy) and spy not in pe._travelling(conn))
        runner = pe._round_runner(conn, seat, pe._travelling(conn))
        check("R.11b the round has a runner to walk it (else the check below would prove nothing)", bool(runner), "no courier or deputy at the seat")
        pe._round_state["last"] = 0
        pe.on_tick(conn, seat, locs, [])
        lr_l = pe.load_letter(conn, lr_id) or {}
        check("R.11c after the real round the letter IS in delivered_room and the order still rides (no failure line)",
              lr_l.get("state") == "delivered_room" and r11["order"]["key"] in matter_post.riding_orders(conn)
              and r11["order"]["key"] not in matter_post.order_failures(conn) and not cases_for_deed(conn, d_r),
              f"state={lr_l.get('state')}")
        lr_state_after_round = lr_l.get("state")
    finally:
        diplomacy.envoy_cids, pe._now_abs, pe._bed_of = real_env, real_now, real_bed
    if lr_id:
        pe._collect(conn, pe.load_letter(conn, lr_id), now + 600)
        check("R.11d home again: the order is acted once (a case or a mission stands, the record is dropped)",
              (bool(cases_for_deed(conn, d_r)) or spy_busy()) and r11["order"]["key"] not in matter_post.riding_orders(conn),
              f"state={(pe.load_letter(conn, lr_id) or {}).get('state')} round_state={lr_state_after_round}")
    # Clear any mission R.11d started on spy before the final review checks
    st_clr = om._fe()._load_state(conn)
    for m_ in om._missions(st_clr):
        if m_.get("state") in om.ACTIVE and m_.get("officer_cid") == spy:
            m_["state"], m_["result"] = "cancelled", "probe"
    om._fe()._save_state(conn, st_clr)

    # ================================================================ F1-F4 (final review fixes)
    print("\n--- F1-F4: final review fixes ---")
    from db import herald

    # F1: a lord halted (at_stop) in one of his held places is _at_home
    try:
        locs[pid] = room_lord
        halted_h = jr(pid)
        halted_h["state"] = "at_stop"
        journeys(halted_h)
        check("F1 a lord halted (at_stop) in a held place is _at_home",
              matter_post._at_home(conn, pid, locs) is True)
        journeys(jr(pid))
        check("F1b the same lord riding (not halted) is NOT _at_home",
              matter_post._at_home(conn, pid, locs) is False)
    finally:
        tick_engine._load_journeys = real_lj
        locs[pid] = room_lord

    # F2: location oracle - lord away + herald abroad as envoy -> cry returns by_letter;
    #     lord away + officer riding home (not yet back) -> mission returns by_letter
    hp = herald.herald_of(conn, pid)
    if not hp or hp == pid or dungeon.edge_of(conn, hp) or herald.riding(conn, hp):
        hp = next((c for c in spare if c not in used and not dungeon.edge_of(conn, c)), stew)
        herald.seat(conn, pid, hp)
    locs[hp] = room_other
    real_env2 = diplomacy.envoy_cids
    try:
        diplomacy.envoy_cids = lambda conn_, st=None: {hp}
        f2_cry = gate_err("cry", {"deed_id": d_r, "place_id": seat}, at=away_room)
        check("F2a lord away + herald abroad as envoy -> cry returns by_letter (no whereabouts refusal)",
              isinstance(f2_cry, dict) and f2_cry.get("reason") == "by_letter"
              and (f2_cry.get("letter_to") or {}).get("cid") == hp, str(f2_cry))
        locs[pid] = away_room
        ok_f2a, why_f2a, rows_f2a = matter_post.check_orders(
            conn, pid, hp, [f2_cry["order"]] if isinstance(f2_cry, dict) else [])
        check("F2a2 check_orders accepts the waiting cry order when lord is away",
              ok_f2a and len(rows_f2a) == 1, f"{ok_f2a} {why_f2a}")
    finally:
        diplomacy.envoy_cids = real_env2
        locs[pid] = room_lord

    d_f2m = make_crime(V1, 140, kind="theft")
    st_f2 = om._fe()._load_state(conn)
    st_f2.setdefault("missions", []).append({
        "id": "probe_f2_riding_home", "kind": "diplomacy", "travel": True,
        "officer_cid": spy, "state": "done", "home_day": int(om._today(conn)) + 5,
    })
    om._fe()._save_state(conn, st_f2)
    try:
        f2_m = gate_err("look_into", {"deed_id": d_f2m}, at=away_room)
        check("F2b lord away + officer riding home -> look_into returns by_letter (no road-home refusal)",
              isinstance(f2_m, dict) and f2_m.get("reason") == "by_letter"
              and (f2_m.get("letter_to") or {}).get("cid") == spy, str(f2_m))
        locs[pid] = away_room
        ok_f2b, why_f2b, rows_f2b = matter_post.check_orders(
            conn, pid, spy, [f2_m["order"]] if isinstance(f2_m, dict) else [])
        check("F2b2 check_orders accepts the waiting mission order when officer is riding home",
              ok_f2b and len(rows_f2b) == 1, f"{ok_f2b} {why_f2b}")
    finally:
        locs[pid] = room_lord
        st_f2 = om._fe()._load_state(conn)
        st_f2["missions"] = [x for x in (st_f2.get("missions") or []) if x.get("id") != "probe_f2_riding_home"]
        om._fe()._save_state(conn, st_f2)

    # F3: post_search_order fallback - away from home: no swap; at home with marshal riding home: swapped to spy
    seen_f3 = []
    real_gate3 = matter_post.order_gate
    matter_post.order_gate = lambda c, p, kind, args, locs=None: (
        seen_f3.append(args.get("officer_cid")) or {"ok": False, "reason": "by_letter"})
    try:
        locs[pid] = away_room
        journeys(jr(mars))
        cases_api.post_search_order({"officer_cid": mars, "target_cid": V1})
        tick_engine._load_journeys = real_lj
        check("F3a away from home + marshal abroad -> no swap (does not leak marshal's absence)",
              seen_f3 == [mars], str(seen_f3))

        locs[pid] = room_lord
        st_f3 = om._fe()._load_state(conn)
        st_f3.setdefault("missions", []).append({
            "id": "probe_f3_mars_rh", "kind": "diplomacy", "travel": True,
            "officer_cid": mars, "state": "done", "home_day": int(om._today(conn)) + 5,
        })
        om._fe()._save_state(conn, st_f3)
        try:
            cases_api.post_search_order({"officer_cid": mars, "target_cid": V1})
            sv_spy3 = locs.get(spy)
            locs[spy] = room_lord
            try:
                cases_api.post_search_order({"officer_cid": mars, "target_cid": V1})
            finally:
                locs[spy] = sv_spy3
            check("F3b at home + marshal riding home -> no swap to a spymaster elsewhere; swapped to one before him",
                  seen_f3 == [mars, mars, spy], str(seen_f3))
        finally:
            st_f3 = om._fe()._load_state(conn)
            st_f3["missions"] = [x for x in (st_f3.get("missions") or []) if x.get("id") != "probe_f3_mars_rh"]
            om._fe()._save_state(conn, st_f3)
    finally:
        matter_post.order_gate = real_gate3
        tick_engine._load_journeys = real_lj
        locs[pid] = room_lord

    # F4: _own_lands_refusal for look_into mirrors deeds_api.look_into
    # (a) open inquiry outside his lands (even when lord's belief on the deed is 'heard') -> refused before note
    d_f4_inq = deeds.record(conn, "theft", V1, victim_id=V2, fort_id=away_pl,
                            county_id=je.county_of(conn, away_pl) or "",
                            minute=now - 2700, crime_key="theft")
    deeds.learn(conn, pid, d_f4_inq, "told", now - 2650, source=V2, feel=False, queue=False)
    je.open_inquiry(conn, d_f4_inq, opened_by=V2, minute=now - 2600)
    f4a = gate_err("look_into", {"deed_id": d_f4_inq})
    # crime-flow FR11a N16 / FR4 [1]: a covert inquiry the lord does not know of (opened by
    # another, never reported to him: case_view hides it) is no case to him - a refusal would
    # betray it; look_into goes the old way, so the note is offered
    check("F4a deed with an inquiry he does not know of, outside his lands -> offered by letter (no oracle)",
          isinstance(f4a, dict) and f4a.get("reason") == "by_letter"
          and (f4a.get("letter_to") or {}).get("cid") == spy, str(f4a))

    # (b) no case and undecided belief ('heard') outside his lands -> follows look_into's truth-check path (by_letter)
    d_f4_h = deeds.record(conn, "theft", V1, victim_id=V2, fort_id=away_pl,
                          county_id=je.county_of(conn, away_pl) or "",
                          minute=now - 2800, crime_key="theft")
    deeds.learn(conn, pid, d_f4_h, "told", now - 2750, source=V2, feel=False, queue=False)
    f4b = gate_err("look_into", {"deed_id": d_f4_h})
    check("F4b deed with no case and undecided belief ('heard') -> offered by_letter (truth-check path)",
          isinstance(f4b, dict) and f4b.get("reason") == "by_letter"
          and (f4b.get("letter_to") or {}).get("cid") == spy, str(f4b))

    # (c) no case and legacy blank belief column on 'saw' edge outside his lands -> effective 'certain' -> refused
    d_f4_leg = deeds.record(conn, "theft", V1, victim_id=V2, fort_id=away_pl,
                            county_id=je.county_of(conn, away_pl) or "",
                            minute=now - 2850, crime_key="theft")
    deeds.learn(conn, pid, d_f4_leg, "saw", now - 2820, feel=False, queue=False)
    if deeds.has_word_cols(conn):
        conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) SET r.belief = ''",
                     {"c": pid, "d": d_f4_leg})
    f4c = gate_err("look_into", {"deed_id": d_f4_leg})
    # crime-flow FR4 [1]: belief-blind - an uncased deed outside his lands is looked into the old
    # way whatever his belief, so the note is offered
    check("F4c legacy blank belief on 'saw' edge outside his lands -> offered by letter (the old look-into)",
          isinstance(f4c, dict) and f4c.get("reason") == "by_letter"
          and (f4c.get("letter_to") or {}).get("cid") == spy, str(f4c))

    # ================================================================ S  (AFK-1129 WP-ORDERS: the edge cases)
    print("\n--- S: orders-travel edge cases ---")
    sv_pid, sv_spy, sv_chan = locs.get(pid), locs.get(spy), locs.get(chan)
    # S.1 an accusal is keyed by deed AND doer; a save's old per-deed key is still read
    k_new = matter_post.order_key("accuse", {"deed_id": "dX", "doer_id": V1})
    legacy = {"order:accuse:dX": {"kind": "accuse", "args": {"deed_id": "dX", "doer_id": V1}, "to": chan}}
    check("S.1 accuse key names the doer; the old per-deed key is matched by its args, the other doer is free",
          k_new == f"order:accuse:dX:{V1}" and matter_post._key_forms(k_new) == [k_new, "order:accuse:dX"]
          and matter_post._riding_rec(legacy, k_new) is not None
          and matter_post._riding_rec(legacy, matter_post.order_key("accuse", {"deed_id": "dX", "doer_id": V2})) is None,
          f"{k_new} {matter_post._key_forms(k_new)}")
    # S.2 a lord in the cells, or under a regent, sends no order (face to face or not)
    d_s = make_crime(V1, 140, kind="theft")
    real_cells, real_reg = matter_post._in_cells, None
    try:
        locs[pid], locs[chan] = room_lord, room_lord
        matter_post._in_cells = lambda c, cid: cid == pid or real_cells(c, cid)
        s2 = gate_err("accuse", {"deed_id": d_s, "doer_id": V1})
        ok2, why2, _r2 = matter_post.check_orders(conn, pid, chan, [{"kind": "accuse", "args": {"deed_id": d_s, "doer_id": V1}}])
        check("S.2 in the cells: the gate and the sealing both refuse, with the reason",
              s2 == "409:You are held in the cells; no order of yours goes out." and not ok2
              and why2 == "You are held in the cells; no order of yours goes out.", f"{s2} | {why2}")
        matter_post._in_cells = real_cells
        from db import contracts
        real_reg = contracts._regency_refusal
        contracts._regency_refusal = lambda c, p=None: "The regent holds the seal until you come of age."
        s2b = gate_err("look_into", {"deed_id": d_s})
        check("S.2b under regency: the regent's refusal", s2b == "409:The regent holds the seal until you come of age.", str(s2b))
    finally:
        matter_post._in_cells = real_cells
        if real_reg is not None:
            contracts._regency_refusal = real_reg
    # S.3 face to face AWAY from his keep: an errand is refused plainly (no letter to a man at his elbow);
    # a court order spoken there still acts
    try:
        locs[pid], locs[spy], locs[chan] = away_room, away_room, away_room
        s3 = gate_err("look_into", {"deed_id": d_s})
        check("S.3 spymaster beside him in another keep -> 409 'away from your keep with you', no letter",
              s3 == f"409:{namer(spy)} is away from your keep with you; the order must wait.", str(s3))
        check("S.3b ... the chancellor beside him there still hears a court order at once",
              gate_err("accuse", {"deed_id": d_s, "doer_id": V1}) is None)
    finally:
        locs[pid], locs[spy], locs[chan] = sv_pid, sv_spy, sv_chan
    # S.4 an order waits on an abroad officer FAILED_DAYS past its day, then no longer
    check("S.4 _waited_too_long: an old letter yes, a fresh one no",
          matter_post._waited_too_long(conn, {"eta_day": today - matter_post.FAILED_DAYS - 1})
          and not matter_post._waited_too_long(conn, {"eta_day": today}))
    # S.5 the docket: only a justice motion that lays a charge travels, to the court officer
    rep = {"id": "deed:dS5", "source": "justice", "kind": "reported_deed", "ref": {"deed_id": d_s, "doer_id": V1}}
    inq = {"id": "case:kS5", "source": "justice", "kind": "inquiry",
           "ref": {"case_id": "kS5", "motions": [{"id": f"charge_suspect_{V2}", "kind": "charge_suspect",
                                                  "args": {"case_id": "kS5", "accused_cid": V2}},
                                                 {"id": "close_inquiry", "kind": "close_inquiry", "args": {"case_id": "kS5"}}]}}
    check("S.5 justice motions: press -> accuse, charge_suspect -> charge; pardon / close / wergild stay direct",
          matter_post._justice_order(rep, "decree", {"choice": "press"}) == ("accuse", {"deed_id": d_s, "doer_id": V1})
          and matter_post._justice_order(inq, "decree", {"choice": f"charge_suspect_{V2}"}) == ("charge", {"case_id": "kS5", "accused_cid": V2})
          and matter_post._justice_order(rep, "decree", {"choice": "pardon"}) is None
          and matter_post._justice_order(inq, "decree", {"choice": "close_inquiry"}) is None
          and matter_post._justice_order({"source": "justice", "kind": "wergild", "ref": {}}, "decree", {"choice": "press"}) is None)
    try:
        locs[pid], locs[chan] = room_lord, room_other
        rt = matter_post.route(conn, pid, rep, "decree", {"choice": "press"}, locs=locs)
        locs[chan] = room_lord
        rt2 = matter_post.route(conn, pid, rep, "decree", {"choice": "press"}, locs=locs)
        check("S.5b a press with the chancellor elsewhere rides to him; face to face it is spoken",
              rt == ("deferred", chan) and rt2 == ("direct", ""), f"{rt} {rt2}")
        locs[chan] = room_other
        word.lord_place = lambda *a, **k: None
        g5 = matter_post.gate(conn, pid, rep, "decree", {"choice": "press"})
        check("S.5c ... and from open country the docket's answer is refused, with the reason",
              g5 == {"ok": False, "reason": matter_post._NO_POST_ANSWER, "lines": []}, str(g5))
    finally:
        word.lord_place = real_lp
        locs[pid], locs[chan] = sv_pid, sv_chan
    # S.7 (AFK-1129 review rev1) the docket's orders hold the orders lane's refusals
    inq7 = {"id": "case:kS7", "source": "justice", "kind": "inquiry",
            "ref": {"case_id": "kS7", "motions": [{"id": "inquire_spymaster", "kind": "inquire",
                                                   "args": {"case_id": "kS7", "officer_cid": spy}}]}}
    check("S.7a an inquiry's 'Have X look into it' is an order (inquire)",
          matter_post._justice_order(inq7, "decree", {"choice": "inquire_spymaster"})
          == ("inquire", {"case_id": "kS7", "officer_cid": spy}))
    real_carrier, real_home, real_riders, real_gone = (matter_post._order_carrier, matter_post._at_home,
                                                       matter_post._riders, matter_post._letter_gone)
    ms_save = matter_post.records(conn)
    try:
        locs[pid], locs[chan] = room_lord, room_other
        matter_post._order_carrier = lambda *a, **k: ""
        matter_post._at_home = lambda *a, **k: False
        g7 = matter_post.gate(conn, pid, rep, "decree", {"choice": "press"})
        check("S.7b away from home with no one to carry it: the docket's press is REFUSED, never spoken at once",
              g7 == {"ok": False, "reason": "There is no one to carry that order.", "lines": []}, str(g7))
        matter_post._order_carrier, matter_post._at_home = real_carrier, real_home
        matter_post._riders = lambda *a, **k: {pid: "journey|0"}
        g7c = matter_post.gate(conn, pid, rep, "decree", {"choice": "press"})
        ok7c, why7c, _r7c = matter_post.check_answers(conn, pid, chan, [{"matter_id": "deed:dS5", "verb": "decree", "choice": "press"}])
        check("S.7c on the road: the gate refuses before the post, and so does the seal",
              g7c == {"ok": False, "reason": matter_post._ON_THE_ROAD, "lines": []} and not ok7c
              and why7c == matter_post._ON_THE_ROAD_ANSWER, f"{g7c} | {why7c}")
        matter_post._riders = real_riders
        matter_post._in_cells = lambda c, cid: cid == pid or real_cells(c, cid)
        check("S.7d the cells hold for a docket order too (gate and seal share _justice_refusal)",
              matter_post._justice_refusal(conn, pid, ("accuse", {"deed_id": d_s, "doer_id": V1}))
              == "You are held in the cells; no order of yours goes out.")
        matter_post._in_cells = real_cells
        # a docket press riding is seen by the Deeds book's accusal, the claim's Bring and the docket's other card
        matter_post._letter_gone = lambda c, r: ""
        jk = matter_post.order_key("accuse", {"deed_id": d_s, "doer_id": V1})
        matter_post._save_records(conn, {**ms_save, "case:kS7d": {
            "verb": "decree", "choice": "press", "args": {}, "letter_id": "lt_probe", "to_cid": chan,
            "sealed_min": now, "kind": "grievance", "agenda_id": "", "order_key": jk,
            "order_args": {"deed_id": d_s, "doer_id": V1}}})
        g7e = gate_err("accuse", {"deed_id": d_s, "doer_id": V1})
        br = matter_post.bring_riding(conn, pid, d_s)
        other = gate_err("accuse", {"deed_id": d_s, "doer_id": V2})
        check("S.7e a docket press riding (case:<id> card) blocks the same accusal elsewhere, not another doer's",
              g7e == f"409:That order is already on its way to {namer(chan)}." and other != g7e
              and br == {"kind": "accuse", "to_name": namer(chan)}
              and matter_post._justice_refusal(conn, pid, ("accuse", {"deed_id": d_s, "doer_id": V1})).startswith(
                  "That order is already on its way"), f"{g7e} | {other} | {br}")
    finally:
        matter_post._order_carrier, matter_post._at_home = real_carrier, real_home
        matter_post._riders, matter_post._letter_gone, matter_post._in_cells = real_riders, real_gone, real_cells
        matter_post._save_records(conn, ms_save)
        locs[pid], locs[chan] = sv_pid, sv_chan
    # S.6 the composer's ride times may be reckoned from where he stands (an order sealed as a guest)
    try:
        rcp = post_api.letter_recipients(from_stand=1)
        check("S.6 /api/letter/recipients?from_stand=1 answers", isinstance(rcp, (list, dict)), str(type(rcp)))
    except Exception as exc:
        check("S.6 /api/letter/recipients?from_stand=1 answers", False, str(exc))

    return _end()


def _end():
    try:
        import main as m
        m.conn.close()
        m.db.close()
    except Exception:
        pass
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
        sys.exit(1)


if __name__ == "__main__":
    main_()
