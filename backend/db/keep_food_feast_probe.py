"""keep_food_feast_probe.py — Epic S1b keep tables, cellar bottles, gated consume, drink offers/errands,
bottle pilfering, unified Great Hall feasts, /api/keep/drink & verifier blocker regressions (0 skips)."""
import datetime, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py."); sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import act_engine, dialogue_actions as dax, main  # noqa: E402
from db import (  # noqa: E402
    affect, deed_menu, drama_engine as de, econ, errand_engine as ee, feasts, finance_engine as fe,
    idle_engine as ie, keep_table as kt, probe_fixtures as pf, purse, room_items as ri,
    valet_engine as ve, venue_facts, war_engine as we, war_leaguer as wl, wardrobe,
)
from db.war_probe import _craft_war, _one, _rows, _today  # noqa: E402

PASS = FAIL = 0

def check(label, ok, detail=""):
    global PASS, FAIL
    if ok: PASS += 1; print(f"  ok    {label}")
    else: FAIL += 1; print(f"  FAIL  {label}  {detail}")

def _soul(conn, cid, name, today, loc, *, roles=None, vis=None, home="", stress=35, dead=False):
    _rows(conn, "MATCH (c:Character {id: $c}) DETACH DELETE c", {"c": cid})
    pf.create_full(conn, "Character", {
        "id": cid, "name": name, "gender": "Male", "dob": datetime.date.fromordinal(max(1, int(today) - 28 * 365)),
        "is_noble": "Noble" in (roles or ()), "is_placeholder": False, "is_dead": bool(dead),
        "roles": list(roles or ["Resident"]), "home_id": str(home or loc or ""), "health": 0 if dead else 100,
        "stress": int(stress), "gold": 500, "visible_traits": list(vis or []), "hidden_traits": [],
        "physical_traits": [], "values": [], "sexuality": "Heterosexual", "soul": "", "outfit": "", "physique": "",
    })
    if loc: conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})
    return cid

def _ensure_room(conn, keep_id, rid, name, role):
    if not _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.id", {"i": rid}):
        pf.create_full(conn, "LocationNode", {"id": rid, "name": name, "type": "Room", "z_level": 0,
                                              "blob": json.dumps({"room_role": role}, separators=(",", ":"))})
        conn.execute("MATCH (s:LocationNode {id: $s}), (r:LocationNode {id: $r}) CREATE (s)-[:CONTAINS]->(r)", {"s": keep_id, "r": rid})
    return rid

def _set_barn(conn, fort_id, *, grain=40.0, ale=5.0, wine=3.0):
    with econ.ECON_LOCK:
        est = econ.load(conn); b = econ.barn(est, fort_id); b.clear()
        if grain > 0: b["grain_sack"] = float(grain)
        if ale > 0: b["ale_cask"] = float(ale)
        if wine > 0: b["wine_cask"] = float(wine)
        econ.sync_larder(conn, est, fort_id); econ.save(conn, est)

def _clear_bottles(conn, room_id):
    for it in ri.items_in_room(conn, room_id):
        if it.get("visual_kind") in kt.BOTTLE_GOODS: ri.destroy_item(conn, it["id"])

def _set_fin(conn, **updates):
    st = fe._load_state(conn) or {}; st.update(updates); fe._save_state(conn, st)

