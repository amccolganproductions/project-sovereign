"""war_living_garrison_probe.py — Epic W2a end-to-end living garrison, war map, ransom & siege camp probe (0 skips)."""
import datetime, json, math, os, sys

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"): print("REFUSING: SOVEREIGN_WORLD_DIR unset."); sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
import kuzu  # noqa: E402
from db import probe_fixtures as pf, world_paths  # noqa: E402
from db.war_probe import _craft_war, _one, _rows, _set_today, _teleport_player, _today  # noqa: E402
PASS = FAIL = 0
def check(label, ok, detail=""):
    global PASS, FAIL
    if ok: PASS += 1; print(f"  ok    {label}")
    else: FAIL += 1; print(f"  FAIL  {label}  {detail}")
def _char_count(conn): return int(_one(conn, "MATCH (c:Character) RETURN count(c)")[0])

def _soul(conn, cid, name, today, loc, *, age=26, noble=False, roles=None, home="", martial=8, gold=50):
    _rows(conn, "MATCH (c:Character {id: $c}) DETACH DELETE c", {"c": cid})
    pf.create_full(conn, "Character", {"id": cid, "name": name, "gender": "Male", "dob": datetime.date.fromordinal(max(1, int(today) - int(age) * 365)),
        "is_noble": bool(noble), "is_placeholder": False, "roles": list(roles or ["Resident"]), "home_id": str(home or loc or ""),
        "health": 100, "stress": 10, "gold": int(gold), "martial": int(martial), "visible_traits": [], "hidden_traits": [],
        "physical_traits": [], "values": [], "sexuality": "Heterosexual", "soul": "", "outfit": "", "physique": ""})
    if loc: conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})
    return cid

def _set_works(conn, county_id, built_map):
    row = _one(conn, "MATCH (l:LocationNode {id: $c}) RETURN l.blob", {"c": county_id})
    blob = json.loads(row[0]) if (row and row[0]) else {}; blob.setdefault("works", {})["built"] = dict(built_map)
    conn.execute("MATCH (l:LocationNode {id: $c}) SET l.blob = $b", {"c": county_id, "b": json.dumps(blob)})

def _wipe_wars(conn, we, wl, d0):
    for q in ("MATCH (w:WarNode) DELETE w", "MATCH (h:HostNode) DELETE h", "MATCH (:TitleNode)-[r:OCCUPIED_BY]->(:TitleNode) DELETE r",
              "MATCH (:TitleNode)-[r:TRUCE_WITH]->(:TitleNode) DELETE r", "MATCH (:Character)-[r:PRISONER_OF]->(:TitleNode) DELETE r"): _rows(conn, q)
    st = we._load_state(conn)
    for k in ("captivity", "leaguer", "siege_stress_day", "siege_flight_day", "siege_wants_out", "sally_tried", "ward"): st.pop(k, None)
    st["cursor"] = d0; we._save_state(conn, st); we._EVAL_CACHE.clear(); wl.clear_besieged_cache()
    from db import diplomacy as dp, dungeon, matters
    dp.save_state(conn, {"instruments": {}, "recent": {}, "pending": [], "cursor": 0}); dungeon.save_state(conn, {"p": {}, "banished": {}, "esc": {}})
    ms = matters.load_matters_state(conn); ms["war_resolved"] = {}; matters.save_matters_state(conn, ms); matters.bump_epoch()

def _make_siege(conn, we, wl, atk_t, def_t, goal_t, fort, d0, extra=None, banners=400):
    w = _craft_war(conn, we, "cb_claim", atk_t, def_t, goal_t, "", d0)
    we._complete_muster(conn, we.WarContext(conn, d0), w, "attacker", d0); ha = we._hosts_of(conn, w["id"])["attacker"]
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.state = 'besieging', h.loc_id = $l, h.target_loc = $l, h.banners = $b", {"id": ha["id"], "l": fort, "b": int(banners)})
    det = we._det(w["detail"])
    sg = {"invest_day": d0, "garrison": 40, "civ_mouths": 10, "wall_level": 2, "supply": 30, "days_left": 20, "setback": 0, "ration_tier": "full",
          "atk_morale": 75.0, "def_morale": 75.0, "recent_events": [], "stage": "castle", "target_loc": fort, "target_title": goal_t, "camp_food_pd": banners * 6}
    if extra: sg.update(extra)
    det["siege"] = sg; conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w["id"], "d": json.dumps(det)}); wl.clear_besieged_cache()
    return next(x for x in we.active_wars(conn) if x["id"] == w["id"]), ha, det, sg

