"""econ_siege_unification_probe.py — Epic F1 end-to-end integration & regression suite (0 skips)."""
import copy, datetime, json, os, shutil, sys, tempfile, threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py."); sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db.war_probe import _craft_war, _one, _rows, _set_today, _teleport_player, _today  # noqa: E402

PASS = FAIL = 0

def check(label, ok, detail=""):
    global PASS, FAIL
    if ok: PASS += 1; print(f"  ok    {label}")
    else: FAIL += 1; print(f"  FAIL  {label}  {detail}")

def _copy_db(src, dst_dir):
    os.makedirs(dst_dir, exist_ok=True); dst = os.path.join(dst_dir, "world.kuzu"); shutil.copy2(src, dst)
    if os.path.exists(src + ".wal"): shutil.copy2(src + ".wal", dst + ".wal")
    return dst

def _larder_db(conn, fid):
    return int(_one(conn, "MATCH (l:LocationNode {id: $f}) RETURN coalesce(l.larder, -1)", {"f": fid})[0])

def _wipe_wars(conn, we, d0):
    for q in ("MATCH (w:WarNode) DELETE w", "MATCH (h:HostNode) DELETE h",
              "MATCH (:TitleNode)-[r:OCCUPIED_BY]->(:TitleNode) DELETE r", "MATCH (:TitleNode)-[r:TRUCE_WITH]->(:TitleNode) DELETE r"):
        _rows(conn, q)
    st = we._load_state(conn); st.pop("leaguer", None); st["cursor"] = d0; we._save_state(conn, st); we._EVAL_CACHE.clear()

def _set_siege(conn, we, atk_t, def_t, goal_t, fort, d0, extra=None, banners=500, muster_def=False):
    w = _craft_war(conn, we, "cb_claim", atk_t, def_t, goal_t, "", d0)
    ctx = we.WarContext(conn, d0); we._complete_muster(conn, ctx, w, "attacker", d0)
    if muster_def: we._complete_muster(conn, ctx, w, "defender", d0)
    ha = we._hosts_of(conn, w["id"])["attacker"]
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.state = 'besieging', h.loc_id = $l, h.target_loc = $l, h.banners = $b",
                 {"id": ha["id"], "l": fort, "b": int(banners)})
    det = we._det(w["detail"])
    sg = {"invest_day": d0, "garrison": 40, "civ_mouths": 10, "town_mouths": 0, "wall_level": 2, "supply": 40,
          "days_left": 25, "setback": 0, "ration_tier": "full", "atk_morale": 75.0, "def_morale": 75.0,
          "last_drain_day": d0, "drained_days": 0, "last_event_day": d0, "recent_events": [], "camp_food_pd": 0,
          "stage": "castle", "target_loc": fort, "target_title": goal_t}
    if extra: sg.update(extra)
    det["siege"] = sg; conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w["id"], "d": json.dumps(det)})
    return w, ha, sg


def _setup_cast(conn, we, fe, econ):
    from db import econ_war as ew
    d0 = _today(conn); _wipe_wars(conn, we, d0)
    st = econ.load(conn); econ.ensure_seeded(conn, st, d0, datetime.date.fromordinal(d0)); econ.save_real(conn, st)
    pid, ptitles = we._player_and_titles(conn); mine = we._player_war_title(conn)[1] or ptitles[0]
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 999999, t.military_strength = 12000", {"t": mine})
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 50000", {"c": pid})
    ctx = we.WarContext(conn, d0)
    pc = [t for t in ptitles if ctx._title.get(t, ("",))[0] == "Count" and we._county_fort(conn, t)]
    if not pc:
        alt = next(t for t in sorted(ctx._title) if ctx._title[t][0] == "Count" and we._county_fort(conn, t))
        _rows(conn, "MATCH (:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"t": alt})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": pid, "t": alt})
        pc = [alt]; we._EVAL_CACHE.clear(); ctx = we.WarContext(conn, d0)
    p_ct, p_fort = pc[0], we._county_fort(conn, pc[0]); p_cid, p_top = we._county_of(conn, p_fort), ctx.realm_top(mine)
    foe_t = foe_ct = foe_fort = foe_cid = ""
    for t in sorted({ctx.realm_top(e) for e in we._evaluators(conn) if not e.startswith("probe_")}):
        if t in (mine, p_top) or not ctx.ruler_of(t) or ctx.ruler_of(t) == pid or ctx.strength(t) <= 0: continue
        fc = next((m for m in sorted(ctx.members(t)) if ctx._title.get(m, ("",))[0] == "Count" and we._county_fort(conn, m)), None)
        if fc: foe_t, foe_ct, foe_fort = t, fc, we._county_fort(conn, fc); foe_cid = we._county_of(conn, foe_fort); break
    cset = ew._ensure_geo(conn)["coastal_counties"]
    fcs = [(c, we._fort_in_county(conn, c)) for c in sorted(st.get("counties") or {}) if we._fort_in_county(conn, c)]
    inl, inl_f = next(((c, f) for c, f in fcs if c not in cset), (p_cid, p_fort))
    cst, cst_f = next(((c, f) for c, f in fcs if c in cset and c != inl), (foe_cid, foe_fort))
    return {"d0": d0, "pid": pid, "mine": mine, "p_ct": p_ct, "p_fort": p_fort, "p_cid": p_cid, "foe_t": foe_t,
            "foe_ct": foe_ct, "foe_fort": foe_fort, "foe_cid": foe_cid, "inl": inl, "inl_f": inl_f, "cst": cst, "cst_f": cst_f, "cset": cset}