def _setup(conn):
    we._configured["done"] = False; we.configure(conn); de.ensure_schema(conn)
    d0 = _today(conn)
    est = econ.load(conn); econ.ensure_seeded(conn, est, d0, datetime.date.fromordinal(d0)); econ.save_real(conn, est)
    pid, ptitles = we._player_and_titles(conn); ctx = we.WarContext(conn, d0)
    pc = [t for t in ptitles if ctx._title.get(t, ("",))[0] == "Count" and we._county_fort(conn, t)]
    if not pc:
        alt = next(t for t in sorted(ctx._title) if ctx._title[t][0] == "Count" and we._county_fort(conn, t))
        _rows(conn, "MATCH (:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"t": alt})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": pid, "t": alt})
        pc = [alt]; we._EVAL_CACHE.clear(); ctx = we.WarContext(conn, d0)
    fort_id, mine = we._county_fort(conn, pc[0]), (we._player_war_title(conn)[1] or ptitles[0])
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 999999", {"t": mine})
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 999999, c.health = 100", {"c": pid})
    keep_id = _one(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) "
                         "RETURN s.id ORDER BY CASE WHEN lower(s.name) CONTAINS 'keep' THEN 0 ELSE 1 END, s.id LIMIT 1", {"f": fort_id})[0]
    rooms = _rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode {type: 'Structure'})-[:CONTAINS]->(r:LocationNode {type: 'Room'}) "
                        "RETURN r.id, coalesce(r.name, ''), coalesce(r.blob, '') ORDER BY r.id", {"f": fort_id})
    _find = lambda pred: next((rid for rid, nm, raw in rooms if pred(nm.lower(), str((wardrobe._parse_blob(raw) or {}).get("room_role") or "").lower())), None)
    hall = _find(lambda nm, r: r == "great_hall" or "great hall" in nm) or _ensure_room(conn, keep_id, f"kfp_hall_{fort_id}", "Great Hall", "great_hall")
    cellar = kt.find_cellar_room(conn, fort_id) or _ensure_room(conn, keep_id, f"kfp_cellar_{fort_id}", "Wine Cellar", "wine_cellar")
    solar = _find(lambda nm, r: r == "solar" or "solar" in nm) or _ensure_room(conn, keep_id, f"kfp_solar_{fort_id}", "Lord's Solar", "solar")
    chamber = _ensure_room(conn, keep_id, f"kfp_chmb_{fort_id}", "East Bedchamber", "bedchamber")
    foe_t = foe_fort = foe_room = None
    for t in sorted({ctx.realm_top(e) for e in we._evaluators(conn) if not e.startswith("probe_")}):
        if t in (mine, ctx.realm_top(mine)) or not ctx.ruler_of(t) or ctx.ruler_of(t) == pid: continue
        fc = next((m for m in sorted(ctx.members(t)) if ctx._title.get(m, ("",))[0] == "Count" and we._county_fort(conn, m)), None)
        if fc and (ff := we._county_fort(conn, fc)) and ff != fort_id:
            fk_row = _one(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) RETURN s.id ORDER BY s.id LIMIT 1", {"f": ff})
            fk_id = fk_row[0] if fk_row else f"kfp_foe_keep_{ff}"
            if not fk_row:
                pf.create_full(conn, "LocationNode", {"id": fk_id, "name": "Rival Keep", "type": "Structure", "z_level": 0, "blob": "{}"})
                conn.execute("MATCH (f:LocationNode {id: $f}), (s:LocationNode {id: $s}) CREATE (f)-[:CONTAINS]->(s)", {"f": ff, "s": fk_id})
            foe_t, foe_fort, foe_room = t, ff, _ensure_room(conn, fk_id, f"kfp_foe_cel_{ff}", "Wine Cellar", "wine_cellar"); break
    vrow = _one(conn, "MATCH (s:LocationNode {type: 'Structure'})-[:CONTAINS]->(r:LocationNode {type: 'Room'}) "
                      "WHERE coalesce(s.blob, '') CONTAINS '\"venue_kind\"' RETURN s.id, r.id ORDER BY r.id LIMIT 1")
    if vrow: v_sid, v_room = vrow[0], vrow[1]
    else:
        v_sid, v_room = f"kfp_inn_{fort_id}", f"kfp_tap_{fort_id}"
        pf.create_full(conn, "LocationNode", {"id": v_sid, "name": "Probe Inn", "type": "Structure", "z_level": 0,
                                              "blob": json.dumps({"charter_subcategory": "Inn", "venue_kind": "tavern", "venue_grade": "tavern", "sign_name": "The Boar"})})
        conn.execute("MATCH (c:LocationNode {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:CONTAINS]->(s)", {"c": we._county_of(conn, fort_id), "s": v_sid})
        _ensure_room(conn, v_sid, v_room, "Taproom", "common_room")
    for q in ("MATCH (w:WarNode) DELETE w", "MATCH (h:HostNode) DELETE h", "MATCH (:Character)-[r:PRISONER_OF]->(:TitleNode) DELETE r"): _rows(conn, q)
    wl.clear_besieged_cache(); _set_fin(conn, active_feast={}, barn_shortfall={})
    return {"d0": d0, "now": d0 * 1440 + 720, "pid": pid, "mine": mine, "p_ct": pc[0], "foe_t": foe_t,
            "foe_fort": foe_fort, "foe_room": foe_room, "v_sid": v_sid, "v_room": v_room,
            "fort": fort_id, "keep": keep_id, "hall": hall, "cellar": cellar, "solar": solar, "chamber": chamber}

