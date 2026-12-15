"""war_sabotage_probe.py — Batch 2 end-to-end probe: spy sabotage, gate bribery, supply-cart raids, blackmail war favours (0 skips)."""
import datetime
import json
import os
import sys
import tempfile
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import probe_fixtures as pf, world_paths  # noqa: E402
from db.war_probe import _craft_war, _one, _rows, _set_today, _teleport_player, _today  # noqa: E402

PASS = FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}", flush=True)
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}", flush=True)


def _soul(conn, cid, name, today, loc, *, roles=None, intrigue=10, martial=10, gold=50,
          traits=None, council_of="", serves_cid=""):
    _rows(conn, "MATCH (c:Character {id: $c}) DETACH DELETE c", {"c": cid})
    pf.create_full(conn, "Character", {
        "id": cid, "name": name, "gender": "Male",
        "dob": datetime.date.fromordinal(max(1, int(today) - 28 * 365)),
        "is_noble": True, "is_placeholder": False, "roles": list(roles or ["Courtier"]),
        "home_id": str(loc or ""), "health": 100, "stress": 10, "gold": int(gold),
        "martial": int(martial), "intrigue": int(intrigue),
        "visible_traits": list(traits or []), "hidden_traits": [], "physical_traits": [],
        "values": [], "sexuality": "Heterosexual", "soul": "", "outfit": "", "physique": "",
        "council_of": str(council_of or ""), "serves_cid": str(serves_cid or ""),
    })
    if loc:
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": loc})
    return cid


def _set_op(conn, a, b, score):
    _rows(conn, "MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) DELETE r", {"a": a, "b": b})
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) CREATE (x)-[:OPINION_OF {score: $s}]->(y)",
                 {"a": a, "b": b, "s": int(score)})


def _wipe_wars(conn, we, wl, d0):
    for q in ("MATCH (w:WarNode) DELETE w", "MATCH (h:HostNode) DELETE h",
              "MATCH (p:PlotNode) DETACH DELETE p",
              "MATCH (:TitleNode)-[r:OCCUPIED_BY]->(:TitleNode) DELETE r",
              "MATCH (:TitleNode)-[r:TRUCE_WITH]->(:TitleNode) DELETE r",
              "MATCH (:Character)-[r:PRISONER_OF]->(:TitleNode) DELETE r"):
        _rows(conn, q)
    st = we._load_state(conn)
    st["cursor"] = d0
    for k in ("leaguer", "captivity", "siege_flight_day", "siege_stress_day"):
        st.pop(k, None)
    we._save_state(conn, st)
    we._EVAL_CACHE.clear()
    wl.clear_besieged_cache()


def _make_siege(conn, we, wl, atk_t, def_t, goal_t, fort, d0, extra=None, banners=400):
    w = _craft_war(conn, we, "cb_claim", atk_t, def_t, goal_t, "", d0)
    we._complete_muster(conn, we.WarContext(conn, d0), w, "attacker", d0)
    ha = we._hosts_of(conn, w["id"])["attacker"]
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.state = 'besieging', h.loc_id = $l, h.target_loc = $l, h.banners = $b",
                 {"id": ha["id"], "l": fort, "b": int(banners)})
    det = we._det(w["detail"])
    sg = {"invest_day": d0, "garrison": 40, "civ_mouths": 10, "wall_level": 2, "supply": 30, "days_left": 20,
          "setback": 0, "ration_tier": "full", "atk_morale": 75.0, "def_morale": 75.0, "recent_events": [],
          "stage": "castle", "target_loc": fort, "target_title": goal_t, "camp_food_pd": 800}
    if extra:
        sg.update(extra)
    det["siege"] = sg
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w["id"], "d": json.dumps(det)})
    wl.clear_besieged_cache()
    return next(x for x in we.active_wars(conn) if x["id"] == w["id"]), ha


def _setup(conn):
    import intrigue_api, war_api
    from db import blackmail, deeds, diplomacy as dp, drama_engine, econ, finance_engine as fe, plots, post_engine as pe
    from db import realm_knowledge as rk, spy_staff as ss, war_engine as we, war_leaguer as wl
    for fn in (drama_engine.ensure_schema, deeds.ensure_schema, pe.ensure_schema, plots.ensure_schema,
               rk.ensure_schema, fe.ensure_schema, dp.ensure_schema, blackmail.ensure_schema):
        fn(conn)
    we._configured["done"] = False
    we.configure(conn)
    war_api.configure(conn)
    intrigue_api.configure(conn)
    ss.register_kinds()
    d0 = _today(conn)
    _wipe_wars(conn, we, wl, d0)
    est = econ.load(conn)
    econ.ensure_seeded(conn, est, d0, datetime.date.fromordinal(d0))
    econ.save_real(conn, est)
    pid, ptitles = we._player_and_titles(conn)
    mine = we._player_war_title(conn)[1] or ptitles[0]
    ctx = we.WarContext(conn, d0)
    pc = [t for t in ptitles if ctx._title.get(t, ("",))[0] == "Count" and we._county_fort(conn, t)]
    if not pc:
        alt = next(t for t in sorted(ctx._title) if ctx._title[t][0] == "Count" and we._county_fort(conn, t))
        _rows(conn, "MATCH (:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"t": alt})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": pid, "t": alt})
        pc = [alt]
        we._EVAL_CACHE.clear()
        ctx = we.WarContext(conn, d0)
    p_ct, p_fort = pc[0], we._county_fort(conn, pc[0])
    p_cid = we._county_of(conn, p_fort)
    p_top = ctx.realm_top(mine)
    foes = []
    for t in sorted({ctx.realm_top(e) for e in we._evaluators(conn) if not e.startswith("probe_")}):
        if t in (mine, p_top) or not ctx.ruler_of(t) or ctx.ruler_of(t) == pid or ctx.strength(t) <= 0:
            continue
        fc = next((m for m in sorted(ctx.members(t)) if ctx._title.get(m, ("",))[0] == "Count" and we._county_fort(conn, m)), None)
        if fc:
            ff = we._county_fort(conn, fc)
            if ff and ff != p_fort:
                foes.append((t, fc, ff, we._county_of(conn, ff), ctx.ruler_of(t)))
        if len(foes) >= 2:
            break
    foe_t, foe_ct, foe_fort, foe_cid, foe_r = foes[0]
    ai_t, ai_ct, ai_fort, ai_cid, ai_r = foes[1]
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 20000, t.military_strength = 6000", {"t": mine})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 8000", {"t": foe_t})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 8000", {"t": ai_t})
    return {"d0": d0, "pid": pid, "mine": mine, "p_ct": p_ct, "p_fort": p_fort, "p_cid": p_cid,
            "foe_t": foe_t, "foe_ct": foe_ct, "foe_fort": foe_fort, "foe_cid": foe_cid, "foe_r": foe_r,
            "ai_t": ai_t, "ai_ct": ai_ct, "ai_fort": ai_fort, "ai_cid": ai_cid, "ai_r": ai_r}


def _set_works(conn, county_id, built_map):
    row = _one(conn, "MATCH (l:LocationNode {id: $c}) RETURN l.blob", {"c": county_id})
    blob = json.loads(row[0]) if (row and row[0]) else {}
    blob.setdefault("works", {})["built"] = dict(built_map)
    conn.execute("MATCH (l:LocationNode {id: $c}) SET l.blob = $b", {"c": county_id, "b": json.dumps(blob)})