def _plant_inn(conn, cid, tag="f1"):
    from db import generate_on_demand as gd, poi_generator as pg, venues
    poi, sid = f"probe_f1_poi_{tag}", f"probe_f1_inn_{tag}"
    gd._insert_nodes_edges(conn, [{"id": poi, "name": f"Probe {tag} Inn", "type": "Traveler's Inn", "x": 5.0, "y": 5.0, "elevation": 0.0, "local_x": 50.0, "local_y": 50.0, "width": 15.0, "height": 15.0, "z_level": 0}], [{"type": "CONTAINS", "from": cid, "to": poi}])
    blob = {"charter_category": "Function", "charter_subcategory": "Inn", "parent_settlement_id": poi, "local_x": 50.0, "local_y": 50.0, "angle": 0.0, "venue_kind": "coaching_inn", "venue_grade": "coaching_inn", "sign_name": venues.sign_name(sid)}
    nodes = [{"id": sid, "name": f"Probe {tag} Inn — Inn", "type": "Structure", "x": 5.0, "y": 5.0, "elevation": 0.0, "local_x": 50.0, "local_y": 50.0, "width": 15.0, "height": 20.0, "z_level": 0, "blob": blob}]
    edges = [{"type": "CONTAINS", "from": poi, "to": sid}]
    pg.generate_house_interior(nodes, edges, sid, "Inn", 50.0, 50.0, 15.0, 20.0, 0.0, 0.0, poi, venue_kind="coaching_inn")
    gd._insert_nodes_edges(conn, nodes, edges)
    return poi, sid, _one(conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1", {"s": sid})[0]

def section_1_and_3(db, conn, fx, econ, fe):
    print("1+3. ECON_LOCK/mutate/refresh_if_stale (OI-2322) & LocationNode.larder auto-sync")
    cid, fort, d0 = fx["p_cid"], fx["p_fort"], fx["d0"]
    check("ECON_LOCK is re-entrant RLock", type(econ.ECON_LOCK) is type(threading.RLock()))
    st0 = econ.load(conn); st0["counties"][cid]["stock"].update({"grain_sack": 100.0, "wine_cask": 10.0})
    st0["barns"][fort] = {"grain_sack": 4.0}; st0["siege_cut"] = []; st0["supply_carts"] = {}; econ.save_real(conn, st0)
    conn2 = kuzu.Connection(db)
    try:
        fin = fe._load_state(conn); warm = fe.open_warm_pass(conn, d0 + 2, state=fin); live = warm["econ"]
        with econ.live_scope(conn, fin, live):
            econ.take(live, cid, "grain_sack", 5.0)
            with econ.mutate(conn2) as ext:
                with econ.ECON_LOCK:
                    econ.take(ext, cid, "wine_cask", 1.5); econ.barn_give(ext, fort, "ale_cask", 2.0, conn=conn2)
                    ext["siege_cut"] = [fx["inl"]]; ext.setdefault("supply_carts", {})["ext_c1"] = {"id": "ext_c1"}
            merged = econ.refresh_if_stale(conn, live, warm["ver_box"]); fe._flush_pass(conn, fin, live, warm["ver_box"])
        after = econ.load(conn2)
        check("refresh_if_stale merges external stock/barn/siege_cut/supply_carts into live pass",
              merged and abs(after["counties"][cid]["stock"]["grain_sack"] - 95.0) < 0.02
              and abs(after["counties"][cid]["stock"]["wine_cask"] - 8.5) < 0.02
              and abs(econ.barn_stock(after, fort, "ale_cask") - 2.0) < 0.02
              and fx["inl"] in (after.get("siege_cut") or ()) and "ext_c1" in (after.get("supply_carts") or ()))
        after["siege_cut"] = []; after["supply_carts"] = {}; econ.save_real(conn2, after)
    finally: conn2.close()
    st = econ.load(conn); st["barns"][fort] = {}
    econ.barn_give(st, fort, "grain_sack", 4.0, conn=conn); l1 = _larder_db(conn, fort)
    econ.barn_take(st, fort, "grain_sack", 1.0, conn=conn); l2 = _larder_db(conn, fort)
    econ.barn_eat(st, fort, 30, conn=conn); l3 = _larder_db(conn, fort); econ.save_real(conn, st)
    check("LocationNode.larder auto-syncs via barn_give/barn_take/barn_eat", l1 == 100 and l2 == 75 and l3 == econ.barn_food_pd(st, fort) == 45)

def section_2_catchup(src_db, work_dir):
    print("2. Interleaved war + finance catch-up equivalence (OI-2316)")
    import tick_engine
    from db import death_engine, drama_engine, econ, finance_engine as fe, war_engine as we
    jump_dir = os.path.join(work_dir, "f1_jump")
    try:
        pdb = kuzu.Database(src_db); pconn = kuzu.Connection(pdb)
        try:
            for fn in (drama_engine.ensure_schema, death_engine.ensure_schema, fe.ensure_schema, fe.ensure_money_scale): fn(pconn)
            we._configured["done"] = False; we.configure(pconn)
            fx = _setup_cast(pconn, we, fe, econ); d0 = fx["d0"]
            d_base = d0 + ((3 - ((d0 + 1) % 7)) % 7)  # 2-day window crossing d % 7 == 3 weekly sweep
            if datetime.date.fromordinal(d_base + 2).month != datetime.date.fromordinal(d_base).month: d_base += 7
            _set_today(pconn, d_base)
            fst = fe._load_state(pconn); fst["day"] = d_base; fe._save_state_real(pconn, fst)
            wst = we._load_state(pconn); wst["cursor"] = d_base; we._save_state(pconn, wst)
            est = econ.load(pconn); est["barns"][fx["foe_fort"]] = {"grain_sack": 20.0, "ale_cask": 5.0}
            econ.sync_larder(pconn, est, fx["foe_fort"]); econ.save_real(pconn, est)
            w, _, _ = _set_siege(pconn, we, fx["mine"], fx["foe_t"], fx["foe_ct"], fx["foe_fort"], d_base, {"days_left": 10})
            wid, foe_fort, foe_cid = w["id"], fx["foe_fort"], fx["foe_cid"]
        finally: pconn.close(); pdb.close()
        j_path = _copy_db(src_db, jump_dir); res = []
        for path, mode in ((j_path, "jump"), (src_db, "1d")):
            tdb = kuzu.Database(path); tconn = kuzu.Connection(tdb)
            try:
                we._configured["done"] = False; we.configure(tconn); old = tick_engine._conn; tick_engine._conn = tconn
                try:
                    for d in (range(d_base + 1, d_base + 3) if mode == "1d" else (d_base + 2,)): _set_today(tconn, d); tick_engine._run_day_passes_impl(d, [])
                finally: tick_engine._conn = old
                ef, ff, wf = econ.load(tconn), fe._load_state(tconn), we._load_state(tconn)
                sg = we._det(_one(tconn, "MATCH (w:WarNode {id: $id}) RETURN w.detail", {"id": wid})[0]).get("siege") or {}
                res.append((ff.get("day"), wf.get("cursor"), econ.barn_food_pd(ef, foe_fort), econ.food_pd(ef["counties"][foe_cid]["stock"]), sg.get("last_drain_day"), sg.get("drained_days"), sg.get("days_left"), sg.get("def_morale"), sg.get("atk_morale")))
            finally: tconn.close(); tdb.close()
        check("tick_engine 2x1d equals 2-day interleaved jump (econ, fin, war, siege)", res[0] == res[1] and res[0][0] == d_base + 2 and res[0][5] == 2, str(res))
    finally: shutil.rmtree(jump_dir, ignore_errors=True)

def section_4_and_5(conn, fx, econ, fe):
    print("4+5. Zero phantom buys, OCCUPIED_BY render cut & ravaged_week crop damage")
    from db import econ_catalog as ec, econ_step as estep, feasts, finance_military as fmil, finance_works as fw
    pid, tid, cid, fort, d0 = fx["pid"], fx["p_ct"], fx["p_cid"], fx["p_fort"], fx["d0"]
    st = econ.load(conn); st["siege_cut"] = []; st["siege_forts"] = []; st["counties"][cid]["stock"] = {"grain_sack": 2.0}; econ.reprice_county(st, cid)
    live_p, ford = econ.price_d(st, cid, "grain_sack"), [g for g in reversed(ec.EAT_ORDER) if ec.is_food(g)]
    c1, r1 = fe._buy_real_shortfall(st, cid, ford, 100, 10000); check("empty barn buys real county stock at live econ.price_d", c1 == 2 * live_p and r1 == 50)
    st["counties"][cid]["stock"] = {"grain_sack": 10.0}; st["siege_cut"] = [cid]
    c2, r2 = fe._buy_real_shortfall(st, cid, ford, 100, 10000); st["siege_cut"] = []; check("siege_cut blocks shortfall grain purchase cleanly", c2 == 0 and r2 == 100)
    st["barns"][fort] = {"ale_cask": 6.0, "wine_cask": 3.0, "grain_sack": 40.0}
    st["counties"][cid]["stock"] = {"grain_sack": 400.0, "ale_cask": 10.0, "wine_cask": 0.0, "spice_box": 0.0, "cloth_bolt": 10.0}; econ.save_real(conn, st)
    cres = estep.court_table_draw(st, cid, "lordly", 20, 6, scale=1.0, purse_d=50000, month_key="f1_m1", price_drawn=True, fort_id=fort)
    check("court_table_draw draws barn first & never conjures 1.5x phantom spice", cres["bought"] == {} and cres["cost_d"] == 0 and cres["forfeit"] and cres["drew"].get("wine_cask", 0) > 0)
    st["barns"][fort] = {"grain_sack": 40.0}; rf = feasts.hold(conn, pid, "lavish", "feast", day=d0, econ_st=st, fin_state=fe._load_state(conn), h=feasts.house_of(conn, pid), confirm_dearth=True)
    check("feasts.hold refuses lavish without wine/spice (bought_d==0)", not rf["ok"] and rf["quote"]["bought_d"] == 0)
    cb = fw._county_blob(conn, cid); cb.setdefault("works", {}).setdefault("built", {})["barracks"] = {"condition": 100, "built_day": d0 - 30}
    conn.execute("MATCH (l:LocationNode {id: $c}) SET l.blob = $b", {"c": cid, "b": json.dumps(cb)}); conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 999999", {"t": tid})
    st["barns"][fort] = {"arms_crate": 2.0, "grain_sack": 40.0}; st["counties"][cid]["stock"]["arms_crate"] = 0.0; st["siege_cut"] = [cid]; st["siege_forts"] = []; econ.save_real(conn, st)
    rh1 = fmil.hire_company(conn, pid, tid, "spears", fort, d0, county_id=cid); st_a = econ.load(conn)
    check("hire_company draws castle barn arms_crate first (import_d==0)", rh1.get("ok") and rh1["arms"]["import_d"] == 0 and econ.barn_stock(st_a, fort, "arms_crate") == 0.0)
    if rh1.get("ok"): fmil.disband_company(conn, pid, tid, rh1["company"]["id"])
    rh2 = fmil.hire_company(conn, pid, tid, "spears", fort, d0 + 1, county_id=cid)
    check("hire_company refuses 2x import under siege_cut", not rh2.get("ok") and "besieged" in (rh2.get("reason") or ""))
    st_a["siege_cut"] = []; econ.save_real(conn, st_a)
    conn.execute("MATCH (g:TitleNode {id: $g}), (o:TitleNode {id: $o}) CREATE (g)-[:OCCUPIED_BY {war_id: 'f1_occ', since_day: $d}]->(o)", {"g": tid, "o": fx["foe_t"], "d": d0})
    st_m = econ.load(conn); st_m["barns"][fort] = {}; st_m["counties"][cid]["stock"] = {}; fin_m = fe._load_state(conn); fin_m["day"] = d0
    fe._run_month(conn, datetime.date(1066, 2, 1), d0 + 35, [], fin_m, econ=st_m); rl = (fin_m.get("render_last") or {}).get(tid) or {}
    check("OCCUPIED_BY cuts render & dry county records barn_shortfall", rl.get("occupied") is True and rl.get("paid_d") == 0 and int((fin_m.get("barn_shortfall") or {}).get(fort) or 0) > 0)
    _rows(conn, "MATCH (:TitleNode)-[r:OCCUPIED_BY]->(:TitleNode) DELETE r")
    c_r = fx["inl"]; st_r = econ.load(conn); ppl = {c_r: {"workers": 100, "total": 200, "arms": 20}}; ci = {c_r: {"land": "plain", "area": 1.0}}
    st_r["counties"][c_r].update({"stock": {"grain_sack": 500.0, "tools_crate": 50.0}, "sown": 100.0, "seed_want": 200.0, "seed": 200.0, "harvest_year": 1065, "sow_spring_year": 1065, "sow_winter_year": 1065})
    st_r["counties"][c_r].pop("sow_ravaged_half", None); d_h = datetime.date(1066, 9, 1)
    st_r["counties"][c_r]["ravaged_week"] = d_h.toordinal() // 7 - 2; st_r2 = copy.deepcopy(st_r); st_r2["counties"][c_r]["ravaged_week"] = 0
    estep.week_step(conn, st_r, ppl, d_h.toordinal(), d=d_h, fin_state={}, county_info=ci); estep.week_step(conn, st_r2, ppl, d_h.toordinal(), d=d_h, fin_state={}, county_info=ci)
    check("ravaged_week cuts harvest yield (0.72x)", st_r["counties"][c_r]["stock"]["grain_sack"] < st_r2["counties"][c_r]["stock"]["grain_sack"])
    d_s = datetime.date(1066, 4, 2); st_s1 = econ.load(conn)
    st_s1["counties"][c_r].update({"stock": {"grain_sack": 500.0}, "sown": 0.0, "seed_want": 200.0, "seed": 200.0, "sow_spring_year": 1065, "sow_winter_year": 1065})
    st_s1["counties"][c_r].pop("sow_ravaged_half", None); st_s2 = copy.deepcopy(st_s1)
    st_s1["counties"][c_r]["ravaged_week"] = d_s.toordinal() // 7; st_s2["counties"][c_r]["ravaged_week"] = 0
    estep.week_step(conn, st_s1, ppl, d_s.toordinal(), d=d_s, fin_state={}, county_info=ci); estep.week_step(conn, st_s2, ppl, d_s.toordinal(), d=d_s, fin_state={}, county_info=ci)
    s1, s2 = float(st_s1["counties"][c_r]["sown"]), float(st_s2["counties"][c_r]["sown"])
    check("ravaged_week damages 20% of newly sown seed", s2 > 0 and abs(s1 - round(s2 * 0.80, 2)) <= 0.1, str((s1, s2)))

def section_6_siege_cut(conn, fx, econ, fe, we):
    print("6. Inland + coastal siege_cut -> trade_frozen & blocks travel/carts/castellans/peddlers/feasts")
    from db import carts, castellans, econ_war as ew, feasts, merchant_travel as mt, peddlers, trade_catalog as tc
    d0, pid, inl, inl_f, cst, cst_f = fx["d0"], fx["pid"], fx["inl"], fx["inl_f"], fx["cst"], fx["cst_f"]
    _wipe_wars(conn, we, d0); w1, ha, _ = _set_siege(conn, we, fx["mine"], fx["foe_t"], fx["foe_ct"], inl_f, d0)
    st = econ.load(conn); ew.hosts_eat(conn, st, {}, d0)
    check("inland siege sets siege_cut & siege_forts without coastal blockade",
          econ.is_siege_cut(st, inl) and econ.is_fort_besieged(st, inl_f) and inl not in (st.get("blockade") or ()), str(st.get("siege_cut")))
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.loc_id = $l, h.target_loc = $l", {"id": ha["id"], "l": cst_f})
    det = we._det(we._war_now(conn, w1["id"])["detail"]); det["siege"]["target_loc"] = cst_f
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w1["id"], "d": json.dumps(det)})
    ew.hosts_eat(conn, st, {}, d0 + 7); econ.save_real(conn, st)
    check("coastal siege sets both siege_cut and coastal blockade",
          econ.is_siege_cut(st, cst) and (cst in (st.get("blockade") or ()) or cst not in fx["cset"]))
    _, sid_c, _ = _plant_inn(conn, cst, tag="cut")
    check("trade_catalog.trade_frozen blocks structure in siege_cut county", bool(tc.trade_frozen(conn, sid_c)))
    w_hop, mkts = mt.hop_table(conn), mt.wanting_markets(conn)
    check("merchant_travel blocks siege_cut origin candidates", mt._county_candidates(w_hop, mkts, st, cst, d0, set()) == [])
    check("carts._pick_cart_run refuses besieged origin/dest",
          carts._pick_cart_run(conn, mt._engine_for(conn), w_hop, st, fe._load_state(conn), "c1", {"owner_title": fx["mine"]},
                               [cst], cst, cst_f, 10, d0, d0 // 7, {}) is None)
    fst_c = {"castle_hauls": [{"to": cst, "good": "grain_sack", "units": 2.0, "due": d0}]}
    landed = castellans.deliver(conn, st, fst_c, datetime.date.fromordinal(d0), d0)
    relief = castellans._buy_relief(conn, st, fst_c, datetime.date.fromordinal(d0), d0, pid, True, fx["p_ct"], cst, 500, 1, {})
    check("castellans holds hauls & refuses relief buy under siege_cut", landed == 0 and fst_c["castle_hauls"][0]["due"] == d0 + 1 and relief == 0)
    st["siege_cut"] = [fx["p_cid"], cst]; econ.save_real(conn, st); p_out = peddlers.weekly(conn, st, {}, d0)
    check("peddlers.weekly excludes siege_cut counties",
          all(m.get("from") not in (fx["p_cid"], cst) and m.get("to") not in (fx["p_cid"], cst) for m in (p_out.get("moves") or [])))
    rf_s = feasts.hold(conn, pid, "modest", "feast", day=d0, econ_st=st, fin_state=fe._load_state(conn), confirm_dearth=True)
    check("feasts.hold refuses under siege_cut", not rf_s["ok"] and rf_s["reason"] == "siege")
    we._lift_siege(conn, we._war_now(conn, w1["id"]), d0 + 1); st_post = econ.load(conn)
    check("lifting siege immediately clears siege_cut/siege_forts",
          cst not in (st_post.get("siege_cut") or ()) and cst_f not in (st_post.get("siege_forts") or ()), str(st_post.get("siege_cut")))

def section_7_and_8(conn, fx, econ, fe, we):
    print("7+8. Live siege drain, rationing, dilemmas, feast, causal fall, dual morale & mini-events")
    from db import war_leaguer as wl
    d0, pid, fort, cid, ct = fx["d0"], fx["pid"], fx["p_fort"], fx["p_cid"], fx["p_ct"]; _wipe_wars(conn, we, d0)
    st = econ.load(conn); st["barns"][fort] = {"grain_sack": 60.0, "ale_cask": 8.0, "wine_cask": 4.0}
    st["counties"][cid]["stock"] = {"grain_sack": 80.0, "ale_cask": 10.0}; st["siege_cut"] = [cid]; st["siege_forts"] = [fort]
    econ.sync_larder(conn, st, fort); econ.save_real(conn, st)
    w, ha, sg_t = _set_siege(conn, we, fx["foe_t"], fx["mine"], ct, fort, d0,
                             {"castle_garrison": 30, "town_mouths": 60, "stage": "town", "player": True}, banners=600)
    _teleport_player(conn, pid, fort); _set_today(conn, d0 + 1)
    bf, bh, bs = (we._siege_daily_burn({**sg_t, "ration_tier": r})[0] for r in ("full", "half", "scraping"))
    check("Stage-1 real mouths & RATION_BURN full/half/scraping", bf == 70 and bh == int(round(70 * 0.65)) and bs == int(round(70 * 0.35)))
    r_rat = wl.act(conn, "set_ration", "half")
    check("war_leaguer.act set_ration updates ration_tier",
          r_rat.get("ok") and we._det(we._war_now(conn, w["id"])["detail"])["siege"].get("ration_tier") == "half")
    b0 = econ.barn_food_pd(econ.load(conn), fort); r_open = wl.act(conn, "open_castle_barn"); b1 = econ.barn_food_pd(econ.load(conn), fort)
    m1 = we._det(we._war_now(conn, w["id"])["detail"])["siege"]["def_morale"]
    check("Stage-1 open_castle_barn transfers barn -> town & lifts def_morale", r_open.get("ok") and b1 < b0 and m1 > 75.0)
    _set_today(conn, d0 + 9)
    det_u = we._det(we._war_now(conn, w["id"])["detail"]); det_u["siege"]["target_title"] = "title_duchy_probe_dummy"
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w["id"], "d": json.dumps(det_u)})
    r_req = wl.act(conn, "requisition_town_grain"); b2 = econ.barn_food_pd(econ.load(conn), fort)
    m2 = we._det(we._war_now(conn, w["id"])["detail"])["siege"]["def_morale"]; u_map = fe._load_state(conn).get("unrest") or {}
    check("Stage-1 requisition_town_grain hauls town -> barn, drops morale & keys county unrest",
          r_req.get("ok") and b2 > b1 and m2 < m1 and ct in u_map and "title_duchy_probe_dummy" not in u_map)
    from db import econ_step as _estep_t
    st_ts = econ.load(conn); st_ts["town_siege_counties"] = [cid]; st_ts["last_week"] = 0
    st_ts["counties"][cid].update({"stock": {"grain_sack": 80.0}, "industries": []}); st_ts2 = copy.deepcopy(st_ts); st_ts2["town_siege_counties"] = []
    _p_ts, _ci_ts, _d_ts = {cid: {"workers": 50, "total": 200, "arms": 20}}, {cid: {"land": "plain", "area": 1.0}}, datetime.date.fromordinal(d0 + 21)
    _estep_t.week_step(conn, st_ts, _p_ts, d0 + 21, d=_d_ts, fin_state={}, county_info=_ci_ts); _estep_t.week_step(conn, st_ts2, _p_ts, d0 + 21, d=_d_ts, fin_state={}, county_info=_ci_ts)
    g_bs, g_nb = float(st_ts["counties"][cid]["stock"]["grain_sack"]), float(st_ts2["counties"][cid]["stock"]["grain_sack"])
    check("Stage-1 town siege skips week_step civilian double-eat", g_bs >= 79.0 and g_bs > g_nb + 20.0, str((g_bs, g_nb)))
    w_now = we._war_now(conn, w["id"]); sg_now = we._det(w_now["detail"])["siege"]
    p_we = we.siege_progress_at(w["id"], int(sg_now["invest_day"]), d0 + 15, int(sg_now["garrison"]), int(sg_now["setback"]), pace=float(sg_now.get("pace") or 1.0), can_sortie=wl._can_sortie_now(conn, w_now, sg_now), wall_level=int(sg_now.get("wall_level") or 0), atk_banners=600)
    check("war_leaguer._prog_now agrees with _siege_pass when atk_banners != garrison", wl._prog_now(w_now, sg_now, d0 + 15, conn=conn) == p_we)
    det_c = we._det(we._war_now(conn, w["id"])["detail"])
    det_c["siege"].update({"stage": "castle", "target_title": ct, "invest_day": d0, "last_drain_day": d0 + 9, "drained_days": 9, "ration_tier": "full", "feast_done": False, "def_morale": 70.0, "atk_morale": 75.0})
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w["id"], "d": json.dumps(det_c)})
    st_f = econ.load(conn); st_f["barns"][fort] = {"grain_sack": 30.0}; econ.save_real(conn, st_f); r_dry = wl.act(conn, "defiant_feast")
    st_f["barns"][fort] = {"grain_sack": 30.0, "wine_cask": 2.0, "ale_cask": 4.0}; econ.sync_larder(conn, st_f, fort); econ.save_real(conn, st_f)
    r_okf = wl.act(conn, "defiant_feast"); st_af = econ.load(conn); m_af = we._det(we._war_now(conn, w["id"])["detail"])["siege"]["def_morale"]
    check("war_leaguer._act_feast refuses dry cellar & deducts real wine+food (+10 def_morale)", not r_dry.get("ok") and r_okf.get("ok") and abs(econ.barn_stock(st_af, fort, "wine_cask") - 1.5) < 0.02 and m_af == 80.0)
    pd_pre = econ.barn_food_pd(st_af, fort); we._siege_pass(conn, we._war_now(conn, w["id"]), d0 + 10, [])
    st_dr = econ.load(conn); pd_post = econ.barn_food_pd(st_dr, fort); g_post = econ.barn_stock(st_dr, fort, "grain_sack")
    check("live siege drain reduces barn & syncs LocationNode.larder", pd_post < pd_pre and _larder_db(conn, fort) == pd_post)
    st_dr["siege_forts"] = [fort]; st_dr["siege_cut"] = [cid]; fe._run_month(conn, datetime.date(1066, 3, 1), d0 + 60, [], fe._load_state(conn), econ=st_dr)
    check("finance_engine._run_month skips monthly barn_eat & cross-line render on besieged fort", econ.barn_stock(st_dr, fort, "grain_sack") == g_post)
    check("wall-scaled works pace stone walls slower than unwalled", we.siege_progress_at(w["id"], d0, d0 + 30, 40, 0, wall_level=3, atk_banners=400) < we.siege_progress_at(w["id"], d0, d0 + 30, 40, 0, wall_level=0, atk_banners=400))
    det8 = we._det(we._war_now(conn, w["id"])["detail"]); det8["siege"].update({"setback": -120, "last_drain_day": d0 + 10, "drained_days": 10, "def_morale": 70.0, "last_assault_day": d0 + 11, "breached": False})
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w["id"], "d": json.dumps(det8)}); we._siege_pass(conn, we._war_now(conn, w["id"]), d0 + 11, [])
    sg8 = we._det(we._war_now(conn, w["id"])["detail"])["siege"]
    check("prog >= 100 does NOT auto-fall & flags breach (-8 def_morale)", not sg8.get("fallen_day") and sg8.get("breached") is True and sg8["def_morale"] <= 62.5)
    sg_ev = {"atk_morale": 75.0, "def_morale": 75.0, "garrison": 40, "last_event_day": d0, "recent_events": []}
    check("daily h01-keyed siege mini-event fires & logs recent_events", next(((off, r) for off in range(3, 80) if (r := we._maybe_siege_mini_event(w, sg_ev, ha, d0 + off))), None) is not None and len(sg_ev["recent_events"]) == 1)
    st_z = econ.load(conn); st_z["barns"][fort] = {}; econ.sync_larder(conn, st_z, fort); econ.save_real(conn, st_z)
    det_h = we._det(we._war_now(conn, w["id"])["detail"]); det_h["siege"].update({"def_morale": 20.0, "days_left": 0, "last_drain_day": d0 + 11, "drained_days": 11, "last_assault_day": d0 + 12})
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w["id"], "d": json.dumps(det_h)}); we._siege_pass(conn, we._war_now(conn, w["id"]), d0 + 12, [])
    sg_h = we._det(we._war_now(conn, w["id"])["detail"]).get("siege") or {}
    check("empty larder + low def_morale causally falls castle via hunger", bool(sg_h.get("fallen_day")) and sg_h.get("how") == "hunger")