def _setup(conn):
    import inventory_api, military_api, war_api
    from db import diplomacy as dp, econ, finance_engine as fe, finance_military as fmil, war_engine as we, war_leaguer as wl, workplace
    we._configured["done"] = False; we.configure(conn); war_api.configure(conn); military_api.configure(conn); inventory_api.configure(conn)
    dp.ensure_schema(conn); fe.ensure_schema(conn); workplace.ensure_schema(conn); d0 = _today(conn); _wipe_wars(conn, we, wl, d0)
    est = econ.load(conn); econ.ensure_seeded(conn, est, d0, datetime.date.fromordinal(d0)); econ.save_real(conn, est)
    pid, ptitles = we._player_and_titles(conn); mine = we._player_war_title(conn)[1] or ptitles[0]
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 99999, t.military_strength = 12000", {"t": mine})
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 10000, c.health = 100", {"c": pid}); ctx = we.WarContext(conn, d0)
    pc = [t for t in ptitles if ctx._title.get(t, ("",))[0] == "Count" and we._county_fort(conn, t)]
    if not pc:
        alt = next(t for t in sorted(ctx._title) if ctx._title[t][0] == "Count" and we._county_fort(conn, t))
        _rows(conn, "MATCH (:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"t": alt})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": pid, "t": alt})
        pc = [alt]; we._EVAL_CACHE.clear(); ctx = we.WarContext(conn, d0)
    p_ct, p_fort = pc[0], we._county_fort(conn, pc[0]); p_cid, p_top = we._county_of(conn, p_fort), ctx.realm_top(mine)
    p_room = (_one(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1", {"f": p_fort}) or [p_fort])[0]
    foes, unpacked_npc = [], None
    for t in sorted({ctx.realm_top(e) for e in we._evaluators(conn) if not e.startswith("probe_")}):
        if t in (mine, p_top) or not ctx.ruler_of(t) or ctx.ruler_of(t) == pid or ctx.strength(t) <= 0: continue
        for m in sorted(ctx.members(t)):
            if ctx._title.get(m, ("",))[0] != "Count" or not (ff := we._county_fort(conn, m)) or ff == p_fort: continue
            fcid = we._county_of(conn, ff)
            if len(foes) < 2 and all(f[0] != t for f in foes): foes.append((t, m, ff, fcid, ctx.ruler_of(t)))
            if unpacked_npc is None and not fmil._is_county_unpacked(conn, fcid): unpacked_npc = (m, m, ff, fcid, ctx.ruler_of(m) or ctx.ruler_of(t))
    if unpacked_npc is None:
        unpacked_npc = ("wlg_unp_t", "wlg_unp_t", "wlg_unp_f", "wlg_unp_c", "wlg_unp_r")
        pf.create_full(conn, "LocationNode", {"id": unpacked_npc[3], "name": "Far Moor", "type": "County", "blob": "{}"})
        pf.create_full(conn, "LocationNode", {"id": unpacked_npc[2], "name": "Far Keep", "type": "Fortification", "blob": "{}"})
        conn.execute("MATCH (c:LocationNode {id: $c}), (f:LocationNode {id: $f}) CREATE (c)-[:CONTAINS]->(f)", {"c": unpacked_npc[3], "f": unpacked_npc[2]})
        pf.create_full(conn, "TitleNode", {"id": unpacked_npc[0], "name": "County of Far Moor", "tier": "Count", "gold": 5000})
        conn.execute("MATCH (t:TitleNode {id: $t}), (c:LocationNode {id: $c}) CREATE (t)-[:CAPITAL_LOCATION]->(c)", {"t": unpacked_npc[0], "c": unpacked_npc[3]})
        _soul(conn, unpacked_npc[4], "Eadric Farlord", d0, unpacked_npc[2], noble=True, roles=["Lord"], gold=500)
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": unpacked_npc[4], "t": unpacked_npc[0]})
    _teleport_player(conn, pid, p_room)
    return {"d0": d0, "pid": pid, "mine": mine, "p_ct": p_ct, "p_fort": p_fort, "p_room": p_room, "p_cid": p_cid,
            "foe_t": foes[0][0], "foe_ct": foes[0][1], "foe_fort": foes[0][2], "foe_cid": foes[0][3], "foe_r": foes[0][4],
            "ai_t": foes[1][0], "ai_ct": foes[1][1], "ai_fort": foes[1][2], "ai_cid": foes[1][3], "ai_r": foes[1][4], "npc_u": unpacked_npc}

def section_1_hybrid_companies(conn, fx):
    print("1. Hybrid finite-soul companies, WORKS_AT bind/restore, distant NPC group & battle attrition")
    import military_api
    from db import econ, finance_engine as fe, finance_military as fmil, workplace
    d0, pid, mine, p_fort, p_cid = fx["d0"], fx["pid"], fx["mine"], fx["p_fort"], fx["p_cid"]
    _set_works(conn, p_cid, {"barracks": {"condition": 100}, "muster_yard": {"condition": 100}, "stables": {"condition": 100}})
    est = econ.load(conn); est.setdefault("barns", {}).setdefault(p_fort, {})["arms_crate"] = 20.0; econ.save_real(conn, est)
    pool0 = fmil._county_adult_pool(conn, p_cid, set(), d0, 12)
    if len(pool0) < 8:
        for i in range(8 - len(pool0)): _soul(conn, f"wlg_peasant_{i}", f"Aldwin Folk {i}", d0, p_cid, roles=["Peasant"])
        pool0 = fmil._county_adult_pool(conn, p_cid, set(), d0, 12)
    prior_cid = pool0[0]
    prior_loc = (_one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(l:LocationNode) WHERE l.id <> $f RETURN l.id ORDER BY l.id LIMIT 1", {"c": p_cid, "f": p_fort}) or [p_cid])[0]
    workplace.set_workplace(conn, prior_cid, prior_loc, role="laborer")
    fst = fe._load_state(conn); fmil.military_of(fst, mine, "Count")["companies"] = []; fe._save_state(conn, fst)
    chars0 = _char_count(conn); res = fmil.hire_company(conn, pid, mine, "spears", p_fort, d0, county_id=p_cid)
    co = res.get("company") or {}; m_cids = list(co.get("member_cids") or []); wp_after = workplace.bulk_workplaces(conn, m_cids)
    b_co = next((x for x in (military_api.build_book(conn).get("muster") or {}).get("companies") or [] if x.get("id") == co.get("id")), {})
    check("player-county hire binds adults via WORKS_AT, saves prior_works, mints 0 Characters & surfaces in military book",
          res.get("ok") and len(m_cids) > 0 and _char_count(conn) == chars0 and all(wp_after.get(c) == p_fort for c in m_cids)
          and (co.get("prior_works") or {}).get(prior_cid) == prior_loc and b_co.get("bound_count") == len(m_cids)
          and abs(float(b_co.get("readiness", -1)) - fmil.DEFAULT_READINESS) < 0.01, f"ok={res.get('ok')} bound={len(m_cids)} b_co={b_co}")
    dis = fmil.disband_company(conn, pid, mine, co["id"]); wp_rest = workplace.bulk_workplaces(conn, m_cids)
    others = [c for c in m_cids if c != prior_cid and not (co.get("prior_works") or {}).get(c)]
    check("disband restores prior_works and clears unattached WORKS_AT",
          dis.get("ok") and wp_rest.get(prior_cid) == prior_loc and all(c not in wp_rest for c in others), str((dis, wp_rest.get(prior_cid))))
    npc_t, _nct, npc_f, npc_c, npc_r = fx["npc_u"]
    _set_works(conn, npc_c, {"barracks": {"condition": 100}}); conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 99999", {"t": npc_t})
    chars_n0 = _char_count(conn); res_npc = fmil.hire_company(conn, npc_r, npc_t, "spears", npc_f, d0, county_id=npc_c); npc_co = res_npc.get("company") or {}
    check("distant unvisited NPC hire stays 1 lightweight JSON group (member_cids == []) and mints 0 Characters",
          res_npc.get("ok") and (npc_co.get("member_cids") or []) == [] and _char_count(conn) == chars_n0, str(res_npc))
    if npc_co.get("id"): fmil.disband_company(conn, npc_r, npc_t, npc_co["id"])
    res2 = fmil.hire_company(conn, pid, mine, "spears", p_fort, d0, county_id=p_cid)
    co2_id, m2_before = (res2.get("company") or {}).get("id"), list((res2.get("company") or {}).get("member_cids") or [])
    from db import dungeon
    cap_m = m2_before[0]; dungeon.capture(conn, cap_m, fx["foe_t"], d0, "battle", war_id="wlg_cap_m")
    fmil.apply_company_losses({"military": {mine: {"companies": [{"id": "tmp", "kind": "spears", "size": 1, "size_full": 1, "member_cids": [cap_m]}]}}}, mine, 1.0, conn=conn, day_ord=d0)
    cap_alive = not bool(_one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": cap_m})[0])
    dungeon.release(conn, cap_m, "probe", d0, send_home=False)
    fst = fe._load_state(conn); fmil.apply_company_losses(fst, mine, 0.35, conn=conn, day_ord=d0); fe._save_state(conn, fst)
    co2_after = next((c for c in fmil._companies(fst, mine) if c.get("id") == co2_id), None) or {}
    m2_after = list(co2_after.get("member_cids") or []); fallen = [c for c in m2_before if c not in m2_after]
    dead_map = {r[0]: bool(r[1]) for r in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, coalesce(c.is_dead, false)", {"ids": m2_before})}
    check("battle attrition kills bound souls via death_engine.kill, spares captives & prunes member_cids/prior_works",
          cap_alive and len(fallen) >= 1 and all(dead_map.get(c) for c in fallen) and all(not dead_map.get(c) for c in m2_after)
          and all(c not in (co2_after.get("prior_works") or {}) for c in fallen), f"cap_alive={cap_alive} fallen={len(fallen)} rem={len(m2_after)}")
    fx["spears_id"] = co2_id

def section_2_castle_patrols(conn, fx):
    print("2. Exterior castle guard patrols (watch scaling, dark lanterns, siege tightening, 0 mints)")
    from db import captain, schedule_model as sm, street_crowd as sc, war_engine as we, war_leaguer as wl
    d0, mine, p_fort = fx["d0"], fx["mine"], fx["p_fort"]
    rg = _soul(conn, "wlg_room_g", "Wulf Roomguard", d0, fx["p_room"], roles=["Guard"], home="", martial=9)
    conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = ''", {"c": rg})
    elig = captain.drill_eligible_guards(conn, p_fort)
    if len(elig) < 5:
        for i in range(5 - len(elig)): _soul(conn, f"wlg_guard_{i}", f"Osric Guard {i}", d0, p_fort, roles=["Guard"], home=p_fort, martial=9)
        elig = captain.drill_eligible_guards(conn, p_fort)
    elig_ids, chars0, counts = {g[0] for g in elig}, _char_count(conn), {}
    for lvl in ("lax", "steady", "hard"):
        captain.set_watch(conn, mine, lvl); counts[lvl] = captain.castle_patrol_posts(conn, p_fort, now_min=d0 * 1440 + 600)
    night_hard = captain.castle_patrol_posts(conn, p_fort, now_min=d0 * 1440 + 23 * 60)
    check("watch scales Guards (incl. 2-hop Room guards) lax <= steady <= hard, dark hard lantern=True, 0 mints",
          rg in elig_ids and len(counts["lax"]) <= len(counts["steady"]) <= len(counts["hard"]) and len(counts["hard"]) > len(counts["lax"])
          and all(p["cid"] in elig_ids and p["post"] in captain.CASTLE_PATROL_POSTS and not p["lantern"] for p in counts["hard"])
          and all(p["dark"] and p["lantern"] and p["activity"] == "Walking the watch" for p in night_hard) and _char_count(conn) == chars0,
          f"rg={rg in elig_ids} n={[len(counts[k]) for k in ('lax', 'steady', 'hard')]}")
    g_sample = night_hard[0]; _set_today(conn, d0); conn.execute("MATCH (g:GameState) SET g.current_time = $t", {"t": 23 * 60}); sm.reset_errand_memo()
    sched = sm.resolve_schedule(conn, g_sample["cid"], roles=["Guard"])
    lay = {"name": "Probe Keep", "kind": "castle_grounds", "size": 120, "buildings": [
        {"name": "Outer Gatehouse", "x": 60, "z": 22, "w": 12, "d": 10}, {"name": "North Curtain Wall", "x": 60, "z": 100, "w": 20, "d": 6},
        {"name": "East Tower", "x": 100, "z": 60, "w": 8, "d": 8}, {"name": "West Tower", "x": 20, "z": 60, "w": 8, "d": 8}]}
    p0, p1 = sc.castle_patrol_point(lay, g_sample["cid"], g_sample["post"], d0 * 1440 + 1439), sc.castle_patrol_point(lay, g_sample["cid"], g_sample["post"], (d0 + 1) * 1440)
    jump = math.hypot(p1[0] - p0[0], p1[1] - p0[1]) if (p0 and p1) else 999.0
    check("schedule_model resolves castle patrol post+lantern & street_crowd.castle_patrol_point is midnight-continuous",
          bool(sched and sched.get("outdoor") and sched.get("patrol") and sched.get("post") == g_sample["post"] and sched.get("lantern"))
          and p0 is not None and p1 is not None and jump < 12.0, f"sched={sched} jump={jump:.2f}")
    captain.set_watch(conn, mine, "lax"); _make_siege(conn, we, wl, fx["foe_t"], mine, fx["p_ct"], p_fort, d0)
    sg_posts = captain.castle_patrol_posts(conn, p_fort, now_min=d0 * 1440 + 23 * 60)
    check("under siege patrols tighten onto gatehouse/wall_walk only, lift count & carry lanterns after dark, 0 mints",
          len(sg_posts) >= len(counts["hard"]) and all(p["besieged"] and p["post"] in ("gatehouse", "wall_walk") and p["lantern"] for p in sg_posts)
          and _char_count(conn) == chars0, f"n={len(sg_posts)} posts={[p['post'] for p in sg_posts]}")
    _wipe_wars(conn, we, wl, d0)

def section_3_drill_progression(conn, fx):
    print("3. Real drill progression (OI-2380): readiness, company_edge & 5-group Martial growth")
    from db import finance_engine as fe, finance_military as fmil, knights, skills
    d0, pid, mine, p_fort = fx["d0"], fx["pid"], fx["mine"], fx["p_fort"]; _teleport_player(conn, pid, p_fort)
    hk = _soul(conn, "wlg_knight", "Sir Leofric", d0, p_fort, noble=True, roles=["Household Knight"], home=p_fort, martial=9)
    _soul(conn, "wlg_squire", "Bram Squire", d0, p_fort, roles=["Squire"], home=p_fort, martial=7)
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 8", {"c": pid})
    fst = fe._load_state(conn); m = fmil.military_of(fst, mine, "Count"); m["drill"] = "hard"
    fst.setdefault("knights", {}).setdefault(mine, {})[hk] = {"duty": "hall", "hired_day": d0 - 30}; fe._save_state(conn, fst)
    r0, e0 = float(m["companies"][0].get("readiness", fmil.DEFAULT_READINESS)), fmil.company_edge(fst, mine)
    fmil.step_company_readiness(m); fmil.step_company_readiness(m); r2, e2 = float(m["companies"][0]["readiness"]), fmil.company_edge(fst, mine)
    m["drill"] = "none"
    for _ in range(12): fmil.step_company_readiness(m)
    r_dec = float(m["companies"][0]["readiness"])
    check("hard drill lifts company readiness & company_edge; 'none' decays readiness back to 0.25 floor",
          r2 > r0 and e2 > e0 and abs(r_dec - fmil.DEFAULT_READINESS) < 1e-6, f"r={r0}->{r2}->{r_dec} e={e0}->{e2}")
    m["drill"] = "hard"; fe._save_state(conn, fst)
    hit, learned = {k: 0 for k in ("knights", "guards", "squires", "companies", "player")}, False
    for mo in range(1, 140):
        bg = (knights.knights_growth_month(conn, mine, state=fst, day_ord=d0 + mo * 31).get("by_group") or {})
        for k in hit: hit[k] += len(bg.get(k) or ())
        if bg.get("knights") and skills.knows_skill(conn, pid, hk, "martial"): learned = True
        if all(hit[k] > 0 for k in hit) and learned: break
    check("monthly hard drill grows Martial across knights/guards/squires/bound company/player & teaches player (OI-2380)",
          all(hit[k] > 0 for k in hit) and learned, f"hit={hit} learned={learned}")

def section_4_starter_horse_and_stables(conn, fx):
    print("4. Tracked starter horse (Law #10, latched, kit-safe) & stables 15% horse upkeep discount")
    import inventory_api, military_api
    from db import finance_engine as fe, finance_military as fmil, stables
    d0, pid, mine, p_fort, p_cid = fx["d0"], fx["pid"], fx["mine"], fx["p_fort"], fx["p_cid"]
    for h in stables.horses_of(conn, pid): conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": h["item_id"]})
    fst = fe._load_state(conn); (fst.get("starter_horse_granted") or {}).pop(pid, None); fe._save_state(conn, fst)
    r1, r2 = stables.ensure_starter_horse(conn, pid), stables.ensure_starter_horse(conn, pid)
    hrow = _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id, i.name, i.bonus, i.blob", {"i": r1["item_id"]})
    conn.execute("MATCH (c:Character {id: $p})-[r:OWNS_ITEM]->(i:ItemNode) WHERE i.id <> $h DELETE r", {"p": pid, "h": r1["item_id"]})
    inventory_api._ensure_starter_kit(pid); has_signet = any(it["name"].startswith("Signet Ring") for it in inventory_api._items_of(pid))
    conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": r1["item_id"]}); r3 = stables.ensure_starter_horse(conn, pid)
    check("ensure_starter_horse seeds 1 Law-#10-clean riding_horse once, never blocks starter kit & latch prevents respawn",
          r1["ok"] and r1["seeded"] and hrow is not None and all(v is not None for v in hrow) and json.loads(hrow[3]).get("good_key") == "riding_horse"
          and has_signet and not r2["seeded"] and r2["reason"] == "already_granted" and not r3["seeded"] and r3["reason"] == "already_granted"
          and not stables.horses_of(conn, pid), f"r1={r1} r2={r2} r3={r3} signet={has_signet}")
    if fx.get("spears_id"): fmil.disband_company(conn, pid, mine, fx["spears_id"])
    _set_works(conn, p_cid, {"barracks": {"condition": 100}, "muster_yard": {"condition": 100}, "stables": {"condition": 100}})
    rh = fmil.hire_company(conn, pid, mine, "horse", p_fort, d0, county_id=p_cid); hc = rh.get("company") or {}
    w_with = fmil.company_wage(hc, fmil._company_has_stables(conn, mine, hc)) if hc.get("kind") else -1
    c_with = next((x for x in military_api.title_companies_view(conn, mine, fe._load_state(conn))[1] if x.get("id") == hc.get("id")), {})
    _set_works(conn, p_cid, {"barracks": {"condition": 100}, "muster_yard": {"condition": 100}, "stables": {"condition": 0}})
    w_no = fmil.company_wage(hc, fmil._company_has_stables(conn, mine, hc)) if hc.get("kind") else -1
    c_no = next((x for x in military_api.title_companies_view(conn, mine, fe._load_state(conn))[1] if x.get("id") == hc.get("id")), {})
    check("built stables gives 15% horse-company upkeep discount (255d vs 300d) and forwards has_stables",
          rh.get("ok") and w_with == 255 and w_no == 300 and c_with.get("has_stables") is True and c_no.get("has_stables") is False,
          f"rh={rh} with={w_with}/{c_with.get('has_stables')} no={w_no}/{c_no.get('has_stables')}")
    _set_works(conn, p_cid, {"barracks": {"condition": 100}, "muster_yard": {"condition": 100}, "stables": {"condition": 100}})

def section_5_zero_omniscience_war_map(conn, fx):
    print("5. Zero-omniscience War Map (OI-3040/3042): foreign isolation, age-stamped sightings & read-only GET")
    import war_api
    from db import econ, poi_reports as pr, war_engine as we, war_leaguer as wl
    d0, pid, mine, p_cid, foe_cid, ai_cid = fx["d0"], fx["pid"], fx["mine"], fx["p_cid"], fx["foe_cid"], fx["ai_cid"]
    _wipe_wars(conn, we, wl, d0); _set_today(conn, d0); pr.save_reports(conn, {}); _teleport_player(conn, pid, fx["p_room"])
    wf, fh, _det, _sg = _make_siege(conn, we, wl, fx["foe_t"], fx["ai_t"], fx["ai_ct"], fx["ai_fort"], d0)
    est = econ.load(conn)
    est.setdefault("supply_carts", {})["wlg_foreign_cart"] = {
        "id": "wlg_foreign_cart", "war_id": wf["id"], "origin_county": foe_cid, "dest_county": ai_cid, "dest_fort": fx["ai_fort"],
        "depart_day": d0, "eta_day": d0 + 4, "route_counties": [[d0, foe_cid], [d0 + 2, ai_cid]]}
    econ.save_real(conn, est)
    raw0 = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.poi_reports, '')")[0]
    snap0, snap0_direct = war_api.war_map(), pr.war_map_snapshot(conn, pid, day_ord=d0)
    raw1 = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.poi_reports, '')")[0]
    check("foreign wars/hosts/sieges/supply carts never leak & GET /api/war/map is strictly read-only",
          snap0 == snap0_direct and foe_cid not in snap0["counties"] and ai_cid not in snap0["counties"]
          and not any(s.get("war_id") == wf["id"] or s["county_id"] in (foe_cid, ai_cid) for s in snap0["sightings"]) and raw0 == raw1,
          f"counties={list(snap0['counties'])} sights={snap0['sightings']}")
    _craft_war(conn, we, "cb_claim", mine, fx["foe_t"], fx["foe_ct"], "", d0)
    own_c = pr.war_map_snapshot(conn, pid, day_ord=d0)["counties"].get(p_cid) or {}
    check("player's own/current county shows live war status at age_days == 0",
          own_c.get("status") == "own_war" and own_c.get("age_days") == 0 and own_c.get("source") == "self", str(own_c))
    pr.record_war_sighting(conn, pid, fx["foe_fort"], "scout", "host", "Foe host sighted near border.",
                           day_ord=d0, war_id=wf["id"], county_id=foe_cid, label="Host of Foe", extra={"host_id": fh["id"]})
    snap_d0 = pr.war_map_snapshot(conn, pid, day_ord=d0)
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.loc_id = $l", {"id": fh["id"], "l": fx["ai_fort"]})
    stale = [s for s in pr.war_map_snapshot(conn, pid, day_ord=d0 + 4)["sightings"] if s.get("war_id") == wf["id"] and s["kind"] == "host"]
    pr.record_war_sighting(conn, pid, fx["ai_fort"], "courier", "host", "Courier reports host moved to siege.",
                           day_ord=d0 + 4, war_id=wf["id"], county_id=ai_cid, label="Host of Foe", extra={"host_id": fh["id"]})
    fresh = [s for s in pr.war_map_snapshot(conn, pid, day_ord=d0 + 4)["sightings"] if s.get("war_id") == wf["id"] and s["kind"] == "host"]
    check("record_war_sighting renders age-stamped scout/courier intel & preserves stale position until updated",
          any(s["loc_id"] == fx["foe_fort"] and s["age_days"] == 0 and s["source"] == "scout" for s in snap_d0["sightings"])
          and len(stale) == 1 and stale[0]["loc_id"] == fx["foe_fort"] and stale[0]["age_days"] == 4
          and len(fresh) == 1 and fresh[0]["loc_id"] == fx["ai_fort"] and fresh[0]["age_days"] == 0 and fresh[0]["source"] == "courier",
          f"stale={stale} fresh={fresh}")
    est = econ.load(conn); (est.get("supply_carts") or {}).pop("wlg_foreign_cart", None); econ.save_real(conn, est)

def section_6_captivity_and_ransom(conn, fx):
    print("6. Captivity/Ransom: captivity_card, war_alert_summary, military_api seam & 1:1 coin conservation")
    import military_api, war_api
    from db import dungeon, purse, war_engine as we, war_leaguer as wl
    d0, pid, mine, foe_t, foe_r = fx["d0"], fx["pid"], fx["mine"], fx["foe_t"], fx["foe_r"]
    _wipe_wars(conn, we, wl, d0); _set_today(conn, d0)
    def _imprison(ransom=400):
        dungeon.capture(conn, pid, foe_t, d0, "battle", war_id="wlg_cap", ransom=ransom)
        st = we._load_state(conn); st["captivity"] = {"war_id": "wlg_cap", "captor_top": foe_t, "since_day": d0, "until_day": d0 + 30}; we._save_state(conn, st)
    _imprison(400); conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 100", {"c": pid})
    conn.execute("MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) SET t.gold = 100", {"c": pid})
    card, alert = war_api.captivity_card(conn), war_api.war_alert_summary(conn)
    book_cap = (military_api.build_book(conn).get("wars") or {}).get("captivity")
    bp, bt = war_api.war_pay_ransom(war_api.PayRansomBody(source="personal")), war_api.war_pay_ransom(war_api.PayRansomBody(source="treasury"))
    check("captivity_card, war_alert_summary, military_api seam & short-coin refusal move 0 coin",
          bool(card) and card["captor_cid"] == foe_r and card["ransom_pence"] == 400 and card["days_left_deadline"] == 30
          and not card["can_pay_personal"] and not card["can_pay_treasury"] and alert["captive"] and bool(alert["headline"])
          and book_cap == card and not bp["ok"] and not bt["ok"] and purse.balance(conn, (purse.CHAR, pid)) == 100
          and war_api.captivity_card(conn) is not None, f"card={card} bad={(bp, bt)}")
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 1000", {"c": pid})
    all_pt = [r[0] for r in _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id ORDER BY t.id", {"c": pid})]
    purses = ((purse.CHAR, pid), (purse.CHAR, foe_r)) + tuple((purse.TITLE, t) for t in all_pt)
    t0, fg0 = sum(purse.balance(conn, p) for p in purses), purse.balance(conn, (purse.CHAR, foe_r))
    rp = war_api.war_pay_ransom(war_api.PayRansomBody(source="personal"))
    st_stale = we._load_state(conn); st_stale["captivity"] = {"war_id": "wlg_cap", "captor_top": foe_t, "since_day": d0, "until_day": d0 + 10}; we._save_state(conn, st_stale)
    r_dbl = war_api.war_pay_ransom(war_api.PayRansomBody(source="personal"))
    check("personal purse ransom conserves coin 1:1, releases & stale captivity without PRISONER_OF cannot double-charge",
          rp["ok"] and sum(purse.balance(conn, p) for p in purses) == t0 and purse.balance(conn, (purse.CHAR, pid)) == 600
          and purse.balance(conn, (purse.CHAR, foe_r)) == fg0 + 400 and war_api.captivity_card(conn) is None
          and not war_api.war_alert_summary(conn)["captive"] and not r_dbl["ok"] and dungeon.edge_of(conn, pid) is None, str((rp, r_dbl)))
    _imprison(400); conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 50", {"c": pid})
    conn.execute("MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) SET t.gold = 0", {"c": pid})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1200", {"t": mine})
    t1, fg1 = sum(purse.balance(conn, p) for p in purses), purse.balance(conn, (purse.CHAR, foe_r))
    rt = war_api.war_pay_ransom(war_api.PayRansomBody(source="treasury"))
    check("county treasury ransom conserves coin 1:1 and releases player cleanly",
          rt["ok"] and sum(purse.balance(conn, p) for p in purses) == t1 and purse.balance(conn, (purse.TITLE, mine)) == 800
          and purse.balance(conn, (purse.CHAR, foe_r)) == fg1 + 400 and war_api.captivity_card(conn) is None and dungeon.edge_of(conn, pid) is None, str(rt))

def section_7_war_council_matters(conn, fx):
    print("7. War Council Matters (matters.py): 4 deduped matters, no distant/read-only leak & captive gate")
    from db import dungeon, econ, matters, poi_reports as pr, purse, sites, war_engine as we, war_leaguer as wl
    d0, pid, mine, p_fort = fx["d0"], fx["pid"], fx["mine"], fx["p_fort"]
    _wipe_wars(conn, we, wl, d0); _set_today(conn, d0); pr.save_reports(conn, {})
    held_c = set(sites.counties_held(conn, pid))
    near_c = held_c | {str(r[0]) for r in _rows(conn, "MATCH (c:LocationNode)-[:BORDERS]-(a:LocationNode) WHERE c.id IN $ids AND a.type = 'County' RETURN DISTINCT a.id", {"ids": sorted(held_c)})}
    far_f = next((r[0] for r in _rows(conn, "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(f:LocationNode {type: 'Fortification'}) RETURN f.id, c.id ORDER BY f.id") if r[1] not in near_c), fx["npc_u"][2])
    w_far = _craft_war(conn, we, "cb_claim", fx["foe_t"], mine, fx["p_ct"], "", d0)
    we._complete_muster(conn, we.WarContext(conn, d0), w_far, "attacker", d0); ha_far = we._hosts_of(conn, w_far["id"])["attacker"]
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.state = 'camped', h.loc_id = $l, h.banners = 200", {"id": ha_far["id"], "l": far_f})
    matters.bump_epoch(); m_far, _, _ = matters.build(conn, pid, write=True)
    far_clean = (not any(x["kind"] == "war_host_approach" for x in m_far)) and not ((pr.load_reports(conn).get(pid) or {}).get("_war") or {}).get("sightings")
    _wipe_wars(conn, we, wl, d0); pr.save_reports(conn, {})
    w, _ha, _det, _sg = _make_siege(conn, we, wl, fx["foe_t"], mine, fx["p_ct"], p_fort, d0)
    we._complete_muster(conn, we.WarContext(conn, d0), w, "defender", d0); hd = we._hosts_of(conn, w["id"])["defender"]
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.state = 'camped', h.banners = 250", {"id": hd["id"]})
    est = econ.load(conn); est.setdefault("hosts", {})[hd["id"]] = {"hungry_weeks": 2}; est["supply_carts"] = {}; econ.save_real(conn, est)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 270", {"t": mine}); matters.bump_epoch()
    m_ok, _, _ = matters.build(conn, pid, write=False); ro_clean = not ((pr.load_reports(conn).get(pid) or {}).get("_war") or {}).get("sightings")
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 50", {"t": mine}); conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 5000", {"c": pid}); matters.bump_epoch()
    m1, _, _ = matters.build(conn, pid, write=True); m2, _, _ = matters.build(conn, pid, write=True)
    want = ("war_siege_home", "war_host_approach", "war_host_supply", "war_chest_empty")
    c1, c2 = {k: sum(1 for x in m1 if x["kind"] == k) for k in want}, {k: sum(1 for x in m2 if x["kind"] == k) for k in want}
    war_rep, cm = (pr.load_reports(conn).get(pid) or {}).get("_war") or {}, next((x for x in m1 if x["kind"] == "war_chest_empty"), None)
    dungeon.capture(conn, pid, fx["foe_t"], d0, "battle", war_id=w["id"]); act_cap = matters.act(conn, pid, cm["id"], "war_fund_chest") if cm else {"ok": True}
    dungeon.release(conn, pid, "probe", d0, send_home=False); act_r = matters.act(conn, pid, cm["id"], "war_fund_chest") if cm else {"ok": False}
    check("4 deduped War Council matters, no distant/write=False leak, captive refusal, stables wage & verb action",
          far_clean and ro_clean and not act_cap.get("ok") and not any(x["kind"] == "war_chest_empty" for x in m_ok)
          and all(c1[k] == 1 and c2[k] == 1 for k in want) and bool(war_rep.get("sightings"))
          and act_r.get("ok") and purse.balance(conn, (purse.TITLE, mine)) == 255,
          f"far={far_clean} ro={ro_clean} cap={act_cap} c1={c1} act={act_r}")

def section_8_offensive_siege_camp(conn, fx):
    print("8. Offensive Siege Camp Lane: mode='offensive', defensive priority & all 4 camp_action verbs")
    import war_api
    from db import econ, war_engine as we, war_leaguer as wl
    d0, pid, mine, foe_fort, foe_t, foe_ct = fx["d0"], fx["pid"], fx["mine"], fx["foe_fort"], fx["foe_t"], fx["foe_ct"]
    _wipe_wars(conn, we, wl, d0); _set_today(conn, d0); conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 50000", {"t": mine})
    w_off, _ha, _det, _sg = _make_siege(conn, we, wl, mine, foe_t, foe_ct, foe_fort, d0 - 80,
                                        extra={"invest_day": d0 - 80, "setback": 0, "camp_food_pd": 800})
    _teleport_player(conn, pid, foe_fort); desc = wl.describe(conn)
    check("war_leaguer.describe returns mode='offensive' with all 4 camp_actions at attacker's siege camp",
          desc.get("live") and desc.get("mode") == "offensive" and desc.get("phase") == "camp_siege"
          and [a["id"] for a in (desc.get("camp_actions") or [])] == ["send_herald", "order_storm", "send_supplies", "lift_siege"], str(desc))
    w_def, _, _, _ = _make_siege(conn, we, wl, fx["ai_t"], mine, fx["p_ct"], fx["p_fort"], d0); desc_prio = wl.describe(conn)
    conn.execute("MATCH (w:WarNode {id: $id}) DELETE w", {"id": w_def["id"]}); wl.clear_besieged_cache()
    check("defensive leaguer at own walls outranks offensive siege camp", desc_prio.get("live") and desc_prio.get("mode") == "defensive", str(desc_prio))
    est = econ.load(conn); est.setdefault("counties", {}).setdefault(fx["p_cid"], {}).setdefault("stock", {}).update({"grain_sack": 80.0, "ale_cask": 20.0})
    est["supply_carts"] = {}; econ.save_real(conn, est)
    r_her = war_api.war_camp_action(war_api.CampActionBody(action="send_herald", war_id=w_off["id"]))
    r_stm = war_api.war_camp_action(war_api.CampActionBody(action="order_storm", war_id=w_off["id"]))
    r_stm2 = war_api.war_camp_action(war_api.CampActionBody(action="order_storm", war_id=w_off["id"]))
    r_sup = war_api.war_camp_action(war_api.CampActionBody(action="send_supplies", war_id=w_off["id"]))
    det_mid = we._det(next(x for x in we.active_wars(conn) if x["id"] == w_off["id"])["detail"])
    carts_now = [c for c in (econ.load(conn).get("supply_carts") or {}).values() if isinstance(c, dict) and c.get("war_id") == w_off["id"]]
    r_lft = war_api.war_camp_action(war_api.CampActionBody(action="lift_siege", war_id=w_off["id"])); desc_after = wl.describe(conn)
    check("all 4 POST /api/war/camp_action verbs work (herald, storm + same-day guard, supplies -> cart, lift_siege -> cleared)",
          r_her.get("ok") and r_stm.get("ok") and not r_stm2.get("ok") and int((det_mid.get("assault_pending") or {}).get("day") or 0) == d0
          and r_sup.get("ok") and len(carts_now) == 1 and r_lft.get("ok") and not desc_after.get("live"),
          f"her={r_her} stm={r_stm}/{r_stm2} sup={r_sup} carts={len(carts_now)} lft={r_lft} after={desc_after}")

def main():
    db = kuzu.Database(world_paths.db_file(), auto_checkpoint=False); conn = kuzu.Connection(db)
    try:
        fx = _setup(conn)
        for fn in (section_1_hybrid_companies, section_2_castle_patrols, section_3_drill_progression, section_4_starter_horse_and_stables,
                   section_5_zero_omniscience_war_map, section_6_captivity_and_ransom, section_7_war_council_matters, section_8_offensive_siege_camp): fn(conn, fx)
    finally: conn.close(); db.close()
    print(f"=== {PASS} passed, {FAIL} failed ==="); sys.exit(1 if FAIL else 0)

if __name__ == "__main__": main()