def _larder(conn, fort):
    r = _one(conn, "MATCH (l:LocationNode {id: $f}) RETURN coalesce(l.larder, -1)", {"f": fort})
    return int(r[0]) if r else -1


def section_1_sabotage_stores(conn, fx):
    print("1. Spy sabotage_stores: econ.barn_take + larder sync, granary/watch counter, camp hit & ravage_lands catch")
    from db import captain, deed_catalog, econ, finance_engine as fe, spy_staff as ss, war_engine as we, war_leaguer as wl
    check("deed_catalog.CATALOG untouched (len == 167)", len(deed_catalog.CATALOG) == 167, str(len(deed_catalog.CATALOG)))
    d0, pid, foe_t, foe_ct, foe_fort, foe_cid, foe_r = (
        fx["d0"], fx["pid"], fx["foe_t"], fx["foe_ct"], fx["foe_fort"], fx["foe_cid"], fx["foe_r"])
    _wipe_wars(conn, we, wl, d0)
    # Seed target castle barn & clear granary
    _set_works(conn, foe_cid, {})
    with econ.mutate(conn) as est:
        est["barns"][foe_fort] = {"grain_sack": 40.0}
        est["counties"][foe_cid]["granary"] = 0
        econ.sync_larder(conn, est, foe_fort)
    # Also make foe besiege ai_fort so camp_food_pd + atk_morale hit is tested simultaneously
    w_camp, _ha = _make_siege(conn, we, wl, foe_t, fx["ai_t"], fx["ai_ct"], fx["ai_fort"], d0 - 5,
                              extra={"atk_morale": 75.0, "camp_food_pd": 1000})
    # Ensure player spymaster & spy agent exist
    sm = _soul(conn, "wsab_sm_p", "Eadric Shadow", d0, fx["p_fort"], roles=["Spymaster"], intrigue=14, council_of=pid)
    ag_cid = _soul(conn, "wsab_ag1", "Wulf Runner", d0, fx["p_fort"], roles=["Courtier"], intrigue=14)
    st = fe._load_state(conn)
    st["spy_agents"] = {}
    ss.appoint_from_offer(conn, pid, ag_cid, None, d0, st)
    ag = next(iter(st["spy_agents"].values()))
    ag.update({"state": "running", "target_tid": foe_t, "dest_fort": foe_fort, "home_fort": fx["p_fort"],
               "task": "sabotage_stores", "title_id": fx["mine"]})
    # Success without granary
    ss._do_sabotage_stores(conn, st, ag, "success", d0, foe_r)
    g1 = econ.barn_stock(econ.load(conn), foe_fort, "grain_sack")
    l1 = _larder(conn, foe_fort)
    sg_after = we._det(we._war_now(conn, w_camp["id"])["detail"])["siege"]
    check("sabotage_stores burns 25% barn food via barn_take, syncs larder, and hits besieging camp morale (-8) & food",
          abs(g1 - 30.0) < 0.05 and l1 == econ.barn_food_pd(econ.load(conn), foe_fort)
          and abs(float(sg_after["atk_morale"]) - 67.0) < 0.05 and int(sg_after["camp_food_pd"]) == 750,
          f"g1={g1} l1={l1} sg={sg_after}")
    # Intact granary halves damage (30 -> 26.25, i.e., 12.5% cut instead of 25%)
    _set_works(conn, foe_cid, {"granary": {"condition": 100}})
    ss._do_sabotage_stores(conn, st, ag, "success", d0 + 1, foe_r)
    g2 = econ.barn_stock(econ.load(conn), foe_fort, "grain_sack")
    check("intact granary halves sabotage_stores barn damage (30.0 -> 26.25)",
          abs(g2 - 26.25) < 0.05, f"g2={g2}")
    # Tight watch_factor counters sabotage_stores (AI spy hitting player fort with hard watch + veteran captain)
    _set_works(conn, fx["p_cid"], {})
    with econ.mutate(conn) as est:
        est["barns"][fx["p_fort"]] = {"grain_sack": 40.0}
        est["counties"][fx["p_cid"]]["granary"] = 0
        econ.sync_larder(conn, est, fx["p_fort"])
    _soul(conn, "wsab_cap_p", "Godwin Guard", d0, fx["p_fort"], roles=["Captain of the Guard"], martial=18)
    captain.set_watch(conn, fx["mine"], "hard")
    wf = captain.watch_factor(conn, fx["p_fort"])
    ag_ai = dict(ag, owner_pid=foe_r, target_tid=fx["mine"], dest_fort=fx["p_fort"], home_fort=foe_fort, title_id=foe_t)
    ss._do_sabotage_stores(conn, st, ag_ai, "success", d0 + 2, pid)
    g3 = econ.barn_stock(econ.load(conn), fx["p_fort"], "grain_sack")
    check("hard watch + veteran captain (watch_factor < 1) reduces sabotage_stores damage",
          wf < 1.0 and g3 > 31.0, f"wf={wf} g3={g3}")
    # Catch mints ravage_lands deed
    real_h = ss.h01
    ss.h01 = lambda k: 0.99 if k.startswith("spy_turn_cap|") else real_h(k)
    try:
        ss._catch_agent(conn, st, ag, ss._graph(conn), d0 + 3, pid, {}, {})
    finally:
        ss.h01 = real_h
    deed_r = _one(conn, "MATCH (d:Deed) WHERE d.kind = 'ravage_lands' AND d.ref_id = $r RETURN d.id ORDER BY d.id LIMIT 1",
                  {"r": ag["id"]})
    check("sabotage_stores catch mints ravage_lands deed", deed_r is not None, str(deed_r))
    _wipe_wars(conn, we, wl, d0)


