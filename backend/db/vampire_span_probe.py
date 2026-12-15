"""vampire_span_probe.py - Vampire Span Autonomy & Fledgling Blood-Madness (OI-4858)."""
import datetime, json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"): print("REFUSING: SOVEREIGN_WORLD_DIR unset"); sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1"); os.environ.setdefault("SOVEREIGN_ACCOST_P", "0"); os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")
PASSED, FAILED, ADULT_DOB = [], [], datetime.date(1036, 3, 1)
def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""), flush=True)
def _col(conn, K, cid, col):
    r = K._one(conn, f"MATCH (c:Character {{id: $id}}) RETURN c.{col} ORDER BY c.id LIMIT 1", {"id": cid}); return r[0] if r else None
def _set_edge(conn, K, a, b, rel, score):
    q = f"MATCH (x:Character {{id: $a}})-[r:{rel}]->(y:Character {{id: $b}})"
    if K._one(conn, q + " RETURN r.score ORDER BY r.score LIMIT 1", {"a": a, "b": b}): conn.execute(q + " SET r.score = $s", {"a": a, "b": b, "s": int(score)})
    else: conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) CREATE (x)-[:{rel} {{score: $s}}]->(y)", {"a": a, "b": b, "s": int(score)})
def _soul(conn, pf, cid, *, name=None, dob=ADULT_DOB, roles=(), visible=(), hidden=(), physique=None, health=100, is_placeholder=False, council_of="", loc=None):
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    pf.create_full(conn, "Character", {"id": cid, "name": name or cid, "dob": dob, "gold": 0, "health": int(health), "is_dead": False,
        "is_placeholder": bool(is_placeholder), "is_noble": False, "council_of": council_of, "roles": list(roles), "visible_traits": list(visible),
        "hidden_traits": list(hidden), "physical_traits": [], "temp_traits": "[]", "physique": json.dumps(physique if physique is not None else {"height": 2})})
    if loc: conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})
def _fort(conn, pf, fid, name="Probe AI Fort"):
    conn.execute("MATCH (l:LocationNode {id: $id}) DETACH DELETE l", {"id": fid}); pf.create_full(conn, "LocationNode", {"id": fid, "name": name, "type": "Fortification"}); conn.__dict__.pop("_sov_loc_tree", None)
def _bites(conn, K, cid, since_min=0):
    return K._rows(conn, "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed) WHERE r.role = 'actor' AND d.kind = 'bite' AND d.minute >= $m RETURN d.id, d.victim_id, d.minute ORDER BY d.minute DESC, d.id DESC", {"c": cid, "m": int(since_min)})
def _has_t(conn, tte, cid, now_min, trait, source=None):
    return any(t.get("trait") == trait and (source is None or t.get("source") == source) for t in tte.get_active_temp_traits(conn, cid, int(now_min)))
def _strip_vamp(conn, K, cid):
    h, v, ph = [t for t in (_col(conn, K, cid, "hidden_traits") or []) if t != "Vampire"], [t for t in (_col(conn, K, cid, "visible_traits") or []) if t != "Lunatic"], dict(K._blob(_col(conn, K, cid, "physique")))
    for k in ("blood_mad_until", "was_lunatic", "sire_cid", "true_sire_cid", "turned_by", "turned_day"): ph.pop(k, None)
    conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = $h, c.visible_traits = $v, c.physique = $p, c.need_thirst = 100, c.need_thirst_at = 0", {"c": cid, "h": h, "v": v, "p": json.dumps(ph)})
def _setup_keep(conn, K, fort, pid, dg, dc, ca):
    import world_api
    blds = (world_api.world_settlement(fort).get("layout") or {}).get("buildings") or []
    if (idx := next((i for i, b in enumerate(blds) if b.get("name") == "Keep"), None)) is not None: world_api.world_settlement_lot(fort, idx)
    cells = [r for r, _n, role in ca._lockup_rooms(conn, fort) if role == "cell"]
    all_r = K._rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id, r.blob, coalesce(r.z_level, 0) ORDER BY r.z_level, r.id", {"f": fort})
    lit_rm = next((r for r, bl, z in all_r if z >= 0 and K._blob(bl).get("room_role") == "great_hall"), None) or (all_r[0][0] if all_r else fort)
    for need, ok in (("cell", bool(cells)), ("guest_chamber", bool(dg.free_guest_chamber(conn, fort, dg.load_state(conn))))):
        if ok: continue
        for rid, bl, _z in all_r:
            d = dict(K._blob(bl))
            if rid not in cells and d.get("room_role") not in ("great_hall", "guest_chamber", "chapel", "gaol", "cell"):
                d["room_role"] = need; conn.execute("MATCH (r:LocationNode {id: $r}) SET r.blob = $b", {"r": rid, "b": json.dumps(d)}); (cells.append(rid) if need == "cell" else None); break
    by_r, f_ids = dc._fort_staff(conn, fort); gaoler = dg._gaoler_of(conn, fort)
    for rk, lbl in (("gaoler", "Gaoler"), ("steward", "Steward"), ("guard", "Guard")):
        if (rk == "gaoler" and not gaoler) or (rk != "gaoler" and not by_r.get(rk)):
            taken = {pid, gaoler} | {x for vals in by_r.values() for x in vals}
            if cand := next((c for c in sorted(f_ids) if c not in taken and dg._alive(conn, c)), ""):
                conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": cand, "r": [lbl, "Household"]}); gaoler = cand if rk == "gaoler" else gaoler; by_r, f_ids = dc._fort_staff(conn, fort)
    return cells, lit_rm, (gaoler or dc._gaoler_or_guard(conn, fort, by_r, {pid}))

