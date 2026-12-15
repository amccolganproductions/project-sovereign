"""siege_life_probe.py — Epic S1a end-to-end siege life, starvation, flight & white-flag parley suite (0 skips)."""
import datetime, json, os, random, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py."); sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import probe_fixtures as pf, world_paths  # noqa: E402
from db.war_probe import _craft_war, _one, _rows, _set_today, _teleport_player, _today  # noqa: E402

PASS = FAIL = 0

def check(label, ok, detail=""):
    global PASS, FAIL
    if ok: PASS += 1; print(f"  ok    {label}")
    else: FAIL += 1; print(f"  FAIL  {label}  {detail}")

def _col(conn, cid, expr): return _one(conn, f"MATCH (c:Character {{id: $c}}) RETURN {expr}", {"c": cid})[0]

def _soul(conn, cid, name, today, loc, *, age=28, hp=100, stress=10, roles=None, vis=None, hid=None, home="", skills=None):
    _rows(conn, "MATCH (c:Character {id: $c}) DETACH DELETE c", {"c": cid})
    props = {"id": cid, "name": name, "gender": "Male", "dob": datetime.date.fromordinal(max(1, int(today) - int(age) * 365)),
             "is_noble": True, "is_placeholder": False, "roles": list(roles or ["Resident"]), "home_id": str(home or loc or ""),
             "health": int(hp), "stress": int(stress), "gold": 500, "visible_traits": list(vis or []), "hidden_traits": list(hid or []),
             "physical_traits": [], "values": [], "sexuality": "Heterosexual", "soul": "", "outfit": "", "physique": ""}
    props.update({k: int(v) for k, v in (skills or {}).items()}); pf.create_full(conn, "Character", props)
    if loc: conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})
    return cid

def _wipe_wars(conn, we, wl, d0):
    for q in ("MATCH (w:WarNode) DELETE w", "MATCH (h:HostNode) DELETE h", "MATCH (:TitleNode)-[r:OCCUPIED_BY]->(:TitleNode) DELETE r",
              "MATCH (:TitleNode)-[r:TRUCE_WITH]->(:TitleNode) DELETE r", "MATCH (:Character)-[r:PRISONER_OF]->(:TitleNode) DELETE r"):
        _rows(conn, q)
    st = we._load_state(conn)
    for k in ("leaguer", "siege_stress_day", "siege_flight_day", "siege_wants_out", "sally_tried", "ward"): st.pop(k, None)
    st["cursor"] = d0; we._save_state(conn, st); we._EVAL_CACHE.clear(); wl.clear_besieged_cache()
    from db import diplomacy as dp, dungeon
    dp.save_state(conn, {"instruments": {}, "recent": {}, "pending": [], "cursor": 0})
    dungeon.save_state(conn, {"p": {}, "banished": {}, "esc": {}})

def _make_siege(conn, we, wl, atk_t, def_t, goal_t, fort, d0, extra=None, banners=500):
    w = _craft_war(conn, we, "cb_claim", atk_t, def_t, goal_t, "", d0)
    we._complete_muster(conn, we.WarContext(conn, d0), w, "attacker", d0)
    ha = we._hosts_of(conn, w["id"])["attacker"]
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.state = 'besieging', h.loc_id = $l, h.target_loc = $l, h.banners = $b", {"id": ha["id"], "l": fort, "b": int(banners)})
    det = we._det(w["detail"])
    sg = {"invest_day": d0, "garrison": 40, "civ_mouths": 10, "wall_level": 2, "supply": 30, "days_left": 20, "setback": 0,
          "ration_tier": "full", "atk_morale": 75.0, "def_morale": 75.0, "recent_events": [], "stage": "castle", "target_loc": fort, "target_title": goal_t}
    if extra: sg.update(extra)
    det["siege"] = sg; conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w["id"], "d": json.dumps(det)}); wl.clear_besieged_cache()
    return next(x for x in we.active_wars(conn) if x["id"] == w["id"]), ha, det, sg

