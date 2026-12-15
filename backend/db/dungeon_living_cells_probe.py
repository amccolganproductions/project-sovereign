"""dungeon_living_cells_probe.py - Living Cells, Overcrowding & House Arrest
end-to-end probe (OI-4859, OI-2864, OI-2554, OI-2958, OI-2987).
Run: backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe dungeon_living_cells_probe
"""
import json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py"); sys.exit(2)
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
    r = _rows(conn, q, p); return r[0] if r else None
def _blob(b):
    try: return json.loads(b) if isinstance(b, str) and b else (b or {})
    except ValueError: return {}

def _set_op(conn, a, b, score):
    if _one(conn, "MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) RETURN r.score", {"a": a, "b": b}):
        conn.execute("MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) SET r.score = $s", {"a": a, "b": b, "s": int(score)})
    else:
        conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) CREATE (x)-[:OPINION_OF {score: $s}]->(y)", {"a": a, "b": b, "s": int(score)})

def _set_traits(conn, cid, vis):
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $v, c.hidden_traits = []", {"c": cid, "v": list(vis)})
def _set_mark(conn, cid, now_min=0, by_cid="", clear=False):
    from db import vampire_balance as vb
    val = "[]" if clear else json.dumps([{"trait": vb.BITE_MARKS[0], "source": vb.BITE_SOURCE, "until_min": int(now_min) + 10000, "cond": ({"by": by_cid} if by_cid else {})}])
    conn.execute("MATCH (c:Character {id: $c}) SET c.temp_traits = $t", {"c": cid, "t": val})
def _know(conn, knower, did):
    return _one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN r.via, coalesce(r.belief, ''), coalesce(r.source, '')", {"c": knower, "d": did})
def _clear_prisoners(conn, dg, day):
    for (cid,) in _rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) RETURN c.id ORDER BY c.id"):
        dg.release(conn, cid, "reset", day, send_home=False)

def _setup_keep(conn, fort, pid, dg, dc):
    import world_api
    from db import crime_actions as ca
    blds = (world_api.world_settlement(fort).get("layout") or {}).get("buildings") or []
    idx = next((i for i, b in enumerate(blds) if b.get("name") == "Keep"), None)
    keep = world_api.world_settlement_lot(fort, idx)["structure_id"] if idx is not None else None
    if not keep: return None, [], [], "", {}, set()
    rooms = ca._lockup_rooms(conn, fort)
    cells, gaols = [r for r, _n, role in rooms if role == "cell"], [r for r, _n, role in rooms if role == "gaol"]
    if not (gaols and len(cells) >= 2):
        used = {r for r, _n, _role in rooms}
        for rid, bl in _rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id, r.blob ORDER BY r.z_level, r.id", {"f": fort}):
            d = _blob(bl)
            if rid in used or d.get("room_role") in ("great_hall", "guest_chamber", "chapel"): continue
            role = "gaol" if not gaols else ("cell" if len(cells) < 2 else "")
            if not role: break
            d["room_role"] = role; conn.execute("MATCH (r:LocationNode {id: $r}) SET r.blob = $b", {"r": rid, "b": json.dumps(d)})
            (gaols if role == "gaol" else cells).append(rid)
    by_role, f_ids = dc._fort_staff(conn, fort)
    gaoler, free_s = dg._gaoler_of(conn, fort), [c for c in sorted(f_ids - {pid}) if dg._alive(conn, c)]
    for rk, lbl in (("gaoler", "Gaoler"), ("guard_sergeant", "Captain of the Guard"), ("steward", "Steward"), ("chaplain", "Chaplain"), ("guard", "Guard")):
        if (rk == "gaoler" and not gaoler) or (rk != "gaoler" and not by_role.get(rk)):
            taken = {gaoler} | {x for vals in by_role.values() for x in vals}
            if cand := next((c for c in free_s if c not in taken), ""):
                conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": cand, "r": [lbl, "Household"]})
                if rk == "gaoler": gaoler = cand
                by_role, f_ids = dc._fort_staff(conn, fort)
    return keep, cells, gaols, (gaoler or dc._gaoler_or_guard(conn, fort, by_role, {pid})), by_role, f_ids