def section_2_sabotage_works(conn, fx):
    print("2. Spy sabotage_works: armoury/walls condition -35, levy_edge & _effective_wall_level drop, ravage_lands catch")
    from db import finance_engine as fe, finance_works as fw, spy_staff as ss, war_engine as we
    d0, pid, foe_t, foe_ct, foe_fort, foe_cid, foe_r = (
        fx["d0"], fx["pid"], fx["foe_t"], fx["foe_ct"], fx["foe_fort"], fx["foe_cid"], fx["foe_r"])
    _set_works(conn, foe_cid, {"armoury": {"condition": 65}, "walls": {"condition": 60}, "stables": {"condition": 100}})
    le0 = fw.military_adders(fw._county_blob(conn, foe_cid))["levy_edge"]
    st = fe._load_state(conn)
    ag_cid = _soul(conn, "wsab_ag2", "Osric Torch", d0, fx["p_fort"], roles=["Courtier"], intrigue=14)
    st["spy_agents"] = {}
    ss.appoint_from_offer(conn, pid, ag_cid, None, d0, st)
    ag = next(iter(st["spy_agents"].values()))
    ag.update({"state": "running", "target_tid": foe_t, "dest_fort": foe_fort, "home_fort": fx["p_fort"],
               "task": "sabotage_works", "task_sub": "", "title_id": fx["mine"]})
    # Auto-picks armoury first: 65 -> 30 (< 40 -> halves levy_edge 0.5 -> 0.25)
    ss._do_sabotage_works(conn, st, ag, "success", d0, foe_r)
    b1 = fw._county_blob(conn, foe_cid)
    c_arm1 = b1["works"]["built"]["armoury"]["condition"]
    le1 = fw.military_adders(b1)["levy_edge"]
    check("sabotage_works auto-picks armoury (65 -> 30) and halves levy_edge (0.5 -> 0.25)",
          le0 == 0.5 and c_arm1 == 30 and le1 == 0.25, f"le0={le0} c_arm1={c_arm1} le1={le1}")
    # Second hit with explicit task_sub="armoury": 30 -> 0 -> strips levy_edge to 0.0
    ag["task_sub"] = "armoury"
    ss._do_sabotage_works(conn, st, ag, "success", d0 + 1, foe_r)
    b2 = fw._county_blob(conn, foe_cid)
    c_arm2 = b2["works"]["built"]["armoury"]["condition"]
    le2 = fw.military_adders(b2)["levy_edge"]
    # Explicit task_sub="walls": 60 -> 25 (< 40 -> _effective_wall_level drops 2 -> 1)
    ag["task_sub"] = "walls"
    ss._do_sabotage_works(conn, st, ag, "success", d0 + 2, foe_r)
    b3 = fw._county_blob(conn, foe_cid)
    c_wal = b3["works"]["built"]["walls"]["condition"]
    wl_eff = we._effective_wall_level(conn, st, foe_ct, 2)
    check("explicit task_sub strips armoury to 0 (levy_edge 0.0) & damages walls (60 -> 25 -> effective wall 1)",
          c_arm2 == 0 and le2 == 0.0 and c_wal == 25 and wl_eff == 1,
          f"arm2={c_arm2} le2={le2} wal={c_wal} eff={wl_eff}")
    real_h = ss.h01
    ss.h01 = lambda k: 0.99 if k.startswith("spy_turn_cap|") else real_h(k)
    try:
        ss._catch_agent(conn, st, ag, ss._graph(conn), d0 + 3, pid, {}, {})
    finally:
        ss.h01 = real_h
    deed_w = _one(conn, "MATCH (d:Deed) WHERE d.kind = 'ravage_lands' AND d.ref_id = $r RETURN d.id ORDER BY d.id LIMIT 1",
                  {"r": ag["id"]})
    check("sabotage_works catch mints ravage_lands deed", deed_w is not None, str(deed_w))
    # Note 6: corrupt condition=None in works blob does not raise TypeError
    _set_works(conn, foe_cid, {"armoury": {"condition": None}, "granary": {"condition": None}})
    ag["task_sub"] = "armoury"
    ss._do_sabotage_works(conn, st, ag, "success", d0 + 4, foe_r)
    ss._do_sabotage_stores(conn, st, ag, "success", d0 + 4, foe_r)
    c_none = fw._county_blob(conn, foe_cid)["works"]["built"]["armoury"]["condition"]
    check("Note 6: condition=None handled safely in _do_sabotage_works & _do_sabotage_stores (100 -> 65)",
          c_none == 65, f"c_none={c_none}")


def section_3_foment_graft(conn, fx):
    print("3. Spy foment_graft: 1:1 coin conserved siphon, corruption +18, unrest +10 & embezzlement catch")
    from db import finance_engine as fe, purse, spy_staff as ss
    d0, pid, mine, foe_t, foe_fort, foe_cid, foe_r = (
        fx["d0"], fx["pid"], fx["mine"], fx["foe_t"], fx["foe_fort"], fx["foe_cid"], fx["foe_r"])
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 3600", {"t": foe_t})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 500", {"t": mine})
    row = _one(conn, "MATCH (l:LocationNode {id: $c}) RETURN l.blob", {"c": foe_cid})
    blob = json.loads(row[0]) if (row and row[0]) else {}
    blob["corruption"], blob["corruption_x"] = 20, 20.0
    conn.execute("MATCH (l:LocationNode {id: $c}) SET l.blob = $b", {"c": foe_cid, "b": json.dumps(blob)})
    st = fe._load_state(conn)
    ag_cid = _soul(conn, "wsab_ag3", "Hild Clerk", d0, fx["p_fort"], roles=["Courtier"], intrigue=14)
    st["spy_agents"] = {}
    ss.appoint_from_offer(conn, pid, ag_cid, None, d0, st)
    ag = next(iter(st["spy_agents"].values()))
    ag.update({"state": "running", "target_tid": foe_t, "dest_fort": foe_fort, "home_fort": fx["p_fort"],
               "task": "foment_graft", "title_id": mine})
    cty_key = ss._county_for_unrest(conn, ag)
    st.setdefault("unrest", {})[cty_key] = 10
    tot0 = int(purse.balance(conn, (purse.TITLE, foe_t))) + int(purse.balance(conn, (purse.TITLE, mine)))
    ss._do_foment_graft(conn, st, ag, "success", d0, ss._graph(conn), foe_r)
    ft1 = int(purse.balance(conn, (purse.TITLE, foe_t)))
    mn1 = int(purse.balance(conn, (purse.TITLE, mine)))
    blob1 = json.loads(_one(conn, "MATCH (l:LocationNode {id: $c}) RETURN l.blob", {"c": foe_cid})[0])
    u1 = int(st["unrest"].get(cty_key, 0))
    check("foment_graft siphons 600d (1:1 coin conserved), raises corruption +18 & unrest +10",
          ft1 == 3000 and mn1 == 1100 and (ft1 + mn1) == tot0
          and blob1["corruption"] == 38 and blob1["corruption_x"] == 38.0 and u1 == 20,
          f"ft1={ft1} mn1={mn1} corr={blob1.get('corruption')} u1={u1}")
    # Cap at 900d
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 12000", {"t": foe_t})
    tot_c0 = 12000 + mn1
    ss._do_foment_graft(conn, st, ag, "success", d0 + 1, ss._graph(conn), foe_r)
    ft2 = int(purse.balance(conn, (purse.TITLE, foe_t)))
    mn2 = int(purse.balance(conn, (purse.TITLE, mine)))
    check("foment_graft caps siphon at 900d with exact 1:1 coin conservation",
          ft2 == 11100 and mn2 == mn1 + 900 and (ft2 + mn2) == tot_c0, f"ft2={ft2} mn2={mn2}")
    real_h = ss.h01
    ss.h01 = lambda k: 0.99 if k.startswith("spy_turn_cap|") else real_h(k)
    try:
        ss._catch_agent(conn, st, ag, ss._graph(conn), d0 + 2, pid, {}, {})
    finally:
        ss.h01 = real_h
    deed_e = _one(conn, "MATCH (d:Deed) WHERE d.kind = 'embezzlement' AND d.ref_id = $r RETURN d.id ORDER BY d.id LIMIT 1",
                  {"r": ag["id"]})
    check("foment_graft catch mints embezzlement deed", deed_e is not None, str(deed_e))
    # Blocker 5: AI foment_graft vs player writes 0 "Siphoned graft" LedgerNodes, conserves 1:1 coin,
    # and routes coin to live owner title (ignoring stale agent["title_id"]).
    ai_t = fx["ai_t"]
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 3600", {"t": mine})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1000", {"t": foe_t})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1000", {"t": ai_t})
    led_pre = len(_rows(conn, "MATCH (l:LedgerNode) WHERE l.title_id = $t AND l.lines CONTAINS 'Siphoned graft' RETURN l.id", {"t": mine}))
    ag_ai_g = dict(ag, owner_pid=foe_r, target_tid=mine, dest_fort=fx["p_fort"], home_fort=foe_fort, title_id=ai_t)
    ss._do_foment_graft(conn, st, ag_ai_g, "success", d0 + 3, ss._graph(conn), pid)
    led_post = len(_rows(conn, "MATCH (l:LedgerNode) WHERE l.title_id = $t AND l.lines CONTAINS 'Siphoned graft' RETURN l.id", {"t": mine}))
    led_d3 = len(_rows(conn, "MATCH (l:LedgerNode) WHERE l.title_id = $t AND l.day = $d AND l.lines CONTAINS 'Siphoned graft' RETURN l.id", {"t": mine, "d": d0 + 3}))
    p_after = int(purse.balance(conn, (purse.TITLE, mine)))
    foe_after = int(purse.balance(conn, (purse.TITLE, foe_t)))
    ai_after = int(purse.balance(conn, (purse.TITLE, ai_t)))
    check("Blocker 5: AI foment_graft vs player writes 0 'Siphoned graft' ledger leaks, conserves 1:1 coin, & routes to live owner title",
          led_post == led_pre and led_d3 == 0 and p_after == 3000 and foe_after == 1600 and ai_after == 1000,
          f"led={led_pre}->{led_post} d3={led_d3} mine={p_after} foe={foe_after} stale_ai={ai_after}")
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 20000", {"t": mine})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 8000", {"t": foe_t})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 8000", {"t": ai_t})