def _setup(conn):
    from db import conditions as cond, diplomacy as dp, econ, war_engine as we, war_leaguer as wl
    we._configured["done"] = False; we.configure(conn); cond.configure(conn); dp.ensure_schema(conn)
    d0 = _today(conn); _wipe_wars(conn, we, wl, d0)
    est = econ.load(conn); econ.ensure_seeded(conn, est, d0, datetime.date.fromordinal(d0)); econ.save_real(conn, est)
    pid, ptitles = we._player_and_titles(conn); mine = we._player_war_title(conn)[1] or ptitles[0]
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 999999, t.military_strength = 12000", {"t": mine})
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 50000, c.health = 100", {"c": pid})
    ctx = we.WarContext(conn, d0)
    pc = [t for t in ptitles if ctx._title.get(t, ("",))[0] == "Count" and we._county_fort(conn, t)]
    if not pc:
        alt = next(t for t in sorted(ctx._title) if ctx._title[t][0] == "Count" and we._county_fort(conn, t))
        _rows(conn, "MATCH (:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"t": alt})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": pid, "t": alt})
        pc = [alt]; we._EVAL_CACHE.clear(); ctx = we.WarContext(conn, d0)
    p_ct, p_fort = pc[0], we._county_fort(conn, pc[0]); p_cid, p_top = we._county_of(conn, p_fort), ctx.realm_top(mine)
    proom = (_one(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1", {"f": p_fort}) or [p_fort])[0]
    foes = []
    for t in sorted({ctx.realm_top(e) for e in we._evaluators(conn) if not e.startswith("probe_")}):
        if t in (mine, p_top) or not ctx.ruler_of(t) or ctx.ruler_of(t) == pid or ctx.strength(t) <= 0: continue
        fc = next((m for m in sorted(ctx.members(t)) if ctx._title.get(m, ("",))[0] == "Count" and we._county_fort(conn, m)), None)
        if fc and (ff := we._county_fort(conn, fc)) and ff != p_fort: foes.append((t, fc, ff, we._county_of(conn, ff), ctx.ruler_of(t)))
        if len(foes) >= 2: break
    _teleport_player(conn, pid, proom)
    return {"d0": d0, "pid": pid, "mine": mine, "p_ct": p_ct, "p_fort": p_fort, "p_room": proom, "p_cid": p_cid,
            "foe_t": foes[0][0], "foe_ct": foes[0][1], "foe_fort": foes[0][2], "foe_cid": foes[0][3], "foe_r": foes[0][4],
            "ai_t": foes[1][0], "ai_ct": foes[1][1], "ai_fort": foes[1][2], "ai_cid": foes[1][3], "ai_r": foes[1][4]}

def section_1_starvation(conn, fx):
    print("1. Starvation lethality, deprivation_pass (catch-up + shortfall immunity) & sickness multipliers")
    from db import conditions as cond, econ, econ_catalog as ec, finance_engine as fe, needs, war_engine as we, war_leaguer as wl
    d0, p_fort, proom = fx["d0"], fx["p_fort"], fx["p_room"]
    c_brink, c_die, c_vamp = _soul(conn, "slp_brink", "Hugh Brink", d0, proom, hp=11, home=p_fort), _soul(conn, "slp_die", "Odo Starved", d0, proom, hp=3, home=p_fort), _soul(conn, "slp_vamp", "Sable Fang", d0, proom, hp=5, hid=["Vampire"], home=p_fort)
    r_b, r_d, r_v = (cond.apply_deprivation_toll(conn, c, reason="siege famine", now_min=d0 * 1440 + 600, hp_drop=d, stress=4) for c, d in ((c_brink, 3), (c_die, 3), (c_vamp, 5)))
    check("apply_deprivation_toll: brink (1..10 HP), 0 HP kills (starvation), vampire exempt",
          r_b["ok"] and r_b["brink"] and not r_b["died"] and r_b["health"] == 8 and r_d["ok"] and r_d["died"]
          and bool(_col(conn, c_die, "coalesce(c.is_dead, false)")) and not r_v["ok"] and int(_col(conn, c_vamp, "coalesce(c.health, 0)")) == 5)
    c_pl = _soul(conn, "slp_pl", "Wulfric Plenty", d0, proom, hp=80, home=p_fort)
    fst = fe._load_state(conn) or {}; fst.setdefault("barn_shortfall", {})[p_fort] = 40; fe._save_state(conn, fst)
    est = econ.load(conn); est["counties"][fx["p_cid"]]["band"] = ec.BAND_PLENTY; est["counties"][fx["p_cid"]]["stock"]["grain_sack"] = 200.0
    est["barns"][p_fort] = {"grain_sack": 2.0}; econ.save_real(conn, est); conn.execute("MATCH (g:GameState) SET g.deprivation_pass_day = 0")
    cond.deprivation_pass(conn, d0, d0 * 1440 + 480); fs_restock = needs._place_food_state(conn, p_fort, d0)
    est["barns"][p_fort] = {}; econ.save_real(conn, est); cond.deprivation_pass(conn, d0 + 1, (d0 + 1) * 1440 + 480)
    check("stale barn_shortfall immune in peacetime BAND_PLENTY & restocked barn keeps meals full", int(_col(conn, c_pl, "c.health")) == 80 and fs_restock == "full")
    fst["barn_shortfall"].pop(p_fort, None); fe._save_state(conn, fst)
    _make_siege(conn, we, wl, fx["foe_t"], fx["mine"], fx["p_ct"], p_fort, d0, extra={"player": True, "ration_tier": "scraping", "days_left": 4})
    c_scr, c_frl = _soul(conn, "slp_scr", "Wulf Scrap", d0, proom, hp=60, stress=10, home=p_fort), _soul(conn, "slp_frl", "Aldith Frail", d0, proom, hp=60, stress=10, vis=["Frail"], home=p_fort)
    conn.execute("MATCH (g:GameState) SET g.deprivation_pass_day = 0")
    dp1, hp1 = cond.deprivation_pass(conn, d0 + 1, (d0 + 1) * 1440 + 480), int(_col(conn, c_scr, "c.health"))
    dp2 = cond.deprivation_pass(conn, d0 + 1, (d0 + 1) * 1440 + 500)
    check("deprivation_pass scraping toll (-1 HP) & same-day idempotency", not dp1["skipped"] and hp1 == 59 and dp2["skipped"] and int(_col(conn, c_scr, "c.health")) == 59)
    w = we.active_wars(conn)[0]; det = we._det(w["detail"]); det["siege"].update({"days_left": 0, "ration_tier": "scraping"}); wl._set_det(conn, w, det)
    est = econ.load(conn); old_band = est["counties"][fx["ai_cid"]].get("band", ec.BAND_ENOUGH)
    est["counties"][fx["ai_cid"]]["band"] = ec.BAND_FAMINE; est["barns"][fx["ai_fort"]] = {}; econ.save_real(conn, est)
    c_fam = _soul(conn, "slp_fam", "Beda Famine", d0, fx["ai_cid"], hp=50, stress=10, home=fx["ai_cid"])
    needs.SPAN_SUSPEND = True
    try:
        st0 = int(_col(conn, c_scr, "coalesce(c.stress, 0)")); cond.deprivation_pass(conn, d0 + 2, (d0 + 2) * 1440 + 480); st1 = int(_col(conn, c_scr, "coalesce(c.stress, 0)"))
        dp_jump = cond.deprivation_pass(conn, d0 + 5, (d0 + 5) * 1440 + 480); st2 = int(_col(conn, c_scr, "coalesce(c.stress, 0)"))
    finally: needs.SPAN_SUSPEND = False
    check("deprivation_pass empty larder (-3/-4 Frail), BAND_FAMINE, 3-day catch-up (-9 HP) & SPAN_SUSPEND stress=0",
          dp_jump.get("days") == 3 and int(_col(conn, c_scr, "c.health")) == 47 and int(_col(conn, c_frl, "c.health")) == 43
          and int(_col(conn, c_fam, "c.health")) == 42 and st1 == st0 == st2)
    bp = cond.ONSET_BASE_P_DAY
    pick_d = next(d for d in range(d0 + 10, d0 + 20000) if bp < random.Random(f"{c_scr}:{d}:onset").random() < bp * 3.6)
    row_b = {"cid": c_scr, "name": "Wulf Scrap", "age": 28, "health": 47, "sick_until_day": 0, "sick_fate": "",
             "temp_traits": "[]", "visible_traits": [], "hidden_traits": [], "physical_traits": [], "vampire": False, "is_dead": False}
    _wipe_wars(conn, we, wl, d0); cond.daily(conn, pick_d, [dict(row_b)], [], {"first_day": 0}); s0 = bool(cond.conditions_of(conn, c_scr))
    _make_siege(conn, we, wl, fx["foe_t"], fx["mine"], fx["p_ct"], p_fort, d0, extra={"player": True})
    cond.daily(conn, pick_d, [dict(row_b, temp_traits=json.dumps([{"trait": "Starving", "until_min": (pick_d + 2) * 1440}]))], [], {"first_day": 0})
    check("conditions.daily applies Starving (2.0x) + besieged (1.8x) sickness onset multipliers",
          not s0 and any((x.get("cond") or {}).get("kind") == "sickness" for x in cond.conditions_of(conn, c_scr)))
    _wipe_wars(conn, we, wl, d0); est = econ.load(conn); est["counties"][fx["ai_cid"]]["band"] = old_band; econ.save_real(conn, est)

def section_2_meals(conn, fx):
    print("2. needs.schedule_pass meal comfort & ration stress gating")
    from db import needs, war_engine as we, war_leaguer as wl
    d0, p_fort, proom = fx["d0"], fx["p_fort"], fx["p_room"]
    c_m = _soul(conn, "slp_meal", "Edith Meal", d0, proom, hp=100, stress=30, home=p_fort)
    d_mon = d0 + (7 - datetime.date.fromordinal(d0).weekday()) % 7 + 7; tmin = d_mon * 1440 + 10 * 60 + 10
    conn.execute("MATCH (c:Character {id: $c}) SET c.needs_live = true, c.last_meal_min = 0", {"c": c_m})
    w, _ha, det, _sg = _make_siege(conn, we, wl, fx["foe_t"], fx["mine"], fx["p_ct"], p_fort, d0, extra={"player": True, "ration_tier": "full", "days_left": 20})
    roster = [{"cid": c_m, "name": "Edith Meal", "roles": ["Resident"]}]
    needs.reset_memo(); conn.execute("MATCH (c:Character {id: $c}) SET c.stress = 30, c.last_meal_min = 0", {"c": c_m})
    needs.set_level(conn, c_m, tmin, energy=50); needs.schedule_pass(conn, p_fort, roster, tmin, 15)
    check("full rations grant meal comfort (stress drops) and +5 energy", int(_col(conn, c_m, "coalesce(c.stress, 0)")) < 30 and needs.read(conn, c_m, tmin)["energy"] == 55)
    det["siege"].update({"ration_tier": "half", "days_left": 10}); wl._set_det(conn, w, det)
    needs.reset_memo(); conn.execute("MATCH (c:Character {id: $c}) SET c.stress = 30, c.last_meal_min = 0", {"c": c_m})
    t2 = (d_mon + 7) * 1440 + 10 * 60 + 10; needs.set_level(conn, c_m, t2, energy=50)
    needs.schedule_pass(conn, p_fort, roster, t2, 15); s_h1, e_h = int(_col(conn, c_m, "coalesce(c.stress, 0)")), needs.read(conn, c_m, t2)["energy"]
    needs.schedule_pass(conn, p_fort, roster, t2 + 5, 5); s_h2 = int(_col(conn, c_m, "coalesce(c.stress, 0)"))
    check("half rations skip comfort, add deduped ration stress (+2 once) & +2 energy", s_h1 >= 32 and s_h2 == s_h1 and e_h == 52)
    det["siege"].update({"ration_tier": "scraping", "days_left": 3}); wl._set_det(conn, w, det)
    needs.reset_memo(); conn.execute("MATCH (c:Character {id: $c}) SET c.stress = 30, c.last_meal_min = 0", {"c": c_m})
    t3 = (d_mon + 14) * 1440 + 10 * 60 + 10; needs.set_level(conn, c_m, t3, energy=50); needs.schedule_pass(conn, p_fort, roster, t3, 15)
    check("scraping rations skip meal comfort and energy credit", int(_col(conn, c_m, "coalesce(c.stress, 0)")) == 30 and needs.read(conn, c_m, t3)["energy"] == 50)
    _wipe_wars(conn, we, wl, d0)

def section_3_lockdown(conn, fx):
    print("3. Unified besieged_at & movement lockdown across all travel/schedule paths")
    from db import conditions as cond, noble_travel as nt, outings, schedule_model as sm, seekers, visits, war_engine as we, war_leaguer as wl
    d0, p_fort, proom, ai_fort, foe_fort = fx["d0"], fx["p_fort"], fx["p_room"], fx["ai_fort"], fx["foe_fort"]
    w_ai, _ha, _det, _sg = _make_siege(conn, we, wl, fx["foe_t"], fx["ai_t"], fx["ai_ct"], ai_fort, d0)
    b_ai, b_safe = wl.besieged_at(conn, ai_fort, d0), cond.besieged_at_safe(conn, ai_fort, d0)
    check("besieged_at covers non-player AI sieges & conditions.besieged_at_safe delegates",
          b_ai is not None and b_safe is not None and b_ai["war"]["id"] == w_ai["id"] == b_safe["war"]["id"] and wl.besieged_at(conn, foe_fort, d0) is None)
    _make_siege(conn, we, wl, fx["foe_t"], fx["mine"], fx["p_ct"], p_fort, d0, extra={"player": True})
    check("inside moves free; cross-line moves blocked", not cond.crosses_siege(conn, proom, p_fort, d0) and cond.crosses_siege(conn, p_fort, foe_fort, d0))
    rd = next(d0 + k for k in range(30) if sm._stable(fx["pid"], str(datetime.date.fromordinal(d0 + k))) < 0.45)
    _set_today(conn, rd); conn.execute("MATCH (g:GameState) SET g.current_time = 900")
    sc_b = sm.resolve_schedule(conn, fx["pid"], roles=["Lord", "Count"]); _set_today(conn, d0)
    check("schedule_model suppresses ruler demesne ride while besieged", sc_b.get("activity") == "At their ledgers" and not sc_b.get("outdoor"))
    orig_tab = outings._table; hol = next(datetime.date.fromordinal(d0 + k) for k in range(14) if outings.holy_day.any_day_on(datetime.date.fromordinal(d0 + k)))
    try:
        outings._table = lambda c, f, gd: {"slp_out": {"dest_house": foe_fort, "town": foe_fort, "dest_kind": "market", "kin_ids": [], "start": 480, "end": 780}}
        away_b = outings.away_cids(conn, p_fort, hol, 600, overrides=set())
    finally: outings._table = orig_tab
    check("outings.away_cids suppresses cross-siege outings", "slp_out" not in away_b)
    v_res = visits.verdict_many(conn, fx["ai_r"], fx["pid"], [d0 + 2], "courtesy")
    vid = "slp_vis_1"; _rows(conn, "MATCH (e:EventNode {id: $i}) DETACH DELETE e", {"i": vid})
    pf.create_full(conn, "EventNode", {"id": vid, "type": "visit", "state": "staying", "description": "visit", "template_key": "", "subject_id": fx["ai_r"], "detail": "{}", "created_date": datetime.date.fromordinal(d0)})
    visits._write(conn, {"id": vid, "guest": fx["ai_r"], "host": fx["pid"], "host_fort": p_fort, "guest_home": ai_fort, "state": "staying", "arrive_day": d0 - 1, "depart_day": d0, "purpose": "courtesy", "stay_days": 2}, "staying")
    rel_d, v_after = visits.release(conn, vid, why="evening_bell"), visits._load(conn, vid) or {}
    check("visits verdict_many blocks ('besieged') & release holds staying guest (+1d)", v_res == [(False, "besieged")] and rel_d == 0 and int(v_after.get("depart_day") or 0) == d0 + 1)
    s_cid = _soul(conn, "slp_seek", "Goda Seeker", d0, proom, home=p_fort)
    s_ctx = {"conn": conn, "today": d0, "travel": nt, "courts": [(fx["pid"], p_fort), (fx["ai_r"], ai_fort), (fx["foe_r"], foe_fort)],
             "pays": {fx["pid"]: True, fx["ai_r"]: True, fx["foe_r"]: True}, "seats": {}, "pid": fx["pid"], "p_fort": p_fort}
    s_rec = {"day": d0, "visited": [], "tries": 0}; s_dests = [f for _h, f, _g in seekers._destinations(s_ctx, s_cid, s_rec, foe_fort, False)]
    check("seekers holds departures from besieged fort & filters besieged destinations",
          seekers._send(s_ctx, s_cid, s_rec, {"name": "Goda Seeker", "roles": []}, p_fort, False, d0) == "none"
          and seekers._advance_from_court(s_ctx, s_cid, s_rec, {"name": "Goda Seeker", "roles": []}, {}, p_fort, d0) is False and p_fort not in s_dests and ai_fort not in s_dests)
    nt_old = nt._conn; nt._conn = conn
    try:
        open_no = nt.open_visit_stay("slp_nt_1", s_cid, "Goda Seeker", foe_fort, p_fort, fx["pid"], 3, "courtesy", d0)
        c_inc = _soul(conn, "slp_inc", "Hamo Visitor", d0, foe_fort, home=foe_fort)
        nt.on_arrival(conn, {"id": "slp_j1", "from": foe_fort, "to": p_fort, "char_id": c_inc, "party": {"leader": c_inc}, "visit": {"leader": c_inc, "home": foe_fort, "dest": p_fort, "reason": "courtesy"}}, [], d0)
        inc_loc = (_one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": c_inc}) or [""])[0]
        check("noble_travel blocks cross-siege departures & halts incoming arrivals at outside_place", open_no is False and inc_loc == wl.outside_place(conn, p_fort))
    finally: nt._conn = nt_old
    _wipe_wars(conn, we, wl, d0); check("besieged_at cache clears immediately when sieges end", wl.besieged_at(conn, p_fort, d0) is None)

def section_4_stress_desertion_betray(conn, fx):
    print("4. Siege stress (incl. 3d catch-up), garrison desertion & starving gate-betrayal")
    from db import needs, plot_betray as pb, temp_traits_engine as tte, war_engine as we, war_leaguer as wl
    d0, p_fort, proom = fx["d0"], fx["p_fort"], fx["p_room"]
    w, _ha, _det, _sg = _make_siege(conn, we, wl, fx["foe_t"], fx["mine"], fx["p_ct"], p_fort, d0, extra={"player": True, "ration_tier": "scraping", "days_left": 0, "garrison": 60, "def_morale": 25.0})
    c_crv, c_brv = _soul(conn, "slp_crv", "Aelfric Craven", d0, proom, stress=76, vis=["Craven"], home=p_fort), _soul(conn, "slp_brv", "Godwin Brave", d0, proom, stress=10, vis=["Brave"], home=p_fort)
    needs.SPAN_SUSPEND = True
    try: sk = wl.siege_stress_pass(conn, d0 + 1)
    finally: needs.SPAN_SUSPEND = False
    sp1, sp_dup = wl.siege_stress_pass(conn, d0 + 1), wl.siege_stress_pass(conn, d0 + 1)
    s_crv, s_brv1 = int(_col(conn, c_crv, "coalesce(c.stress, 0)")), int(_col(conn, c_brv, "coalesce(c.stress, 0)"))
    has_dread = any(t.get("trait") == "SiegeDread" for t in (tte.get_active_temp_traits(conn, c_crv, (d0 + 1) * 1440 + 600) or []))
    sp3 = wl.siege_stress_pass(conn, d0 + 4); s_brv3 = int(_col(conn, c_brv, "coalesce(c.stress, 0)"))
    check("siege_stress_pass: SPAN_SUSPEND skips, Craven > Brave, SiegeDread + wants_out, idempotent, 3d catch-up",
          sk.get("skipped") == "span" and sp1["souls"] >= 2 and sp_dup.get("skipped") == "done" and has_dread
          and wl.siege_wants_out(conn, c_crv, d0 + 1) and (s_crv - 76 if s_crv >= 76 else 100) > (s_brv1 - 10)
          and sp3.get("days") == 3 and s_brv3 >= s_brv1 + 2 * (s_brv1 - 10))
    des_d = next(d for d in range(d0 + 1, d0 + 120) if we.h01(f"siege_desert|{w['id']}|{p_fort}|{d}") < 0.60)
    st = we._load_state(conn); st["siege_flight_day"] = des_d - 1; we._save_state(conn, st); fp = wl.siege_flight_pass(conn, des_d)
    gar_now = int((we._det(next(x for x in we.active_wars(conn) if x["id"] == w["id"])["detail"]).get("siege") or {}).get("garrison") or 0)
    ev_hit = _one(conn, "MATCH (e:EventNode) WHERE e.detail CONTAINS 'siege_desertion' RETURN e.id ORDER BY e.id LIMIT 1")
    check("siege_flight_pass triggers keyed garrison desertion (floor >= 1) + household tidings", fp["deserted"] >= 1 and 1 <= gar_now < 60 and ev_hit is not None)
    c_gate = _soul(conn, "slp_gate", "Osmund Porter", d0, proom, roles=["Captain", "Guard"], home=p_fort)
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p", {"c": c_gate, "p": fx["pid"]})
    _rows(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) DELETE r", {"a": c_gate, "b": fx["pid"]})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:OPINION_OF {score: 20}]->(b)", {"a": c_gate, "b": fx["pid"]})
    g_starve = pb.can_open_gate(conn, c_gate, p_fort, d0 + 1)
    conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) SET r.score = 55", {"a": c_gate, "b": fx["pid"]})
    check("plot_betray.can_open_gate grants 'starving' motive at scraping/empty (op < 40) only",
          g_starve is not None and g_starve.get("why") == "starving" and pb.can_open_gate(conn, c_gate, p_fort, d0 + 1) is None)
    _wipe_wars(conn, we, wl, d0)

def section_5_sally_hostages_diplomacy(conn, fx):
    print("5. Sally odds, capture/hostages, peace leverage, idle offer, escape visit close & courier rules")
    from db import diplomacy as dp, dungeon, guests, idle_engine as ie, peace_terms as pt, visits, war_engine as we, war_leaguer as wl
    d0, p_fort, proom = fx["d0"], fx["p_fort"], fx["p_room"]
    w, ha, _det, _sg = _make_siege(conn, we, wl, fx["foe_t"], fx["mine"], fx["p_ct"], p_fort, d0, extra={"player": True, "ration_tier": "scraping", "days_left": 0})
    c_hi, c_lo = _soul(conn, "slp_hi", "Sly Sibyl", d0, proom, home=p_fort, skills={"intrigue": 28}), _soul(conn, "slp_lo", "Slow Sweyn", d0, proom, home=p_fort, skills={"intrigue": 2})
    check("sally_odds(escaper_cid) scales with escaper intrigue and darkness", wl.sally_odds(conn, w, 1, True, c_hi) < wl.sally_odds(conn, w, 1, False, c_hi) < wl.sally_odds(conn, w, 1, False, c_lo))
    c_sp, c_k1, c_k2 = _soul(conn, "slp_sp", "Matilda Spouse", d0, proom, home=p_fort), _soul(conn, "slp_k1", "Eadgar Son", d0, proom, home=p_fort), _soul(conn, "slp_k2", "Wulfstan Son", d0, proom, home=p_fort)
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO]->(b)", {"a": fx["pid"], "b": c_sp})
    for k in (c_k1, c_k2): conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (p)-[:IS_PARENT_OF]->(c)", {"p": fx["pid"], "c": k})
    cap_sp = wl.sally_capture_npc(conn, w, c_sp, d0); hb1 = pt.hostage_bonus(conn, w, "attacker")
    wl.sally_capture_npc(conn, w, c_k1, d0); hb2 = pt.hostage_bonus(conn, w, "attacker")
    wl.sally_capture_npc(conn, w, c_k2, d0); hb3 = pt.hostage_bonus(conn, w, "attacker")
    hlist = (we._det(next(x for x in we.active_wars(conn) if x["id"] == w["id"])["detail"]).get("siege") or {}).get("hostages") or []
    comp = pt.compose(conn, w["id"])
    check("sally_capture_npc -> dungeon.capture + sg['hostages'] + peace_terms.hostage_bonus (+15, cap +30)",
          bool(cap_sp and cap_sp["captive"] and cap_sp["hostage"] and cap_sp["rel"] == "spouse") and dungeon.edge_of(conn, c_sp) is not None
          and any(h.get("cid") == c_sp and h.get("name") == "Matilda Spouse" and h.get("rel") == "spouse" and h.get("day") == d0 for h in hlist)
          and (hb1, hb2, hb3) == (15, 30, 30) and comp.get("ok") and comp.get("hostage_bonus") == -30)
    c_gst = _soul(conn, "slp_gst", "Guest Guy", d0, proom, stress=15, home=fx["ai_fort"])
    orig_lodged = guests.lodged_at
    try:
        guests.lodged_at = lambda c, f: [c_gst] if f == p_fort else []
        cap_g = wl.sally_capture_npc(conn, w, c_gst, d0)
    finally: guests.lodged_at = orig_lodged
    check("neutral guest caught at lines is turned back with stress, not imprisoned", bool(cap_g and cap_g["turned_back"] and not cap_g["captive"]) and dungeon.edge_of(conn, c_gst) is None)
    ve = "slp_vis_esc"; _rows(conn, "MATCH (e:EventNode {id: $i}) DETACH DELETE e", {"i": ve})
    pf.create_full(conn, "EventNode", {"id": ve, "type": "visit", "state": "staying", "description": "visit", "template_key": "", "subject_id": c_gst, "detail": "{}", "created_date": datetime.date.fromordinal(d0)})
    visits._write(conn, {"id": ve, "guest": c_gst, "host": fx["pid"], "host_fort": p_fort, "guest_home": fx["ai_fort"], "state": "staying", "arrive_day": d0, "depart_day": d0 + 3, "purpose": "courtesy", "stay_days": 3}, "staying")
    wl._start_npc_escape(conn, c_gst, "Guest Guy", p_fort, fx["ai_fort"], "slp_esc_nit")
    check("_start_npc_escape closes active visits.py stay row for escaping guest", (visits._load(conn, ve) or {}).get("state") == "broken")
    c_srv, c_k3 = _soul(conn, "slp_srv", "Tostig Groom", d0, proom, stress=85, roles=["Servant"], vis=["Craven"], home=p_fort), _soul(conn, "slp_k3", "Aldred Kin", d0, proom, stress=40, home=p_fort)
    conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (p)-[:IS_PARENT_OF]->(c)", {"p": fx["pid"], "c": c_k3})
    off_srv = ie._sally_flight_offer(conn, p_fort, c_srv, {"stress": 85, "roles": ["Servant"], "trait_names": ["Craven"]}, fx["pid"], d0 * 1440 + 600)
    off_k0 = ie._sally_flight_offer(conn, p_fort, c_k3, {"stress": 40, "roles": ["Resident"], "trait_names": []}, fx["pid"], d0 * 1440 + 600)
    off_k1 = ie._sally_flight_offer(conn, p_fort, c_k3, {"stress": 85, "roles": ["Resident"], "trait_names": []}, fx["pid"], d0 * 1440 + 600)
    check("idle_engine slip_out_sally offered to desperate servant; kin gated to extreme stress + starvation", off_srv is not None and off_k0 is None and off_k1 is not None and off_k1["kin"] is True)
    inst_reg = dp.send(conn, "correspondence", fx["pid"], fx["ai_r"], {"text": "aid"}, d0)
    inst_po = dp.send(conn, "peace_offer", fx["pid"], fx["foe_r"], {"war_id": w["id"], "terms": []}, d0)
    inst_ho = dp.send(conn, "host_order", fx["foe_r"], "", {"war_id": w["id"], "order": "hold"}, d0, to_kind="host", to_ident=ha["id"])
    dp.daily_step(conn, max(int(inst_reg["arrive_day"]), int(inst_po["arrive_day"]), int(inst_ho["arrive_day"])) + 1)
    ins_map = dp.load_state(conn)["instruments"]
    inst_her = dp.send(conn, "siege_herald", fx["pid"], fx["foe_r"], {"war_id": w["id"], "intent": "request_parley"}, d0)
    check("diplomacy holds ordinary courier while siege_herald, peace_offer & attacker host_order pass",
          ins_map[inst_reg["id"]]["state"] == "riding" and bool(ins_map[inst_reg["id"]].get("siege_held"))
          and not inst_po.get("siege_held") and ins_map[inst_po["id"]]["state"] == "arrived"
          and not inst_ho.get("siege_held") and ins_map[inst_ho["id"]]["state"] != "riding" and int(ins_map[inst_ho["id"]].get("arrived_day") or 0) > 0
          and inst_her["state"] == "arrived" and int(inst_her["arrive_day"]) == d0)
    _wipe_wars(conn, we, wl, d0)