def main_():
    import random, main as m, player_api, scene_context, tick_engine as te, war_api
    from db import (crime_actions as ca, deeds, dungeon as dg, dungeon_cells as dc, familiarity,
                    finance_engine as fe, finance_sweep, idle_engine, officer_missions, plot_keep,
                    plot_strike, post_engine as pe, purse, schedule_model as sm, span_engine as se,
                    war_engine as we, word)
    conn = m.conn; dg.ensure_schema(conn); pid = dg.player_id(conn)
    seat_tid, _ = player_api.primary_seat(conn, pid)
    fort = we._county_fort(conn, seat_tid) if seat_tid else ""
    keep, cells, gaols, gaoler, by_role, f_ids = _setup_keep(conn, fort, pid, dg, dc) if fort else (None, [], [], "", {}, set())
    check("0a. substrate: seat, keep, lockup & staff",
          bool(pid and seat_tid and keep and cells and gaols and gaoler and by_role.get("guard_sergeant") and by_role.get("steward") and by_role.get("chaplain")))
    if not (pid and seat_tid and keep and cells and gaols and gaoler): return
    today, now_min = dg.today_ord(conn), dg._now_min(conn); _clear_prisoners(conn, dg, today)
    titled = {r[0] for r in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN DISTINCT c.id")}
    heirs = {r[0] for r in _rows(conn, "MATCH (c:Character)-[:HEIR_TO]->(:TitleNode) RETURN DISTINCT c.id")}
    excl = f_ids | {pid, gaoler}
    commoners = [r[0] for r in _rows(conn, "MATCH (c:Character) WHERE NOT coalesce(c.is_dead, false) AND NOT coalesce(c.is_noble, false) AND coalesce(c.council_of, '') = '' RETURN c.id ORDER BY c.id") if r[0] not in excl and r[0] not in titled and r[0] not in heirs][:14]
    nobles = [r[0] for r in _rows(conn, "MATCH (c:Character) WHERE NOT coalesce(c.is_dead, false) AND coalesce(c.is_noble, false) AND coalesce(c.council_of, '') = '' RETURN c.id ORDER BY c.id") if r[0] not in excl and r[0] not in titled][:5]
    ai_row = next((r for r in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) WHERE NOT coalesce(c.is_dead, false) AND c.id <> $p RETURN c.id, t.id ORDER BY t.id, c.id", {"p": pid}) if r[0] not in excl and we._county_fort(conn, r[1]) and we._county_fort(conn, r[1]) != fort), None)
    check("0b. substrate: commoners, nobles & AI captor", len(commoners) >= 12 and len(nobles) >= 3 and bool(ai_row))
    if len(commoners) < 12 or len(nobles) < 3 or not ai_row: return
    ai_cid, ai_top, ai_fort = ai_row[0], ai_row[1], we._county_fort(conn, ai_row[1])

    # 1. Cry-out skepticism & no-omniscience (#22)
    c1, c2, c3a, c3b = commoners[0], commoners[1], commoners[2], commoners[3]
    dg.capture(conn, c1, seat_tid, today, "crime"); _set_mark(conn, c1, clear=True)
    did1 = deeds.record(conn, "bite", pid, victim_id=c1, fort_id=fort, minute=now_min, deed_id="deed_probe_cry_dismiss")
    deeds.learn(conn, c1, did1, "saw", now_min, queue=False); _set_traits(conn, gaoler, ["Cynical"]); _set_op(conn, gaoler, pid, 65); _set_op(conn, c1, gaoler, 10)
    op0 = dg._score(conn, c1, gaoler, "OPINION_OF"); dc.daily_step(conn, today + 1)
    check("1a. cry_out dismissed: Cynical high-loyalty gaoler ignores unmarked cry & opinion drops", not deeds.via_of(conn, gaoler, did1) and dg._score(conn, c1, gaoler, "OPINION_OF") < op0)
    dg.release(conn, c1, "reset", today + 1, send_home=False)

    dg.capture(conn, c2, seat_tid, today + 1, "crime")
    did2 = deeds.record(conn, "bite", pid, victim_id=c2, fort_id=fort, minute=now_min, deed_id="deed_probe_cry_alarmed")
    deeds.learn(conn, c2, did2, "saw", now_min, queue=False); _set_mark(conn, c2, now_min, by_cid=pid); _set_traits(conn, gaoler, ["Trusting"]); _set_op(conn, gaoler, pid, -40)
    sent_words, orig_send = [], word.send_word
    word.send_word = lambda *a, **kw: (sent_words.append(kw.get("kind")), orig_send(*a, **kw))[1]
    try: res1b = dc.daily_step(conn, today + 2)
    finally: word.send_word = orig_send
    gk2, peers, offs = _know(conn, gaoler, did2), dc._nearby(by_role, {c2, pid, gaoler}, limit=2), dc._officers(conn, pid, fort, by_role, for_bite=True, excl={c2, pid, gaoler})
    check("1b. cry_out alarmed: gaoler learns strictly belief='heard' (never certain/believed)", res1b["cried"] >= 1 and bool(gk2) and gk2[1] == "heard" and gk2[2] == c2, f"gk2={gk2}")
    check("1c. player culprit: nearby guards/servants seeded & ZERO word.send_word to player", bool(peers) and all((_know(conn, p, did2) or ("", ""))[1] == "heard" for p in peers) and not sent_words, f"words={sent_words}")
    check("1d. alarmed report (score>=70): captain/steward/chaplain learn deed as 'heard'", len(offs) >= 2 and all((_know(conn, o, did2) or ("", ""))[1] == "heard" for o in offs), f"offs={len(offs)}")
    dg.release(conn, c2, "reset", today + 2, send_home=False)

    dg.capture(conn, c3a, seat_tid, today + 2, "crime"); dg.capture(conn, c3b, seat_tid, today + 2, "crime")
    did3 = deeds.record(conn, "bite", pid, victim_id=c3a, fort_id=fort, minute=now_min, deed_id="deed_probe_cry_anon")
    deeds.learn(conn, c3a, did3, "told_unknown", now_min, queue=False); _set_mark(conn, c3a, now_min); _set_mark(conn, c3b, now_min)
    dc.daily_step(conn, today + 3)
    gk3a, mem3b = _know(conn, gaoler, did3), _one(conn, "MATCH (c:Character {id: $g})-[:HAS_MEMORY]->(m:MemoryNode {id: $mid}) RETURN m.id", {"g": gaoler, "mid": f"mem_cell_marks_{gaoler}_{c3b}_{today + 3}"})
    check("1e. asleep/masked bite cries anonymously (told_unknown + mark-only memory, no unmask)", bool(gk3a) and gk3a[0] == "told_unknown" and gk3a[1] == "heard" and bool(mem3b), f"gk3a={gk3a} mem3b={mem3b}")
    _set_mark(conn, c3a, clear=True); _set_mark(conn, c3b, clear=True); _clear_prisoners(conn, dg, today + 3)

    # 2. Cellmate gossip & corroboration
    g1, g2 = commoners[4], commoners[5]
    dg.capture(conn, g1, seat_tid, today + 3, "crime"); dg.capture(conn, g2, seat_tid, today + 3, "crime")
    st_g = dg.load_state(conn); st_g["p"][g1]["room"] = st_g["p"][g2]["room"] = cells[0]
    st_g["p"][g1]["cell_act"] = st_g["p"][g2]["cell_act"] = today + 4; dg.save_state(conn, st_g)
    did_gos = deeds.record(conn, "murder", pid, victim_id=commoners[11], fort_id=fort, minute=now_min, deed_id="deed_probe_gossip")
    deeds.learn(conn, g1, did_gos, "saw", now_min, queue=False)
    res2, gk_g2 = dc.daily_step(conn, today + 4), None; gk_g2 = _know(conn, g2, did_gos)
    c_delta = (dc.cry_out_belief_score(has_bite_mark=False, corroborated=True, hh_rumour=False, gaoler_op=0, gaoler_traits=set(), prisoner_noble=False, prisoner_traits=set(), is_occult=False)
               - dc.cry_out_belief_score(has_bite_mark=False, corroborated=False, hh_rumour=False, gaoler_op=0, gaoler_traits=set(), prisoner_noble=False, prisoner_traits=set(), is_occult=False))
    check("2. cellmate gossip shares crime deed (belief='heard') & +20 corroboration boost", res2["gossiped"] >= 1 and bool(gk_g2) and gk_g2[1] == "heard" and gk_g2[2] == g1 and c_delta == 20, f"res2={res2} gk={gk_g2}")
    _clear_prisoners(conn, dg, today + 4)

    # 3. Secret leak (#22) & 3-day cooldown
    lk1 = commoners[6]
    dg.capture(conn, lk1, seat_tid, today + 4, "crime"); _set_mark(conn, lk1, clear=True); _set_op(conn, lk1, pid, -45); _set_traits(conn, lk1, ["Vengeful", "Deceitful"])
    did_s1 = deeds.record(conn, "embezzlement", pid, fort_id=fort, minute=now_min, deed_id="deed_probe_secret1")
    did_s2 = deeds.record(conn, "perjury", pid, fort_id=fort, minute=now_min, deed_id="deed_probe_secret2")
    deeds.learn(conn, lk1, did_s1, "saw", now_min, queue=False)
    day_lk = next(d for d in range(today + 5, today + 60) if dg.h01(f"cell_leak|{lk1}|{d}") < 0.40)
    res3 = dc.daily_step(conn, day_lk); gk_s1 = _know(conn, gaoler, did_s1)
    deeds.learn(conn, lk1, did_s2, "saw", now_min, queue=False); dc.daily_step(conn, day_lk + 1)
    check("3. secret leak teaches gaoler belief='heard' source=cid & respects 3-day cooldown",
          res3["leaked"] >= 1 and bool(gk_s1) and gk_s1[1] == "heard" and gk_s1[2] == lk1 and not deeds.via_of(conn, gaoler, did_s2), f"res3={res3} gk1={gk_s1}")
    _clear_prisoners(conn, dg, day_lk + 1)

    # 4. Real coin-moving bribe (refusal, smuggled letter, bribe_boost)
    b1, b2, b3 = commoners[7], commoners[8], commoners[9]
    dg.capture(conn, b1, seat_tid, day_lk + 1, "crime"); _set_mark(conn, b1, clear=True); _set_op(conn, b1, pid, 10)
    purse.transfer(conn, None, (purse.CHAR, b1), 300, "probe_seed"); _set_traits(conn, gaoler, ["Honest", "Loyal", "Just"]); _set_op(conn, gaoler, pid, 60)
    b1_0, g_0, day_b1 = purse.balance(conn, (purse.CHAR, b1)), purse.balance(conn, (purse.CHAR, gaoler)), day_lk + 2
    dc.daily_step(conn, day_b1)
    check("4a. Honest/Loyal gaoler refuses bribe: zero coin moved & bribery deed minted",
          purse.balance(conn, (purse.CHAR, b1)) == b1_0 and purse.balance(conn, (purse.CHAR, gaoler)) == g_0 and bool(deeds.get(conn, f"deed_bribery_{deeds.h(f'{b1}|{gaoler}|{day_b1}')}")))
    dg.release(conn, b1, "reset", day_b1, send_home=False)

    _set_traits(conn, gaoler, ["Greedy", "Deceitful", "Arbitrary"]); _set_op(conn, gaoler, pid, -50)
    dg.capture(conn, b2, seat_tid, day_b1, "crime"); _set_mark(conn, b2, clear=True); _set_op(conn, b2, pid, 10)
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $a", {"c": b2, "a": ai_cid})
    purse.transfer(conn, (purse.CHAR, b2), None, purse.balance(conn, (purse.CHAR, b2)), "probe_zero", partial=True)
    purse.transfer(conn, None, (purse.CHAR, b2), 150, "probe_seed")
    b2_0, g_1, day_b2 = purse.balance(conn, (purse.CHAR, b2)), purse.balance(conn, (purse.CHAR, gaoler)), day_b1 + 1
    prev_nollm = os.environ.get("SOVEREIGN_NO_LLM"); os.environ["SOVEREIGN_NO_LLM"] = "0"
    try: res4b = dc.daily_step(conn, day_b2)
    finally: os.environ["SOVEREIGN_NO_LLM"] = prev_nollm or "1"
    smug_l = [l for l in pe.all_letters(conn) if l.get("sender_cid") == b2 and l.get("origin") == "smuggled" and (l.get("draft") or {}).get("purpose") == "smuggled_plea"]
    check("4b. Corrupt gaoler accepts smuggle bribe: 120d moved, bribe_taken deed & smuggled_plea letter",
          res4b["smuggled"] >= 1 and purse.balance(conn, (purse.CHAR, b2)) == b2_0 - 120 and purse.balance(conn, (purse.CHAR, gaoler)) == g_1 + 120
          and bool(deeds.get(conn, f"deed_bribe_taken_{deeds.h(f'{gaoler}|{b2}|{day_b2}')}")) and bool(smug_l), f"res={res4b} ltr={len(smug_l)}")
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": b2}); dg.release(conn, b2, "reset", day_b2, send_home=False)

    dg.capture(conn, b3, seat_tid, day_b2, "crime"); _set_mark(conn, b3, clear=True); _set_op(conn, b3, pid, 10)
    purse.transfer(conn, (purse.CHAR, b3), None, purse.balance(conn, (purse.CHAR, b3)), "probe_zero", partial=True)
    purse.transfer(conn, None, (purse.CHAR, b3), 300, "probe_seed")
    day_b3 = next(d for d in range(day_b2 + 1, day_b2 + 60) if dg.h01(f"bribe_esc|{b3}|{d}") >= 0.25)
    b3_0, g_2 = purse.balance(conn, (purse.CHAR, b3)), purse.balance(conn, (purse.CHAR, gaoler))
    dc.daily_step(conn, day_b3); rec_b3 = dg.rec_of(conn, b3, adopt=False)
    p_b3, m_b3, _ = dg.escape_odds(conn, b3, rec_b3, dg._month_key(day_b3))
    check("4c. Corrupt gaoler escape bribe: 240d moved, bribe_boost set & escape_odds uses 'bribe'",
          purse.balance(conn, (purse.CHAR, b3)) == b3_0 - 240 and purse.balance(conn, (purse.CHAR, gaoler)) == g_2 + 240 and rec_b3.get("bribe_boost") == day_b3 and m_b3 == "bribe" and p_b3 > 0.05)
    _clear_prisoners(conn, dg, day_b3)

    # 5. Capacity, overcrowding, small-keep floor & war overflow (#29, OI-2987)
    saved_bl = [(r, _one(conn, "MATCH (l:LocationNode {id: $r}) RETURN l.blob", {"r": r})[0]) for r in cells]
    try:
        for r, bl in saved_bl:
            d = _blob(bl); d["room_role"] = "store"; conn.execute("MATCH (l:LocationNode {id: $r}) SET l.blob = $b", {"r": r, "b": json.dumps(d)})
        cap_small = dg.capacity_of(conn, fort, captor=pid, day_ord=day_b3)
    finally:
        for r, bl in saved_bl: conn.execute("MATCH (l:LocationNode {id: $r}) SET l.blob = $b", {"r": r, "b": bl})
    sent_cid = next(c for c in sorted(f_ids - {pid, gaoler}) if dg._alive(conn, c))
    cap_base = dg.capacity_of(conn, fort, captor=pid, day_ord=day_b3)
    conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = $d", {"c": sent_cid, "d": day_b3 + 10})
    cap_sent = dg.capacity_of(conn, fort, captor=pid, day_ord=day_b3)
    conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = 0", {"c": sent_cid})
    check("5a. MIN_KEEP_CAP=6 floor & gaoled_until_day counted in capacity_of", ca.MIN_KEEP_CAP == 6 and cap_small["cap"] == 6 and cap_sent["held"] == cap_base["held"] + 1)

    probe_c = commoners[0]; dg.capture(conn, probe_c, seat_tid, day_b3, "war")
    p_norm = dg.escape_odds(conn, probe_c, dg.rec_of(conn, probe_c, adopt=False), dg._month_key(day_b3))[0]
    p_crowd, p_pack, st_crowd, st_pack = 0.0, 0.0, "", ""
    for x in nobles[:3] + commoners[1:12]:
        dg.capture(conn, x, seat_tid, day_b3, "war"); cn = dg.capacity_of(conn, fort, captor=pid, day_ord=day_b3)
        if not st_crowd and cn["status"] == "crowded": st_crowd, p_crowd = cn["status"], dg.escape_odds(conn, probe_c, dg.rec_of(conn, probe_c, adopt=False), dg._month_key(day_b3))[0]
        if cn["status"] == "packed": st_pack, p_pack = cn["status"], dg.escape_odds(conn, probe_c, dg.rec_of(conn, probe_c, adopt=False), dg._month_key(day_b3))[0]; break
    only_dg = {k: False for k in se.DEFAULT_WAKES}
    wk_on = se._check_wakes_after_day(conn, pid, {"wakes": {**only_dg, "dungeon": True}}, day_b3 + 10)
    wk_off = se._check_wakes_after_day(conn, pid, {"wakes": {**only_dg, "dungeon": False}}, day_b3 + 10)
    check("5b. normal->crowded (1.5x)->packed (2.5x) & dungeon_overcrowded Span wake gated",
          st_crowd == "crowded" and st_pack == "packed" and abs(p_crowd - min(0.5, p_norm * 1.5)) < 1e-6 and abs(p_pack - min(0.5, p_norm * 2.5)) < 1e-6
          and se.DEFAULT_WAKES.get("dungeon") is True and (wk_on or {}).get("kind") == "dungeon_overcrowded" and wk_off is None, f"p={p_norm:.4f}/{p_crowd:.4f}/{p_pack:.4f} wk={wk_on}")
    # Regression (Blocker 2): monthly upkeep debits once per (captor, fort) even across 2 title edges.
    pay_t = dg._captor_top(conn, pid) or seat_tid
    purse.transfer(conn, None, (purse.TITLE, pay_t), 500, "probe_upk_seed")
    dg.set_place(conn, nobles[0], "house"); dg.toggle_guard(conn, pid, nobles[0])
    for extra_c in commoners[1:14]:
        if dg.capacity_of(conn, fort, captor=pid, day_ord=day_b3)["overflow"] >= 3: break
        if not dg.held(conn, extra_c): dg.capture(conn, extra_c, seat_tid, day_b3, "war")
    conn.execute("MATCH (c:Character {id: $c})-[p:PRISONER_OF]->(:TitleNode) DELETE p", {"c": probe_c})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:PRISONER_OF {war_id: '', since_day: $d, ransom: 600}]->(t)", {"c": probe_c, "t": ai_top, "d": day_b3})
    day_upk = day_b3 + 35; st_u0 = dg.load_state(conn)
    st_u0["month"], st_u0["cell_day"], st_u0["crowd_day"] = dg._month_key(day_upk) - 1, day_upk, day_upk; dg.save_state(conn, st_u0)
    bal_u0 = purse.balance(conn, (purse.TITLE, pay_t))
    dg.daily_step(conn, day_upk)
    bal_u1 = purse.balance(conn, (purse.TITLE, pay_t))
    ov_u = dg.capacity_of(conn, fort, captor=pid, day_ord=day_upk)["overflow"]
    exp_u = dg.OVERFLOW_UPKEEP_D * ov_u + dg.GUARD_UPKEEP_D * int(dg.is_guarded(conn, nobles[0]))
    check("5b2. monthly upkeep single-debit per (captor, fort) across multi-title edges (Blocker 2)",
          exp_u > 0 and (bal_u0 - bal_u1) == exp_u, f"debited={bal_u0 - bal_u1} exp={exp_u} ov={ov_u}")
    par = dg.parole_overflow(conn, pid, day_upk)
    check("5c. parole_overflow releases low-value commoners while retaining nobles", par["ok"] and par["released"] > 0 and dg.held(conn, nobles[0]), f"par={par}")
    _clear_prisoners(conn, dg, day_upk)

    for idx, c_room in enumerate(cells):
        dg.capture(conn, commoners[idx], seat_tid, day_b3, "war")
        st_d = dg.load_state(conn); st_d["p"][commoners[idx]]["room"] = c_room; dg.save_state(conn, st_d)
        dg._set_loc(conn, commoners[idx], c_room)  # room-anchored commoner (Blocker 5)
    dg.capture(conn, nobles[1], seat_tid, day_b3, "war")
    st_d2 = dg.load_state(conn); n_room = st_d2["p"][nobles[1]]["room"]
    sharers = [c for c, r in st_d2["p"].items() if c != nobles[1] and r.get("room") == n_room]
    disp_c = next(c for idx, c in enumerate(commoners[:len(cells)]) if st_d2["p"][c]["room"] != cells[idx])
    disp_loc = (_one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id", {"c": disp_c}) or [""])[0]
    ghosts = _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $r}) RETURN c.id", {"r": n_room})
    occ_d2 = {c: r["room"] for c, r in st_d2["p"].items() if r.get("room")}
    next_pick = ca.pick_cell(conn, fort, nobles[2], occ_d2)
    check("5d. noble stays solitary & displaced room-anchored commoner clears LOCATED_IN (Blocker 5)",
          n_room in cells and not sharers and disp_loc != n_room and not ghosts and (not next_pick or next_pick[0] != n_room),
          f"room={n_room} sharers={sharers} disp_loc={disp_loc} ghosts={ghosts} pick={next_pick}")
    _clear_prisoners(conn, dg, day_b3)

    ai_cap0 = dg.capacity_of(conn, ai_fort, captor=ai_cid, day_ord=day_b3)["cap"]
    dg.capture(conn, nobles[0], ai_top, day_b3, "war", war_id="war_probe_2987")
    for c_ai in commoners[:12]: dg.capture(conn, c_ai, ai_top, day_b3, "war", war_id="war_probe_2987")
    ai_cap_after, moved_2987, edge_n0 = dg.capacity_of(conn, ai_fort, captor=ai_cid, day_ord=day_b3), dg.on_priced_peace_leftovers(conn, "war_probe_2987", day_b3), dg.edge_of(conn, nobles[0])
    check("5e. AI war overflow auto-paroles & on_priced_peace_leftovers detaches war_id",
          ai_cap_after["effective"] <= int(ai_cap0 * 1.25) and moved_2987 >= 1 and bool(edge_n0) and edge_n0[1] == "" and (dg.rec_of(conn, nobles[0], adopt=False).get("war") or "") == "", f"ai_cap={ai_cap_after} moved={moved_2987}")
    _clear_prisoners(conn, dg, day_b3)

    # 6. House Arrest (OI-2864)
    c_cell, c_host, n_house = commoners[0], commoners[1], nobles[0]
    dg.capture(conn, c_cell, seat_tid, day_b3, "crime"); dg.capture(conn, c_host, seat_tid, day_b3, "war_hostage"); dg.capture(conn, n_house, seat_tid, day_b3, "war")
    ok_c, _ = dg.set_place(conn, c_cell, "house"); ok_h, _ = dg.set_place(conn, c_host, "house"); dg.release(conn, c_host, "reset", day_b3, send_home=False)
    ok_n, why_n = dg.set_place(conn, n_house, "house"); ov = dg.room_overrides(conn, fort)
    check("6a. house arrest noble/hostage eligibility & room_overrides pins cell ONLY",
          (not ok_c) and ok_h and ok_n and c_cell in ov and n_house not in ov and n_house in dg.house_arrest_cids(conn, fort) and c_cell in dg.celled_cids(conn, fort), f"ok=({ok_c},{ok_h},{ok_n}:{why_n})")
    by_r = {k: [f"rm_{k}"] for k in ("great_hall", "chapel", "long_gallery", "library", "parlour", "withdrawing_chamber", "solar", "council", "armoury", "counting", "gate_passage", "battlements", "courtyard", "pleasance")}
    allowed = {"rm_bed", "rm_great_hall", "rm_chapel", "rm_long_gallery", "rm_library", "rm_parlour", "rm_withdrawing_chamber"}
    picks = {sm.castle_room_target(n_house, "noble", h, f"1066-06-{d:02d}", by_r, {}, "rm_bed", house_arrest=True) for d in (1, 2, 3) for h in range(24)}
    night_ok = all(sm.castle_room_target(n_house, "noble", h, "1066-06-01", by_r, {}, "rm_bed", house_arrest=True) == "rm_bed" for h in (0, 3, 7))
    meal_ok = all(sm.castle_room_target(n_house, "noble", h, "1066-06-01", by_r, {}, "rm_bed", house_arrest=True) == "rm_great_hall" for h in sm.CASTLE_MEAL_HOURS)
    br_live, _ = sm.build_castle_pools(conn, fort); bed_h = dg.rec_of(conn, n_house, adopt=False)["room"]
    allowed_live = {r for rk in ("great_hall", *sm.HOUSE_ARREST_ROLES) for r in (br_live.get(rk) or ())} | {bed_h}
    if te._conn is None: te._conn = conn
    locs_k = {n_house: bed_h}
    te._castle_pass(fort, 10, "1066-06-01", locs_k, set(), [], random.Random(7),
                    keep_out=frozenset(br_live.get("great_hall") or ()) | frozenset({bed_h}), walk=False)
    check("6b. house_arrest schedule & _castle_pass keep_out fallback stay in indoor guest rooms (Blocker 4)",
          picks.issubset(allowed) and night_ok and meal_ok and (locs_k.get(n_house) in allowed_live),
          f"bad={sorted(picks - allowed)} live={locs_k.get(n_house)}")

    familiarity.note_conversation(conn, [pid, c_cell], 10, now_min=now_min); familiarity.note_conversation(conn, [pid, n_house], 10, now_min=now_min)
    mini_ros = [{"cid": x, "name": dg._name(conn, x), "age": 30, "role_key": "noble", "roles": ["Resident"], "traits": set(), "is_placeholder": False} for x in (c_cell, n_house)]
    pq_cids = {mem["cid"] for _sc, mem, _w in idle_engine.priority_queue(conn, fort, mini_ros, pid, {}, (now_min // 1440) * 1440 + 720)}
    l_cb, l_hb = pe.create_letter(conn, c_cell, ai_cid, "blk", origin="idle", sent_minute=now_min), pe.create_letter(conn, n_house, ai_cid, "blk", origin="idle", sent_minute=now_min)
    l_cs, l_hs = pe.create_letter(conn, c_cell, ai_cid, "smg", origin="smuggled", sent_minute=now_min), pe.create_letter(conn, n_house, ai_cid, "smg", origin="smuggled", sent_minute=now_min)
    check("6c. live idle excludes cell & keeps house; mail blocks normal for both & allows smuggled", c_cell not in pq_cids and n_house in pq_cids and l_cb is None and l_hb is None and bool(l_cs) and bool(l_hs))

    _set_op(conn, n_house, pid, 0); _set_traits(conn, n_house, ["Honest"])
    p_hon = dg.escape_odds(conn, n_house, dg.rec_of(conn, n_house, adopt=False), dg._month_key(day_b3))[0]
    _set_traits(conn, n_house, ["Deceitful"])
    p_dec = dg.escape_odds(conn, n_house, dg.rec_of(conn, n_house, adopt=False), dg._month_key(day_b3))[0]
    tg_on = dg.toggle_guard(conn, pid, n_house); is_g_on = dg.is_guarded(conn, n_house)
    p_grd = dg.escape_odds(conn, n_house, dg.rec_of(conn, n_house, adopt=False), dg._month_key(day_b3))[0]
    lc, lh, lf = scene_context.npc_captivity_line(conn, c_cell), scene_context.npc_captivity_line(conn, n_house), scene_context.npc_captivity_line(conn, ai_cid)
    # Regression (Blocker 3 + hardening): set_place house->cell clears guarded; cell->house clears bribe_boost.
    dg.set_place(conn, n_house, "cell")
    clr_g_cell = (not dg.rec_of(conn, n_house, adopt=False).get("guarded")) and (not dg.is_guarded(conn, n_house))
    st_bb = dg.load_state(conn); st_bb["p"][n_house]["bribe_boost"] = day_b3; dg.save_state(conn, st_bb)
    dg.set_place(conn, n_house, "house")
    clr_bb_house = not dg.rec_of(conn, n_house, adopt=False).get("bribe_boost")
    dg.escape(conn, n_house, day_b3, method="slip")
    check("6d. honour parole, toggle_guard (0.35x), captivity_line<=140, guarded/bribe_boost clears & parole_broken",
          p_hon < p_dec and tg_on["ok"] and tg_on["guarded"] and is_g_on and clr_g_cell and clr_bb_house and not dg.is_guarded(conn, n_house)
          and abs(p_grd - p_dec * 0.35) < 1e-6 and 0 < len(lc) <= 140 and 0 < len(lh) <= 140 and lf == "" and bool(deeds.get(conn, dg._deed_id("parole_broken", n_house, day_b3))))

    # 7. Player-as-prisoner agency + OI-2554 + OI-2958
    rec_cc = dg.rec_of(conn, c_cell, adopt=False)
    hh_mems = [c for c in sorted(dg._fort_household(conn, fort) - {pid, c_cell}) if dg._alive(conn, c)]
    knowers_cc = dg._knowers(conn, "prisoner_banished", pid, c_cell, rec_cc)
    fate_did = dg.record_fate_deed(conn, "prisoner_banished", pid, c_cell, rec_cc, day_b3)
    hh_knew = sum(1 for h in hh_mems if deeds.via_of(conn, h, fate_did))
    check("7a. OI-2554: record_fate_deed teaches captor household (excluding captor)", bool(fate_did) and pid not in knowers_cc and hh_knew > 0 and hh_knew == len(hh_mems), f"{hh_knew}/{len(hh_mems)}")

    st_t = dg.load_state(conn); st_t["tidings"].append([day_b3, "PROBE_OI2958_TIDING", ""]); dg.save_state(conn, st_t)
    fs0 = list((fe._load_state(conn) or {}).get("tidings") or [])
    ev, cb = finance_sweep.economy_view(conn, fe, pid), officer_missions._council_book(conn, pid, day_b3)
    check("7b. OI-2958: economy_view & _council_book expose dungeon_tidings without mutating finance_state",
          "PROBE_OI2958_TIDING" in (ev.get("dungeon_tidings") or []) and "PROBE_OI2958_TIDING" in (cb.get("dungeon_tidings") or []) and fs0 == list((fe._load_state(conn) or {}).get("tidings") or []))
    _clear_prisoners(conn, dg, day_b3)

    dg.capture(conn, pid, ai_top, today, "war", war_id="war_pl_probe")
    # Regression (Blocker 1): captured player (place='chamber') counts as celled/imprisoned in plot gates.
    check("7c0. captured player (place='chamber') counted in celled_cids, gaoled_ids & _imprisoned_set (Blocker 1)",
          pid in dg.celled_cids(conn) and pid in plot_keep.gaoled_ids(conn, [pid]) and pid in plot_strike._imprisoned_set(conn, [pid], today))
    wst = we._load_state(conn) or {}; wst["captivity"] = {"war_id": "war_pl_probe", "captor_top": ai_top, "captor_cid": ai_cid, "since_day": today, "until_day": today + 30}; we._save_state(conn, wst)
    ai_guard = commoners[10]; dg._set_loc(conn, ai_guard, ai_fort)
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Gaoler', 'Household']", {"c": ai_guard})
    _set_traits(conn, ai_guard, ["Greedy", "Deceitful", "Arbitrary"]); _set_op(conn, ai_guard, ai_cid, -50)
    purse.transfer(conn, None, (purse.CHAR, pid), 600, "probe_pl_seed")
    did_pl = deeds.record(conn, "bite", ai_cid, victim_id=pid, fort_id=ai_fort, minute=now_min, deed_id="deed_probe_pl_cry")
    deeds.learn(conn, pid, did_pl, "saw", now_min, queue=False); _set_mark(conn, pid, now_min, by_cid=ai_cid)
    ca_d = (war_api.captivity_card(conn, pid) or {}).get("cell_actions") or {}
    r_cry = dc.player_captive_act(conn, pid, "cry_out", deed_id=did_pl)
    r_smg = dc.player_captive_act(conn, pid, "bribe_letter", target_cid=(ca_d.get("smuggle_targets") or [{"cid": nobles[2]}])[0]["cid"])
    # Regression (Blocker 3): _demote_player_to_cell clears stale guarded flag on house->cell.
    st_p = dg.load_state(conn); st_p["p"][pid].update({"place": "house", "guarded": True, "bribe_day": today - 20}); dg.save_state(conn, st_p)
    dc._demote_player_to_cell(conn, pid, ai_fort)
    rec_dem = dg.rec_of(conn, pid, adopt=False)
    dem_ok = rec_dem.get("place") == "cell" and not rec_dem.get("guarded")
    r_esc = dc.player_captive_act(conn, pid, "bribe_escape"); _set_mark(conn, pid, clear=True)
    check("7c. player captivity_card, _demote_player_to_cell clears guarded (Blocker 3) & bribe_escape clears captivity",
          bool(ca_d.get("can_cry_out")) and bool(ca_d.get("can_bribe_escape")) and dem_ok and r_cry["ok"] and r_smg["ok"] and r_smg["outcome"] == "smuggled"
          and r_esc["ok"] and r_esc["escaped"] and dg.edge_of(conn, pid) is None and not (we._load_state(conn) or {}).get("captivity"), f"dem={dem_ok} cry={r_cry} smg={r_smg} esc={r_esc}")

    # 8. Replay idempotency
    day_rep = day_upk + 40
    dg.capture(conn, commoners[0], seat_tid, day_rep - 5, "crime"); dg.capture(conn, commoners[1], seat_tid, day_rep - 5, "crime")
    dg.daily_step(conn, day_rep)
    snap = lambda: (len(pe.all_letters(conn)), len(dg.load_state(conn).get("tidings") or []), len(dg.load_state(conn).get("esc") or {}),
                    _one(conn, "MATCH ()-[r:KNOWS_DEED]->() RETURN count(r)")[0], _one(conn, "MATCH (d:Deed) RETURN count(d)")[0])
    s1 = snap(); dg.daily_step(conn, day_rep); s2 = snap()
    check("8. replay idempotency: second dungeon.daily_step on same day_ord mutates nothing", s1 == s2, f"s1={s1} s2={s2}")

if __name__ == "__main__":
    main_()
    print(f"\nSUMMARY: {len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED: print("FAILED:", ", ".join(FAILED))
    sys.exit(0 if not FAILED else 1)