def section_4_ai_wartime_and_kill_target(conn, fx):
    print("4. AI wartime spy targeting (sabotage + Marshal/Captain kill target) & player task_target kill")
    from db import finance_engine as fe, spy_staff as ss, war_engine as we, war_leaguer as wl
    d0, pid, mine, foe_t, foe_ct, foe_fort, foe_r, ai_t, ai_r = (
        fx["d0"], fx["pid"], fx["mine"], fx["foe_t"], fx["foe_ct"], fx["foe_fort"], fx["foe_r"], fx["ai_t"], fx["ai_r"])
    _wipe_wars(conn, we, wl, d0)
    # Plant Marshal & Captain in foe_fort
    mar_f = _soul(conn, "wsab_mar_f", "Leofric Marshal", d0, foe_fort, roles=["Marshal"], martial=16, council_of=foe_r)
    cap_f = _soul(conn, "wsab_cap_f2", "Aelfric Captain", d0, foe_fort, roles=["Captain of the Guard"], martial=15)
    # Put ai_t at war with foe_t
    _craft_war(conn, we, "cb_claim", ai_t, foe_t, foe_ct, "", d0)
    g = ss._graph(conn)
    st = fe._load_state(conn)
    # Sweep mk seeds for _ai_task to verify wartime sabotage tasks + kill appear
    picked = {ss._ai_task(conn, ai_r, foe_t, g, None, st, d0, mk, {}, pid) for mk in range(1, 40)}
    kt = ss._war_kill_target(conn, foe_r, foe_fort, ai_r, 1, pid)
    check("AI wartime _ai_task selects sabotage_stores/sabotage_works/foment_graft/kill & _war_kill_target picks Marshal/Captain",
          {"sabotage_stores", "sabotage_works", "foment_graft", "kill"} <= picked and kt in (mar_f, cap_f) and kt != foe_r,
          f"picked={picked} kt={kt}")
    # Player place_agent / order_agent passing task_target for kill
    ag_cid = _soul(conn, "wsab_ag4", "Aldred Blade", d0, fx["p_fort"], roles=["Courtier"], intrigue=14)
    st["spy_agents"] = {}
    ss.appoint_from_offer(conn, pid, ag_cid, None, d0, st)
    r_pl = ss.place_agent(conn, pid, ag_cid, foe_t, "kill", d0, task_target=mar_f, state=st)
    ag = st["spy_agents"][r_pl["id"]]
    ag["state"] = "running"
    r_ord = ss.order_agent(conn, pid, ag["id"], "kill", d0 + 1, task_target=cap_f, state=st)
    check("place_agent & order_agent accept task_target for kill (enemy officer)",
          r_pl.get("ok") and ag.get("task_target_cid") == mar_f and r_ord.get("ok")
          and (ag.get("order") or {}).get("task_target_cid") == cap_f,
          f"pl={r_pl} ord={r_ord} ag_tgt={ag.get('task_target_cid')} ord_d={ag.get('order')}")
    _wipe_wars(conn, we, wl, d0)