def section_6_parley_awareness_api(conn, fx):
    print("6. Herald, white-flag parley (authority/ransom/concession/Day-1 refusal), awareness & war_api")
    import scene_context, war_api
    from db import dungeon, econ, purse, siege_parley as sp, war_engine as we, war_leaguer as wl
    d0, p_fort, proom = fx["d0"], fx["p_fort"], fx["p_room"]; _set_today(conn, d0); war_api.configure(conn)
    check("scene_context.siege_and_captivity_block returns '' in peacetime", scene_context.siege_and_captivity_block(conn, proom, fx["pid"], day_ord=d0) == "")
    w_atk, _ha_a, _da, _sga = _make_siege(conn, we, wl, fx["mine"], fx["foe_t"], fx["foe_ct"], fx["foe_fort"], d0, extra={"days_left": 20, "def_morale": 75.0})
    r_day1 = sp.act_white_flag_parley(conn, fx["pid"], w_atk["id"], "offer_safe_conduct")
    c_ah = _soul(conn, "slp_ah", "Aldwin Captive", d0, fx["foe_fort"], home=p_fort)
    dungeon.capture(conn, c_ah, fx["foe_t"], d0, "war", war_id=w_atk["id"])
    sp.act_white_flag_parley(conn, fx["pid"], w_atk["id"], "exchange_hostage", {"cid": c_ah, "mode": "concession"})
    sb_atk = int((we._det(next(x for x in we.active_wars(conn) if x["id"] == w_atk["id"])["detail"]).get("siege") or {}).get("setback") or 0)
    check("attacker Day-1 offer_safe_conduct refused & attacker hostage concession adds +6 setback", r_day1["ok"] and r_day1.get("yielded") is False and sb_atk == 6)
    _wipe_wars(conn, we, wl, d0)
    w, ha, _det, _sg = _make_siege(conn, we, wl, fx["foe_t"], fx["mine"], fx["p_ct"], p_fort, d0, extra={"player": True, "ration_tier": "half", "days_left": 8, "atk_morale": 40.0, "def_morale": 38.0})
    c_sub = _soul(conn, "slp_sub", "Sir Hugh Marshal", d0, fx["foe_fort"], home=fx["foe_fort"])
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.commander_cid = $c", {"id": ha["id"], "c": c_sub})
    c_h, c_h2 = _soul(conn, "slp_host", "Aethel Hostage", d0, proom, home=p_fort), _soul(conn, "slp_host2", "Gyrth Hostage", d0, proom, home=p_fort)
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO]->(b)", {"a": fx["pid"], "b": c_h})
    conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (p)-[:IS_PARENT_OF]->(c)", {"p": fx["pid"], "c": c_h2})
    wl.sally_capture_npc(conn, w, c_h, d0); wl.sally_capture_npc(conn, w, c_h2, d0)
    h_day = next(d for d in range(d0, d0 + 30) if we.h01(f"siege_herald|{w['id']}|{d}|ask_terms|{c_sub}") < 0.70); _set_today(conn, h_day)
    hr = sp.send_siege_herald(conn, fx["pid"], w["id"], "ask_terms", note="Speak at the gate.")
    op_sub = sp.open_white_flag_parley(conn, fx["pid"], w["id"]); chips_sub = {c["id"]: c for c in op_sub.get("chips") or []}
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.commander_cid = $c", {"id": ha["id"], "c": fx["foe_r"]})
    op_rul = sp.open_white_flag_parley(conn, fx["pid"], w["id"]); chips_rul = {c["id"]: c for c in op_rul.get("chips") or []}
    check("send_siege_herald same-day (eta_day=today, parley_ready) & commander_is_ruler authority split",
          hr["ok"] and hr["eta_day"] == h_day and hr["delay_days"] == 0 and hr["granted"] and hr["parley_ready"]
          and not op_sub["commander_is_ruler"] and chips_sub["propose_peace"]["authority"] == "courier_to_ruler"
          and chips_sub["offer_safe_conduct"]["authority"] == "on_the_spot" and chips_sub["exchange_hostage"]["available"]
          and op_rul["commander_is_ruler"] and chips_rul["propose_peace"]["authority"] == "on_the_spot")
    est = econ.load(conn); est.setdefault("barns", {})[p_fort] = {"grain_sack": 1.0}; econ.save_real(conn, est)
    sc_blk = scene_context.siege_and_captivity_block(conn, proom, fx["pid"], day_ord=h_day)
    sents = [s for s in sc_blk.replace("SIEGE & CAPTIVITY:", "").strip().split(".") if s.strip()]
    ov, lg = war_api.war_overview(), war_api.war_leaguer_state()
    ov_sg = next((m.get("siege") for m in (ov.get("my_wars") or []) if m.get("war_id") == w["id"]), None) or {}
    live_keys = ("ration_tier", "days_left", "atk_morale", "def_morale", "hostages", "recent_events", "parley_ready")
    check("scene_context compact (<=2 sentences, dry cellar + hostage) & war_api exposes all 7 live siege fields",
          sc_blk.startswith("SIEGE & CAPTIVITY:") and 1 <= len(sents) <= 2 and "Aethel Hostage" in sc_blk and "dry" in sc_blk
          and all(k in ov_sg for k in live_keys) and all(k in lg for k in live_keys) and bool(lg["parley_ready"]))
    req_ran = next(h["ransom"] for h in op_sub["hostages"] if h["cid"] == c_h)
    bad_low = sp.act_white_flag_parley(conn, fx["pid"], w["id"], "exchange_hostage", {"cid": c_h, "mode": "ransom", "gold": max(1, req_ran - 1)})
    purses = (("title", fx["p_ct"]), ("title", fx["mine"]), ("title", fx["foe_t"]), ("char", fx["pid"]))
    t0 = sum(purse.balance(conn, p) for p in purses)
    ex = sp.act_white_flag_parley(conn, fx["pid"], w["id"], "exchange_hostage", {"cid": c_h, "mode": "ransom", "gold": req_ran})
    t1 = sum(purse.balance(conn, p) for p in purses)
    sp.act_white_flag_parley(conn, fx["pid"], w["id"], "exchange_hostage", {"cid": c_h2, "mode": "concession"})
    sb_def = int((we._det(next(x for x in we.active_wars(conn) if x["id"] == w["id"])["detail"]).get("siege") or {}).get("setback") or 0)
    dfy, yld = sp.act_white_flag_parley(conn, fx["pid"], w["id"], "defy"), sp.act_white_flag_parley(conn, fx["pid"], w["id"], "offer_safe_conduct")
    check("act_white_flag_parley: ransom rejects underpay, conserves coin & releases; def concession=-6; defy & yield",
          not bad_low["ok"] and ex["ok"] and ex["paid"] == req_ran and t1 == t0 and dungeon.edge_of(conn, c_h) is None
          and sb_def == -6 and dfy["ok"] and dfy.get("defied") and yld["ok"] and yld.get("yielded") and yld.get("how") == "yield" and wl.besieged_at(conn, p_fort, h_day) is None)
    _wipe_wars(conn, we, wl, d0); _set_today(conn, d0)
    w_ai = _craft_war(conn, we, "cb_claim", fx["foe_t"], fx["ai_t"], fx["ai_ct"], "", d0 - 10)
    w_pl = _craft_war(conn, we, "cb_claim", fx["foe_t"], fx["mine"], fx["p_ct"], "", d0)
    d_pl = we._det(w_pl["detail"]); d_pl["delivery_day"] = d0; conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w_pl["id"], "d": json.dumps(d_pl)})
    cb = we.context_block(conn, brief=True)
    ev_loc, ev_far = we._mint_event(conn, w_pl, "war_test_loc", d0, "Banners stood before your own gate."), we._mint_event(conn, w_ai, "war_test_far", d0, "Banners moved far away.")
    we.news_for_player(conn, now_min=d0 * 1440 + 605)
    det_loc, det_far = we._det(_one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": ev_loc})[0]), we._det(_one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": ev_far})[0])
    check("war_engine.context_block prioritizes day-0 player war & news_for_player delivers own-county at delay=0",
          bool(cb) and (we._strip(d_pl.get("atk_name", "")) in cb or we._strip(d_pl.get("def_name", "")) in cb)
          and isinstance(det_loc.get("word"), dict) and not isinstance(det_far.get("word"), dict))

def main():
    db = kuzu.Database(world_paths.db_file()); conn = kuzu.Connection(db)
    try:
        fx = _setup(conn)
        section_1_starvation(conn, fx); section_2_meals(conn, fx); section_3_lockdown(conn, fx)
        section_4_stress_desertion_betray(conn, fx); section_5_sally_hostages_diplomacy(conn, fx); section_6_parley_awareness_api(conn, fx)
    finally: conn.close(); db.close()
    print(f"=== {PASS} passed, {FAIL} failed ==="); sys.exit(1 if FAIL else 0)

if __name__ == "__main__":
    main()
