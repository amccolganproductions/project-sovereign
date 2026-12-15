"""captor_price_probe.py - AI Captor Price Demands (OI-2956, OI-2861) & Hostages (OI-3039).

Run: backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe captor_price_probe
"""
import os, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""), flush=True)


def _rows(conn, q, p=None):
    res, out = conn.execute(q, p or {}), []
    while res.has_next(): out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _reset_free(conn, dg, we, pid, day):
    if dg.edge_of(conn, pid): dg.release(conn, pid, "probe_reset", day)
    wst = we._load_state(conn)
    wst.pop("captivity", None)
    we._save_state(conn, wst)


def _begin_cap(conn, dg, we, wf, pid, cap_top, day, **kw):
    _reset_free(conn, dg, we, pid, day)
    wst = we._load_state(conn)
    wf._captivity_begin(conn, None, day, wst, captor=cap_top, **kw)
    we._save_state(conn, wst)


def main_():
    import main as m, player_api, scene_context, war_api
    from db import death_engine as de, diplomacy as dp, drama_actions as da
    from db import dungeon as dg, purse, regency_rule as rr, titles, war_engine as we, war_field as wf

    conn = m.conn
    dg.ensure_schema(conn)
    dg.register_kinds()
    pid, day = dg.player_id(conn), dg.today_ord(conn)
    seat_tid = (player_api.primary_seat(conn, pid) or ("", ""))[0]
    p_rows = sorted(_rows(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id, t.tier ORDER BY t.id", {"p": pid}),
                    key=lambda r: (-de.TIER_ORDER.get(r[1] or "", 0), r[0]))
    p_top, p_rank = (p_rows[0][0], de.TIER_ORDER.get(p_rows[0][1] or "", 0)) if p_rows else ("", 0)
    cands = sorted([r for r in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                                           "WHERE c.id <> $p AND NOT coalesce(c.is_dead, false) RETURN c.id, t.id, t.tier ORDER BY t.id", {"p": pid})
                    if de.TIER_ORDER.get(r[2] or "", 0) > max(1, p_rank)],
                   key=lambda r: (-de.TIER_ORDER.get(r[2] or "", 0), r[1]))
    cap_cid, cap_top = (cands[0][0], cands[0][1]) if cands else ("", "")
    p_held = {r[0] for r in p_rows}
    spares = [r[0] for r in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                                        "WHERE t.tier = 'Count' AND c.id <> $cap RETURN t.id ORDER BY t.id", {"cap": cap_cid}) if r[0] not in p_held]
    spare = spares[0] if spares else ""
    npc_h = (_one(conn, "MATCH (c:Character) WHERE c.id <> $p AND c.id <> $cap AND NOT coalesce(c.is_dead, false) "
                        "AND coalesce(c.is_noble, false) RETURN c.id ORDER BY c.id LIMIT 1", {"p": pid, "cap": cap_cid}) or [""])[0]
    check("0. substrate: player, seat, higher-tier AI captor, spare county, noble hostage",
          bool(pid and seat_tid and p_top and cap_cid and cap_top and spare and npc_h),
          f"p={pid} p_top={p_top}({p_rank}) cap={cap_cid}/{cap_top} spare={spare}")
    if not (pid and seat_tid and p_top and cap_cid and cap_top and spare and npc_h): return
    titles.transfer(conn, spare, pid, "probe", day)
    conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r", {"t": p_top})
    conn.execute("MATCH (c:Character {id: $p})-[r:CLAIM_ON]->(t:TitleNode {id: $t}) DELETE r", {"p": pid, "t": cap_top})
    conn.execute("MATCH (c:Character {id: $p}), (t:TitleNode {id: $t}) CREATE (c)-[:CLAIM_ON]->(t)", {"p": pid, "t": cap_top})
    dg._ctx_reset()
    # 1. Initial capture -> chamber + in_person + is_prisoner_of.
    _begin_cap(conn, dg, we, wf, pid, cap_top, day)
    rec0 = dg.rec_of(conn, pid)
    in_fl = dg.price_in_flight(conn, rec0) or dg.ransom_in_flight(conn, rec0)
    check("1. is_prisoner_of true for captor_top and false for wrong title",
          dg.is_prisoner_of(conn, pid, cap_top) and not dg.is_prisoner_of(conn, pid, seat_tid))
    check("2. initial player capture sets place='chamber' and sends in_person demand",
          rec0.get("place") == "chamber" and bool(in_fl and in_fl.get("in_person") and in_fl.get("state") == "arrived"),
          f"place={rec0.get('place')} in_fl={in_fl}")

    # 2. _price_options safety + price_demand + captivity_card + ransom_locked + parley + scene_context.
    opts = [o["arg"] for o in dg._price_options(conn, cap_cid, pid, rec0)]
    check("3. _price_options unlocks pid with fealty/cede:spare/renounce and protects seat & top",
          "fealty" in opts and f"cede:{spare}" in opts and f"renounce:{cap_top}" in opts
          and f"cede:{seat_tid}" not in opts and f"cede:{p_top}" not in opts, str(opts))
    if dg.price_in_flight(conn, rec0): dg._void_instrument(conn, rec0["price_inst"], "probe")
    res = dg.apply_fate(conn, cap_cid, pid, "price", "fealty", by="ai", day=day)
    iid = res.get("inst_id") or ""
    inst = dp.load_state(conn)["instruments"].get(iid) or {}
    pay = inst.get("payload") or {}
    check("4. price_demand sealed in_person with Contract B payload & answers",
          bool(res.get("ok") and iid and inst.get("in_person") and inst.get("state") == "arrived"
               and pay.get("cid") == pid and pay.get("captor_top") == cap_top and pay.get("captor_cid") == cap_cid
               and pay.get("price") == "fealty" and int(pay.get("counter_gold") or 0) > 0
               and [a["id"] for a in dp.answers_of(inst)] == ["accept", "counter_ransom", "refuse"]), f"{res} {pay}")
    if not iid: return
    card = war_api.captivity_card(conn, pid) or {}
    pdc = card.get("price_demand") or {}
    check("5. captivity_card exposes price_demand & ransom_locked=True",
          bool(card.get("ransom_locked") is True and not card.get("can_pay_personal") and not card.get("can_pay_treasury")
               and pdc.get("id") == iid and pdc.get("price") == "fealty" and len(pdc.get("answers") or []) == 3), str(card))
    check("6. pay_ransom & pay_own_ransom blocked while price_demand stands",
          not war_api.war_pay_ransom(war_api.PayRansomBody(source="personal")).get("ok")
          and not war_api.war_act(war_api.WarActBody(action="pay_own_ransom")).get("ok"))
    blk = scene_context.siege_and_captivity_block(conn, "", pid, day)
    sc_choices = {c.get("choice") for c in da.statecraft_chips(conn, pid, cap_cid) if c.get("inst_id") == iid}
    check("7. statecraft_chips surfaces price_demand & scene_context stays compact without quotes",
          sc_choices == {"accept", "counter_ransom", "refuse"}
          and ("swear fealty" in blk and len(blk) < 260 and '"' not in blk), f"chips={sc_choices} blk={blk}")

    # 3. counter_ransom: unaffordable stays pending; rejected keeps locked + follow-up; accepted frees.
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 0", {"p": pid})
    for t in p_held | {spare}:
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 0", {"t": t})
    r_poor = dp.answer(conn, iid, "counter_ransom", day)
    check("8. unaffordable counter_ransom refused and leaves demand pending",
          not r_poor.get("ok") and dp.load_state(conn)["instruments"][iid]["state"] == "arrived", str(r_poor))
    v = dg._values(conn, cap_cid)
    p_acc = dg._clamp(0.45 + int(v.get("greed") or 0) / 200.0 - int(v.get("ambition") or 0) / 250.0 - int(v.get("vengefulness") or 0) / 300.0, 0.10, 0.90)
    cg = int(pay["counter_gold"])
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = $g", {"p": pid, "g": cg + 500})
    ref_day = next(d for d in range(day, day + 200) if dg.h01(f"price_counter|{pid}|{iid}|{d}") >= p_acc)
    g0 = purse.balance(conn, (purse.CHAR, pid))
    r_crej = dp.answer(conn, iid, "counter_ransom", ref_day)
    fid = dg.rec_of(conn, pid).get("price_inst") or ""
    follow = dp.load_state(conn)["instruments"].get(fid) or {}
    card_rej = war_api.captivity_card(conn, pid) or {}
    pend_rej = [p["inst_id"] for p in dp.pending_for(conn, pid, known_only=True)]
    check("9. rejected counter_ransom charges 0, arrives immediately with ransom_locked=True (zero 24h loophole)",
          bool(r_crej.get("ok") and dg.is_prisoner_of(conn, pid, cap_top) and purse.balance(conn, (purse.CHAR, pid)) == g0
               and fid and fid != iid and follow.get("state") == "arrived" and int(follow.get("arrive_day") or 0) == ref_day
               and int((follow.get("payload") or {}).get("counter_gold") or 0) == 0 and fid in pend_rej
               and card_rej.get("ransom_locked") is True and (card_rej.get("price_demand") or {}).get("id") == fid
               and card_rej.get("place") == "chamber" and card_rej.get("days_left") is not None
               and not war_api.war_pay_ransom(war_api.PayRansomBody(source="personal")).get("ok")
               and not we.pay_own_ransom(conn).get("ok")), f"{r_crej} {follow} {card_rej}")
    dp.edit_instrument(conn, fid, lambda i, _s: i.__setitem__("state", "riding"))
    check("9b. riding price_inst still locks ransom (zero 24h loophole)",
          (war_api.captivity_card(conn, pid) or {}).get("ransom_locked") is True)
    dp.edit_instrument(conn, fid, lambda i, _s: i.__setitem__("state", "arrived"))
    dp.daily_step(conn, ref_day + 1)
    f_arr = dp.load_state(conn)["instruments"].get(fid) or {}
    check("10. follow-up price_demand stays arrived without counter_ransom chip",
          f_arr.get("state") == "arrived" and [a["id"] for a in dp.answers_of(f_arr)] == ["accept", "refuse"], str(f_arr))

    # 4. Refuse (Addendum #23): cell + +25d capped at +60d + opinion drop + stiff ransom + unlocks + cell move.
    op0, ran0 = dg._score(conn, cap_cid, pid, "OPINION_OF"), int((dg.edge_of(conn, pid) or (0, 0, 0, 0))[3] or 0)
    r_ref = dp.answer(conn, fid, "refuse", ref_day + 1)
    rec_a = dg.rec_of(conn, pid)
    u1 = int((we._load_state(conn).get("captivity") or {}).get("until_day") or 0)
    op1, ran1 = dg._score(conn, cap_cid, pid, "OPINION_OF"), int((dg.edge_of(conn, pid) or (0, 0, 0, 0))[3] or 0)
    card_ref = war_api.captivity_card(conn, pid) or {}
    check("11. refuse moves to cell, extends to +55d, drops opinion, raises stiff ransom, reports place & days_left",
          bool(r_ref.get("ok") and rec_a.get("place") == "cell" and u1 == day + 55
               and op1 == max(-100, op0 + dg.PRICE_REFUSE_OPINION) and ran1 > ran0
               and not card_ref.get("ransom_locked") and card_ref.get("place") == "cell"
               and card_ref.get("days_left") == max(0, u1 - day)),
          f"place={rec_a.get('place')} u={u1} op={op0}->{op1} ran={ran0}->{ran1} card={card_ref}")
    from db import crime_actions
    cell_fort = next((f for (f,) in _rows(conn, "MATCH (l:LocationNode {type: 'Fortification'}) RETURN l.id ORDER BY l.id")
                      if dg._keep_structure(conn, f) and crime_actions.pick_cell(conn, f, pid)), "")
    if cell_fort:
        st_cf = dg.load_state(conn); st_cf["p"][pid]["fort"] = cell_fort; dg.save_state(conn, st_cf)
    r2 = dg._send_price_demand(conn, cap_cid, pid, dg.rec_of(conn, pid), "fealty", "swear fealty", ref_day + 2)
    dp.answer(conn, r2["inst_id"], "refuse", ref_day + 2)
    rec_c = dg.rec_of(conn, pid)
    loc_c = (_one(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"p": pid}) or [""])[0]
    check("12. repeated refusal caps strictly at +60d & relocates LOCATED_IN to keep cell when materialised",
          int((we._load_state(conn).get("captivity") or {}).get("until_day") or 0) == day + 60
          and bool(cell_fort) and bool(rec_c.get("room")) and loc_c == rec_c["room"],
          f"cell_fort={cell_fort} room={rec_c.get('room')} loc={loc_c}")

    # 5. Accepted counter_ransom frees player and transfers coin.
    r3 = dg._send_price_demand(conn, cap_cid, pid, dg.rec_of(conn, pid), "fealty", "swear fealty", ref_day + 3)
    cg3 = int(dp.load_state(conn)["instruments"][r3["inst_id"]]["payload"]["counter_gold"])
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = $g", {"p": pid, "g": cg3 + 500})
    acc_day = next(d for d in range(ref_day + 3, ref_day + 200) if dg.h01(f"price_counter|{pid}|{r3['inst_id']}|{d}") < p_acc)
    r_cacc = dp.answer(conn, r3["inst_id"], "counter_ransom", acc_day)
    check("13. accepted counter_ransom settles coin and releases player",
          bool(r_cacc.get("ok") and not dg.is_prisoner_of(conn, pid, cap_top) and purse.balance(conn, (purse.CHAR, pid)) == 500))

    # 6. Accept cede:<spare> (OI-2861), fealty, renounce + direct deed learning.
    for tag, arg in (("cede", f"cede:{spare}"), ("fealty", "fealty"), ("renounce", f"renounce:{cap_top}")):
        _begin_cap(conn, dg, we, wf, pid, cap_top, acc_day + 1)
        if dg.price_in_flight(conn, dg.rec_of(conn, pid)):
            dg._void_instrument(conn, dg.rec_of(conn, pid)["price_inst"], "probe")
        rd = dg.apply_fate(conn, cap_cid, pid, "price", arg, by="ai", day=acc_day + 1)
        ans = dp.answer(conn, rd["inst_id"], "accept", acc_day + 1)
        if tag == "cede":
            h = (_one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN c.id", {"t": spare}) or [""])[0]
            l = (_one(conn, "MATCH (t:TitleNode {id: $t})-[:DE_FACTO_VASSAL_OF]->(l:TitleNode) RETURN l.id", {"t": spare}) or [""])[0]
            check("14. accept cede:<spare> transfers title, files under captor_top (OI-2861), and frees",
                  bool(ans.get("ok") and h == cap_cid and l == cap_top and not dg.edge_of(conn, pid)), f"h={h} l={l} exp={cap_top}")
        elif tag == "fealty":
            vl = (_one(conn, "MATCH (t:TitleNode {id: $t})-[:DE_FACTO_VASSAL_OF]->(l:TitleNode) RETURN l.id", {"t": p_top}) or [""])[0]
            check("15. accept fealty swears top title under captor_top and frees",
                  bool(ans.get("ok") and vl == cap_top and not dg.edge_of(conn, pid)), f"vl={vl}")
        else:
            cl = _one(conn, "MATCH (c:Character {id: $p})-[:CLAIM_ON]->(t:TitleNode {id: $t}) RETURN t.id", {"p": pid, "t": cap_top})
            check("16. accept renounce deletes CLAIM_ON and frees", bool(ans.get("ok") and cl is None and not dg.edge_of(conn, pid)))
    drow = _one(conn, "MATCH (p:Character {id: $p})-[k:KNOWS_DEED]->(d:Deed {kind: 'prisoner_price'}) RETURN k.via ORDER BY d.id DESC LIMIT 1", {"p": pid})
    check("17. prisoner_price deed learned directly as 'witnessed' by player", bool(drow and drow[0] == "witnessed"), str(drow))

    # 7. Regency minor ward auto-refusal + release voids pending price_demand.
    _reset_free(conn, dg, we, pid, acc_day + 2)
    dg.capture(conn, pid, cap_top, acc_day + 2, "war")
    reg = {"regent_cid": npc_h}
    check("18. regency_rule auto-refuses fealty & cede:* for minor ward",
          rr.decide(conn, {"id": "p_f", "kind": "price_demand", "payload": {"cid": pid, "captor_top": cap_top, "price": "fealty", "counter_gold": 99}}, reg, acc_day + 2) == ("refuse", "excluded")
          and rr.decide(conn, {"id": "p_c", "kind": "price_demand", "payload": {"cid": pid, "captor_top": cap_top, "price": f"cede:{spare}", "counter_gold": 99}}, reg, acc_day + 2) == ("refuse", "excluded"))
    rv = dg._send_price_demand(conn, cap_cid, pid, dg.rec_of(conn, pid), "fealty", "swear fealty", acc_day + 2)
    dg.release(conn, pid, "war", acc_day + 2)
    check("19. release voids pending price_demand", dp.load_state(conn)["instruments"][rv["inst_id"]]["state"] == "void")
    # 8. OI-3039 Hostage: skips Day-0 demand, _ai_fate protects, daily_step auto-releases at until_day.
    hday = acc_day + 5
    dg.capture(conn, npc_h, cap_top, hday, "hostage", war_id="", until_day=hday + 90)
    _begin_cap(conn, dg, we, wf, pid, cap_top, hday, days=90, cause="hostage")
    rec_hp = dg.rec_of(conn, pid)
    card_hp = war_api.captivity_card(conn, pid) or {}
    check("20. OI-3039 hostage skips Day-0 demand, locks ransom, protects _ai_fate, and notes hostage",
          bool(not dg.price_in_flight(conn, rec_hp) and not dg.ransom_in_flight(conn, rec_hp)
               and card_hp.get("ransom_locked") is True and card_hp.get("cause") == "hostage"
               and "hostage" in (war_api.war_alert_summary(conn).get("headline") or "")
               and not we.pay_own_ransom(conn).get("ok")
               and not war_api.war_pay_ransom(war_api.PayRansomBody(source="personal")).get("ok")
               and dg._ai_fate(conn, cap_cid, npc_h, dg.rec_of(conn, npc_h), 1) is None
               and "hostage" in scene_context.siege_and_captivity_block(conn, "", pid, hday)), str(card_hp))
    dg.daily_step(conn, hday + 90)
    check("21. OI-3039 daily_step auto-releases both NPC and player hostages at until_day", not dg.edge_of(conn, npc_h) and not dg.edge_of(conn, pid))


if __name__ == "__main__":
    main_()
    print(f"\nSUMMARY: {len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(0 if not FAILED else 1)