def main_():
    import main as m, player_api, tick_engine as te
    from db import (ages, crime_actions as ca, deeds, dungeon as dg, dungeon_cells as dc, handshake as hs,
                    idle_engine as ie, justice_engine as je, keys as K, name_knowledge as nk, needs, probe_fixtures as pf,
                    religion as rel, roster, span_engine as se, span_pursuits as sp, temp_traits_engine as tte,
                    vampire as vp, vampire_balance as vb, vampire_span as vs, war_engine as we, word, word_spread as ws)
    from db.household_generator import role_key_of
    conn = m.conn; te._conn = te._conn or conn
    dg.ensure_schema(conn); se.ensure_schema(conn); vs.ensure_schema(conn); je.configure(conn); tte.ensure_temp_traits_schema(conn)
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'solitary', g.journeys = '[]', g.pending_trip = ''")
    pid = se.player_id(conn); seat_tid, _ = player_api.primary_seat(conn, pid)
    fort = word.seat_of(conn, pid) or dg._player_seat_fort(conn, pid) or (we._county_fort(conn, seat_tid) if seat_tid else "")
    cells, lit_rm, gaoler = _setup_keep(conn, K, fort, pid, dg, dc, ca); today = dg.today_ord(conn)
    def _move_pid(loc):
        dg._set_loc(conn, pid, loc)
        if isinstance(getattr(m, "character_locations", None), dict): m.character_locations[pid] = loc
    def _set_day(d): st = vs._load_state(conn); st["last_day"] = int(d); st["pending_wakes"] = []; vs._save_state(conn, st)
    def _del(*cids):
        for c in cids: conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": c})
    _fday = lambda cid, st, pc: next(d for d in range(st, st + 120) if vs._h01(f"vspan_frenzy|{cid}|{d}") < pc and (vs._night_min(cid, d) % 1440) // 60 in (1, 2, 3, 4))
    for (pc,) in K._rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) RETURN c.id ORDER BY c.id"): dg.release(conn, pc, "reset", today, send_home=False)
    if se.is_open(conn): se.stop(conn, pid)
    _strip_vamp(conn, K, pid); _move_pid(lit_rm)
    hh = [x for x in roster.fort_roster(conn, fort, deep=True, with_casting=True) if x["id"] not in {pid, gaoler, word.steward_of(conn, fort)}
          and not x.get("is_placeholder") and not vp.is_vampire(x.get("hidden_traits")) and (vs._age_on(x.get("dob"), today) or 0) >= ages.ADULT_AGE]
    for i in range(max(0, 6 - len(hh))): _soul(conn, pf, f"vsp_hh_{i}", roles=["Household"], loc=lit_rm); hh.append({"id": f"vsp_hh_{i}"})
    for x in hh[:6]: conn.execute("MATCH (c:Character {id: $c}) SET c.health = 100, c.temp_traits = '[]', c.physique = CASE WHEN coalesce(c.physique, '') = '' THEN '{\"height\":2}' ELSE c.physique END", {"c": x["id"]})
    only_off = {k: False for k in se.DEFAULT_WAKES}

    # 1. Week-1 fresh thirst, 3x burn, live frenzy & Day-8 banking/no-oracle
    t1 = (today - 20) * 1440 + 23 * 60; _soul(conn, pf, "vsp_s1"); _soul(conn, pf, "vsp_f1")
    vp.make_vampire(conn, "vsp_s1", t1 - 10000, fresh=False); vp.make_vampire(conn, "vsp_f1", t1, fresh=True, true_sire_cid="vsp_s1")
    ca._expose_vampire(conn, "vsp_f1", "vsp_s1", t1, via="saw"); ph1 = dict(K._blob(_col(conn, K, "vsp_f1", "physique")))
    l0, l24 = needs.thirst_level(conn, "vsp_f1", t1), needs.thirst_level(conn, "vsp_f1", t1 + 1440)
    sl20, sl69, sl70 = vp.state_lines(ph1, 30, t1, thirst=20), vp.state_lines(ph1, 30, t1, thirst=69), vp.state_lines(ph1, 30, t1, thirst=70)
    needs.set_thirst(conn, "vsp_f1", 40, t1); needs.set_thirst(conn, "vsp_s1", 40, t1)
    sb = ie._thirst_stirs(conn, {"cid": "vsp_f1", "traits": {"Vampire", "Lunatic"}, "physique": ph1}, t1)
    ss = ie._thirst_stirs(conn, {"cid": "vsp_s1", "traits": {"Vampire"}, "physique": {"height": 2}}, t1)
    needs.set_thirst(conn, "vsp_f1", 80, t1); vp.daily_pass(conn, t1 + 7 * 1440 + 60)
    ph1e, v1e = K._blob(_col(conn, K, "vsp_f1", "physique")), list(_col(conn, K, "vsp_f1", "visible_traits") or [])
    l8, sk8 = needs.thirst_level(conn, "vsp_f1", t1 + 7 * 1440 + 60), dict(vp.secret_knowers(conn, "vsp_f1"))
    check("1. Week-1 fresh thirst=20, 3x burn, STATE_FRESH/FED, live frenzy & Day-8 banking/no-oracle",
          l0 == 20 and needs.thirst_band(l0) == "parched" and l24 == 10 and any("crowds out prudence" in s for s in sl20)
          and vp.STATE_FED not in sl20 and vp.STATE_FED not in sl69 and vp.STATE_FED in sl70 and sb and not ss
          and ie._feed_reckless(set(), 20, berserk=True) and not ie._feed_reckless({"Lunatic"}, 20) and ie._feed_reckless({"Lunatic"}, 5)
          and "blood_mad_until" not in ph1e and "Lunatic" not in v1e and l8 == 10 and "vsp_s1" not in sk8, f"l=({l0},{l24},{l8}) sk8={sk8}")
    _del("vsp_s1", "vsp_f1")

    # 2. Free fledgling blood-madness (#21), no-oracle hard wakes & Chronicle House routing
    fled2 = hh[0]["id"]; fled2_nm = str(_col(conn, K, fled2, "name") or ""); d2 = _fday(fled2, today + 2, 0.55)
    _soul(conn, pf, "vsp_kid2", dob=datetime.date.fromordinal(d2 - 8 * 365), roles=["Household"], loc=lit_rm)
    _soul(conn, pf, "vsp_ph2", roles=["Household"], is_placeholder=True, loc=lit_rm)
    filt2 = {x["id"] for x in vs._filter_prey(conn, [{"id": pid, "dob": ADULT_DOB}, {"id": "vsp_kid2", "dob": datetime.date.fromordinal(d2 - 8 * 365)},
             {"id": "vsp_ph2", "dob": ADULT_DOB, "is_placeholder": True}, {"id": hh[1]["id"], "dob": ADULT_DOB}], exclude={fled2, pid}, away=set(), celled=set(), d=d2, t_min=d2 * 1440)}
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t", {"d": datetime.date.fromordinal(d2 - 1), "t": 20 * 60})
    _set_day(d2 - 1); vp.make_vampire(conn, fled2, (d2 - 1) * 1440 + 18 * 60, fresh=True); se.begin(conn, pid, 7, wakes=only_off); res2 = se.step(conn, pid)
    wk2, b2 = res2.get("wake") or {}, _bites(conn, K, fled2, (d2 - 1) * 1440); vic2 = b2[0][1] if b2 else ""
    op2 = se.load(conn).get("open_span") or res2.get("span") or {}; secs2 = sp.build_chronicle_sections(op2)
    fnews, wtxt = [n for n in (op2.get("news") or []) if n.get("kind") == "vampire_frenzy"], (wk2.get("text") or "")
    check("2. Free fledgling blood-madness, adult mortal target, no-oracle hard wake & Chronicle House",
          filt2 == {hh[1]["id"]} and bool(b2) and vic2 not in ("", pid, "vsp_kid2", "vsp_ph2") and (vs._age_on(_col(conn, K, vic2, "dob"), d2) or 0) >= ages.ADULT_AGE
          and not bool(_col(conn, K, vic2, "is_placeholder")) and (_has_t(conn, tte, vic2, d2 * 1440 + 60, "Wounded", "bite") or int(_col(conn, K, vic2, "health") or 100) < 100) and wk2.get("kind") == "fledgling_frenzy"
          and wk2.get("may_carry_on") is False and wk2.get("ref") == vic2 and fled2_nm not in wtxt and "vampire" not in wtxt.lower() and "fledgling" not in wtxt.lower()
          and bool(fnews) and any(fnews[0]["text"][:60] in h for h in secs2["house"]) and not any(fnews[0]["text"][:60] in r for r in secs2["realm"]), f"wk={wk2} vic={vic2} n={len(fnews)}")
    if se.is_open(conn): se.stop(conn, pid)
    _strip_vamp(conn, K, fled2); _del("vsp_kid2", "vsp_ph2")

    # 9a (run right after Suite 2 so se.step stays within a few days of world clock, avoiding long catch-up)
    fled9 = hh[0]["id"]; conn.execute("MATCH (c:Character {id: $c}) SET c.health = 100, c.temp_traits = '[]'", {"c": hh[1]["id"]})
    d9a = next(d for d in range(d2 + 2, d2 + 120) if vs._h01(f"vspan_frenzy|{fled9}|{d}") < 0.55 and (t := vs._night_min(fled9, d, hi_min=d * 1440 + 60)) is not None and (t % 1440) // 60 in (22, 23, 0))
    land9 = d9a * 1440 + 60; conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 60", {"d": datetime.date.fromordinal(d9a - 1)})
    _set_day(d9a - 1); vp.make_vampire(conn, fled9, (d9a - 1) * 1440 + 30, fresh=True); se.begin(conn, pid, 7, wakes=only_off); res9 = se.step(conn, pid)
    b9a, n9a = _bites(conn, K, fled9, (d9a - 1) * 1440), [n for n in (res9.get("news_today") or []) if n.get("kind") == "vampire_frenzy"]
    ev9 = K._one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.abs_minute, e.detail ORDER BY e.id LIMIT 1", {"id": n9a[0].get("ev_id") or ""}) if n9a else None
    c9a = (bool(b9a) and b9a[0][2] <= land9 and int(_col(conn, K, fled9, "need_thirst_at") or 0) <= land9
           and bool(n9a) and bool(ev9) and int(ev9[0] or 0) <= land9 and int(K._blob(ev9[1]).get("news_at") or 0) <= land9)
    if se.is_open(conn): se.stop(conn, pid)
    _strip_vamp(conn, K, fled9)

    # 3. Solitary cell confinement, clamour cooldown, Carry-On latch, abroad/capture & early-return drain
    fled3 = hh[2]["id"]; d_cl = next(d for d in range(d9a + 5, d9a + 200) if vs._h01(f"vspan_cl|{fled3}|{d}") < 0.20 and vs._h01(f"vspan_cl|{fled3}|{d + 1}") < 0.20)
    _set_day(d_cl - 1); conn.execute("MATCH (c:Character {id: $c}) SET c.health = 100", {"c": fled3})
    vp.make_vampire(conn, fled3, (d_cl - 1) * 1440 + 18 * 60, fresh=True); dg.capture(conn, fled3, seat_tid, d_cl - 1, "tyranny"); _set_edge(conn, K, gaoler, fled3, "FEAR_OF", 0)
    s3_1 = vs.daily_pass(conn, d_cl, is_span=True, allow_wakes=True); f3_1 = dg._score(conn, gaoler, fled3, "FEAR_OF")
    s3_2 = vs.daily_pass(conn, d_cl + 1, is_span=True, allow_wakes=True); f3_2 = dg._score(conn, gaoler, fled3, "FEAR_OF")
    fr3 = s3_1["frenzy"] + s3_2["frenzy"] + sum(vs.daily_pass(conn, d, is_span=True, allow_wakes=True)["frenzy"] for d in range(d_cl + 2, d_cl + 7)); wm3 = vs.drain_pending_wakes(conn, d_cl + 6)
    ph3 = dict(K._blob(_col(conn, K, fled3, "physique"))); ph3.update({"true_sire_cid": pid, "blood_mad_until": (d_cl + 13) * 1440})
    conn.execute("MATCH (c:Character {id: $c}) SET c.physique = $p, c.health = 100", {"c": fled3, "p": json.dumps(ph3)}); osp3 = {"wakes": only_off, "seen_fledgling_starve": {}}
    def _s3(day, th, op=osp3, **kw):
        needs.set_thirst(conn, fled3, th, (day - 1) * 1440 + 18 * 60); vs.daily_pass(conn, day, is_span=True, allow_wakes=True)
        return se._check_wakes_after_day(conn, pid, op, day, **kw)
    wf1, wf2, wf3 = _s3(d_cl + 7, 10), _s3(d_cl + 8, 8), _s3(d_cl + 9, 0)
    conn.execute("MATCH (c:Character {id: $p}), (t:TitleNode {id: $t}) CREATE (c)-[:PRISONER_OF {war_id: '', since_day: $d, ransom: 0}]->(t)", {"p": pid, "t": seat_tid, "d": d_cl + 10})
    try: w_cap = _s3(d_cl + 10, 0, {"wakes": only_off, "seen_fledgling_starve": {}})
    finally: conn.execute("MATCH (c:Character {id: $p})-[r:PRISONER_OF]->(:TitleNode) DELETE r", {"p": pid})
    r_cap = vs.drain_pending_wakes(conn, d_cl + 10)
    oth = (K._one(conn, "MATCH (l:LocationNode) WHERE l.type = 'Fortification' AND l.id <> $f RETURN l.id ORDER BY l.id LIMIT 1", {"f": fort}) or [None])[0]
    if not oth: _fort(conn, pf, "vsp_abr_f"); oth = "vsp_abr_f"
    needs.set_thirst(conn, fled3, 0, (d_cl + 10) * 1440 + 18 * 60); vs.daily_pass(conn, d_cl + 11, is_span=True, allow_wakes=True)
    _move_pid(oth); w_abr = se._check_wakes_after_day(conn, pid, {"wakes": only_off, "seen_fledgling_starve": {}}, d_cl + 11); _move_pid(lit_rm); r_abr = vs.drain_pending_wakes(conn, d_cl + 11)
    w_dead = _s3(d_cl + 12, 0, {"wakes": only_off}, lord_gone=True); r_dead = vs.drain_pending_wakes(conn, d_cl + 12)
    check("3. Solitary cell 0 bites, clamour 2d cd +2 FEAR, sire-only soft wake, Carry-On & abroad/capture/early drain",
          fr3 == 0 and not _bites(conn, K, fled3, (d_cl - 1) * 1440) and not wm3 and s3_1["clamour"] == 1 and s3_2["clamour"] == 0 and f3_1 == 2 and f3_2 == 2
          and (wf1 or {}).get("kind") == "fledgling_frenzy" and wf1.get("may_carry_on") is True and wf2 is None and (wf3 or {}).get("kind") == "fledgling_frenzy"
          and f"{fled3}:empty" in osp3["seen_fledgling_starve"] and w_cap is None and not r_cap and w_abr is None and not r_abr and (w_dead or {}).get("kind") == "lord_dead" and not r_dead,
          f"cl=({s3_1['clamour']},{s3_2['clamour']}) f=({f3_1},{f3_2}) wf=({bool(wf1)},{wf2},{bool(wf3)}) cap={w_cap} abr={w_abr} dead={w_dead}")
    dg.release(conn, fled3, "reset", d_cl + 12, send_home=False); _strip_vamp(conn, K, fled3)

    # 4. Shared cellmates, OI-4859 vampire _pick_cry exemption & house arrest prey roles
    fled4, mate4, maid4 = hh[3]["id"], hh[4]["id"], hh[5]["id"]; d4a = _fday(fled4, d_cl + 17, 0.55)
    _set_day(d4a - 1); vp.make_vampire(conn, fled4, (d4a - 1) * 1440 + 18 * 60, fresh=True)
    dg.capture(conn, fled4, seat_tid, d4a - 1, "war_hostage"); dg.capture(conn, mate4, seat_tid, d4a - 1, "crime")
    st4 = dg.load_state(conn); st4["p"][fled4]["room"] = st4["p"][mate4]["room"] = cells[0]; dg.save_state(conn, st4)
    s4a = vs.daily_pass(conn, d4a, is_span=True, allow_wakes=True); b4a = _bites(conn, K, fled4, (d4a - 1) * 1440)
    td4 = deeds.record(conn, "bite", pid, victim_id=fled4, fort_id=fort, minute=d4a * 1440, deed_id="deed_vsp_own_turn"); deeds.learn(conn, fled4, td4, "saw", d4a * 1440, queue=False)
    kn4 = deeds.known_by(conn, fled4, limit=None); cry_v, cry_m = dc._pick_cry(conn, fled4, kn4, set(), True, pid, {pid}), dc._pick_cry(conn, fled4, kn4, set(), True, pid, {pid}, is_vamp=False)
    dg.release(conn, mate4, "reset", d4a, send_home=False); ok_ha, _ = dg.set_place(conn, fled4, "house")
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Chambermaid', 'Household'], c.health = 100, c.temp_traits = '[]'", {"c": maid4})
    d4b = _fday(fled4, d4a + 2, 0.35); _set_day(d4b - 1); ph4 = dict(K._blob(_col(conn, K, fled4, "physique"))); ph4["blood_mad_until"] = (d4b + 5) * 1440
    conn.execute("MATCH (c:Character {id: $c}) SET c.physique = $p", {"c": fled4, "p": json.dumps(ph4)}); needs.set_thirst(conn, fled4, 20, (d4b - 1) * 1440 + 18 * 60)
    vs.daily_pass(conn, d4b, is_span=True, allow_wakes=True); b4b = _bites(conn, K, fled4, (d4b - 1) * 1440)
    ha_rk = role_key_of(list(_col(conn, K, b4b[0][1], "roles") or ())) if b4b else ""
    check("4. Shared cellmate frenzy, vampire _pick_cry exemption & house arrest HOUSE_ARREST_PREY_ROLES",
          s4a["frenzy"] >= 1 and bool(b4a) and b4a[0][1] == mate4 and cry_v[:2] == (None, False) and (cry_m[0] is not None or cry_m[1])
          and ok_ha and bool(b4b) and ha_rk in vs.HOUSE_ARREST_PREY_ROLES, f"cm={b4a[:1]} cry=({cry_v[:2]},{cry_m[:2]}) ha=({ok_ha},{ha_rk})")
    dg.release(conn, fled4, "reset", d4b, send_home=False); _strip_vamp(conn, K, fled4)

    # 5. Settled NPC Span hunting (#28), heat caution, unmaterialized AI forts & legacy helper gone
    vamp5 = hh[0]["id"]; d5 = d4b + 5; _set_day(d5); vp.make_vampire(conn, vamp5, (d5 - 20) * 1440, fresh=False); needs.set_thirst(conn, vamp5, 20, d5 * 1440)
    s5 = vs.daily_pass(conn, d5 + 5, is_span=True, allow_wakes=False); th5 = needs.thirst_level(conn, vamp5, (d5 + 5) * 1440)
    d5h = d5 + 6; t5h = vs._night_min(vamp5, d5h, sleeper=True); hr5 = (t5h % 1440) // 60
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Sadistic']", {"c": vamp5})
    conn.execute("MATCH (c:Character {id: $c}) SET c.health = 100, c.temp_traits = '[]'", {"c": hh[1]["id"]}); needs.set_thirst(conn, vamp5, 20, (d5h - 1) * 1440 + 18 * 60)
    kc5 = je.mint_case(conn, f"vsp_heat_{d5h}", "bite", vamp5, fort_id=fort, county_id=je.county_of(conn, fort) or "", minted_minute=t5h - 60, state="accused")
    heat5 = vb.heat_active(conn, vamp5, fort, t5h); _fort(conn, pf, "vsp_ai_u"); _fort(conn, pf, "vsp_ai_e")
    _soul(conn, pf, "vsp_ai_v1", loc="vsp_ai_u"); _soul(conn, pf, "vsp_ai_m1", loc="vsp_ai_u"); _soul(conn, pf, "vsp_ai_v2", loc="vsp_ai_e")
    for vc in ("vsp_ai_v1", "vsp_ai_v2"): vp.make_vampire(conn, vc, (d5 - 20) * 1440, fresh=False); needs.set_thirst(conn, vc, 20, (d5h - 1) * 1440 + 18 * 60)
    vs.daily_pass(conn, d5h, is_span=True, allow_wakes=False); b5h = _bites(conn, K, vamp5, (d5h - 1) * 1440)
    v5_ok = bool(b5h and not _col(conn, K, b5h[0][1], "is_dead"))
    check("5. Settled Span hunt >50, heat non-lethal sleeper 22-04h, unmaterialized/empty AI forts & no legacy refill",
          not hasattr(se, "_span_npc_vampire_feed") and s5["hunts"] >= 1 and (th5 or 0) > 50 and heat5 == "open_case" and (hr5 >= 22 or hr5 < 5) and v5_ok
          and (needs.thirst_level(conn, "vsp_ai_v1", d5h * 1440) or 0) > 50 and _has_t(conn, tte, "vsp_ai_m1", d5h * 1440, "Wounded", "bite")
          and (needs.thirst_level(conn, "vsp_ai_v2", d5h * 1440) or 0) > 50, f"th5={th5} heat={heat5} hr={hr5} v5={v5_ok}")
    conn.execute("MATCH (k:CaseNode {id: $k}) DETACH DELETE k", {"k": kc5}); _strip_vamp(conn, K, vamp5); _del("vsp_ai_v1", "vsp_ai_m1", "vsp_ai_v2")

    # 6. Lossy blood-sharing (-35/+30), floor<55 pre-seer refusal, separate _identifies, strict blood_rite vs tolerant
    t6 = d5h * 1440 + 12 * 60; _soul(conn, pf, "vsp_s6", name="SireSix"); _soul(conn, pf, "vsp_f6", name="FledSix"); _soul(conn, pf, "vsp_e6", name="EyeSix")
    vp.make_vampire(conn, "vsp_s6", t6 - 20000, fresh=False); ca.bite(conn, "vsp_s6", "vsp_f6", "turn", lit_rm, t6, [], locations={"vsp_s6": lit_rm, "vsp_f6": lit_rm}, victim_asleep=True)
    ph6 = K._blob(_col(conn, K, "vsp_f6", "physique"))
    par_ok = ph6.get("true_sire_cid") == "vsp_s6" and not ph6.get("sire_cid") and hs.knows_vampire(conn, "vsp_s6", "vsp_f6") and hs.feeding_open(conn, "offer_neck", "vsp_s6", "vsp_f6")
    conn.execute("MATCH (c:Character {id: 'vsp_s6'}) SET c.temp_traits = '[]'"); needs.set_thirst(conn, "vsp_s6", 80, t6 + 10); needs.set_thirst(conn, "vsp_f6", 20, t6 + 10)
    r6 = ca.bite(conn, "vsp_f6", "vsp_s6", "drain", lit_rm, t6 + 10, [], willing=True, locations={"vsp_f6": lit_rm, "vsp_s6": lit_rm})
    s6a, f6a = needs.thirst_level(conn, "vsp_s6", t6 + 10), needs.thirst_level(conn, "vsp_f6", t6 + 10)
    nm6 = not _has_t(conn, tte, "vsp_s6", t6 + 11, "Wounded") and not _has_t(conn, tte, "vsp_s6", t6 + 11, "Drained")
    needs.set_thirst(conn, "vsp_s6", 50, t6 + 20); sn, orig_rs = [0], ca._room_seers
    ca._room_seers = lambda *a, **kw: (sn.__setitem__(0, sn[0] + 1), orig_rs(*a, **kw))[1]
    try: slow = hs.settle(conn, "offer_neck", {"id": "vsp_s6", "name": "SireSix", "hidden_traits": ["Vampire"]}, {"id": "vsp_f6", "name": "FledSix", "hidden_traits": ["Vampire"]}, True, t6 + 20, locations={"vsp_s6": lit_rm, "vsp_f6": lit_rm, "vsp_e6": lit_rm}, player_id=pid, tag="probe")
    finally: ca._room_seers = orig_rs
    nk.ensure_knows_name(conn, "vsp_e6", "vsp_f6", "probe", 0); conn.execute("MATCH (a:Character {id: 'vsp_e6'}), (b:Character {id: 'vsp_f6'}) CREATE (a)-[:HAS_MET]->(b)")
    m_e6 = ca._member(conn, "vsp_e6"); ts6 = next(m for m in range(t6 + 30, t6 + 630) if ca._bite_seers(conn, "vsp_f6", [m_e6], lit_rm, m, "bite") and ca._identifies(conn, "vsp_e6", "vsp_f6", room_id=lit_rm, now_min=m, brief_glance=True))
    cty = je.county_of(conn, fort) or ""
    cty_t = (K._rows(conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode {id: $c}) OPTIONAL MATCH (t)-[:STATE_RELIGION]->(r:ReligionNode) RETURN t.id, r.id ORDER BY t.id", {"c": cty})
             or K._rows(conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(:LocationNode)-[:CONTAINS*1..3]->(l:LocationNode {id: $c}) OPTIONAL MATCH (t)-[:STATE_RELIGION]->(r:ReligionNode) RETURN t.id, r.id ORDER BY t.id", {"c": cty}))
    for rq, rn in (("rel_catholic", "Catholicism"), ("rel_norse", "Norse")):
        if not K._one(conn, "MATCH (r:ReligionNode {id: $id}) RETURN r.id ORDER BY r.id LIMIT 1", {"id": rq}): pf.create_full(conn, "ReligionNode", {"id": rq, "name": rn, "fervor": 50})
    def _set_rel(target):
        for tid, _ in cty_t:
            r_use = target.get(tid) if isinstance(target, dict) else target
            conn.execute("MATCH (t:TitleNode {id: $t})-[r:STATE_RELIGION]->(:ReligionNode) DELETE r", {"t": tid})
            if r_use: conn.execute("MATCH (t:TitleNode {id: $t}), (r:ReligionNode {id: $r}) CREATE (t)-[:STATE_RELIGION]->(r)", {"t": tid, "r": r_use})
    try:
        _set_rel("rel_catholic"); needs.set_thirst(conn, "vsp_s6", 90, ts6); loc6 = {"vsp_f6": lit_rm, "vsp_s6": lit_rm, "vsp_e6": lit_rm}
        rw1 = ca.bite(conn, "vsp_f6", "vsp_s6", "drain", lit_rm, ts6, [], willing=True, locations=loc6)
        ds = deeds.get(conn, _bites(conn, K, "vsp_f6", ts6)[0][0]) or {}; ks = je.case_of(conn, deeds.press(conn, "vsp_e6", ds.get("id") or "", minute=ts6 + 1) or "")
        sep6 = hs.knows_vampire(conn, "vsp_e6", "vsp_f6") and not hs.knows_vampire(conn, "vsp_e6", "vsp_s6")
        _set_rel("rel_norse"); needs.set_thirst(conn, "vsp_s6", 90, ts6 + 5); ca.bite(conn, "vsp_f6", "vsp_s6", "drain", lit_rm, ts6 + 5, [], willing=True, locations=loc6)
        dt = deeds.get(conn, _bites(conn, K, "vsp_f6", ts6 + 5)[0][0]) or {}
        tol6 = (rel.county_faith(conn, cty) == "rel_norse" and deeds.effective_crime_key(dt) == "" and deeds.effective_crime_key(dt, fallback_kind=True) == ""
                and deeds.press(conn, "vsp_e6", dt.get("id") or "", minute=ts6 + 6) is None and not je.open_inquiry(conn, dt.get("id") or "", opened_by="vsp_e6", minute=ts6 + 6)["ok"] and not dg._lawful_arrest_cause(conn, pid, "vsp_f6", dt.get("id") or "")[0])
    finally: _set_rel(dict(cty_t))
    check("6. Lossy -35/+30 share, floor<55 pre-seer refusal, separate _identifies, blood_rite church & tolerant block",
          par_ok and r6.get("ok") and s6a == 45 and f6a == 50 and nm6 and sn[0] == 0 and not slow.get("done") and "too little blood to spare" in (slow.get("line") or "")
          and rw1.get("case_id") is None and sep6 and ds.get("crime_key") == "blood_rite" and ds.get("forum") == "church"
          and (ks or {}).get("court") == "church" and (ks or {}).get("crime") == "blood_rite" and tol6, f"sh=({s6a},{f6a}) sn={sn[0]} sep={sep6} tol={tol6}")
    if ks and ks.get("id"): conn.execute("MATCH (k:CaseNode {id: $k}) DETACH DELETE k", {"k": ks["id"]})
    _del("vsp_s6", "vsp_f6", "vsp_e6")

    # 7. Reversible arrest tyranny & anti-exploit gate + word_spread exclusion
    d7 = d5h + 5; t7 = d7 * 1440 + 600
    _soul(conn, pf, "vsp_v7", loc=lit_rm); _soul(conn, pf, "vsp_k7", loc=lit_rm); _soul(conn, pf, "vsp_c7", council_of=pid, loc=lit_rm); _soul(conn, pf, "vsp_h7", loc=lit_rm)
    conn.execute("MATCH (a:Character {id: 'vsp_k7'}), (b:Character {id: 'vsp_v7'}) CREATE (a)-[:MARRIED_TO]->(b), (b)-[:MARRIED_TO]->(a)")
    conn.execute("MATCH (a:Character {id: 'vsp_c7'}), (b:Character {id: 'vsp_h7'}) CREATE (a)-[:HAS_MET]->(b), (b)-[:HAS_MET]->(a)")
    def _zero7():
        for x in ("vsp_k7", "vsp_c7", "vsp_v7"):
            for r in ("OPINION_OF", "TRUST_OF", "FEAR_OF"): _set_edge(conn, K, x, pid, r, 0)
    nl7 = True
    for i, how in enumerate(("ransomed", "banished", "escaped")):
        _zero7(); ar = dg.arrest(conn, pid, "vsp_v7", day=d7 + i, minute=t7 + i * 10, locations={pid: lit_rm, "vsp_v7": lit_rm})
        ud = (dg.rec_of(conn, "vsp_v7", adopt=False).get("tyranny") or {}).get("unjust_deed") or ""
        dg.release(conn, "vsp_v7", how, day=d7 + i, send_home=False); sb7 = dg.load_state(conn); sb7["banished"].pop("vsp_v7", None); dg.save_state(conn, sb7)
        nl7 &= bool(ar.get("ok")) and not ar.get("lawful") and bool(ud) and not (deeds.get(conn, ud) or {}).get("absolved") and dg._score(conn, "vsp_c7", pid, "OPINION_OF") == dg.ARREST_TYRANNY_COURT_OPINION and dg._score(conn, "vsp_k7", pid, "OPINION_OF") == dg.ARREST_TYRANNY_KIN_OPINION
    _zero7(); dg.arrest(conn, pid, "vsp_v7", day=d7 + 4, minute=t7 + 100, locations={pid: lit_rm, "vsp_v7": lit_rm})
    ud7 = (dg.rec_of(conn, "vsp_v7", adopt=False).get("tyranny") or {}).get("unjust_deed") or ""
    deeds.learn(conn, "vsp_c7", ud7, "saw", t7 + 100, queue=False); op_pre = ws.tell_odds(conn, "vsp_c7", "vsp_h7", ud7, t7 + 120)
    dg.release(conn, "vsp_v7", "freed", day=d7 + 4, send_home=False); op_post = ws.tell_odds(conn, "vsp_c7", "vsp_h7", ud7, t7 + 120)
    qb7 = {r[1] for r in K._rows(conn, ws._DEED_Q_BASE, {"lo": t7, "hi": t7 + 200})}
    m7 = K._one(conn, "MATCH (c:Character {id: 'vsp_v7'})-[:HAS_MEMORY]->(m:MemoryNode {id: $m}) RETURN m.id ORDER BY m.id LIMIT 1", {"m": f"mem_arrest_vsp_v7_{d7 + 4}"})
    check("7. Reversible arrest tyranny: non-freed keeps tyranny, freed reverts/absolves & skips word_spread, victim remembers",
          nl7 and op_pre > 0.0 and op_post == 0.0 and ud7 not in qb7 and bool((deeds.get(conn, ud7) or {}).get("absolved"))
          and dg._score(conn, "vsp_c7", pid, "OPINION_OF") == 0 and dg._score(conn, "vsp_c7", pid, "FEAR_OF") == 0 and dg._score(conn, "vsp_k7", pid, "OPINION_OF") == 0
          and dg._score(conn, "vsp_k7", pid, "TRUST_OF") == 0 and dg._score(conn, "vsp_v7", pid, "OPINION_OF") == dg.ARREST_TYRANNY_OPINION and bool(m7), f"nl={nl7} odds=({op_pre:.2f}->{op_post:.2f})")
    _del("vsp_v7", "vsp_k7", "vsp_c7", "vsp_h7")

    # 8. Post-Day-7 celled starvation, fresh thirst re-read, live midnight skip_fort/causality & replay idempotency
    d8 = d7 + 10; _set_day(d8 - 1); _fort(conn, pf, "vsp_ai_8")
    _soul(conn, pf, "vsp_v8c", health=80, loc=lit_rm); _soul(conn, pf, "vsp_v8f", health=80, loc="vsp_ai_e")
    _soul(conn, pf, "vsp_v8h", health=80, loc=lit_rm); _soul(conn, pf, "vsp_v8a", health=80, loc="vsp_ai_8"); _soul(conn, pf, "vsp_m8a", health=100, loc="vsp_ai_8")
    for c in ("vsp_v8c", "vsp_v8f", "vsp_v8h", "vsp_v8a"): vp.make_vampire(conn, c, (d8 - 30) * 1440, fresh=False)
    dg.capture(conn, "vsp_v8c", seat_tid, d8 - 1, "tyranny"); needs.set_thirst(conn, "vsp_v8c", 0, (d8 - 1) * 1440); needs.set_thirst(conn, "vsp_v8f", 0, (d8 - 1) * 1440)
    needs.set_thirst(conn, "vsp_v8h", 90, (d8 - 1) * 1440); needs.set_thirst(conn, "vsp_v8a", 90, (d8 - 1) * 1440); s8a = vs.daily_pass(conn, d8, is_span=True, allow_wakes=True)
    hpc1, hpf1, wk8 = _col(conn, K, "vsp_v8c", "health"), _col(conn, K, "vsp_v8f", "health"), [w for w in vs.drain_pending_wakes(conn, d8) if w.get("cid") == "vsp_v8c"]
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 0", {"d": datetime.date.fromordinal(d8 + 1)})
    needs.set_thirst(conn, "vsp_v8h", 15, d8 * 1440); needs.set_thirst(conn, "vsp_v8a", 15, d8 * 1440); vs.daily_pass(conn, d8 + 1, is_span=False, allow_wakes=False, skip_fort=fort)
    thh, tha, hpc2 = needs.thirst_level(conn, "vsp_v8h", (d8 + 1) * 1440), needs.thirst_level(conn, "vsp_v8a", (d8 + 1) * 1440), _col(conn, K, "vsp_v8c", "health")
    mid_cut = (d8 + 1) * 1440; b8a = _bites(conn, K, "vsp_v8a", d8 * 1440)
    mid_ok = bool(b8a) and b8a[0][2] <= mid_cut and int(_col(conn, K, "vsp_v8a", "need_thirst_at") or 0) <= mid_cut and not K._rows(conn, "MATCH (d:Deed) WHERE d.kind = 'bite' AND d.minute > $hi RETURN d.id ORDER BY d.id LIMIT 1", {"hi": mid_cut})
    s8r = vs.daily_pass(conn, d8 + 1, is_span=True, allow_wakes=True)
    check("8. Celled starvation -3 HP/d, fresh thirst re-read, live midnight skip_fort/causality & replay idempotency",
          s8a["starve"] >= 1 and hpc1 == 80 - needs.THIRST_STARVE_HEALTH and hpf1 >= 80 and not wk8 and (thh or 0) <= 20 and (tha or 0) > 50 and hpc2 == hpc1 and mid_ok
          and not vs.drain_pending_wakes(conn, d8 + 1) and s8r == {"days": 0, "frenzy": 0, "hunts": 0, "shares": 0, "clamour": 0, "starve": 0, "wakes": 0}, f"hp=({hpc1},{hpf1},{hpc2}) th=({thh},{tha}) mid={mid_ok}")
    dg.release(conn, "vsp_v8c", "reset", d8 + 1, send_home=False); _del("vsp_v8c", "vsp_v8f", "vsp_v8h", "vsp_v8a", "vsp_m8a")

    # 9. Blocker #1 clock-causality regressions: night-started Span (01:00, c9a above), evening turn (23:30) & Step A->B sire order
    fled9b = hh[2]["id"]; d9b = next(d for d in range(d8 + 5, d8 + 120) if vs._h01(f"vspan_frenzy|{fled9b}|{d}") < 0.55)
    turn9b = (d9b - 1) * 1440 + 23 * 60 + 30; conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 480", {"d": datetime.date.fromordinal(d9b)})
    conn.execute("MATCH (c:Character {id: $c}) SET c.health = 100, c.temp_traits = '[]'", {"c": hh[1]["id"]}); _set_day(d9b - 1); vp.make_vampire(conn, fled9b, turn9b, fresh=True)
    vs.daily_pass(conn, d9b, is_span=True, allow_wakes=False); b9b = _bites(conn, K, fled9b, (d9b - 1) * 1440)
    c9b = bool(b9b) and all(r[2] >= turn9b for r in b9b) and int(_col(conn, K, fled9b, "need_thirst_at") or 0) >= turn9b
    _strip_vamp(conn, K, fled9b)
    _soul(conn, pf, "vsp_s9", loc=lit_rm); _soul(conn, pf, "vsp_f9", loc=lit_rm); conn.execute("MATCH (c:Character {id: $c}) SET c.health = 100, c.temp_traits = '[]'", {"c": hh[1]["id"]})
    d9c = next(d for d in range(d9b + 5, d9b + 200) if (vs._night_min("vsp_f9", d) % 1440) // 60 in (0, 1, 2) and (vs._night_min("vsp_s9", d, sleeper=True) % 1440) // 60 in (22, 23))
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 480", {"d": datetime.date.fromordinal(d9c)}); _set_day(d9c - 1)
    vp.make_vampire(conn, "vsp_s9", (d9c - 30) * 1440, fresh=False); needs.set_thirst(conn, "vsp_s9", 61, (d9c - 1) * 1440 + 18 * 60)
    vp.make_vampire(conn, "vsp_f9", (d9c - 1) * 1440 + 18 * 60, fresh=True, true_sire_cid="vsp_s9"); dg.capture(conn, "vsp_f9", seat_tid, d9c - 1, "tyranny")
    s9c = vs.daily_pass(conn, d9c, is_span=True, allow_wakes=False); b_sh, b_hu = _bites(conn, K, "vsp_f9", (d9c - 1) * 1440), _bites(conn, K, "vsp_s9", (d9c - 1) * 1440)
    c9c = s9c["shares"] >= 1 and s9c["hunts"] >= 1 and bool(b_sh) and bool(b_hu) and b_hu[0][2] >= b_sh[0][2] and int(_col(conn, K, "vsp_s9", "need_thirst_at") or 0) >= b_sh[0][2]
    check("9. Blocker #1 clock causality: night-start Span 01:00, evening turn 23:30 & Step A->B sire timestamp order",
          c9a and c9b and c9c, f"c9a={c9a}(n={len(n9a)},b={b9a[:1]}) c9b={c9b}(b={b9b[:1]}) c9c={c9c}(sh={b_sh[:1]},hu={b_hu[:1]})")
    dg.release(conn, "vsp_f9", "reset", d9c, send_home=False); _del("vsp_s9", "vsp_f9")
if __name__ == "__main__":
    try: main_()
    finally:
        try: import main as _m; _m.conn.close(); _m.db.close()
        except Exception: pass
    print(f"\nSUMMARY: {len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED: print("FAILED:", ", ".join(FAILED))
    sys.exit(0 if not FAILED else 1)