def section_1_table_state(conn, fx):
    print("1. keep_table.table_state_of: empty / rations / normal / feast + restocked-barn invariant")
    f, h, d0, now = fx["fort"], fx["hall"], fx["d0"], fx["now"]
    _set_fin(conn, active_feast={}, barn_shortfall={}); _set_barn(conn, f, grain=40.0, ale=4.0, wine=2.0)
    ts_n = kt.table_state_of(conn, f, h, now_min=now)
    check("1a normal stocked board + has_ale + has_wine", ts_n["state"] == "normal" and ts_n["has_ale"] and ts_n["has_wine"] and not ts_n["feast_active"], str(ts_n))
    _set_fin(conn, barn_shortfall={f: 3}); ts_restocked = kt.table_state_of(conn, f, h, now_min=now)
    _set_barn(conn, f, grain=1.0, ale=2.0, wine=1.0); _set_fin(conn, barn_shortfall={f: 9999}); ts_deficit = kt.table_state_of(conn, f, h, now_min=now)
    check("1b restocked barn clears stale shortfall -> normal; deficit shortfall -> rations",
          ts_restocked["state"] == "normal" and ts_deficit["state"] == "rations", f"{ts_restocked} / {ts_deficit}")
    _set_fin(conn, barn_shortfall={}); _set_barn(conn, f, grain=0.0, ale=0.0, wine=0.0); ts_e = kt.table_state_of(conn, f, h, now_min=now)
    check("1c zero food/ale/wine flips board to empty & flags False", ts_e["state"] == "empty" and not ts_e["has_ale"] and not ts_e["has_wine"], str(ts_e))
    _set_barn(conn, f, grain=30.0, ale=0.0, wine=2.0)
    _set_fin(conn, active_feast={f: {"day": d0, "tier": "customary", "occasion": "feast", "host_cid": fx["pid"], "defiant": False}})
    ts_f, ts_next = kt.table_state_of(conn, f, h, now_min=now), kt.table_state_of(conn, f, h, now_min=(d0 + 1) * 1440 + 600)
    check("1d active_feast sets feast on day & expires cleanly next day",
          ts_f["state"] == "feast" and ts_f["feast_active"] and not ts_f["has_ale"] and ts_f["has_wine"] and ts_next["state"] == "normal" and not ts_next["feast_active"])
    _set_fin(conn, active_feast={})

def section_2_thin_air_refusal(conn, fx):
    print("2. Thin-air consume refusal (act_engine._act_consume, deed_menu, dialogue_actions)")
    f, h, ch, pid, d0 = fx["fort"], fx["hall"], fx["chamber"], fx["pid"], fx["d0"]
    npc, p_row = _soul(conn, "kfp_guest", "Giles Guest", d0, ch, home=f), main.fetch_characters(conn)[0]
    _clear_bottles(conn, ch); _clear_bottles(conn, h)
    for cid in (pid, npc):
        for iid, raw in _rows(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) RETURN i.id, i.blob", {"c": cid}):
            if kt._is_bottle(wardrobe._parse_blob(raw)): ri.destroy_item(conn, iid)
    _set_barn(conn, f, grain=0.0, ale=0.0, wine=0.0)
    main.character_locations[pid] = ch; main.character_locations[npc] = ch
    check("2a _act_consume refuses eat & drink in dry non-dining chamber",
          act_engine._act_consume(conn, main, p_row, "eat").get("refused") and act_engine._act_consume(conn, main, p_row, "drink").get("refused"))
    main.character_locations[pid] = h
    check("2b _act_consume refuses eat & drink in bare/dry Great Hall",
          act_engine._act_consume(conn, main, p_row, "eat").get("refused") and act_engine._act_consume(conn, main, p_row, "drink").get("refused"))
    _set_barn(conn, f, grain=35.0, ale=3.0, wine=2.0); r_ok = act_engine._act_consume(conn, main, p_row, "eat")
    check("2c _act_consume allows eat on stocked Great Hall board", not r_ok.get("refused") and r_ok.get("consumed", {}).get("what") == "eat")
    all_c = [p_row, {"id": npc, "name": "Giles Guest", "roles": ["Resident"], "gender": "Male"}]
    main.character_locations[pid] = ch
    m_dry = deed_menu.build_deed_menu(conn, all_c[1], all_c, locations={pid: ch, npc: ch})
    v_dry = {v["properties"]["verb"]["const"] for v in deed_menu.act_variants(m_dry)}
    check("2d deed_menu omits eat always & omits drink/offer_drink when dry", not m_dry["can_drink"] and not ({"eat", "drink", "offer_drink"} & v_dry))
    dr_dry = dax.execute_structured(conn, all_c[1], {"acts": [{"verb": "drink"}, {"verb": "eat"}]}, m_dry, locations={pid: ch, npc: ch}, tag="kfp")
    check("2e execute_structured refuses NPC drink & eat with no real source/board", len(dr_dry) == 2 and all(not x.get("ok") for x in dr_dry))
    btl = kt.mint_bottle(conn, "wine_bottle", owner_cid=pid, room_id=ch, now_min=fx["now"])
    m_wet = deed_menu.build_deed_menu(conn, all_c[1], all_c, locations={pid: ch, npc: ch})
    v_wet = {v["properties"]["verb"]["const"] for v in deed_menu.act_variants(m_wet)}
    check("2f deed_menu enables drink & offer_drink (still omits eat) when real bottle present",
          m_wet["can_drink"] and "drink" in v_wet and "offer_drink" in v_wet and "eat" not in v_wet)
    ri.destroy_item(conn, btl)