def section_5_gate_bribery(conn, fx):
    print("5. Gate bribery: corruptible_gate_insiders, offer_gate_bribe (1:1 coin + gate_opened + refusal bribery deed), camp_action & AI")
    import war_api
    from db import plot_betray as pb, plots, purse, war_engine as we, war_leaguer as wl
    d0, pid, mine, foe_t, foe_ct, foe_fort, foe_r = (
        fx["d0"], fx["pid"], fx["mine"], fx["foe_t"], fx["foe_ct"], fx["foe_fort"], fx["foe_r"])
    _wipe_wars(conn, we, wl, d0)
    _set_today(conn, d0)
    # Plant loyal guard (+60) and corruptible porter/guard (-20, Greedy)
    loyal_g = _soul(conn, "wsab_g_loy", "Sigebert Loyal", d0, foe_fort, roles=["Guard"], traits=["Honest"])
    corr_g = _soul(conn, "wsab_g_cor", "Wulfric Greedy", d0, foe_fort, roles=["Gate Porter"], traits=["Greedy"], gold=20)
    _set_op(conn, loyal_g, foe_r, 60)
    _set_op(conn, corr_g, foe_r, -20)
    w, _ha = _make_siege(conn, we, wl, mine, foe_t, foe_ct, foe_fort, d0 - 10, extra={"invest_day": d0 - 10})
    cands = pb.corruptible_gate_insiders(conn, foe_fort, pid)
    cids = [c["cid"] for c in cands]
    check("corruptible_gate_insiders finds corruptible gatekeeper and excludes loyal high-op guard",
          corr_g in cids and loyal_g not in cids, f"cids={cids}")
    # Offensive camp surfaces bribe_gate when days >= 7 and corruptible insider exists
    _teleport_player(conn, pid, foe_fort)
    desc1 = wl.describe(conn)
    act_ids1 = [a["id"] for a in (desc1.get("camp_actions") or [])]
    check("offensive siege camp conditionally appends bribe_gate after 7d with candidate",
          act_ids1[:4] == ["send_herald", "order_storm", "send_supplies", "lift_siege"] and "bribe_gate" in act_ids1,
          str(act_ids1))
    # Refusal path: zero coin moved + bribery deed minted
    real_h = pb.h01
    pb.h01 = lambda k: 0.999
    try:
        m0 = int(purse.balance(conn, (purse.TITLE, mine)))
        g0 = int(purse.balance(conn, (purse.CHAR, corr_g)))
        ref = pb.offer_gate_bribe(conn, pid, foe_fort, 400, now_min=d0 * 1440 + 600, insider_cid=corr_g)
    finally:
        pb.h01 = real_h
    b_deed = _one(conn, "MATCH (d:Deed) WHERE d.kind = 'bribery' AND d.ref_id = $w RETURN d.id ORDER BY d.id LIMIT 1",
                  {"w": w["id"]})
    check("offer_gate_bribe refusal moves 0 coin and mints bribery deed",
          not ref.get("ok") and ref.get("refused") and int(purse.balance(conn, (purse.TITLE, mine))) == m0
          and int(purse.balance(conn, (purse.CHAR, corr_g))) == g0 and b_deed is not None,
          f"ref={ref} deed={b_deed}")
    # Acceptance via war_api.war_camp_action("bribe_gate"): 1:1 coin conserved, plot created, strike stamps gate_opened with no double pay
    pb.h01 = lambda k: 0.0
    try:
        tot0 = int(purse.balance(conn, (purse.TITLE, mine))) + int(purse.balance(conn, (purse.CHAR, corr_g)))
        acc = war_api.war_camp_action(war_api.CampActionBody(action="bribe_gate", war_id=w["id"], bribe_d=400))
        plot_id = acc.get("plot_id") or ""
        m1 = int(purse.balance(conn, (purse.TITLE, mine)))
        g1 = int(purse.balance(conn, (purse.CHAR, corr_g)))
        plots.set_state(conn, plot_id, "ripe", now_min=d0 * 1440 + 800)
        st_res = pb.strike_betray(conn, plot_id, d0 * 1440 + 900)
    finally:
        pb.h01 = real_h
    m2 = int(purse.balance(conn, (purse.TITLE, mine)))
    g2 = int(purse.balance(conn, (purse.CHAR, corr_g)))
    sg_open = we._det(we._war_now(conn, w["id"])["detail"]).get("siege") or {}
    desc2 = wl.describe(conn)
    act_ids2 = [a["id"] for a in (desc2.get("camp_actions") or [])]
    check("offer_gate_bribe via camp_action conserves 400d 1:1, stamps gate_opened on strike with 0 double-pay & hides bribe_gate",
          acc.get("ok") and plot_id and m1 == m0 - 400 and g1 == g0 + 400 and (m1 + g1) == tot0
          and st_res.get("outcome") == "gate_opened" and we.gate_open_live(sg_open)
          and m2 == m1 and g2 == g1 and "bribe_gate" not in act_ids2,
          f"acc={acc} st={st_res} coin=({m0}->{m1}->{m2}, {g0}->{g1}->{g2}) acts2={act_ids2}")
    # AI besieger weekly bribe roll (days >= 14)
    _wipe_wars(conn, we, wl, d0)
    corr_ai = _soul(conn, "wsab_g_ai", "Eadwig Gate", d0, fx["ai_fort"], roles=["Guard"], traits=["Deceitful"], gold=10)
    _set_op(conn, corr_ai, fx["ai_r"], -30)
    _make_siege(conn, we, wl, foe_t, fx["ai_t"], fx["ai_ct"], fx["ai_fort"], d0 - 20, extra={"invest_day": d0 - 20})
    real_we_h = we.h01
    we.h01 = lambda k: 0.0
    pb.h01 = lambda k: 0.0
    try:
        ai_res = wl.ai_siege_bribe_week(conn, d0)
    finally:
        we.h01 = real_we_h
        pb.h01 = real_h
    check("ai_siege_bribe_week fires AI besieger gate bribe when siege >= 14d and AI has gold",
          ai_res.get("bribes") == 1, str(ai_res))
    # Blocker 4: allied player bribing gate debits player's own chest (never AI leader's), & non-attackers rejected
    _wipe_wars(conn, we, wl, d0)
    corr_al = _soul(conn, "wsab_g_al", "Osbern Gate", d0, fx["ai_fort"], roles=["Guard"], traits=["Greedy"], gold=10)
    _set_op(conn, corr_al, fx["ai_r"], -30)
    w_al, _ha_al = _make_siege(conn, we, wl, foe_t, fx["ai_t"], fx["ai_ct"], fx["ai_fort"], d0 - 10, extra={"invest_day": d0 - 10})
    # Neutral player (not in war) must be rejected by both offer_gate_bribe & accept_gate_bribe
    pb.h01 = lambda k: 0.0
    try:
        neut_off = pb.offer_gate_bribe(conn, pid, fx["ai_fort"], 400, now_min=d0 * 1440 + 600, insider_cid=corr_al)
        neut_acc = pb.accept_gate_bribe(conn, corr_al, pid, fx["ai_fort"], 400, now_min=d0 * 1440 + 600)
        def_off = pb.offer_gate_bribe(conn, fx["ai_r"], fx["ai_fort"], 400, now_min=d0 * 1440 + 600, insider_cid=corr_al)
        def_acc = pb.accept_gate_bribe(conn, corr_al, fx["ai_r"], fx["ai_fort"], 400, now_min=d0 * 1440 + 600)
    finally:
        pb.h01 = real_h
    check("Blocker 4a: offer_gate_bribe & accept_gate_bribe reject neutral and defender callers",
          not neut_off.get("ok") and neut_acc is None and not def_off.get("ok") and def_acc is None,
          f"neut={neut_off}/{neut_acc} def={def_off}/{def_acc}")
    # Join player as attacking ally -> bribe debits player's chest (mine), NOT AI leader (foe_t)
    det_al = we._det(we._war_now(conn, w_al["id"])["detail"])
    det_al["allies"] = {"attacker": [mine], "defender": []}
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w_al["id"], "d": json.dumps(det_al)})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 5000", {"t": mine})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 8000", {"t": foe_t})
    pb.h01 = lambda k: 0.0
    try:
        al_res = pb.offer_gate_bribe(conn, pid, fx["ai_fort"], 400, now_min=d0 * 1440 + 600, insider_cid=corr_al)
    finally:
        pb.h01 = real_h
    m_al = int(purse.balance(conn, (purse.TITLE, mine)))
    f_al = int(purse.balance(conn, (purse.TITLE, foe_t)))
    g_al = int(purse.balance(conn, (purse.CHAR, corr_al)))
    check("Blocker 4b: allied player offer_gate_bribe debits player's own chest (mine), never AI leader (foe_t)",
          al_res.get("ok") and m_al == 4600 and f_al == 8000 and g_al == 410,
          f"res={al_res} mine={m_al} foe={f_al} guard={g_al}")
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 20000", {"t": mine})
    _wipe_wars(conn, we, wl, d0)