def section_9_and_10(conn, fx, econ, we):
    print("9+10. Supply carts + AI retreat & econ-scaled venues + 4 alcohol bottles")
    from db import ruler_ai as rai, supply_carts as sc, trade_catalog as tc, trade_engine as te, venue_menu as vm
    d0, pid = fx["d0"], fx["pid"]; _wipe_wars(conn, we, d0)
    w, ha, sg = _set_siege(conn, we, fx["mine"], fx["foe_t"], fx["foe_ct"], fx["foe_fort"], d0, {"wall_level": 1}, banners=300, muster_def=True)
    st = econ.load(conn); st["siege_cut"] = [fx["foe_cid"]]; st["siege_forts"] = [fx["foe_fort"]]; st["supply_carts"] = {}
    st["counties"][fx["foe_cid"]]["stock"] = {}; st["counties"][fx["p_cid"]]["stock"] = {"grain_sack": 120.0, "ale_cask": 20.0}
    rec = sc.dispatch_supply_cart(conn, st, we._war_now(conn, w["id"]), we._hosts_of(conn, w["id"])["attacker"], sg, d0)
    j_hit = any(j.get("kind") == sc.KIND and j.get("id") == (rec or {}).get("id") for j in we._journeys_blob(conn))
    check("supply_carts.dispatch deducts friendly grain+ale & creates journey",
          rec is not None and rec["food_pd"] > 0 and j_hit and st["counties"][fx["p_cid"]]["stock"]["grain_sack"] < 120.0)
    rec["route_counties"] = [[d0, fx["p_cid"]], [d0 + 2, fx["foe_cid"]]]; rec["eta_day"] = d0 + 2
    out_m, out_a = sc.daily_step(conn, st, d0 + 1, []), sc.daily_step(conn, st, d0 + 2, [])
    sg_a = we._det(we._war_now(conn, w["id"])["detail"])["siege"]
    check("supply_carts advances on road & delivers camp_food_pd", out_m["moved"] == 1 and rec["id"] in out_a["arrived"] and sg_a["camp_food_pd"] == rec["food_pd"])
    hd = we._hosts_of(conn, w["id"])["defender"]
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.state = 'camped', h.loc_id = $l, h.banners = 200", {"id": hd["id"], "l": fx["foe_fort"]})
    hit_cid = next(f"war_supply_cart_{w['id']}_int_{k}" for k in range(40)
                   if we.h01(f"sc_host|war_supply_cart_{w['id']}_int_{k}|{d0 + 3}|{fx['foe_cid']}") < sc.HOST_INTERCEPT_P)
    st["supply_carts"][hit_cid] = {"id": hit_cid, "war_id": w["id"], "origin_county": fx["p_cid"], "dest_county": fx["foe_cid"],
                                   "grain_sacks": 10.0, "ale_casks": 2.0, "food_pd": 290, "depart_day": d0 + 2,
                                   "eta_day": d0 + 4, "last_day": d0 + 2, "route_counties": [[d0 + 3, fx["foe_cid"]]]}
    am0 = float(we._det(we._war_now(conn, w["id"])["detail"])["siege"]["atk_morale"]); out_i = sc.daily_step(conn, st, d0 + 3, [])
    am1 = float(we._det(we._war_now(conn, w["id"])["detail"])["siege"]["atk_morale"])
    check("enemy host intercepts supply cart (-10 atk_morale)",
          hit_cid in out_i["intercepted"] and abs((am0 - am1) - sc.MORALE_HIT_INTERCEPT) < 0.01, str((out_i, am0, am1)))
    # Blocker 1 + 2 pins: aborted cart saves refund & cleanup on 1d pass; _ai_withdraw_siege stays withdrawn next day
    st["supply_carts"]["abort_c"] = {"id": "abort_c", "war_id": w["id"], "origin_county": fx["p_cid"], "dest_county": fx["foe_cid"],
                                     "grain_sacks": 10.0, "ale_casks": 2.0, "food_pd": 290, "depart_day": d0 + 2, "eta_day": d0 + 8,
                                     "last_day": d0 + 2, "route_counties": [[d0 + 3, fx["foe_cid"]]]}
    g_pre_ab = float(st["counties"][fx["p_cid"]]["stock"]["grain_sack"]); econ.save_real(conn, st)
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.score = 30", {"id": w["id"]})
    we._ai_withdraw_siege(conn, we._war_now(conn, w["id"]), we._hosts_of(conn, w["id"])["attacker"], d0 + 3, "morale", [])
    wst = we._load_state(conn); wst["cursor"] = d0 + 3; we._save_state(conn, wst)
    we.daily_pass(conn, d0 + 4, [])
    st_ab = econ.load(conn); sg_post_wd = we._det(we._war_now(conn, w["id"])["detail"]).get("siege") or {}
    check("aborted supply cart refunds+removes on 1d pass & _ai_withdraw_siege stays withdrawn",
          "abort_c" not in (st_ab.get("supply_carts") or {})
          and float(st_ab["counties"][fx["p_cid"]]["stock"]["grain_sack"]) >= g_pre_ab + 9.9
          and not sg_post_wd.get("invest_day"), str((st_ab.get("supply_carts"), sg_post_wd)))
    check("ruler_ai.should_lift_siege detects morale/starving_broke/stalled",
          rai.should_lift_siege({"atk_morale": 10}, ha, 10, 30, 500, False, False) == "morale"
          and rai.should_lift_siege({"atk_morale": 50}, ha, 10, 30, 0, True, False) == "starving_broke"
          and rai.should_lift_siege({"atk_morale": 60, "days_left": 50}, ha, 50, 10, 500, False, False) == "stalled")
    _, sid, room = _plant_inn(conn, fx["p_cid"], tag="ven"); _wipe_wars(conn, we, d0)
    st = econ.load(conn); st["siege_cut"] = []; st["siege_forts"] = []
    st["counties"][fx["p_cid"]]["stock"].update({"wine_cask": 40.0, "ale_cask": 40.0}); econ.reprice_county(st, fx["p_cid"])
    p_plenty = vm.unit_price(conn, sid, "wine_cup", county_id=fx["p_cid"], econ_st=st)
    st["counties"][fx["p_cid"]]["stock"]["wine_cask"] = 0.2; econ.reprice_county(st, fx["p_cid"])
    check("venue_menu unit_price scales with county scarcity", vm.unit_price(conn, sid, "wine_cup", county_id=fx["p_cid"], econ_st=st) > p_plenty)
    st["counties"][fx["p_cid"]]["stock"].update({"wine_cask": 0.0, "ale_cask": 0.0}); econ.save_real(conn, st)
    m_dry = {it["key"]: it for it in (vm.menu_for_room(conn, pid, room) or [])}
    check("venue_menu dry-cask refusal marks unavailable & refuses orders",
          not m_dry["wine_cup"]["available"] and not m_dry["ale_cup"]["available"]
          and not vm.order(conn, pid, room, "drink", "wine_cup")["ok"] and not vm.order(conn, pid, room, "drink", "ale_cup")["ok"])
    caps0 = {g: te._store_retail_cap(st, fx["p_cid"], g) for g in sorted(tc.BOTTLE_GOODS)}
    st["counties"][fx["p_cid"]]["stock"].update({"wine_cask": 2.0, "ale_cask": 2.0})
    caps1 = {g: te._store_retail_cap(st, fx["p_cid"], g) for g in sorted(tc.BOTTLE_GOODS)}
    check("4 alcohol bottles capped to 0 when dry and positive when casks stocked",
          tc.BOTTLE_GOODS == frozenset({"wine_bottle", "spiced_wine", "honey_mead", "strong_cordial"})
          and all(v == 0 for v in caps0.values()) and all(v > 0 for v in caps1.values()))
    st["siege_cut"] = [fx["p_cid"]]; econ.save_real(conn, st)
    m_frz = vm.menu_for_room(conn, pid, room) or []
    check("trade_frozen closes venue_menu & refuses orders", bool(m_frz) and all(not it["available"] for it in m_frz) and not vm.order(conn, pid, room, "drink", "wine_cup")["ok"])

def main():
    work_dir = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="f1_probe_")
    own_tmp = not bool(os.environ.get("SOVEREIGN_PROBE_WORK_DIR"))
    try:
        section_2_catchup(world_paths.db_file(), work_dir)
        db = kuzu.Database(world_paths.db_file()); conn = kuzu.Connection(db)
        try:
            from db import econ, finance_engine as fe, war_engine as we
            we._configured["done"] = False; we.configure(conn); fx = _setup_cast(conn, we, fe, econ)
            section_1_and_3(db, conn, fx, econ, fe); section_4_and_5(conn, fx, econ, fe)
            section_6_siege_cut(conn, fx, econ, fe, we); section_7_and_8(conn, fx, econ, fe, we); section_9_and_10(conn, fx, econ, we)
        finally: conn.close(); db.close()
    finally:
        if own_tmp: shutil.rmtree(work_dir, ignore_errors=True)
    print(f"=== {PASS} passed, {FAIL} failed ==="); sys.exit(1 if FAIL else 0)

if __name__ == "__main__":
    main()