def section_3_draw_cellar_stash_offer(conn, fx):
    print("3. Real draw, anti-dupe cellar bottling, solar stash, offer_drink_to & venue billing")
    f, h, cel, sol, pid, now = fx["fort"], fx["hall"], fx["cellar"], fx["solar"], fx["pid"], fx["now"]
    _clear_bottles(conn, cel); _clear_bottles(conn, sol); _clear_bottles(conn, h)
    _set_barn(conn, f, grain=30.0, ale=2.0, wine=0.0)
    check("3a seed_cellar_bottles seeds 0 bottles when wine_cask <= 0", kt.seed_cellar_bottles(conn, f, now_min=now) == [])
    a0 = econ.barn_stock(econ.load(conn), f, "ale_cask")
    d_jug = kt.draw_drink(conn, pid, h, kind="ale", source_pref="table_jug")
    check("3b draw_drink from table jug decrements ale_cask by 0.02",
          d_jug.get("ok") and abs((a0 - econ.barn_stock(econ.load(conn), f, "ale_cask")) - kt.CUP_CASK_DRAIN) < 1e-4)
    _set_barn(conn, f, grain=30.0, ale=2.0, wine=3.0)
    w_s0 = econ.barn_stock(econ.load(conn), f, "wine_cask")
    seeded = kt.seed_cellar_bottles(conn, f, now_min=now); w_s1 = econ.barn_stock(econ.load(conn), f, "wine_cask")
    seeded2 = kt.seed_cellar_bottles(conn, f, now_min=now); w_s2 = econ.barn_stock(econ.load(conn), f, "wine_cask")
    s_rows = _rows(conn, "MATCH (i:ItemNode) WHERE i.id IN $ids RETURN i.id, i.name, i.bonus, i.blob", {"ids": seeded})
    check("3c seed_cellar_bottles deducts 1/12 cask/bottle, Kuzu-clean, idempotent on repeat",
          1 <= len(seeded) <= 4 and set(seeded) == set(seeded2) and abs((w_s0 - w_s1) - len(seeded) * kt.STASH_CASK_DRAIN) < 0.02
          and abs(w_s1 - w_s2) < 1e-6 and all(r[1] is not None and r[2] is not None and r[3] is not None for r in s_rows), f"{w_s0}->{w_s1}->{w_s2}")
    _clear_bottles(conn, cel); _set_barn(conn, f, grain=30.0, ale=2.0, wine=0.10)
    once = kt.seed_cellar_bottles(conn, f, now_min=now); _clear_bottles(conn, cel); twice = kt.seed_cellar_bottles(conn, f, now_min=now)
    check("3d removing cellar bottle & re-seeding drains wine_cask and stops once dry (no dupe)",
          len(once) == 1 and twice == [] and econ.barn_stock(econ.load(conn), f, "wine_cask") < kt.STASH_CASK_DRAIN)
    _set_barn(conn, f, grain=30.0, ale=2.0, wine=3.0); kt.seed_cellar_bottles(conn, f, now_min=now)
    w0, b0_c = econ.barn_stock(econ.load(conn), f, "wine_cask"), ri.items_in_room(conn, cel)[0]["cups_left"]
    d_vat = kt.draw_drink(conn, pid, cel, kind="wine", source_pref="cellar_cask")
    check("3e source_pref='cellar_cask' drains wine_cask by 0.02 without touching cellar bottles",
          d_vat.get("ok") and d_vat.get("source") == "cellar_cask"
          and abs((w0 - econ.barn_stock(econ.load(conn), f, "wine_cask")) - kt.CUP_CASK_DRAIN) < 1e-4 and b0_c == ri.items_in_room(conn, cel)[0]["cups_left"])
    w_pre = econ.barn_stock(econ.load(conn), f, "wine_cask")
    st_r = kt.stock_solar_stash(conn, pid, sol, good_key="wine_bottle", now_min=now)
    sol_btls = [it for it in ri.items_in_room(conn, sol) if it["id"] == st_r.get("item_id")]
    check("3f stock_solar_stash draws STASH_CASK_DRAIN & places valid bottle in solar",
          st_r.get("ok") and abs((w_pre - econ.barn_stock(econ.load(conn), f, "wine_cask")) - kt.STASH_CASK_DRAIN) < 1e-4
          and len(sol_btls) == 1 and sol_btls[0]["cups_left"] == 4)
    recv, corpse = _soul(conn, "kfp_recv", "Bram Cup", fx["d0"], sol, home=f, stress=48), _soul(conn, "kfp_dead", "Dead Ned", fx["d0"], sol, home=f, dead=True)
    affect.reset_memo(); s_before, bid = affect.get_stress(conn, recv), st_r["item_id"]
    check("3g offer_drink_to refuses dead receiver and receiver absent from locations",
          not kt.offer_drink_to(conn, pid, corpse, sol, item_id=bid, locations={pid: sol, corpse: sol}, now_min=now).get("ok")
          and not kt.offer_drink_to(conn, pid, recv, sol, item_id=bid, locations={pid: sol}, now_min=now).get("ok"))
    for step in range(4):
        of = kt.offer_drink_to(conn, pid, recv, sol, item_id=bid, locations={pid: sol, recv: sol}, now_min=now + step * 5)
        if not of.get("ok"): break
    c_after = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.drink_cups, 0)", {"c": recv})[0]
    check("3h offer_drink_to counts cups, comforts receiver, destroys bottle at 0 cups",
          of.get("ok") and int(c_after) == 4 and affect.get_stress(conn, recv) < s_before and _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id", {"i": bid}) is None)
    v_cid = venue_facts._county_of(conn, fx["v_sid"])
    with econ.ECON_LOCK:
        est_v = econ.load(conn)
        if v_cid and v_cid in (est_v.get("counties") or {}):
            est_v["counties"][v_cid]["stock"]["ale_cask"] = max(10.0, float(est_v["counties"][v_cid]["stock"].get("ale_cask") or 0.0))
            econ.save(conn, est_v)
    v_guest, old_gold = _soul(conn, "kfp_vg", "Odo Tap", fx["d0"], fx["v_room"], home=f), purse.balance(conn, (purse.CHAR, pid))
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 0", {"c": pid})
    of_broke = kt.offer_drink_to(conn, pid, v_guest, fx["v_room"], locations={pid: fx["v_room"], v_guest: fx["v_room"]}, now_min=now)
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 5000", {"c": pid})
    g0, ale_v0 = purse.balance(conn, (purse.CHAR, pid)), float((econ.load(conn).get("counties") or {}).get(v_cid, {}).get("stock", {}).get("ale_cask", 0.0)) if v_cid else 0.0
    of_paid = kt.offer_drink_to(conn, pid, v_guest, fx["v_room"], locations={pid: fx["v_room"], v_guest: fx["v_room"]}, now_min=now)
    g1, ale_v1 = purse.balance(conn, (purse.CHAR, pid)), float((econ.load(conn).get("counties") or {}).get(v_cid, {}).get("stock", {}).get("ale_cask", 0.0)) if v_cid else 0.0
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": pid, "g": int(old_gold)})
    check("3i venue offer_drink_to refuses broke player, else charges coin & deducts venue stock",
          not of_broke.get("ok") and of_paid.get("ok") and of_paid.get("paid", 0) > 0 and g1 < g0 and (not v_cid or ale_v1 < ale_v0),
          f"g={g0}->{g1} ale={ale_v0}->{ale_v1}")

def section_4_errand_and_theft(conn, fx):
    print("4. errand_engine.start_fetch_drink & idle_engine Drunkard/Thief bottle pilfering")
    f, cel, sol, ch, pid, now, d0 = fx["fort"], fx["cellar"], fx["solar"], fx["chamber"], fx["pid"], fx["now"], fx["d0"]
    srv = _soul(conn, "kfp_srv", "Piers Page", d0, sol, roles=["Servant", "Page"], home=f)
    _clear_bottles(conn, cel); _clear_bottles(conn, sol); _set_barn(conn, f, grain=20.0, ale=2.0, wine=2.0)
    r_ale = ee.start_fetch_drink(conn, f, srv, pid, want="ale", locations={pid: sol, srv: sol}, events=[], now_min=now)
    r_win = ee.start_fetch_drink(conn, f, srv, pid, want="wine", locations={pid: sol, srv: sol}, events=[], now_min=now)
    check("4a start_fetch_drink delivers ale jug & wine bottle when stocked", r_ale.get("ok") and r_win.get("ok") and r_ale.get("item_id") and r_win.get("item_id"))
    _clear_bottles(conn, cel); _set_barn(conn, f, grain=20.0, ale=0.0, wine=0.0)
    r_da = ee.start_fetch_drink(conn, f, srv, pid, want="ale", locations={pid: sol, srv: sol}, now_min=now)
    r_dw = ee.start_fetch_drink(conn, f, srv, pid, want="wine", locations={pid: sol, srv: sol}, now_min=now)
    check("4b start_fetch_drink refuses honestly with dry_cellar when dry",
          not r_da.get("ok") and r_da.get("reason") == "dry_cellar" and not r_dw.get("ok") and r_dw.get("reason") == "dry_cellar")
    thief = _soul(conn, "kfp_thief", "Wat Sott", d0, ch, roles=["Resident"], vis=["Drunkard"], home=f); _clear_bottles(conn, ch)
    t_btl = kt.mint_bottle(conn, "spiced_wine", owner_cid=pid, room_id=ch, now_min=now)
    member, locs_th = {"cid": thief, "name": "Wat Sott", "roles": ["Resident"], "traits": {"Drunkard"}, "age": 28}, {thief: ch, pid: sol}
    offers = ie._crime_offers(conn, member, [member], locs_th, pid, now, heat=None)
    b_mark = next((m for m in offers.get("steal") or () if m.get("kind") == "bottle" and m.get("item_id") == t_btl), None)
    check("4c _crime_offers offers placed keep bottle to Drunkard NPC", "steal" in (offers.get("choices") or ()) and b_mark is not None)
    res_c = ie._execute_crime(conn, f, {"cid": thief, "name": "Wat Sott", "trait_names": ["Drunkard"], "age": 28},
                              {}, "steal", {"cid": b_mark["cid"]}, locs_th, pid, [], now) if b_mark else "no_mark"
    ow_after = (_one(conn, "MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN c.id", {"i": t_btl}) or [""])[0]
    blob_after = wardrobe._parse_blob(_one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": t_btl})[0]) or {}
    deed_cnt = _one(conn, "MATCH (c:Character {id: $a})-[:INVOLVED_IN]->(d:Deed {kind: 'theft', ref_id: $i}) RETURN count(d)", {"a": thief, "i": t_btl})[0]
    check("4d _execute_crime steals bottle via _steal_item, sets carried, records theft deed",
          str(res_c).startswith("steal:") and ow_after == thief and "placed" not in blob_after and blob_after.get("kept") == "carried" and int(deed_cnt) >= 1)
    ri.destroy_item(conn, t_btl)

def section_5_real_feasts(conn, fx):
    print("5. Unified Great Hall feasts (feasts.hold, war_leaguer._act_feast, stage_hall_feast, lean revel)")
    f, h, pid, d0, now = fx["fort"], fx["hall"], fx["pid"], fx["d0"], fx["now"]
    mus = _soul(conn, "kfp_mus", "Ralf Minstrel", d0, fx["keep"], roles=["Musician"], home=f, stress=45)
    stew = _soul(conn, "kfp_stew", "Ailric Steward", d0, fx["keep"], roles=["Steward"], home=f, stress=45)
    _set_barn(conn, f, grain=80.0, ale=6.0, wine=6.0); _set_fin(conn, active_feast={}, barn_shortfall={})
    main.character_locations[stew] = fx["solar"]; main.active_parley_members = {pid, stew}
    est, fin = econ.load(conn), (fe._load_state(conn) or {})
    r_f = feasts.hold(conn, pid, "customary", "feast", day=d0, econ_st=est, fin_state=fin, confirm_dearth=True)
    fe._save_state(conn, fin); econ.save(conn, est)
    parley_kept = main.character_locations.get(stew) == fx["solar"]; main.active_parley_members = set()
    hf = r_f.get("hall_feast") or {}
    ev_row = _one(conn, "MATCH (e:EventNode {id: $i}) RETURN e.template_key, e.room_id", {"i": hf.get("event_id") or ""})
    check("5a feasts.hold sets active_feast -> feast, stages Great Hall & never teleports active parley NPC",
          r_f.get("ok") and kt.table_state_of(conn, f, h, now_min=now)["state"] == "feast" and parley_kept
          and hf.get("ok") and ev_row is not None and ev_row[0] == "feast_revel" and mus in (hf.get("musicians") or ()) and bool(hf.get("crier_cid")))
    if fx["foe_fort"]:
        pre_keys = set(main.character_locations); de.stage_hall_feast(conn, fx["foe_fort"], "", "customary", "feast", d0)
        check("5b off-screen NPC stage_hall_feast does not pollute main.character_locations", set(main.character_locations) == pre_keys)
    _set_fin(conn, active_feast={}); _set_barn(conn, f, grain=80.0, ale=6.0, wine=6.0)
    w = _craft_war(conn, we, "cb_claim", fx["foe_t"], fx["mine"], fx["p_ct"], "", d0)
    we._complete_muster(conn, we.WarContext(conn, d0), w, "attacker", d0); ha = we._hosts_of(conn, w["id"])["attacker"]
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.state = 'besieging', h.loc_id = $l, h.target_loc = $l, h.banners = 500", {"id": ha["id"], "l": f})
    det = we._det(w["detail"])
    sg = {"invest_day": d0, "garrison": 30, "civ_mouths": 10, "wall_level": 2, "supply": 30, "days_left": 15, "setback": 0,
          "ration_tier": "half", "atk_morale": 75.0, "def_morale": 60.0, "recent_events": [], "stage": "castle", "target_loc": f, "target_title": fx["p_ct"]}
    det["siege"] = sg; conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w["id"], "d": json.dumps(det)}); wl.clear_besieged_cache()
    rf_def = wl._act_feast(conn, next(x for x in we.active_wars(conn) if x["id"] == w["id"]), det, sg, d0)
    ev_def = _one(conn, "MATCH (e:EventNode {id: $i}) RETURN e.detail", {"i": f"evf_{f}_{d0}_defiant"})
    check("5c besieged war_leaguer._act_feast sets defiant active_feast -> feast table & stages hall event",
          rf_def.get("ok") and kt.table_state_of(conn, f, h, now_min=now)["state"] == "feast" and ev_def is not None and '"defiant": true' in str(ev_def[0]).lower())
    ev_lean_id = f"ev_kfp_lean_{d0}"; _rows(conn, "MATCH (e:EventNode {id: $i}) DETACH DELETE e", {"i": ev_lean_id})
    de._create_beat_event(conn, f, ev_lean_id, "feast_revel", {"cid": stew, "name": "Ailric Steward"}, None, datetime.date.fromordinal(d0), None, at_abs=now, room_id=h)
    ev_obj = {"id": ev_lean_id, "template_key": "feast_revel", "subject_id": stew, "target_id": "", "abs_minute": now, "duration_min": 60, "room_id": h, "room_name": "Great Hall",
              "detail_obj": {"cast": {"a": stew, "a_name": "Ailric Steward"}, "feast_name": "Michaelmas", "congregation": [mus], "flags": {}}}
    is_lean, occ_txt = de._provision_feast_revel(conn, f, ev_obj), de.render_text(ev_obj, "occurrence")
    check("5d _provision_feast_revel downgrades to lean under siege & renders lean variant",
          is_lean and ev_obj["detail_obj"].get("rite") == "lean" and "lean commons" in occ_txt.lower(), occ_txt)
    _rows(conn, "MATCH (w:WarNode) DELETE w"); _rows(conn, "MATCH (h:HostNode) DELETE h"); wl.clear_besieged_cache(); _set_barn(conn, f, grain=0.0, ale=0.0, wine=0.0)
    ev_dry = dict(ev_obj, id=f"ev_kfp_dry_{d0}", detail_obj={"cast": {"a": stew, "a_name": "Ailric Steward"}, "feast_name": "Yule", "congregation": [mus], "flags": {}})
    de._create_beat_event(conn, f, ev_dry["id"], "feast_revel", {"cid": stew, "name": "Ailric Steward"}, None, datetime.date.fromordinal(d0), None, at_abs=now, room_id=h)
    check("5e _provision_feast_revel downgrades to lean when barn food is dry", de._provision_feast_revel(conn, f, ev_dry) and ev_dry["detail_obj"].get("lean_observance"))