def section_6_supply_cart_raids(conn, fx):
    print("6. Covert supply-cart raids: war_leaguer surfacing, camp_action/war_api raid (-10 atk_morale), 7d cooldown")
    import war_api
    from db import econ, supply_carts as sc, war_engine as we, war_leaguer as wl
    d0, pid, mine, p_ct, p_fort, foe_t = fx["d0"], fx["pid"], fx["mine"], fx["p_ct"], fx["p_fort"], fx["foe_t"]
    _wipe_wars(conn, we, wl, d0)
    _set_today(conn, d0)
    w, _ha = _make_siege(conn, we, wl, foe_t, mine, p_ct, p_fort, d0 - 3, extra={"atk_morale": 75.0})
    _teleport_player(conn, pid, p_fort)
    cart_id = f"war_supply_cart_{w['id']}_{d0}"
    with econ.mutate(conn) as est:
        est["supply_carts"] = {cart_id: {
            "id": cart_id, "war_id": w["id"], "origin_county": fx["foe_cid"], "dest_county": fx["p_cid"],
            "grain_sacks": 12.0, "ale_casks": 2.0, "food_pd": 340, "depart_day": d0 - 1, "eta_day": d0 + 3,
            "last_day": d0 - 1, "route_counties": [[d0 - 1, fx["foe_cid"]], [d0 + 3, fx["p_cid"]]]}}
    we._save_journeys_blob(conn, [{"id": cart_id, "char_id": cart_id, "kind": sc.KIND}])
    open_res = wl.act(conn, "open")
    chip_ids = [c["id"] for c in (open_res.get("scene") or {}).get("chips") or []]
    def_desc = wl.describe(conn)
    def_cacts = [a["id"] for a in (def_desc.get("camp_actions") or [])]
    check("defensive leaguer surfaces raid_supply_carts in walls chips & WarBar camp_actions when enemy cart is in flight",
          "raid_supply_carts" in chip_ids and "raid_supply_carts" in def_cacts, f"chips={chip_ids} cacts={def_cacts}")
    real_h = we.h01
    we.h01 = lambda k: 0.0
    try:
        r1 = war_api.war_camp_action(war_api.CampActionBody(action="raid_supply_carts", war_id=w["id"]))
        r2 = war_api.war_camp_action(war_api.CampActionBody(action="raid_supply_carts", war_id=w["id"]))
    finally:
        we.h01 = real_h
    sg_after = we._det(we._war_now(conn, w["id"])["detail"])["siege"]
    carts_left = sc.active_enemy_carts(conn, w["id"])
    j_left = [j for j in we._journeys_blob(conn) if j.get("char_id") == cart_id]
    check("raid_enemy_carts destroys cart + journey, hits atk_morale -10.0, and enforces 7d cooldown",
          r1.get("ok") and r1.get("hit") and abs(float(sg_after["atk_morale"]) - 65.0) < 0.01
          and not carts_left and not j_left and not r2.get("ok"),
          f"r1={r1} r2={r2} sg={sg_after.get('atk_morale')} carts={carts_left}")
    # Blocker 3: camp_action("raid_supply_carts") rejects attacking, neutral, and outside-own-walls callers
    _wipe_wars(conn, we, wl, d0)
    w_atk, _ = _make_siege(conn, we, wl, mine, foe_t, fx["foe_ct"], fx["foe_fort"], d0 - 3)
    w_neu, _ = _make_siege(conn, we, wl, foe_t, fx["ai_t"], fx["ai_ct"], fx["ai_fort"], d0 - 3)
    with econ.mutate(conn) as est:
        est["supply_carts"] = {
            f"c_atk_{w_atk['id']}": {"id": f"c_atk_{w_atk['id']}", "war_id": w_atk["id"], "origin_county": fx["p_cid"], "dest_county": fx["foe_cid"], "grain_sacks": 10.0, "ale_casks": 2.0, "food_pd": 300, "depart_day": d0 - 1, "eta_day": d0 + 3, "last_day": d0 - 1, "route_counties": []},
            f"c_neu_{w_neu['id']}": {"id": f"c_neu_{w_neu['id']}", "war_id": w_neu["id"], "origin_county": fx["foe_cid"], "dest_county": fx["ai_cid"], "grain_sacks": 10.0, "ale_casks": 2.0, "food_pd": 300, "depart_day": d0 - 1, "eta_day": d0 + 3, "last_day": d0 - 1, "route_counties": []},
        }
    _teleport_player(conn, pid, fx["foe_fort"])
    r_atk = wl.camp_action(conn, "raid_supply_carts", war_id=w_atk["id"])
    r_neu = wl.camp_action(conn, "raid_supply_carts", war_id=w_neu["id"])
    # Also defender outside own walls rejected
    w_out, _ = _make_siege(conn, we, wl, fx["ai_t"], mine, p_ct, p_fort, d0 - 3)
    with econ.mutate(conn) as est:
        est["supply_carts"][f"c_out_{w_out['id']}"] = {"id": f"c_out_{w_out['id']}", "war_id": w_out["id"], "origin_county": fx["ai_cid"], "dest_county": fx["p_cid"], "grain_sacks": 10.0, "ale_casks": 2.0, "food_pd": 300, "depart_day": d0 - 1, "eta_day": d0 + 3, "last_day": d0 - 1, "route_counties": []}
    r_out = wl.camp_action(conn, "raid_supply_carts", war_id=w_out["id"])
    check("Blocker 3: camp_action(raid_supply_carts) rejects attacker, neutral, and outside-walls callers without burning carts",
          not r_atk.get("ok") and not r_neu.get("ok") and not r_out.get("ok")
          and bool(sc.active_enemy_carts(conn, w_atk["id"])) and bool(sc.active_enemy_carts(conn, w_neu["id"]))
          and bool(sc.active_enemy_carts(conn, w_out["id"])),
          f"atk={r_atk} neu={r_neu} out={r_out}")
    _wipe_wars(conn, we, wl, d0)


def section_7_blackmail_war_favours(conn, fx):
    print("7. Blackmail war favours: 4-key demand_options intact, refuse_muster + recall, sit_out_alliance, open_gate via intrigue_api")
    import intrigue_api
    from db import blackmail as bm, deeds, plot_betray as pb, plots, war_engine as we, war_leaguer as wl
    d0, pid, mine, foe_t, foe_ct, foe_fort, foe_r, ai_t, ai_r = (
        fx["d0"], fx["pid"], fx["mine"], fx["foe_t"], fx["foe_ct"], fx["foe_fort"], fx["foe_r"], fx["ai_t"], fx["ai_r"])
    _wipe_wars(conn, we, wl, d0)
    _set_today(conn, d0)
    now_min = d0 * 1440 + 600
    # 1) Verify demand_options 4-key contract untouched
    did = deeds.record(conn, "theft", foe_r, victim_id=ai_r, minute=now_min - 2000, teach_doers=True)
    deeds.learn(conn, pid, did, "saw", now_min - 1000, queue=False)
    opts = bm.demand_options(conn, pid, foe_r, did)
    check("blackmail.demand_options preserves exact 4-key contract (coin|silence|vote|favour)",
          set(opts.keys()) == {"coin", "silence", "vote", "favour"}, str(opts.keys()))
    # 2) refuse_muster: blocks muster for 180d + immediately recalls vassal banners from active host
    v_cid = _soul(conn, "wsab_vas", "Beorn Vassal", d0, foe_fort, roles=["Count"])
    v_tid = "title_wsab_vassal"
    _rows(conn, "MATCH (t:TitleNode {id: $t}) DETACH DELETE t", {"t": v_tid})
    pf.create_full(conn, "TitleNode", {"id": v_tid, "name": "County of Beorn", "tier": "Count", "gold": 300, "military_strength": 100})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": v_cid, "t": v_tid})
    conn.execute("MATCH (v:TitleNode {id: $v}), (l:TitleNode {id: $l}) CREATE (v)-[:DE_FACTO_VASSAL_OF]->(l)", {"v": v_tid, "l": foe_t})
    w_rm, ha_rm = _make_siege(conn, we, wl, foe_t, mine, fx["p_ct"], fx["p_fort"], d0 - 5, banners=120)
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.banners = 120, h.contributions = $c",
                 {"id": ha_rm["id"], "c": json.dumps({foe_t: 80, v_tid: 40})})
    st_bm = bm.load_state(conn)
    st_bm["favours"][f"{v_cid}|{pid}"] = {"bm_id": "bm_w1", "debtor": v_cid, "creditor": pid, "deed_id": did, "day": d0}
    bm.save_state(conn, st_bm)
    r_rm = intrigue_api.api_intrigue_call_favour(
        intrigue_api.CallFavourBody(debtor_cid=v_cid, favour_kind="refuse_muster", war_id=w_rm["id"]))
    h_after = we._hosts_of(conn, w_rm["id"])["attacker"]
    con_after = we._det(h_after.get("contributions"))
    check("redeem_favour(refuse_muster) via intrigue_api sets 180d block & immediately recalls vassal banners from active host",
          r_rm.get("ok") and r_rm.get("what") == "refuse_muster" and r_rm.get("recalled") == 40
          and int(h_after["banners"]) == 80 and v_tid not in con_after
          and bm.refuses_muster(conn, v_cid, day_ord=d0)
          and bm.refuses_muster(conn, v_cid, day_ord=d0 + 180)
          and not bm.refuses_muster(conn, v_cid, day_ord=d0 + 181),
          f"r={r_rm} banners={h_after.get('banners')} con={con_after}")
    # 3) sit_out_alliance
    st_bm = bm.load_state(conn)
    st_bm["favours"][f"{ai_r}|{pid}"] = {"bm_id": "bm_w2", "debtor": ai_r, "creditor": pid, "deed_id": did, "day": d0}
    bm.save_state(conn, st_bm)
    r_sa = intrigue_api.api_intrigue_call_favour(
        intrigue_api.CallFavourBody(debtor_cid=ai_r, favour_kind="sit_out_alliance", ally_tid=foe_t))
    check("redeem_favour(sit_out_alliance) via intrigue_api sets 180d alliance block & spends favour",
          r_sa.get("ok") and r_sa.get("what") == "sit_out_alliance"
          and bm.sits_out_alliance(conn, ai_r, day_ord=d0)
          and not bm.sits_out_alliance(conn, ai_r, day_ord=d0 + 181)
          and f"{ai_r}|{pid}" not in bm.load_state(conn)["favours"], str(r_sa))
    # 4) open_gate
    _wipe_wars(conn, we, wl, d0)
    w_og, _ha_og = _make_siege(conn, we, wl, mine, foe_t, foe_ct, foe_fort, d0 - 2)
    gk = _soul(conn, "wsab_bm_gk", "Edric Gate", d0, foe_fort, roles=["Guard"])
    st_bm = bm.load_state(conn)
    st_bm["favours"][f"{gk}|{pid}"] = {"bm_id": "bm_w3", "debtor": gk, "creditor": pid, "deed_id": did, "day": d0}
    bm.save_state(conn, st_bm)
    r_og = intrigue_api.api_intrigue_call_favour(
        intrigue_api.CallFavourBody(debtor_cid=gk, favour_kind="open_gate"))  # fort_id="" auto-resolves from debtor's fort
    gpid = r_og.get("plot_id") or ""
    p_row = plots.get_plot(conn, gpid) if gpid else None
    real_h = pb.h01
    pb.h01 = lambda k: 0.0
    try:
        if gpid:
            plots.set_state(conn, gpid, "ripe", now_min=now_min + 100)
            pb.strike_betray(conn, gpid, now_min + 200)
    finally:
        pb.h01 = real_h
    sg_og = we._det(we._war_now(conn, w_og["id"])["detail"]).get("siege") or {}
    check("redeem_favour(open_gate) calls accept_gate_bribe(bribe_d=0) -> open_gate plot -> stamps gate_opened",
          r_og.get("ok") and r_og.get("what") == "open_gate" and p_row is not None
          and p_row["aim"] == "open_gate" and int((p_row.get("detail_obj") or {}).get("bribe_d") or 0) == 0
          and we.gate_open_live(sg_og),
          f"r={r_og} sg={sg_og.get('gate_opened')}")
    # Blocker 2 regressions: day_ord=0 expiry, ineligible refuse_muster/sit_out_alliance, ally_keys guard, open_gate side/dup/open/prisoner guards
    st_bm = bm.load_state(conn)
    st_bm["war_favours"][f"{v_cid}|refuse_muster"]["until_day"] = d0 - 1
    bm.save_state(conn, st_bm)
    check("Blocker 2a: day_ord=0 does not resurrect expired war favour",
          not bm.refuses_muster(conn, v_cid, day_ord=0), "expected False for expired favour at day_ord=0")
    unlanded = _soul(conn, "wsab_unlanded", "Aldwin Courtier", d0, foe_fort, roles=["Courtier"])
    st_bm = bm.load_state(conn)
    st_bm["favours"][f"{unlanded}|{pid}"] = {"bm_id": "bm_u1", "debtor": unlanded, "creditor": pid, "deed_id": did, "day": d0}
    st_bm["favours"][f"{foe_r}|{pid}"] = {"bm_id": "bm_i1", "debtor": foe_r, "creditor": pid, "deed_id": did, "day": d0}
    bm.save_state(conn, st_bm)
    r_u_rm = bm.redeem_favour(conn, pid, unlanded, now_min=now_min, favour_kind="refuse_muster")
    r_u_sa = bm.redeem_favour(conn, pid, unlanded, now_min=now_min, favour_kind="sit_out_alliance")
    r_i_rm = bm.redeem_favour(conn, pid, foe_r, now_min=now_min, favour_kind="refuse_muster")
    favs_after = bm.load_state(conn)["favours"]
    check("Blocker 2b: refuse_muster rejects unlanded & independent; sit_out_alliance rejects unlanded — none burn favour",
          not r_u_rm.get("ok") and not r_u_sa.get("ok") and not r_i_rm.get("ok")
          and f"{unlanded}|{pid}" in favs_after and f"{foe_r}|{pid}" in favs_after,
          f"u_rm={r_u_rm} u_sa={r_u_sa} i_rm={r_i_rm}")
    # refuse_muster skips ally_keys so ally entries are never corrupted
    _wipe_wars(conn, we, wl, d0)
    w_ak, ha_ak = _make_siege(conn, we, wl, foe_t, mine, fx["p_ct"], fx["p_fort"], d0 - 3, banners=120)
    det_ak = we._det(we._war_now(conn, w_ak["id"])["detail"])
    det_ak["allies"] = {"attacker": [v_tid], "defender": []}
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w_ak["id"], "d": json.dumps(det_ak)})
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.banners = 120, h.contributions = $c, h.detail = $d",
                 {"id": ha_ak["id"], "c": json.dumps({foe_t: 80, v_tid: 40}), "d": json.dumps({"ally_keys": {v_tid: [v_tid]}})})
    st_bm = bm.load_state(conn)
    st_bm["favours"][f"{v_cid}|{pid}"] = {"bm_id": "bm_ak", "debtor": v_cid, "creditor": pid, "deed_id": did, "day": d0}
    bm.save_state(conn, st_bm)
    r_ak = bm.redeem_favour(conn, pid, v_cid, now_min=now_min, favour_kind="refuse_muster", war_id=w_ak["id"])
    ha_ak_after = we._hosts_of(conn, w_ak["id"])["attacker"]
    check("Blocker 2c: refuse_muster skips ally_keys and does not desync war allies",
          r_ak.get("ok") and r_ak.get("recalled") == 0 and int(ha_ak_after["banners"]) == 120
          and v_tid in we._det(ha_ak_after["contributions"]) and v_tid in we.war_allies(we._war_now(conn, w_ak["id"]), "attacker"),
          f"r={r_ak} b={ha_ak_after['banners']}")
    # open_gate rejects defender (self-betrayal), neutral, prisoner, already-open gate, and duplicate active plot — without burning favour
    p_gk = _soul(conn, "wsab_pgk", "Wulfstan Porter", d0, fx["p_fort"], roles=["Gate Porter"])
    ai_gk = _soul(conn, "wsab_aigk", "Osric Porter", d0, fx["ai_fort"], roles=["Gate Porter"])
    _wipe_wars(conn, we, wl, d0)
    _make_siege(conn, we, wl, foe_t, mine, fx["p_ct"], fx["p_fort"], d0 - 2)
    _make_siege(conn, we, wl, foe_t, fx["ai_t"], fx["ai_ct"], fx["ai_fort"], d0 - 2)
    w_og2, _ = _make_siege(conn, we, wl, mine, foe_t, foe_ct, foe_fort, d0 - 2)
    gk2 = _soul(conn, "wsab_bm_gk2", "Cynewulf Guard", d0, foe_fort, roles=["Guard"])
    gk3 = _soul(conn, "wsab_bm_gk3", "Leofwine Guard", d0, foe_fort, roles=["Guard"])
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:PRISONER_OF]->(t)", {"c": gk2, "t": foe_t})
    st_bm = bm.load_state(conn)
    for d_c in (p_gk, ai_gk, gk2, gk3):
        st_bm["favours"][f"{d_c}|{pid}"] = {"bm_id": f"bm_og_{d_c}", "debtor": d_c, "creditor": pid, "deed_id": did, "day": d0}
    bm.save_state(conn, st_bm)
    r_og_def = bm.redeem_favour(conn, pid, p_gk, now_min=now_min, favour_kind="open_gate")
    r_og_neu = bm.redeem_favour(conn, pid, ai_gk, now_min=now_min, favour_kind="open_gate")
    r_og_pris = bm.redeem_favour(conn, pid, gk2, now_min=now_min, favour_kind="open_gate")
    # Mark gate open -> gk3 rejected without burning; clear gate_opened -> gk3 succeeds -> gk2 (freed) rejected as duplicate plot
    det_og2 = we._det(we._war_now(conn, w_og2["id"])["detail"])
    det_og2["siege"]["gate_opened"] = {"by": gk, "plot_id": "plt_pre", "day": d0}
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w_og2["id"], "d": json.dumps(det_og2)})
    r_og_open = bm.redeem_favour(conn, pid, gk3, now_min=now_min, favour_kind="open_gate")
    det_og2["siege"].pop("gate_opened", None)
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w_og2["id"], "d": json.dumps(det_og2)})
    r_og_ok = bm.redeem_favour(conn, pid, gk3, now_min=now_min, favour_kind="open_gate")
    _rows(conn, "MATCH (c:Character {id: $c})-[r:PRISONER_OF]->(:TitleNode) DELETE r", {"c": gk2})
    r_og_dup = bm.redeem_favour(conn, pid, gk2, now_min=now_min, favour_kind="open_gate")
    favs_og = bm.load_state(conn)["favours"]
    check("Blocker 2d: open_gate rejects defender/neutral/prisoner/already-open/duplicate-plot without burning favours",
          not r_og_def.get("ok") and not r_og_neu.get("ok") and not r_og_pris.get("ok")
          and not r_og_open.get("ok") and r_og_ok.get("ok") and not r_og_dup.get("ok")
          and f"{p_gk}|{pid}" in favs_og and f"{ai_gk}|{pid}" in favs_og and f"{gk2}|{pid}" in favs_og
          and f"{gk3}|{pid}" not in favs_og,
          f"def={r_og_def} neu={r_og_neu} pris={r_og_pris} open={r_og_open} ok={r_og_ok} dup={r_og_dup}")
    _wipe_wars(conn, we, wl, d0)