def section_6_api_and_valet(conn, fx):
    print("6. POST /api/keep/drink (set parley, captive/ownership guards), GET /api/room & valet reminders")
    f, h, cel, sol, pid, d0 = fx["fort"], fx["hall"], fx["cellar"], fx["solar"], fx["pid"], fx["d0"]
    _set_fin(conn, active_feast={}, barn_shortfall={}); _set_barn(conn, f, grain=50.0, ale=4.0, wine=3.0); _clear_bottles(conn, cel); _clear_bottles(conn, sol)
    main.character_locations[pid] = cel; rm_cel = main.get_room_details()
    check("6a GET /api/room in cellar returns table_state & lazily bottles cellar wine",
          isinstance(rm_cel.get("table_state"), dict) and rm_cel["table_state"]["state"] == "normal" and any(it.get("visual_kind") in kt.BOTTLE_GOODS for it in ri.items_in_room(conn, cel)))
    w0, b0_c = econ.barn_stock(econ.load(conn), f, "wine_cask"), ri.items_in_room(conn, cel)[0]["cups_left"]
    pv = main.post_keep_drink(main.KeepDrinkRequest(action="pour_vat"))
    ss = main.post_keep_drink(main.KeepDrinkRequest(action="stock_stash", good_key="wine_bottle"))
    check("6b POST /api/keep/drink pour_vat drains cask (not cellar bottles) & stock_stash places bottle",
          pv.get("ok") and abs((w0 - econ.barn_stock(econ.load(conn), f, "wine_cask")) - (kt.CUP_CASK_DRAIN + kt.STASH_CASK_DRAIN)) < 0.02
          and b0_c == ri.items_in_room(conn, cel)[0]["cups_left"] and isinstance(pv.get("table_state"), dict) and ss.get("ok") and bool(ss.get("item_id")))
    guest = _soul(conn, "kfp_api_g", "Hugh Parley", d0, h, roles=["Servant", "Page"], home=f)
    main.character_locations[pid] = h; main.character_locations[guest] = h; main.active_parley_members = {pid, guest}
    pj, od = main.post_keep_drink(main.KeepDrinkRequest(action="pour_jug")), main.post_keep_drink(main.KeepDrinkRequest(action="offer_drink"))
    fd, bad = main.post_keep_drink(main.KeepDrinkRequest(action="fetch_drink", want="ale")), main.post_keep_drink(main.KeepDrinkRequest(action="bogus"))
    main.active_parley_members = set()
    check("6c POST /api/keep/drink pour_jug, set-parley offer_drink/fetch_drink & unknown action refusal",
          pj.get("ok") and od.get("ok") and fd.get("ok") and bool(fd.get("item_id")) and not bad.get("ok") and bad.get("reason") == "unknown_action", f"{pj} / {od} / {fd}")
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:PRISONER_OF {war_id: '', since_day: $d, ransom: 0}]->(t)", {"c": pid, "t": fx["foe_t"], "d": d0})
    cap_r = [main.post_keep_drink(main.KeepDrinkRequest(action=a)) for a in ("stock_stash", "fetch_drink", "pour_vat")]
    _rows(conn, "MATCH (:Character {id: $c})-[r:PRISONER_OF]->(:TitleNode) DELETE r", {"c": pid})
    main.character_locations[pid] = fx["foe_room"]
    for_ss, for_fd = main.post_keep_drink(main.KeepDrinkRequest(action="stock_stash", good_key="wine_bottle")), main.post_keep_drink(main.KeepDrinkRequest(action="fetch_drink", target_cid=guest, want="ale"))
    check("6d captive refuses stock_stash/fetch_drink/pour_vat & rival keep refuses stock_stash/fetch_drink",
          all(not r.get("ok") and r.get("reason") == "captive" for r in cap_r) and not for_ss.get("ok") and for_ss.get("reason") == "not_your_keep" and not for_fd.get("ok") and for_fd.get("reason") == "not_your_keep",
          f"cap={cap_r} for={for_ss}/{for_fd}")
    main.character_locations[pid] = sol; seen_why, last_why, orig_pr = {}, [""], ee.page_reminder
    ee.page_reminder = lambda c, evs, p, *a, **kw: (last_why.__setitem__(0, kw.get("why", "")) or True)
    try:
        for idx, (st_name, setup_fn) in enumerate((
            ("normal", lambda: (_set_fin(conn, active_feast={}, barn_shortfall={}), _set_barn(conn, f, grain=40.0, ale=3.0, wine=2.0))),
            ("rations", lambda: (_set_fin(conn, active_feast={}, barn_shortfall={f: 9999}), _set_barn(conn, f, grain=1.0, ale=2.0, wine=1.0))),
            ("feast", lambda: (_set_fin(conn, active_feast={f: {"day": d0 + idx, "tier": "customary", "occasion": "feast", "host_cid": pid, "defiant": False}}, barn_shortfall={}), _set_barn(conn, f, grain=40.0, ale=3.0, wine=2.0))),
            ("empty", lambda: (_set_fin(conn, active_feast={}, barn_shortfall={}), _set_barn(conn, f, grain=0.0, ale=0.0, wine=0.0))),
        )):
            setup_fn(); last_why[0] = ""
            seen_why[st_name] = last_why[0] if ve.meal_reminder_pass(conn, [], (d0 + idx) * 1440 + ve.DINNER_H * 60 + 5) else ""
    finally: ee.page_reminder = orig_pr
    check("6e valet_engine.meal_reminder_pass adapts reminder line to normal/rations/feast/empty",
          seen_why.get("normal") == ve.MEAL_FACTS["dinner"] and "lean rations" in seen_why.get("rations", "").lower()
          and "feast" in seen_why.get("feast", "").lower() and "bare" in seen_why.get("empty", "").lower(), str(seen_why))

def run():
    conn = main.conn; fx = _setup(conn)
    for fn in (section_1_table_state, section_2_thin_air_refusal, section_3_draw_cellar_stash_offer,
               section_4_errand_and_theft, section_5_real_feasts, section_6_api_and_valet): fn(conn, fx)
    print(f"\nkeep_food_feast_probe: {PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)

if __name__ == "__main__":
    run()