def section_8_jump_equivalence(src_db, work_dir):
    print("8. Jump equivalence: spy_staff sabotage tasks N*1d == N-day jump")
    from db import finance_engine as fe, finance_works as fw, spy_staff as ss, war_engine as we, war_leaguer as wl
    snaps = []
    for mode in ("single", "jump"):
        d_dir = os.path.join(work_dir, f"sab_jmp_{mode}")
        os.makedirs(d_dir, exist_ok=True)
        dst = os.path.join(d_dir, "world.kuzu")
        shutil.copy2(src_db, dst)
        if os.path.exists(src_db + ".wal"):
            shutil.copy2(src_db + ".wal", dst + ".wal")
        tdb = kuzu.Database(dst, auto_checkpoint=False)
        tconn = kuzu.Connection(tdb)
        try:
            fx = _setup(tconn)
            d0, pid, foe_t, foe_fort, foe_cid = fx["d0"], fx["pid"], fx["foe_t"], fx["foe_fort"], fx["foe_cid"]
            _set_works(tconn, foe_cid, {"armoury": {"condition": 90}})
            _soul(tconn, "wsab_jsm", "Spy M", d0, fx["p_fort"], roles=["Spymaster"], intrigue=14, council_of=pid)
            ag_c = _soul(tconn, "wsab_jag", "Spy J", d0, fx["p_fort"], roles=["Courtier"], intrigue=14)
            st = fe._load_state(tconn)
            st["spy_agents"] = {}
            st["spy_last_day"] = d0
            ss.appoint_from_offer(tconn, pid, ag_c, None, d0, st)
            ss.place_agent(tconn, pid, ag_c, foe_t, "sabotage_works", d0, state=st)
            end = d0 + 35
            if mode == "single":
                for d in range(d0 + 1, end + 1):
                    ss.daily_step(tconn, st, d, pid)
            else:
                ss.daily_step(tconn, st, end, pid)
            cond = fw.works_of(fw._county_blob(tconn, foe_cid))["built"].get("armoury", {}).get("condition")
            ag_snap = {k: {kk: vv for kk, vv in v.items()} for k, v in st["spy_agents"].items()}
            snaps.append({"cond": cond, "agents": ag_snap, "alert": st.get("spy_alert")})
        finally:
            tconn.close()
            tdb.close()
    check("spy_staff sabotage_works 35x1d equals 1x35d jump exactly",
          snaps[0] == snaps[1], f"{snaps[0]} != {snaps[1]}")


def main():
    work_dir = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="war_sab_probe_")
    own_tmp = not bool(os.environ.get("SOVEREIGN_PROBE_WORK_DIR"))
    try:
        section_8_jump_equivalence(world_paths.db_file(), work_dir)
        db = kuzu.Database(world_paths.db_file(), auto_checkpoint=False)
        conn = kuzu.Connection(db)
        try:
            fx = _setup(conn)
            section_1_sabotage_stores(conn, fx)
            section_2_sabotage_works(conn, fx)
            section_3_foment_graft(conn, fx)
            section_4_ai_wartime_and_kill_target(conn, fx)
            section_5_gate_bribery(conn, fx)
            section_6_supply_cart_raids(conn, fx)
            section_7_blackmail_war_favours(conn, fx)
        finally:
            conn.close()
            db.close()
    finally:
        if own_tmp:
            shutil.rmtree(work_dir, ignore_errors=True)
    print(f"=== {PASS} passed, {FAIL} failed ===", flush=True)
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
