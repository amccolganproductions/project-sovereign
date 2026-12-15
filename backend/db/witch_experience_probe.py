"""witch_experience_probe.py — world-agnostic integration probe for Witch Experience & Wild POIs (A-E)."""
import datetime, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py."); sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main as _m  # noqa: E402
import act_engine, deeds_api, dialogue_dynamic_ext as ddx, dialogue_prompts as dp, scene_context, tick_engine, world_clock  # noqa: E402
from db import (  # noqa: E402
    books, challenge, clergy_gen, conditions, crime_actions as ca, death_engine, deed_menu as dm, deeds, familiarity,
    generate_on_demand as god, justice_engine as je, name_knowledge as nk, needs, officer_missions as om, open_country as oc,
    outfit_catalogue as OC, outfit_store, probe_fixtures as pf, religion, room_items as RI, search, skills, sneak_state,
    span_engine, station_jobs as sj, temp_traits_engine as tte, virtues, wardrobe, wild_menu as wm, witch_craft as wc,
    witch_law as wl, witch_pois as wp, witch_social as ws, workplace, world_paths,
)

PASS, FAIL, DOB_ADULT = 0, 0, datetime.date(1038, 4, 5)

def check(label, ok, detail=""):
    global PASS, FAIL
    if ok: PASS += 1; print(f"  ok    {label}")
    else: FAIL += 1; print(f"  FAIL  {label}  {detail}")

def _rows(conn, q, p=None):
    res, out = conn.execute(q, p or {}), []
    while res.has_next(): out.append(res.get_next())
    return out

def _one(conn, q, p=None): r = _rows(conn, q, p); return r[0] if r else None
def _set_clock(conn, d, minute=540): conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t", {"d": d, "t": int(minute)})

def _moon_days(base=datetime.date(1066, 7, 1)):
    return (next(base + datetime.timedelta(days=k) for k in range(45) if world_clock.moon_illum(base + datetime.timedelta(days=k)) >= 0.85),
            next(base + datetime.timedelta(days=k) for k in range(45) if world_clock.moon_illum(base + datetime.timedelta(days=k)) < 0.35))

def _loc(conn, lid, name, ltype, blob=None, parent=None):
    conn.execute("MATCH (l:LocationNode {id: $i}) DETACH DELETE l", {"i": lid})
    pf.create_full(conn, "LocationNode", {"id": lid, "name": name, "type": ltype, "blob": json.dumps(blob) if isinstance(blob, dict) else str(blob or "")})
    if parent: conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) CREATE (p)-[:CONTAINS]->(c)", {"p": parent, "c": lid})

def _county(conn, cid, tid, rel_id, name, *, head=False):
    _loc(conn, cid, name, "County"); conn.execute("MATCH (t:TitleNode {id: $t}) DETACH DELETE t", {"t": tid})
    pf.create_full(conn, "TitleNode", {"id": tid, "name": f"County of {name}", "tier": "Count"})
    conn.execute("MATCH (t:TitleNode {id: $t}), (c:LocationNode {id: $c}) CREATE (t)-[:CAPITAL_LOCATION]->(c)", {"t": tid, "c": cid})
    conn.execute("MATCH (t:TitleNode {id: $t}), (r:ReligionNode {id: $r}) CREATE (t)-[:STATE_RELIGION]->(r)", {"t": tid, "r": rel_id})
    if head: _soul(conn, clergy_gen._cid("churchhead", cid, 0), f"Father {name}", gender="Male", roles=["Resident", clergy_gen.HEAD_ROLE], faith=rel_id, room_id=cid)

def _soul(conn, cid, name, *, gender="Female", roles=None, noble=False, room_id=None, sleep_room=None, works_at=None,
          home_id="", gold=500, health=100, piety=60, stress=10, traits=None, hidden=None, values=None, faith=None, live_needs=False):
    conn.execute("MATCH (c:Character {id: $i}) DETACH DELETE c", {"i": cid})
    props = {"id": cid, "name": name, "gender": gender, "dob": DOB_ADULT, "is_noble": bool(noble), "roles": list(roles or ["Resident"]),
             "gold": int(gold), "health": int(health), "piety": int(piety), "stress": int(stress), "home_id": str(home_id or ""),
             "visible_traits": list(traits or []), "hidden_traits": list(hidden or []), "values": list(values or []), "physical_traits": [], "physique": json.dumps({"height": 2})}
    if live_needs: props.update(needs_live=True, need_energy=100, need_energy_at=0)
    pf.create_full(conn, "Character", props)
    for rel, tgt in (("LOCATED_IN", room_id), ("SLEEPS_AT", sleep_room), ("WORKS_AT", works_at)):
        if tgt: conn.execute(f"MATCH (c:Character {{id: $c}}), (l:LocationNode {{id: $l}}) CREATE (c)-[:{rel}]->(l)", {"c": cid, "l": tgt})
    if faith: religion.follow(conn, cid, faith)

def _item(conn, owner_cid, iid, name, value=10, bonus="", blob=None):
    conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": iid})
    pf.create_full(conn, "ItemNode", {"id": iid, "name": str(name), "value": int(value), "bonus": str(bonus or ""), "blob": json.dumps(blob if isinstance(blob, dict) else {}, separators=(",", ":"))})
    if owner_cid: conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": owner_cid, "i": iid})
    return iid

def _non_null_strings(conn, table, nid):
    cols = [c for c, _t in pf.string_columns(conn, table)]
    row = _one(conn, f"MATCH (x:{table} {{id: $i}}) RETURN " + ", ".join(f"x.{c}" for c in cols), {"i": nid})
    return bool(row) and all(v is not None for v in row)

def _craft_now(conn, cid, craft_id, room_id, now_min, **kw):
    res = wc.start_craft(conn, cid, craft_id, room_id, now_min, **kw)
    if not res.get("ok"): return res, None, now_min
    t1 = int(now_min) + int(wc.CRAFTS[craft_id]["work_min"]) + 2
    before = {r[0] for r in _rows(conn, "MATCH (:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) RETURN i.id", {"c": cid})}
    sj.tick_station(conn, room_id, t1, locations={cid: room_id})
    after = [r[0] for r in _rows(conn, "MATCH (:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) RETURN i.id ORDER BY i.id", {"c": cid}) if r[0] not in before]
    return res, (after[-1] if after else None), t1


def section_a(conn, pid, fm_day):
    print("\nA. Swamp Witch's Hut, vacancy turnover, hideouts & wild POIs")
    _set_clock(conn, fm_day, 12 * 60); _county(conn, "we_a_cty", "we_a_tit", "rel_catholic", "Fenmere")
    _loc(conn, "we_a_wet", "Fen Wetlands", "Wetlands", parent="we_a_cty")
    _loc(conn, "we_a_hut", "Swamp Witch's Hut", "Structure", {"kind": "Swamp Witch's Hut", "open_country": True, "biome": "Wetlands", "x": 10.0, "y": 10.0}, parent="we_a_wet")
    god.ensure_structure_interior(conn, "we_a_hut")
    elder, elder2 = wp.populate_swamp_witch_hut(conn, "we_a_hut", current_date=fm_day), wp.populate_swamp_witch_hut(conn, "we_a_hut", current_date=fm_day)
    erow = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.hidden_traits, []), coalesce(c.home_id, '')", {"c": elder}) if elder else None
    sleeps = _one(conn, "MATCH (:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id ORDER BY r.id LIMIT 1", {"c": elder}) if elder else None
    e_items = _rows(conn, "MATCH (:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) RETURN i.id, i.blob ORDER BY i.id", {"c": elder}) if elder else []
    gks, crs = {json.loads(b).get("good_key") for _i, b in e_items if b}, {json.loads(b).get("craft") for _i, b in e_items if b}
    all_nn = bool(elder) and _non_null_strings(conn, "Character", elder) and all(_non_null_strings(conn, "ItemNode", i) for i, _b in e_items)
    check("A1 Swamp Witch's Hut deterministic Witch elder, simples/crafts & non-NULL strings",
          oc.KINDS["Swamp Witch's Hut"]["unpeopled"] is False and bool(elder) and elder == elder2
          and erow and "Witch" in (erow[0] or ()) and erow[1] == "we_a_hut" and workplace.workplace_of(conn, elder) == "we_a_hut"
          and bool(sleeps) and set(wp.WITCH_SIMPLES) <= gks and {"herbal_remedy", "ward_charm"} <= crs and all_nn, f"elder={elder} nn={all_nn}")

    _soul(conn, "we_a_app", "Maren Apprentice", roles=["Resident", "Apprentice"], room_id="we_a_hut", works_at="we_a_hut", home_id="we_a_hut")
    t_vac = fm_day.toordinal() * 1440 + 13 * 60; death_engine.kill(conn, elder, "probe", at_minute=t_vac)
    app_r, app_wp = _one(conn, "MATCH (c:Character {id: 'we_a_app'}) RETURN c.roles"), workplace.workplace_of(conn, "we_a_app")
    hut_b1 = json.loads(_one(conn, "MATCH (s:LocationNode {id: 'we_a_hut'}) RETURN s.blob")[0] or "{}")
    death_engine.kill(conn, "we_a_app", "probe", at_minute=t_vac + 30)
    hut_b2 = json.loads(_one(conn, "MATCH (s:LocationNode {id: 'we_a_hut'}) RETURN s.blob")[0] or "{}")
    check("A2 Vacancy promotes apprentice, then solo death sets witch_hut_vacant=True & blocks backfill",
          app_r and "Wise Woman" in (app_r[0] or ()) and app_wp == "we_a_hut" and not hut_b1.get("witch_hut_vacant")
          and hut_b2.get("witch_hut_vacant") is True and god.backfill_structure_occupants(conn, "we_a_hut") is False)

    _soul(conn, "we_a_mortal", "Tom Mortal", gold=200, room_id="we_a_hut")
    _soul(conn, "we_a_claim", "Bess Hideout", hidden=["Witch"], gold=200, room_id="we_a_hut")
    _loc(conn, "we_a_ruin", "Overgrown Ruins", "Structure", {"kind": "Overgrown Ruins", "open_country": True, "biome": "Forest"}, parent="we_a_wet")
    _loc(conn, "we_a_ruin_rm", "Ruined Cellar", "Room", {"room_role": "hut"}, parent="we_a_ruin")
    ref_m, cl_hut, cl_ruin = wp.can_claim_hideout(conn, "we_a_mortal", "we_a_hut"), wp.claim_hideout(conn, "we_a_claim", "we_a_hut", t_vac), wp.claim_hideout(conn, "we_a_claim", "we_a_ruin", t_vac)
    h_st, g_after = (wc.load_witch_state(conn).get("hideouts") or {}), int(_one(conn, "MATCH (c:Character {id: 'we_a_claim'}) RETURN c.gold")[0])
    check("A3 Claiming empty hut (0d) & wild ruin (60d) writes hideouts & is_hideout_station",
          not ref_m["ok"] and cl_hut["ok"] and cl_hut["cost"] == 0 and cl_ruin["ok"] and cl_ruin["cost"] == 60
          and g_after == 140 and {"we_a_hut", "we_a_ruin"} <= set(h_st)
          and wp.is_hideout_station(conn, cl_hut["room_id"], "we_a_claim") and wp.is_hideout_station(conn, cl_ruin["room_id"], "we_a_claim"))

    prof_w = {"is_witch": True, "has_herbal": True, "learning": 12, "has_simples": True}
    f_fen = wp.bonus_forage_items({"kind": "Swamp Witch's Hut", "biome": "Wetlands"}, "success", "k_fen", prof_w, full_moon=True)
    f_moss = wp.bonus_forage_items({"kind": "Burial Mound", "biome": "Hills"}, "success", "k_moss", prof_w, full_moon=True)
    f_simp = wp.bonus_forage_items({"kind": "Cave Entrance", "biome": "Forest"}, "success", "k_simp", prof_w, full_moon=False)
    _loc(conn, "we_a_hills", "Barrow Hills", "Hills", parent="we_a_cty")
    _loc(conn, "we_a_mound", "Standing Stone Mound", "Structure", {"kind": "Burial Mound", "open_country": True, "biome": "Hills"}, parent="we_a_hills")
    _loc(conn, "we_a_mound_air", "Mound Ring", "Room", {"room_role": "wild"}, parent="we_a_mound")
    _item(conn, pid, "we_a_psimp", "Wild Simples", 5, blob={"good_key": "wild_simples"})
    p_actor = {"id": pid, "name": _one(conn, "MATCH (c:Character {id: $p}) RETURN c.name", {"p": pid})[0], "roles": ["Player"]}
    act_engine.configure(conn, lambda: {pid: "we_a_mound_air"})
    class _StubM:
        active_parley_members = set()
        advance_time = staticmethod(lambda c, mins: world_clock.advance(c, int(mins)))
    orig_mm = act_engine._main_module; act_engine._main_module = lambda: _StubM
    try:
        _set_clock(conn, fm_day, 12 * 60); day_ref = act_engine.perform_act(conn, p_actor, "moonlit_rite", in_parley=True)
        _set_clock(conn, fm_day, 23 * 60); dusk_ok = act_engine.perform_act(conn, p_actor, "moonlit_rite", in_parley=True)
    finally: act_engine._main_module = orig_mm
    check("A4 Wild POI simples foraging & dusk-only moonlit_rite via wild_menu + act_engine",
          len(f_fen) == 2 and f_fen[0]["good_key"] == "fen_nightshade" and len(f_moss) == 2 and f_moss[0]["good_key"] == "grave_moss"
          and len(f_simp) == 1 and f_simp[0]["good_key"] == "wild_simples" and day_ref.get("refused") is True
          and dusk_ok.get("ok") is True and dusk_ok.get("refused") is False and dusk_ok.get("minutes") == wm.MOONLIT_RITE_MINUTES
          and isinstance((dusk_ok.get("wild") or {}).get("rite"), dict), f"day={day_ref.get('refused')} dusk={dusk_ok}")


def section_b(conn, fm_day, dm_day):
    print("\nB. 8-craft kit, station queue, sympathetic poppets, wards, cordial & divination")
    _county(conn, "we_b_cty", "we_b_tit", "rel_catholic", "Bramshire")
    for lid, nm, tp, bl, par in (
        ("we_b_fort", "Bram Keep", "Fortification", None, "we_b_cty"), ("we_b_keep", "Bram Tower", "Structure", None, "we_b_fort"),
        ("we_b_still", "Still Room", "Room", {"room_role": "still_room"}, "we_b_keep"), ("we_b_dark", "Dark Cellar", "Room", {"room_role": "cellar"}, "we_b_keep"),
        ("we_b_bed1", "Symp Bed", "Room", {"room_role": "bedroom"}, "we_b_keep"), ("we_b_bed2", "Plain Bed", "Room", {"room_role": "bedroom"}, "we_b_keep"),
        ("we_b_stone", "Standing Stone", "Structure", {"kind": "Burial Mound", "open_country": True}, "we_b_cty"),
        ("we_b_stone_r", "Stone Circle", "Room", {"room_role": "wild"}, "we_b_stone"),
    ): _loc(conn, lid, nm, tp, bl, par)
    _soul(conn, "we_b_cath", "Aelith Catholic", hidden=["Witch"], faith="rel_catholic", room_id="we_b_still", piety=70, stress=10, live_needs=True)
    _soul(conn, "we_b_pagan", "Freya Pagan", hidden=["Witch"], faith="rel_norse", room_id="we_b_still", piety=70, stress=10, live_needs=True)
    _soul(conn, "we_b_pat", "Odo Patient", room_id="we_b_still", stress=40, live_needs=True)
    _soul(conn, "we_b_v1", "Ralph Symp", room_id="we_b_bed1", sleep_room="we_b_bed1", health=90, live_needs=True)
    _soul(conn, "we_b_v2", "Hugh Plain", room_id="we_b_bed2", sleep_room="we_b_bed2", health=90, live_needs=True)
    _soul(conn, "we_b_talk", "Giles Loose", gender="Male", room_id="we_b_still")

    t_fm = fm_day.toordinal() * 1440 + 10 * 60; _set_clock(conn, fm_day, 10 * 60); needs.set_level(conn, "we_b_cath", t_fm, energy=100)
    toll_c, toll_p = wc.craft_toll(conn, "we_b_cath", "slow_poison"), wc.craft_toll(conn, "we_b_pagan", "slow_poison")
    for k, gk in (("we_b_ing1", "wild_simples"), ("we_b_fn1", "fen_nightshade"), ("we_b_fn2", "fen_nightshade")):
        _item(conn, "we_b_cath", k, gk.replace("_", " ").title(), blob={"good_key": gk})
    e0 = needs.read(conn, "we_b_cath", t_fm)["energy"]
    r_rem, rem_id, t_fm = _craft_now(conn, "we_b_cath", "herbal_remedy", "we_b_still", t_fm)
    rem_b = json.loads(_one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": rem_id})[0]) if rem_id else {}
    e1 = needs.read(conn, "we_b_cath", t_fm)["energy"]
    st0, pi0 = _one(conn, "MATCH (c:Character {id: 'we_b_cath'}) RETURN c.stress, c.piety")
    r_poi, poi_id, t_fm = _craft_now(conn, "we_b_cath", "slow_poison", "we_b_still", t_fm)
    st1, pi1 = _one(conn, "MATCH (c:Character {id: 'we_b_cath'}) RETURN c.stress, c.piety")
    check("B1 station_jobs witchcraft queue, heavier Abrahamic toll, full-moon boost & no hunger bar",
          toll_c["strict_faith"] and not toll_p["strict_faith"] and toll_c["stress"] == toll_p["stress"] + 6
          and toll_c["piety"] == toll_p["piety"] + 6 and "hunger" not in toll_c and r_rem["ok"] and r_rem["full_moon"]
          and rem_b.get("potency") == 1.25 and e1 < e0 and r_poi["ok"] and bool(poi_id) and st1 > st0 and pi1 < pi0)

    conditions.add(conn, "we_b_pat", "poison", 2, t_fm, source="test", doom_day=fm_day.toordinal() + 5)
    u_rem = wc.use_or_deliver(conn, "we_b_cath", rem_id, "we_b_pat", "we_b_still", {}, t_fm, [])
    for k, gk in (("we_b_sd1a", "wild_simples"), ("we_b_sd1b", "fen_nightshade"), ("we_b_sd2a", "wild_simples"), ("we_b_sd2b", "fen_nightshade"), ("we_b_mt1", "wild_simples")):
        _item(conn, "we_b_cath", k, gk.replace("_", " ").title(), blob={"good_key": gk})
    _, sd1, t_fm = _craft_now(conn, "we_b_cath", "sleep_draught", "we_b_still", t_fm)
    u_sd_ok = wc.use_or_deliver(conn, "we_b_cath", sd1, "we_b_pat", "we_b_still", {}, t_fm, [], covert=False)
    _, sd2, t_fm = _craft_now(conn, "we_b_cath", "sleep_draught", "we_b_still", t_fm)
    hood_g = next(k for k in OC.CATALOGUE if outfit_store.is_hood_garment({"g": k}))
    outfit_store.wear(conn, "we_b_cath", {"head": {"g": hood_g, "hood_up": True}})
    t_night = fm_day.toordinal() * 1440 + 23 * 60; _set_clock(conn, fm_day, 23 * 60)
    tte.add_temp_trait(conn, "we_b_v2", "Drowsy", 60, t_night, source="probe")
    dlocs = {"we_b_cath": "we_b_dark", "we_b_v2": "we_b_dark"}
    u_sd_cov = wc.use_or_deliver(conn, "we_b_cath", sd2, "we_b_v2", "we_b_dark", dlocs, t_night, [], covert=True)
    anon_dark = not sneak_state.witness_identifies(conn, "we_b_v2", "we_b_cath", room_id="we_b_dark", now_min=t_night)
    _, mt_id, t_fm = _craft_now(conn, "we_b_cath", "moon_tea", "we_b_still", t_fm)
    u_mt = wc.use_or_deliver(conn, "we_b_cath", mt_id, "we_b_pat", "we_b_still", {}, t_fm, [])
    u_poi = wc.use_or_deliver(conn, "we_b_cath", poi_id, "we_b_v2", "we_b_dark", dlocs, t_night, [], covert=True)
    v2_tt = json.loads(_one(conn, "MATCH (c:Character {id: 'we_b_v2'}) RETURN coalesce(c.temp_traits, '[]')")[0] or "[]")
    has_poi = any(isinstance(x, dict) and (x.get("cond") or {}).get("kind") == "poison" and int((x.get("cond") or {}).get("doom_day") or 0) >= fm_day.toordinal() + 4 for x in v2_tt)
    check("B2 herbal_remedy, sleep_draught (consensual + dark/hood covert), moon_tea & slow_poison",
          u_rem["ok"] and u_rem["remedy"]["treated"] and u_sd_ok["ok"] and u_sd_ok["stress_delta"] == -15
          and u_sd_cov["ok"] and u_sd_cov["covert"] and u_sd_cov["trait"] == "Drowsy" and sneak_state.wears_hood(conn, "we_b_cath") and anon_dark
          and u_mt["ok"] and wc.has_moon_tea_active(conn, "we_b_pat", fm_day.toordinal()) and u_poi["ok"] and not u_poi["identified"] and has_poi)

    t_dm = dm_day.toordinal() * 1440 + 10 * 60; _set_clock(conn, dm_day, 10 * 60); wardrobe.ensure(conn, "we_b_v1")
    v1_gar = next(i for i, b in wardrobe._owned_blobs(conn, "we_b_v1").items() if wardrobe.is_washable(b) and i not in wardrobe.worn_item_ids(conn, "we_b_v1"))
    gb = dict(wardrobe._blob_of(conn, v1_gar) or {}); gb["washed_day"] = 0; gb["stain"] = {"kind": "blood", "at_min": t_dm - 60}; wardrobe._set_blob(conn, v1_gar, gb)
    RI.place_item(conn, v1_gar, "we_b_bed1", spot="floor", by_cid="we_b_v1", now_min=t_dm - 30)
    RI.pickup_items(conn, "we_b_cath", "we_b_bed1", [v1_gar], t_dm - 10, locations={"we_b_cath": "we_b_bed1"}, events_out=[])
    for k, gk in (("we_b_gm1", "grave_moss"), ("we_b_gm2", "grave_moss"), ("we_b_wd1", "wild_simples"), ("we_b_wd2", "wild_simples")):
        _item(conn, "we_b_cath", k, gk.replace("_", " ").title(), blob={"good_key": gk})
    _, pop_s, t_dm = _craft_now(conn, "we_b_cath", "hex_poppet", "we_b_still", t_dm, bound_garment_id=v1_gar, target_cid="we_b_v1")
    _, pop_p, t_dm = _craft_now(conn, "we_b_cath", "hex_poppet", "we_b_still", t_dm, target_cid="we_b_v2")
    wc.use_or_deliver(conn, "we_b_cath", pop_s, "", "we_b_bed1", {}, t_dm, []); wc.use_or_deliver(conn, "we_b_cath", pop_p, "", "we_b_bed2", {}, t_dm, [])
    vis_p, tk1 = RI.items_in_room(conn, "we_b_bed1", viewer_cid="we_b_v1", lit=True), wc.daily_hex_tick(conn, dm_day.toordinal(), t_dm + 60, [])
    a_s, a_p = (next(x for x in tk1["affected"] if x["target_cid"] == c) for c in ("we_b_v1", "we_b_v2"))
    _, w_rm, t_dm = _craft_now(conn, "we_b_cath", "ward_charm", "we_b_still", t_dm)
    _, w_wr, t_dm = _craft_now(conn, "we_b_cath", "ward_charm", "we_b_still", t_dm)
    wc.use_or_deliver(conn, "we_b_cath", w_rm, "", "we_b_bed1", {}, t_dm, []); wc.use_or_deliver(conn, "we_b_cath", w_wr, "we_b_v2", "we_b_bed2", {}, t_dm, [])
    spot_d = next(dm_day.toordinal() + k for k in range(1, 30) if not wc.is_full_moon(conn, dm_day.toordinal() + k) and challenge.h01(f"ward_spot|{pop_s}|we_b_v1|{dm_day.toordinal() + k}") < 0.35)
    tk2 = wc.daily_hex_tick(conn, spot_d, spot_d * 1440 + 420, [])
    a_s2, a_p2 = (next(x for x in tk2["affected"] if x["target_cid"] == c) for c in ("we_b_v1", "we_b_v2"))
    dest = wc.destroy_witch_item(conn, "we_b_v1", pop_s, spot_d * 1440 + 480); wc.destroy_witch_item(conn, "we_b_v2", pop_p, spot_d * 1440 + 480)
    check("B3 hex_poppet 2x stolen garment sympathy, 0.5x room/worn ward mitigation, detection & destroy",
          any(x["visual_kind"] == "hex_poppet" for x in vis_p) and a_s["potency"] == 2.0 and a_p["potency"] == 1.0
          and a_s2["warded"] and a_s2["potency"] == 1.0 and a_p2["warded"] and a_p2["potency"] == 0.5
          and any(s["item_id"] == pop_s for s in tk2["spotted"]) and dest["ok"] and dest["hex_cleared"] and wc.hex_penalty_for(conn, "we_b_v1") == 0)

    for k, gk in (("we_b_lt1", "wild_simples"), ("we_b_lt2", "fen_nightshade"), ("we_b_dv1", "grave_moss")):
        _item(conn, "we_b_cath", k, gk.replace("_", " ").title(), blob={"good_key": gk})
    _, lt_id, t_dm = _craft_now(conn, "we_b_cath", "loose_tongue_cordial", "we_b_still", t_dm)
    wc.use_or_deliver(conn, "we_b_cath", lt_id, "we_b_talk", "we_b_still", {}, t_dm, [])
    act_s, tgt_s = wc._char_sheet(conn, "we_b_cath"), {**wc._char_sheet(conn, "we_b_talk"), "age": 28}
    r_per, r_ext, r_sed = (challenge.roll_challenge(conn, act_s, tgt_s, ct, "average", ctx={"now_abs": t_dm + 5, "apply": False}) for ct in ("persuasion", "extraction", "seduction"))
    has_c = lambda r: any(p.get("name") == "loose-tongue cordial" and p.get("mod") == 12 for p in (r.get("breakdown") or ()))
    div_r = wc.perform_divination(conn, "we_b_cath", "we_b_pagan", "we_b_stone_r", fm_day.toordinal() * 1440 + 23 * 60)
    mem_ok = bool(div_r.get("memory_id") and _one(conn, "MATCH (:Character {id: 'we_b_cath'})-[:HAS_MEMORY]->(m:MemoryNode {id: $m}) RETURN m.id", {"m": div_r["memory_id"]}))
    check("B4 loose_tongue_cordial +12 persuasion/extraction (never seduction) & fallible divination memory",
          has_c(r_per) and has_c(r_ext) and not has_c(r_sed) and wc.cordial_mod_for(conn, "we_b_talk", "seduction", t_dm + 5) == 0
          and div_r["ok"] and bool(div_r["clue"]) and div_r["band"] in ("success", "partial_success", "partial_failure", "full_failure") and mem_ok,
          f"per={has_c(r_per)} ext={has_c(r_ext)} sed={has_c(r_sed)} div={div_r.get('band')}/{mem_ok}")


def section_c(conn, pid, fm_day):
    print("\nC. Social web: initiation, solitary study, clientele, covens & autonomous NPC witches")
    _county(conn, "we_c_cty", "we_c_tit", "rel_catholic", "Aldshire", head=True); _county(conn, "we_c_quiet", "we_c_qtit", "rel_norse", "Quietvale")
    _loc(conn, "we_c_still", "Coven Still", "Room", {"room_role": "still_room"}, parent="we_c_cty")
    _soul(conn, "we_c_mentor", "Sybil Mentor", hidden=["Witch"], room_id="we_c_still", gold=50); _soul(conn, "we_c_pupil", "Clara Pupil", room_id="we_c_still", gold=50)
    conn.execute("MATCH (a:Character {id: 'we_c_mentor'}), (b:Character {id: 'we_c_pupil'}) CREATE (a)-[:TRUST_OF {score: 35}]->(b), (a)-[:OPINION_OF {score: 50}]->(b), (a)-[:ESTEEM_OF {score: 15, reproach: false, admires: true, rolled: ''}]->(b)")
    t_c = fm_day.toordinal() * 1440 + 600
    init_lo = ws.perform_initiation(conn, "we_c_mentor", "we_c_pupil", room_id="we_c_still", county_id="we_c_cty", now_min=t_c)
    conn.execute("MATCH (a:Character {id: 'we_c_mentor'})-[r:TRUST_OF]->(b:Character {id: 'we_c_pupil'}) SET r.score = 45")
    init_hi = ws.perform_initiation(conn, "we_c_mentor", "we_c_pupil", room_id="we_c_still", county_id="we_c_cty", now_min=t_c + 10)
    lin = (wc.load_witch_state(conn).get("lineage") or {}).get("we_c_pupil") or {}
    check("C1 Earned initiation devotion path gated at trust>=40/opinion>=45/esteem>=10; writes trait, deed & lineage",
          not init_lo["ok"] and init_hi["ok"] and init_hi.get("path") == "devotion" and wp.is_witch_character(conn, "we_c_pupil")
          and bool(init_hi["deed_id"]) and lin.get("mentor") == "we_c_mentor" and ws.knows_witch_secret(conn, "we_c_pupil", "we_c_mentor"))

    # C1b: Deceitful witch with low trust (15) initiates via complicity (patronage / fear / dark trait); plain mortal still blocked
    _soul(conn, "we_c_dec", "Morgause Deceitful", traits=["Deceitful"], hidden=["Witch"], room_id="we_c_still", gold=50)
    _soul(conn, "we_c_p_pat", "Wulf Patron", room_id="we_c_still", gold=50)
    _soul(conn, "we_c_p_fear", "Hilda Fearful", room_id="we_c_still", gold=50)
    _soul(conn, "we_c_p_amb", "Giles Ambitious", traits=["Ambitious"], room_id="we_c_still", gold=50)
    _soul(conn, "we_c_p_plain", "Beda Plain", room_id="we_c_still", gold=50)
    for pid_t, op_s in (("we_c_p_pat", 20), ("we_c_p_fear", -5), ("we_c_p_amb", 20), ("we_c_p_plain", 20)):
        conn.execute("MATCH (a:Character {id: 'we_c_dec'}), (b:Character {id: $b}) CREATE (a)-[:TRUST_OF {score: 15}]->(b), (a)-[:OPINION_OF {score: $op}]->(b)", {"b": pid_t, "op": op_s})
    conn.execute("MATCH (a:Character {id: 'we_c_p_fear'}), (b:Character {id: 'we_c_dec'}) CREATE (a)-[:FEAR_OF {score: 45}]->(b)")
    wl.record_witch_deed(conn, "witch_patronage", "we_c_dec", partner_cid="we_c_p_pat", room_id="we_c_still", county_id="we_c_cty", facts=("witch", "dark"), now_min=t_c + 12)
    c_pat = ws.perform_initiation(conn, "we_c_dec", "we_c_p_pat", room_id="we_c_still", county_id="we_c_cty", now_min=t_c + 14)
    c_fear = ws.can_initiate(conn, "we_c_dec", "we_c_p_fear")
    c_amb = ws.can_initiate(conn, "we_c_dec", "we_c_p_amb")
    c_plain = ws.can_initiate(conn, "we_c_dec", "we_c_p_plain")
    check("C1b Deceitful witch (trust=15) initiates via complicity (patronage, fear, dark trait); plain mortal blocked",
          c_pat["ok"] and c_pat.get("path") == "complicity" and wp.is_witch_character(conn, "we_c_p_pat")
          and c_fear["ok"] and c_fear.get("path") == "complicity"
          and c_amb["ok"] and c_amb.get("path") == "complicity" and not c_plain["ok"],
          f"pat={c_pat} fear={c_fear} amb={c_amb} plain={c_plain}")

    _soul(conn, "we_c_solo", "Edith Solitary", room_id="we_c_still")
    bk_id = _item(conn, "we_c_solo", "we_c_herbal", "Herbal of Dioscorides", 96, blob={"kind": "book", "book_key": "book_herbal"})
    _item(conn, "we_c_solo", "we_c_simp", "Wild Simples", 5, blob={"good_key": "wild_simples"}); _set_clock(conn, fm_day, 10 * 60)
    b1, b2 = books.read_sitting(conn, "we_c_solo", bk_id, advance=False), books.read_sitting(conn, "we_c_solo", bk_id, advance=False)
    pre_aw = ws.check_solitary_awakening(conn, "we_c_solo", county_id="we_c_cty", now_min=t_c + 20)
    wp.record_moonlit_rite(conn, "we_c_solo", {"kind": "Burial Mound", "name": "Barrow"}, fm_day.toordinal(), True, "success")
    post_aw = ws.check_solitary_awakening(conn, "we_c_solo", county_id="we_c_cty", now_min=t_c + 30)
    check("C2 Solitary study (book_herbal + simples + moonlit_rite) awakens Witch trait",
          b1["ok"] and b2["ok"] and not pre_aw["awakened"] and "moonlit_rite" in (pre_aw.get("missing") or ())
          and post_aw["awakened"] and wp.is_witch_character(conn, "we_c_solo"))

    _soul(conn, "we_c_client", "Godric Client", gender="Male", room_id="we_c_still", gold=200)
    _item(conn, "we_c_mentor", "we_c_stockp", "Slow Poison Phial", 40, bonus="slow_poison",
          blob={"kind": "witch_item", "craft": "slow_poison", "maker": "we_c_mentor", "potency": 1.0, "kept": outfit_store.CARRIED, "carrier": "we_c_mentor"})
    g_m0 = int(_one(conn, "MATCH (c:Character {id: 'we_c_mentor'}) RETURN c.gold")[0])
    com = ws.commission_craft(conn, "we_c_client", "we_c_mentor", "slow_poison", room_id="we_c_still", county_id="we_c_cty", now_min=t_c + 40)
    g_c1, g_m1 = (int(_one(conn, "MATCH (c:Character {id: $i}) RETURN c.gold", {"i": c})[0]) for c in ("we_c_client", "we_c_mentor"))
    p_deed = deeds.get(conn, com.get("deed_id") or "") if com.get("deed_id") else None
    check("C3 Secret clientele commission transfers coin & writes shared witch_patronage complicity deed",
          com["ok"] and g_c1 == 200 - com["price"] and g_m1 == g_m0 + com["price"]
          and p_deed and p_deed.get("kind") == "witch_patronage" and ws.knows_witch_secret(conn, "we_c_client", "we_c_mentor"))

    t_cov = t_c + 50
    for k in range(7): _soul(conn, f"we_c_w{k}", f"Coven Witch {k}", hidden=["Witch"], room_id="we_c_still")
    no_sec = ws.form_or_join_coven(conn, "we_c_w0", "we_c_w1", county_id="we_c_cty", now_min=t_cov)
    for k in range(1, 7): wl.record_witch_deed(conn, "witch_initiation", "we_c_w0", partner_cid=f"we_c_w{k}", county_id="we_c_cty", now_min=t_cov)
    joined = [ws.form_or_join_coven(conn, "we_c_w0", f"we_c_w{k}", county_id="we_c_cty", now_min=t_cov)["ok"] for k in range(1, 6)]
    full_r = ws.form_or_join_coven(conn, "we_c_w0", "we_c_w6", county_id="we_c_cty", now_min=t_cov)
    wl.open_witch_inquiry(conn, "we_c_client", "we_c_w0", "", "we_c_cty", "", "suspicion", [], fm_day.toordinal(), t_cov)
    w1, w2 = ws.warn_coven_of_inquiry(conn, "we_c_cty", t_cov), ws.warn_coven_of_inquiry(conn, "we_c_cty", t_cov + 5)
    for c in ("we_c_d1", "we_c_d2"): _soul(conn, c, f"Dissolve {c}", hidden=["Witch"], room_id="we_c_still")
    wl.record_witch_deed(conn, "witch_initiation", "we_c_d1", partner_cid="we_c_d2", county_id="we_c_quiet", now_min=t_cov)
    ws.form_or_join_coven(conn, "we_c_d1", "we_c_d2", county_id="we_c_quiet", now_min=t_cov); lv = ws.leave_coven(conn, "we_c_d1", t_cov + 10)
    check("C4 Coven requires mutual KNOWS_DEED, caps at 6, dedupes inquiry warnings & dissolves on leave",
          no_sec["reason"] == "mutual_secret_required" and all(joined) and full_r["reason"] == "coven_full"
          and w1 == 6 and w2 == 0 and lv["ok"] and lv["dissolved"] and ws.coven_of(conn, "we_c_d2") is None)

    # C4b: Zero-oracle mutual secret-witch recognition -> immediate coven founding without initiating a mortal
    _soul(conn, "we_c_rec1", "Astrid SecretA", hidden=["Witch"], room_id="we_c_still")
    _soul(conn, "we_c_rec2", "Runa SecretB", hidden=["Witch"], room_id="we_c_still")
    _soul(conn, "we_c_rec_m", "Odo Nonwitch", room_id="we_c_still")
    _soul(conn, "we_c_rec_h", "Valka HostileWitch", hidden=["Witch"], room_id="we_c_still")
    _soul(conn, "we_c_rec_far", "Sif FarWitch", hidden=["Witch"], room_id="we_c_quiet")
    conn.execute("MATCH (a:Character {id: 'we_c_rec1'}), (b:Character {id: 'we_c_rec_h'}) CREATE (a)-[:OPINION_OF {score: -20}]->(b), (b)-[:OPINION_OF {score: -20}]->(a)")
    r_mortal = ws.recognize_fellow_witch(conn, "we_c_rec1", "we_c_rec_m", room_id="we_c_still", county_id="we_c_cty", now_min=t_cov + 15)
    r_hostile = ws.recognize_fellow_witch(conn, "we_c_rec1", "we_c_rec_h", room_id="we_c_still", county_id="we_c_cty", now_min=t_cov + 15)
    r_far = ws.recognize_fellow_witch(conn, "we_c_rec1", "we_c_rec_far", county_id="we_c_cty", now_min=t_cov + 15)
    r_ok = ws.recognize_fellow_witch(conn, "we_c_rec1", "we_c_rec2", room_id="we_c_still", county_id="we_c_cty", now_min=t_cov + 16)
    cov_rec = ws.form_or_join_coven(conn, "we_c_rec1", "we_c_rec2", county_id="we_c_cty", now_min=t_cov + 17)
    check("C4b Mutual secret-witch recognition (zero-oracle on non-witch/hostile/far) enables immediate coven founding",
          not r_mortal["ok"] and not r_mortal["recognized"] and r_mortal["reason"] == "They show no sign of the craft."
          and not r_hostile["ok"] and r_hostile["reason"] == r_mortal["reason"]
          and not r_far["ok"] and not r_far["recognized"]
          and r_ok["ok"] and r_ok["recognized"] and bool(r_ok["deed_id"])
          and ws.knows_witch_secret(conn, "we_c_rec1", "we_c_rec2") and ws.knows_witch_secret(conn, "we_c_rec2", "we_c_rec1")
          and dm.knows_witch(conn, "we_c_rec1", "we_c_rec2") and dm.knows_witch(conn, "we_c_rec2", "we_c_rec1")
          and cov_rec["ok"] and ws.coven_of(conn, "we_c_rec1") is not None,
          f"m={r_mortal} h={r_hostile} far={r_far} ok={r_ok} cov={cov_rec}")

    for lid, nm, tp, bl, par in (("we_c_rbed", "Rival Bed", "Room", {"room_role": "bedroom"}, "we_c_quiet"), ("we_c_rbed2", "Rival2 Bed", "Room", {"room_role": "bedroom"}, "we_c_cty"),
                                 ("we_c_swh", "Swamp Witch's Hut", "Structure", {"kind": "Swamp Witch's Hut", "open_country": True}, "we_c_quiet")): _loc(conn, lid, nm, tp, bl, par)
    _soul(conn, "we_c_kind", "Mildred Kind", hidden=["Witch"], traits=["Compassionate"], room_id="we_c_quiet")
    _soul(conn, "we_c_sick", "Ailric Sick", gender="Male", room_id="we_c_quiet")
    _soul(conn, "we_c_cruel", "Morwen Cruel", hidden=["Witch"], traits=["Cruel", "Brave"], room_id="we_c_quiet")
    _soul(conn, "we_c_rival", "Osric Rival", gender="Male", room_id="we_c_rbed", sleep_room="we_c_rbed")
    _soul(conn, "we_c_caut", "Wulfhild Cautious", hidden=["Witch"], traits=["Cruel", "Cautious"], room_id="we_c_still")
    _soul(conn, "we_c_rival2", "Leofric Rival2", gender="Male", room_id="we_c_rbed2", sleep_room="we_c_rbed2")
    _soul(conn, "we_c_sw", "Yrsa Swamp", hidden=["Witch"], roles=["Resident", "Wise Woman"], room_id="we_c_swh", works_at="we_c_swh")
    for a, b, rel in (("we_c_kind", "we_c_sick", "IS_FRIEND"), ("we_c_cruel", "we_c_rival", "IS_RIVAL"), ("we_c_caut", "we_c_rival2", "IS_RIVAL")):
        conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) CREATE (a)-[:{rel}]->(b)", {"a": a, "b": b})
    wardrobe.ensure(conn, "we_c_rival")
    rv_gar = next(i for i, b in wardrobe._owned_blobs(conn, "we_c_rival").items() if wardrobe.is_washable(b))
    rv_b = dict(wardrobe._blob_of(conn, rv_gar) or {}); rv_b["washed_day"] = 0; wardrobe._set_blob(conn, rv_gar, rv_b)
    RI.place_item(conn, rv_gar, "we_c_rbed", spot="floor", by_cid="we_c_rival", now_min=t_cov)
    auto_d = next(d for d in range(fm_day.toordinal() + 10, fm_day.toordinal() + 1200)
                  if challenge.h01(f"witch_heal|we_c_kind|{d}") < 0.45 and challenge.h01(f"witch_dark|we_c_cruel|{d}") < 0.18
                  and challenge.h01(f"witch_kind|we_c_cruel|we_c_rival|{d}") < 0.65
                  and challenge.h01(f"witch_swipe|we_c_cruel|we_c_rival|{d}") < 0.55 and challenge.h01(f"witch_dark|we_c_caut|{d}") < 0.18)
    conditions.add(conn, "we_c_sick", "sickness", 2, auto_d * 1440 + 300, source="probe")
    p_orig_h = list((_one(conn, "MATCH (c:Character {id: $p}) RETURN coalesce(c.hidden_traits, [])", {"p": pid}) or [[]])[0])
    if "Witch" not in p_orig_h: conn.execute("MATCH (c:Character {id: $p}) SET c.hidden_traits = $h", {"p": pid, "h": p_orig_h + ["Witch"]})
    try:
        st_r = wc.load_witch_state(conn); st_r["last_auto_day"] = auto_d - 1; wc.save_witch_state(conn, st_r)
        d1, d2 = ws.daily_witch_pass(conn, auto_d, auto_d * 1440 + 480), ws.daily_witch_pass(conn, auto_d, auto_d * 1440 + 485)
    finally: conn.execute("MATCH (c:Character {id: $p}) SET c.hidden_traits = $h", {"p": pid, "h": p_orig_h})
    p_auto = _rows(conn, "MATCH (:Character {id: $p})-[:INVOLVED_IN {role: 'actor'}]->(d:Deed) WHERE d.minute = $m RETURN d.id", {"p": pid, "m": auto_d * 1440 + 480})
    r1_pop = [it for it in RI.items_in_room(conn, "we_c_rbed", lit=True) if it["visual_kind"] == "hex_poppet"]
    r2_pop = [it for it in RI.items_in_room(conn, "we_c_rbed2", lit=True) if it["visual_kind"] == "hex_poppet"]
    sw_pop = bool(r1_pop and json.loads(_one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": r1_pop[0]["id"]})[0] or "{}").get("sympathetic"))
    sw_cnt = len(_rows(conn, "MATCH (:Character {id: 'we_c_sw'})-[:OWNS_ITEM]->(i:ItemNode) RETURN i.id"))
    span_day = datetime.date.fromordinal(auto_d); _set_clock(conn, span_day, 600)
    saved_te = (tick_engine._advance_journeys, tick_engine.run_day_passes, tick_engine._schedule_pass)
    tick_engine._advance_journeys = tick_engine.run_day_passes = tick_engine._schedule_pass = lambda *_a, **_k: None
    try: span_engine._pass_one_day(conn, span_day, 600)
    finally: tick_engine._advance_journeys, tick_engine.run_day_passes, tick_engine._schedule_pass = saved_te
    st_sp = wc.load_witch_state(conn)
    check("C5 daily_witch_pass idempotent, skips player, kind heal, cruel hex/swipe, cautious pause, restock & Span",
          not d1["skipped"] and d2["skipped"] and d1["healed"] >= 1 and d1["hexed"] >= 1 and d1["restocked"] >= 1
          and not p_auto and sw_pop and not r2_pop and sw_cnt >= 5
          and int(st_sp.get("last_auto_day") or 0) >= auto_d + 1 and int(st_sp.get("last_hex_day") or 0) >= auto_d + 1)


def section_d(conn, pid, fm_day):
    print("\nD. Zero-oracle secrecy, virtues AXIS RULE, faith-split law, noble maleficia & false accusations")
    gate_leaks = any(familiarity.gate_knows_hidden(f"we_a_{i}", f"we_b_{i}", "Witch", intr) for i in range(20) for intr in (False, True))
    conc_id = deeds.record(conn, "concealment", pid, ref_id="Witch", facts=("witch",), minute=fm_day.toordinal() * 1440 + 700)
    other_c = deeds.record(conn, "concealment", "we_c_mentor", ref_id="Witch", facts=("witch",), minute=fm_day.toordinal() * 1440 + 701)
    check("D1 Witch excluded from Day-1 familiarity gate & own witch secret blocked from Herald",
          "Witch" in familiarity._NEVER_FAIL_OPEN and not gate_leaks
          and deeds_api._can_cry(conn, pid, deeds.get(conn, conc_id), {"edge": True, "roles": ["actor"]}) is False
          and deeds_api._can_cry(conn, pid, deeds.get(conn, other_c), {"edge": True, "roles": []}) is True)

    _soul(conn, "we_d_act", "Rowena Caster", hidden=["Witch"])
    for cid, nm, val in (("we_d_zeal", "Brother Zealous", ["Zealous"]), ("we_d_cyn", "Hakon Cynical", ["Cynical"]), ("we_d_comp", "Alys Compassionate", ["Compassionate"])):
        _soul(conn, cid, nm, traits=val, values=val)
    t_v = fm_day.toordinal() * 1440 + 710
    wl.record_witch_deed(conn, "witch_craft", "we_d_act", witnesses=("we_d_zeal", "we_d_cyn"), facts=("witch", "dark"), now_min=t_v)
    wl.record_witch_deed(conn, "witch_craft", "we_d_act", witnesses=("we_d_comp",), facts=("witch", "white", "herbal_remedy"), now_min=t_v + 5)
    ez, ec, ecp = (virtues.esteem_row(conn, w, "we_d_act")["score"] for w in ("we_d_zeal", "we_d_cyn", "we_d_comp"))
    check("D2 virtues.judge AXIS RULE: Zealous down, Cynical up on dark craft; Compassionate up on white remedy", ez < 0 and ec > 0 and ecp > 0, f"zeal={ez} cyn={ec} comp={ecp}")

    _county(conn, "we_d_pag", "we_d_ptit", "rel_norse", "Skjold"); _county(conn, "we_d_sis", "we_d_stit", "rel_matriarchal", "Moonvale")
    _county(conn, "we_d_cat", "we_d_ctit", "rel_catholic", "StCuthbert", head=True)
    for lid, nm, tp, bl, par in (("we_d_fort", "Cuthbert Keep", "Fortification", None, "we_d_cat"), ("we_d_keep", "Cuthbert Tower", "Structure", None, "we_d_fort"),
                                 ("we_d_rm", "Herbalist Cell", "Room", {"room_role": "bedroom"}, "we_d_keep"), ("we_d_pfort", "Skjold Hall", "Fortification", None, "we_d_pag")):
        _loc(conn, lid, nm, tp, bl, par)
    check("D3 Tolerant counties (Pagan/Sisters of the Moon) no crime; strict Catholic routes to church heresy",
          wl.county_witch_law(conn, "we_d_pag") == "tolerant" and wl.county_witch_law(conn, "we_d_sis") == "tolerant" and wl.county_witch_law(conn, "we_d_cat") == "strict"
          and deeds.law_of(conn, "witch_craft", ("witch", "dark"), county_id="we_d_pag") == ("", "")
          and deeds.law_of(conn, "witch_craft", ("witch", "dark"), county_id="we_d_sis") == ("", "")
          and deeds.law_of(conn, "witch_craft", ("witch", "dark"), county_id="we_d_cat") == ("heresy", "church")
          and deeds.law_of(conn, "witch_craft", ("witch", "white"), county_id="we_d_cat") == ("", ""))

    _soul(conn, "we_d_noble", "Lord Ranulf", gender="Male", noble=True, room_id="we_d_rm", faith="rel_catholic")
    _soul(conn, "we_d_vic", "Edric Victim", gender="Male", room_id="we_d_rm", faith="rel_catholic")
    _soul(conn, "we_d_acc", "Father Accuser", gender="Male", roles=["Resident", "Chaplain"], traits=["Zealous"], room_id="we_d_rm", faith="rel_catholic")
    p_ev = _item(conn, "we_d_noble", "we_d_pois_ev", "Slow Poison Phial", 40, bonus="slow_poison", blob={"kind": "witch_item", "craft": "slow_poison", "maker": "we_d_noble"})
    mal_cat = wl.file_lethal_maleficia(conn, "we_d_acc", "we_d_noble", "we_d_vic", "we_d_cat", [p_ev], t_v)
    sec_row = _one(conn, "MATCH (k:CaseNode {id: $i}) RETURN k.crime, k.court, k.state", {"i": mal_cat["secular_case_id"]}) if mal_cat.get("secular_case_id") else None
    ch_row = _one(conn, "MATCH (k:CaseNode {id: $i}) RETURN k.crime, k.court", {"i": mal_cat["church_case_id"]}) if mal_cat.get("church_case_id") else None
    mal_pag = wl.file_lethal_maleficia(conn, "we_d_acc", "we_d_noble", "we_d_vic", "we_d_pag", [p_ev], t_v + 10)
    check("D4 file_lethal_maleficia opens secular shire bound_over poison charge against noble + church heresy in strict county",
          mal_cat["ok"] and sec_row == ["poison", "shire", "bound_over"] and ch_row == ["heresy", "church"] and mal_pag["ok"] and mal_pag["church_case_id"] is None)

    _soul(conn, "we_d_inno", "Gwen Midwife", roles=["Resident", "Herbalist", "Midwife"], hidden=[], room_id="we_d_rm", sleep_room="we_d_rm", faith="rel_catholic")
    _soul(conn, "we_d_frame", "Malice Framer", hidden=["Witch"], room_id="we_d_rm")
    _soul(conn, "we_d_off", "Gilbert Bailiff", gender="Male", roles=["Resident", "Steward"], room_id="we_d_keep")
    pl_pop = _item(conn, "we_d_frame", "we_d_plpop", "Wax Hex Poppet", 35, bonus="hex_poppet",
                   blob={"kind": "witch_item", "craft": "hex_poppet", "maker": "we_d_frame", "kept": outfit_store.CARRIED, "carrier": "we_d_frame"})
    pl_res = ca.plant_item(conn, "we_d_frame", pl_pop, "we_d_inno", "we_d_rm", {"we_d_frame": "we_d_rm", "we_d_inno": "we_d_rm"}, t_v + 20, [])
    ev_f = search.find_witch_evidence(conn, person_cid="we_d_inno", include_chamber=True)
    clues = om._inq_clues(conn, {"id": "m_we_d"}, fm_day.toordinal(), "", {"kind": "witch_craft"}, ["we_d_inno"], "we_d_off", pid,
                          case={"crime": "heresy", "fort_id": "we_d_fort", "detail_obj": {"witchcraft": True}})
    w_clue = next((c for c in clues if c.get("k") == "witchcraft" and "we_d_inno" in (c.get("c") or ())), None)
    facts, reg_w = om._inq_facts(conn, {}, [w_clue] if w_clue else [], "we_d_inno", "we_d_off"), [e for e in ddx.EXT_REGISTRY if e.get("const") == "DYN_FIND_WITCHCRAFT"]
    f_day = next(d for d in range(fm_day.toordinal() + 1, fm_day.toordinal() + 200) if wl._h01(f"witch_false|we_d_cat|we_d_fort|we_d_vic|{d}") < 0.55)
    f_acc = wl.maybe_false_accusation(conn, "we_d_cat", "we_d_fort", "we_d_vic", "illness", f_day, f_day * 1440 + 600)
    check("D5 Zero-oracle plant_item, find_witch_evidence, officer_missions k=witchcraft/DYN_FIND_WITCHCRAFT & false accusation",
          pl_res["ok"] and any(e["id"] == pl_pop and e["owner"] == "we_d_inno" and "planted_by" not in e for e in ev_f)
          and w_clue is not None and len(reg_w) == 1 and tuple(reg_w[0].get("slots") or ()) == ("item", "who") and any("Witching goods" in f for f in facts)
          and f_acc and f_acc["ok"] and f_acc["state"] == "inquiry" and f_acc["accused_id"] == "we_d_inno" and not wp.is_witch_character(conn, "we_d_inno"))


def section_e(conn, pid, fm_day):
    print("\nE. Parley chips, NPC grammar variants, bounded prompt hints & static-prefix purity")
    _loc(conn, "we_e_norm", "Plain Hall", "Room", {"room_role": "great_hall"})
    for cid, nm, hid in (("we_e_w1", "Isolde Witch", ["Witch"]), ("we_e_w2", "Freydis Witch", ["Witch"]), ("we_e_mort", "Wulf Mortal", []), ("we_e_ign", "Bram Ignorant", [])):
        _soul(conn, cid, nm, hidden=hid, room_id="we_e_norm")
    t_e = fm_day.toordinal() * 1440 + 800
    opt_ign, opt_unmet = dm.witch_parley_options(conn, "we_e_mort", ["we_e_w1"]), dm.witch_parley_options(conn, "we_e_w1", ["we_e_w2"])
    wl.record_witch_deed(conn, "witch_craft", "we_e_w1", witnesses=("we_e_mort",), facts=("witch", "dark"), now_min=t_e)
    opt_know = dm.witch_parley_options(conn, "we_e_mort", ["we_e_w1"])
    wl.record_witch_deed(conn, "witch_initiation", "we_e_w1", partner_cid="we_e_w2", now_min=t_e + 5)
    opt_mut = dm.witch_parley_options(conn, "we_e_w1", ["we_e_w2"])
    w1_d, w2_d, m_d = ({"id": i, "name": n, "roles": ["Resident"], "hidden_traits": h} for i, n, h in (("we_e_w1", "Isolde Witch", ["Witch"]), ("we_e_w2", "Freydis Witch", ["Witch"]), ("we_e_mort", "Wulf Mortal", [])))
    locs, sess = {"we_e_w1": "we_e_norm", "we_e_w2": "we_e_norm", "we_e_mort": "we_e_norm"}, type("S", (), {"members": {"we_e_w1", "we_e_w2", "we_e_mort"}})()
    vars_w = {v["properties"]["verb"]["const"] for v in dm.act_variants(dm.build_deed_menu(conn, w1_d, [w1_d, w2_d, m_d], sess=sess, locations=locs, room_id="we_e_norm", now_min=t_e + 10))}
    vars_m = {v["properties"]["verb"]["const"] for v in dm.act_variants(dm.build_deed_menu(conn, m_d, [w1_d, w2_d, m_d], sess=sess, locations=locs, room_id="we_e_norm", now_min=t_e + 10))}
    check("E1 Zero-oracle witch_parley_options & NPC grammar variants (craft_offer, initiate, coven_invite)",
          opt_ign == {"is_witch": False, "craft_offer_targets": [], "initiate_targets": [], "coven_targets": []}
          and opt_unmet["coven_targets"] == [] and opt_know["craft_offer_targets"] == ["we_e_w1"] and opt_know["initiate_targets"] == ["we_e_w1"]
          and opt_mut["coven_targets"] == ["we_e_w2"] and {"witch_craft_offer", "witch_coven_invite"} <= vars_w and "witch_initiate" in vars_m,
          f"vw={vars_w & {'witch_craft_offer','witch_coven_invite'}} vm={vars_m & {'witch_initiate'}}")

    p_row = _one(conn, "MATCH (c:Character {id: $p}) RETURN c.name, coalesce(c.hidden_traits, [])", {"p": pid})
    p_name, p_orig = str(p_row[0] or "Player"), list(p_row[1] or [])
    p_dict = {"id": pid, "name": p_name, "roles": ["Player"], "hidden_traits": p_orig + ([] if "Witch" in p_orig else ["Witch"])}
    wl.record_witch_deed(conn, "witch_craft", pid, witnesses=("we_e_mort",), facts=("witch", "dark"), now_min=t_e + 15)
    h_ign = scene_context.witch_volatile_hint(conn, {"room_id": "we_e_norm"}, {"id": "we_e_ign", "hidden_traits": []}, p_dict, lit=True)
    h_know = scene_context.witch_volatile_hint(conn, {"room_id": "we_e_norm"}, m_d, p_dict, lit=True)
    h_dark = scene_context.witch_volatile_hint(conn, {"room_id": "we_e_norm"}, m_d, p_dict, lit=False)
    nk.mask_identity("we_e_mort", pid, tag="we_e_probe")
    try: h_mask = scene_context.witch_volatile_hint(conn, {"room_id": "we_e_norm"}, m_d, p_dict, lit=True)
    finally: nk.unmask("we_e_probe")
    _loc(conn, "we_e_hide", "Swamp Witch's Hut", "Structure", {"kind": "Swamp Witch's Hut", "open_country": True}, parent="we_c_cty")
    _loc(conn, "we_e_hrm", "Witch Room", "Room", {"room_role": "hut"}, parent="we_e_hide")
    for iid, nm, cr, sp in (("we_e_pop", "Wax Hex Poppet", "hex_poppet", "bedside"), ("we_e_wrd", "Woven Herb Ward", "ward_charm", "table")):
        RI.place_item(conn, _item(conn, "we_e_w1", iid, nm, 25, blob={"kind": "witch_item", "craft": cr}), "we_e_hrm", spot=sp, by_cid="we_e_w1", now_min=t_e + 20)
    h_max = scene_context.witch_volatile_hint(conn, {"room_id": "we_e_hrm"}, w1_d, p_dict, lit=True)
    static_all = dp.DLG_STATIC_CRITICAL + dp.DLG_STATIC_RULES + dp.DLG_STATIC_SCHEMA
    sents = lambda s: len([x for x in s.replace("THE CRAFT — ", "").strip().split(".") if x.strip()])
    check("E2 witch_volatile_hint <=2 sentences, silent for ignorant, masked/dark safe & zero static-prefix pollution",
          h_ign == "" and h_know.startswith("THE CRAFT — ") and sents(h_know) <= 2 and p_name not in h_know
          and h_dark == "" and h_mask == "" and h_max.startswith("THE CRAFT — ") and sents(h_max) <= 2 and len(h_max) <= 240
          and all(tok not in static_all for tok in ("THE CRAFT", "witch_craft_offer", "witch_coven_invite", "witch_initiate")))


def section_f(conn, pid, fm_day, dm_day):
    print("\nF. Adversarial review regressions (B2-B9, I1-I8, M1-M4)")
    import dialogue_actions as da
    from db import econ, laundry_engine as le, lifecycle_engine as lc, purse
    t_f = fm_day.toordinal() * 1440 + 600
    _set_clock(conn, fm_day, 10 * 60)

    # F1 (B2): non-witch dark-craft & divination gate, gaoled block, paid divination cost & masked target name
    _county(conn, "we_f_cty", "we_f_tit", "rel_catholic", "Barrowshire", head=True)
    for lid, nm, tp, bl, par in (
        ("we_f_fort", "Barrow Keep", "Fortification", None, "we_f_cty"),
        ("we_f_keep", "Barrow Hall", "Structure", None, "we_f_fort"),
        ("we_f_gh", "Great Hall", "Room", {"room_role": "great_hall"}, "we_f_keep"),
        ("we_f_hearth", "Hearth", "AssetPoint", None, "we_f_gh"),
        ("we_f_kit", "Keep Kitchen", "Room", {"room_role": "kitchen"}, "we_f_keep"),
        ("we_f_caul", "Cauldron", "AssetPoint", None, "we_f_kit"),
    ): _loc(conn, lid, nm, tp, bl, par)
    _soul(conn, "we_f_mortal", "Milo Nonwitch", gender="Male", room_id="we_f_kit", live_needs=True)
    _soul(conn, "we_f_witch", "Agnes Witch", hidden=["Witch"], faith="rel_catholic", room_id="we_f_kit", piety=70, stress=10, live_needs=True)
    _soul(conn, "we_f_stranger", "Secret Bartholomew", gender="Male", hidden=["Schemer"], room_id="we_f_kit")
    for k, gk in (("we_f_m_fn1", "fen_nightshade"), ("we_f_m_fn2", "fen_nightshade"), ("we_f_m_gm", "grave_moss")):
        _item(conn, "we_f_mortal", k, gk.replace("_", " ").title(), blob={"good_key": gk})
    r_nw_dark = wc.start_craft(conn, "we_f_mortal", "slow_poison", "we_f_kit", t_f)
    r_nw_div = wc.perform_divination(conn, "we_f_mortal", "we_f_stranger", "we_f_kit", t_f)
    r_w_noing = wc.cast_divination(conn, "we_f_witch", "we_f_stranger", "we_f_kit", t_f)
    _item(conn, "we_f_witch", "we_f_w_gm", "Grave Moss", blob={"good_key": "grave_moss"})
    r_w_badrm = wc.cast_divination(conn, "we_f_witch", "we_f_stranger", "we_f_gh", t_f)
    conn.execute("MATCH (c:Character {id: 'we_f_witch'}) SET c.gaoled_until_day = $d", {"d": fm_day.toordinal() + 5})
    r_w_gaol = wc.cast_divination(conn, "we_f_witch", "we_f_stranger", "we_f_kit", t_f)
    conn.execute("MATCH (c:Character {id: 'we_f_witch'}) SET c.gaoled_until_day = 0")
    needs.set_level(conn, "we_f_witch", t_f, energy=100)
    e0 = needs.read(conn, "we_f_witch", t_f)["energy"]
    st0, pi0 = _one(conn, "MATCH (c:Character {id: 'we_f_witch'}) RETURN c.stress, c.piety")
    nk.mask_identity("we_f_witch", "we_f_stranger", tag="we_f_mask")
    try:
        r_div = wc.cast_divination(conn, "we_f_witch", "we_f_stranger", "we_f_kit", t_f, lit=False, target_in_room=True)
    finally:
        nk.unmask("we_f_mask")
    e1 = needs.read(conn, "we_f_witch", t_f)["energy"]
    st1, pi1 = _one(conn, "MATCH (c:Character {id: 'we_f_witch'}) RETURN c.stress, c.piety")
    gm_gone = _one(conn, "MATCH (i:ItemNode {id: 'we_f_w_gm'}) RETURN i.id") is None
    mem_txt = str((_one(conn, "MATCH (m:MemoryNode {id: $m}) RETURN m.subjective_summary", {"m": r_div.get("memory_id") or ""}) or [""])[0])
    check("F1 (B2) dark-craft/divination witch+gaol gate, paid grave_moss/toll & masked target label",
          r_nw_dark.get("reason") == "requires_witch" and r_nw_div.get("reason") == "requires_witch"
          and str(r_w_noing.get("reason") or "").startswith("missing_ingredients")
          and r_w_badrm.get("reason") == "invalid_station" and r_w_gaol.get("reason") == "gaoled"
          and r_div.get("ok") and gm_gone and e1 < e0 and st1 > st0 and pi1 < pi0
          and "Bartholomew" not in str(r_div.get("clue") or "") and "Bartholomew" not in mem_txt,
          f"nw={r_nw_dark.get('reason')}/{r_nw_div.get('reason')} div={r_div.get('ok')} clue={r_div.get('clue')}")

    # F2 (B3): kitchen laundry+witchcraft isolation, sick self-crafter exemption & Swamp Witch hut Structure worker
    _soul(conn, "we_f_lndw", "Berta Laundress", roles=["Resident", "Laundress"], room_id="we_f_kit", home_id="we_f_keep")
    wardrobe.ensure(conn, "we_f_mortal")
    m_gar = next(i for i, b in wardrobe._owned_blobs(conn, "we_f_mortal").items() if wardrobe.is_washable(b) and i not in wardrobe.worn_item_ids(conn, "we_f_mortal"))
    mb = dict(wardrobe._blob_of(conn, m_gar) or {}); mb["washed_day"] = 0; mb["stain"] = {"kind": "blood", "at_min": t_f - 30}; wardrobe._set_blob(conn, m_gar, mb)
    ld_drop = le.drop_in_laundry(conn, "we_f_mortal", "we_f_kit", [m_gar], t_f)
    _item(conn, "we_f_mortal", "we_f_sick_simp", "Wild Simples", blob={"good_key": "wild_simples"})
    conn.execute("MATCH (c:Character {id: 'we_f_mortal'}) SET c.sick_until_day = $d", {"d": fm_day.toordinal() + 4})
    w_start = wc.start_craft(conn, "we_f_mortal", "herbal_remedy", "we_f_kit", t_f)
    v_lnd = sj.station_view(conn, "we_f_kit", kind="laundry", now_min=t_f)
    v_wch = sj.station_view(conn, "we_f_kit", kind="witchcraft", now_min=t_f)
    b_before = {r[0] for r in _rows(conn, "MATCH (:Character {id: 'we_f_mortal'})-[:OWNS_ITEM]->(i:ItemNode) RETURN i.id")}
    sj.tick_fort_stations(conn, "we_f_fort", t_f + 40, locations={"we_f_lndw": "we_f_kit", "we_f_mortal": "we_f_kit"})
    b_after = [r[0] for r in _rows(conn, "MATCH (:Character {id: 'we_f_mortal'})-[:OWNS_ITEM]->(i:ItemNode) RETURN i.id ORDER BY i.id") if r[0] not in b_before]
    gar_after = wardrobe._blob_of(conn, m_gar) or {}
    conn.execute("MATCH (c:Character {id: 'we_f_mortal'}) SET c.sick_until_day = 0")
    _loc(conn, "we_f_hut", "Swamp Witch's Hut", "Structure", {"kind": "Swamp Witch's Hut", "open_country": True, "biome": "Wetlands"}, parent="we_f_cty")
    _loc(conn, "we_f_hut_rm", "Hut Hearth", "Room", {"room_role": "hut"}, parent="we_f_hut")
    _soul(conn, "we_f_hutw", "Githa Wisewoman", hidden=["Witch"], roles=["Resident", "Wise Woman"], room_id="we_f_hut", works_at="we_f_hut")
    hut_w = sj.eligible_workers(conn, "we_f_hut_rm", "witchcraft", t_f, locations={"we_f_hutw": "we_f_hut"})
    check("F2 (B3) kitchen laundry+witchcraft isolated, sick player self-brews & hut Structure worker found",
          ld_drop.get("ok") and w_start.get("ok") and len(v_lnd["items"]) == 1 and v_lnd["items"][0]["kind"] == "laundry"
          and len(v_wch["items"]) == 1 and v_wch["items"][0]["kind"] == "witchcraft"
          and len(b_after) == 1 and not gar_after.get("in_station") and not gar_after.get("stain")
          and any(w["cid"] == "we_f_hutw" for w in hut_w),
          f"lnd={len(v_lnd['items'])} wch={len(v_wch['items'])} brew={b_after} hutw={hut_w}")

    # F3 (B4): Hearth in Great Hall is NOT a brew room; non-witch/no-simples has no craft affinity
    _soul(conn, "we_f_king", "Plain King", gender="Male", noble=True, room_id="we_f_gh")
    check("F3 (B4) Great Hall hearth rejected as brew room & plain king has no craft affinity",
          wc.is_valid_brew_room(conn, "we_f_gh") is False and wc.is_valid_brew_room(conn, "we_f_kit") is True
          and wc.player_has_craft_affinity(conn, "we_f_king") is False
          and wc.player_has_craft_affinity(conn, "we_f_witch") is True)

    # F4 (B5 & I1): witch_parley_options initiate_targets when aw=True + dialogue_actions witch verbs execute
    _soul(conn, "we_f_da_w1", "Hilda CovenA", hidden=["Witch"], room_id="we_f_kit", gold=100)
    _soul(conn, "we_f_da_w2", "Runa CovenB", hidden=["Witch"], room_id="we_f_kit", gold=100)
    _soul(conn, "we_f_da_m", "Aldwin Seeker", gender="Male", room_id="we_f_kit", gold=200)
    _soul(conn, "we_f_da_unw", "Oswin Unwilling", gender="Male", room_id="we_f_kit", gold=200)
    opts_aw = dm.witch_parley_options(conn, "we_f_da_w1", ["we_f_da_m"])
    wl.record_witch_deed(conn, "witch_craft", "we_f_da_w1", witnesses=("we_f_da_m",), facts=("witch", "dark"), now_min=t_f)
    wl.record_witch_deed(conn, "witch_initiation", "we_f_da_w1", partner_cid="we_f_da_w2", now_min=t_f)
    conn.execute("MATCH (a:Character {id: 'we_f_da_w1'}), (b:Character {id: 'we_f_da_m'}) CREATE (a)-[:TRUST_OF {score: 80}]->(b), (a)-[:OPINION_OF {score: 80}]->(b), (a)-[:ESTEEM_OF {score: 40, reproach: false, admires: true, rolled: ''}]->(b)")
    conn.execute("MATCH (a:Character {id: 'we_f_da_w2'}), (b:Character {id: 'we_f_da_w1'}) CREATE (a)-[:TRUST_OF {score: 50}]->(b), (a)-[:OPINION_OF {score: 50}]->(b)")
    _item(conn, "we_f_da_w1", "we_f_da_rem", "Herbal Remedy", 12, bonus="herbal_remedy",
          blob={"kind": "witch_item", "craft": "herbal_remedy", "maker": "we_f_da_w1", "potency": 1.0, "kept": outfit_store.CARRIED, "carrier": "we_f_da_w1"})
    w1_d = {"id": "we_f_da_w1", "name": "Hilda CovenA", "roles": ["Resident"], "hidden_traits": ["Witch"]}
    w2_d = {"id": "we_f_da_w2", "name": "Runa CovenB", "roles": ["Resident"], "hidden_traits": ["Witch"]}
    m_d = {"id": "we_f_da_m", "name": "Aldwin Seeker", "roles": ["Resident"], "hidden_traits": []}
    u_d = {"id": "we_f_da_unw", "name": "Oswin Unwilling", "roles": ["Resident"], "hidden_traits": []}
    da_locs = {c["id"]: "we_f_kit" for c in (w1_d, w2_d, m_d, u_d)}
    da_names = {c["id"]: c["name"] for c in (w1_d, w2_d, m_d, u_d)}
    da_sess = type("S", (), {"members": set(da_locs)})()
    menu_m = dm.build_deed_menu(conn, m_d, [w1_d, w2_d, m_d, u_d], sess=da_sess, locations=da_locs, room_id="we_f_kit", now_min=t_f)
    res_co = da.execute_structured(conn, m_d, {"acts": [{"verb": "witch_craft_offer", "target": dm.alias_for(menu_m, "we_f_da_w1"), "craft": "herbal_remedy"}]}, menu_m, da_names)
    res_in = da.execute_structured(conn, m_d, {"acts": [{"verb": "witch_initiate", "target": dm.alias_for(menu_m, "we_f_da_w1")}]}, menu_m, da_names)
    menu_w1 = dm.build_deed_menu(conn, w1_d, [w1_d, w2_d, m_d, u_d], sess=da_sess, locations=da_locs, room_id="we_f_kit", now_min=t_f)
    res_cv = da.execute_structured(conn, w1_d, {"acts": [{"verb": "witch_coven_invite", "target": dm.alias_for(menu_w1, "we_f_da_w2")}]}, menu_w1, da_names)
    res_unw = da.execute_structured(conn, w1_d, {"acts": [{"verb": "witch_craft_offer", "target": dm.alias_for(menu_w1, "we_f_da_unw"), "craft": "slow_poison"}]}, menu_w1, da_names)
    unw_gold = int(_one(conn, "MATCH (c:Character {id: 'we_f_da_unw'}) RETURN c.gold")[0])
    check("F4 (B5 & I1) witch initiate_targets populated & dialogue_actions executes craft_offer/initiate/coven_invite",
          opts_aw["initiate_targets"] == ["we_f_da_m"]
          and any(r.get("verb") == "witch_craft_offer" and r.get("ok") for r in res_co)
          and any(r.get("verb") == "witch_initiate" and r.get("ok") for r in res_in) and wp.is_witch_character(conn, "we_f_da_m")
          and any(r.get("verb") == "witch_coven_invite" and r.get("ok") for r in res_cv) and ws.coven_of(conn, "we_f_da_w1") is not None
          and any(r.get("verb") == "witch_craft_offer" and not r.get("ok") for r in res_unw) and unw_gold == 200,
          f"init={opts_aw['initiate_targets']} co={res_co} in={res_in} cv={res_cv}")

    # F5 (B6 & M4): moon_tea blocks lifecycle_engine.attempt_conception + undirected MARRIED_TO
    _soul(conn, "we_f_mom", "Emma Mother", gender="Female", room_id="we_f_kit")
    _soul(conn, "we_f_dad", "Leo Father", gender="Male", room_id="we_f_kit")
    conn.execute("MATCH (a:Character {id: 'we_f_dad'}), (b:Character {id: 'we_f_mom'}) CREATE (a)-[:MARRIED_TO]->(b)")
    mt_i = _item(conn, "we_f_mom", "we_f_mt", "Moon Tea", 14, bonus="moon_tea",
                 blob={"kind": "witch_item", "craft": "moon_tea", "maker": "we_f_witch", "potency": 1.0, "kept": outfit_store.CARRIED, "carrier": "we_f_mom"})
    mt_u = wc.use_or_deliver(conn, "we_f_mom", mt_i, "we_f_mom", "we_f_kit", {"we_f_mom": "we_f_kit", "we_f_dad": "we_f_gh"}, t_f, [])
    c_blk = lc.attempt_conception(conn, "we_f_mom", "we_f_dad", fm_day.toordinal(), p=1.0, key="we_f_mt_blk", allow_player=True)
    c_ok = lc.attempt_conception(conn, "we_f_mom", "we_f_dad", fm_day.toordinal() + 35, p=1.0, key="we_f_mt_ok", allow_player=True)
    check("F5 (B6 & M4) moon_tea blocks attempt_conception until expiry & undirected MARRIED_TO spouse_secret",
          mt_u.get("ok") and mt_u.get("spouse_secret") is True and c_blk is None and c_ok == "we_f_mom",
          f"sec={mt_u.get('spouse_secret')} blk={c_blk} ok={c_ok}")

    # F6 (B7 & I7): zero-oracle lethal maleficia escalation on death (tolerant county noble) + officer inquiry + hex cause/I7
    _county(conn, "we_f_pag", "we_f_ptit", "rel_norse", "Northwold")
    for lid, nm, tp, bl, par in (
        ("we_f_pfort", "North Keep", "Fortification", None, "we_f_pag"),
        ("we_f_pkeep", "North Hall", "Structure", None, "we_f_pfort"),
        ("we_f_pbed", "Victim Bed", "Room", {"room_role": "bedroom"}, "we_f_pkeep"),
        ("we_f_nbed", "Noble Bed", "Room", {"room_role": "bedroom"}, "we_f_pkeep"),
    ): _loc(conn, lid, nm, tp, bl, par)
    _soul(conn, "we_f_pvic", "Torben Victim", gender="Male", room_id="we_f_pbed", sleep_room="we_f_pbed", faith="rel_norse", health=2)
    _soul(conn, "we_f_pnob", "Lord Sigurd", gender="Male", noble=True, hidden=[], room_id="we_f_nbed", sleep_room="we_f_nbed", faith="rel_norse")
    _soul(conn, "we_f_pstew", "Rolf Steward", gender="Male", roles=["Resident", "Steward"], room_id="we_f_pkeep", faith="rel_norse")
    _item(conn, "we_f_pnob", "we_f_sp_ev", "Slow Poison Phial", 40, bonus="slow_poison",
          blob={"kind": "witch_item", "craft": "slow_poison", "maker": "we_f_witch", "kept": outfit_store.CARRIED, "carrier": "we_f_pnob"})
    # Also check hex_poppet fatal cause='illness' and I7 event gating
    _item(conn, "we_f_witch", "we_f_hx_pop", "Wax Hex Poppet", 35, bonus="hex_poppet",
          blob={"kind": "witch_item", "craft": "hex_poppet", "maker": "we_f_witch", "bound_to": "we_f_pvic", "potency": 2.0})
    _item(conn, "we_f_pvic", "we_f_hx_wrd", "Woven Herb Ward", 18, bonus="ward_charm",
          blob={"kind": "witch_item", "craft": "ward_charm", "maker": "we_f_witch"})
    RI.place_item(conn, "we_f_hx_pop", "we_f_pbed", spot="bedside", by_cid="we_f_witch", now_min=t_f)
    RI.place_item(conn, "we_f_hx_wrd", "we_f_pbed", spot="table", by_cid="we_f_pvic", now_min=t_f)
    hx_evs = []
    spot_fd = next(dm_day.toordinal() + k for k in range(1, 30) if challenge.h01(f"ward_spot|we_f_hx_pop|we_f_pvic|{dm_day.toordinal() + k}") < 0.35)
    hx_tk = wc.daily_hex_tick(conn, spot_fd, spot_fd * 1440 + 420, hx_evs)
    pend = json.loads((_one(conn, "MATCH (g:GameState) RETURN g.pending_deaths") or ["[]"])[0] or "[]")
    pend_v = next((p for p in pend if p.get("cid") == "we_f_pvic"), None)
    death_engine.kill(conn, "we_f_pvic", "illness", at_minute=t_f + 60)
    sec_cases = _rows(conn, "MATCH (k:CaseNode) WHERE k.crime = 'poison' AND k.accused_id = 'we_f_pnob' AND k.victim_id = 'we_f_pvic' RETURN k.court, k.state ORDER BY k.id")
    # Officer inquiry lethal escalation (planted poppet, strict county, dead victim)
    _soul(conn, "we_f_ivic", "Dead Serf", gender="Male", room_id="we_f_gh", faith="rel_catholic")
    _soul(conn, "we_f_isus", "Framed Commoner", gender="Male", hidden=[], room_id="we_f_gh", sleep_room="we_f_gh", faith="rel_catholic")
    _soul(conn, "we_f_ioff", "Inq Bailiff", gender="Male", roles=["Resident", "Steward"], room_id="we_f_keep", faith="rel_catholic")
    death_engine.kill(conn, "we_f_ivic", "probe", at_minute=t_f)
    _item(conn, "we_f_isus", "we_f_ipop", "Wax Hex Poppet", 35, bonus="hex_poppet",
          blob={"kind": "witch_item", "craft": "hex_poppet", "maker": "we_f_witch", "planted_by": "we_f_witch", "kept": outfit_store.CARRIED, "carrier": "we_f_isus"})
    inq_c = wl.open_witch_inquiry(conn, "we_f_ioff", "we_f_isus", "we_f_ivic", "we_f_cty", "we_f_fort", "illness", [], fm_day.toordinal(), t_f)
    om._resolve_inquire(conn, {}, {"id": "m_we_f_inq", "owner_pid": pid, "officer_cid": "we_f_ioff", "case_id": inq_c["case_id"], "kind": "inquire", "state": "running"}, fm_day.toordinal())
    inq_sec = _rows(conn, "MATCH (k:CaseNode) WHERE k.crime = 'poison' AND k.accused_id = 'we_f_isus' AND k.victim_id = 'we_f_ivic' RETURN k.court, k.state ORDER BY k.id")
    check("F6 (B7 & I7) zero-oracle lethal maleficia escalates on death (noble/tolerant) & inquiry + clean hex cause/no NPC leak",
          pend_v is not None and pend_v.get("cause") == "illness" and not hx_evs and bool(hx_tk["spotted"])
          and sec_cases and sec_cases[0] == ["shire", "bound_over"] and bool(inq_sec),
          f"pend={pend_v} hx_evs={hx_evs} sec={sec_cases} inq_sec={inq_sec}")

    # F7 (B8): commission_craft deliver_to client, worn-garment rejection & failed-start refund
    _soul(conn, "we_f_cw", "Vespera Brewer", hidden=["Witch"], room_id="we_f_kit", gold=100)
    _soul(conn, "we_f_cl", "Rowan Client", gender="Male", room_id="we_f_kit", gold=200)
    wardrobe.ensure(conn, "we_f_cl")
    worn_g = next(iter(wardrobe.worn_item_ids(conn, "we_f_cl")))
    _item(conn, "we_f_cw", "we_f_cw_gm", "Grave Moss", blob={"good_key": "grave_moss"})
    r_worn = ws.commission_craft(conn, "we_f_cl", "we_f_cw", "hex_poppet", room_id="we_f_kit", county_id="we_f_cty", now_min=t_f, bound_garment_id=worn_g, target_cid="we_f_stranger")
    g_after_worn = int(_one(conn, "MATCH (c:Character {id: 'we_f_cl'}) RETURN c.gold")[0])
    r_noing = ws.commission_craft(conn, "we_f_cl", "we_f_cw", "slow_poison", room_id="we_f_kit", county_id="we_f_cty", now_min=t_f)
    g_after_ref = int(_one(conn, "MATCH (c:Character {id: 'we_f_cl'}) RETURN c.gold")[0])
    _item(conn, "we_f_cw", "we_f_cw_ws", "Wild Simples", blob={"good_key": "wild_simples"})
    cl_before = {r[0] for r in _rows(conn, "MATCH (:Character {id: 'we_f_cl'})-[:OWNS_ITEM]->(i:ItemNode) RETURN i.id")}
    r_comm = ws.commission_craft(conn, "we_f_cl", "we_f_cw", "herbal_remedy", room_id="we_f_kit", county_id="we_f_cty", now_min=t_f)
    sj.tick_station(conn, "we_f_kit", t_f + 40, locations={"we_f_cw": "we_f_kit"}, kind="witchcraft")
    cl_after = [r[0] for r in _rows(conn, "MATCH (:Character {id: 'we_f_cl'})-[:OWNS_ITEM]->(i:ItemNode) RETURN i.id ORDER BY i.id") if r[0] not in cl_before]
    cl_blob = json.loads(_one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": cl_after[-1]})[0]) if cl_after else {}
    check("F7 (B8) commission_craft rejects worn garment, refunds on failure & delivers brewed item to client",
          r_worn.get("reason") == "garment_is_worn" and worn_g in wardrobe.worn_item_ids(conn, "we_f_cl") and g_after_worn == 200
          and not r_noing.get("ok") and g_after_ref == 200
          and r_comm.get("ok") and r_comm.get("mode") == "commissioned" and len(cl_after) == 1 and cl_blob.get("carrier") == "we_f_cl",
          f"worn={r_worn.get('reason')} ref={g_after_ref} cl_after={cl_after} carrier={cl_blob.get('carrier')}")

    # F8a (B9): claim_hideout coin conservation to (FOLK, county_id) + NPC consent check
    est0 = econ.load(conn)
    real_cty = next(iter(sorted((est0.get("counties") or {}).keys())), "")
    coin_ok = False
    if real_cty:
        _loc(conn, "we_f_ruin_c", "Overgrown Ruins", "Structure", {"kind": "Overgrown Ruins", "open_country": True, "biome": "Forest"}, parent=real_cty)
        _loc(conn, "we_f_ruin_rm", "Ruin Vault", "Room", {"room_role": "hut"}, parent="we_f_ruin_c")
        _soul(conn, "we_f_claimer", "Bryn Claimer", hidden=["Witch"], gold=150, room_id="we_f_ruin_rm")
        f0 = purse.balance(conn, (purse.FOLK, real_cty))
        cl_r = wp.claim_hideout(conn, "we_f_claimer", "we_f_ruin_c", t_f)
        f1 = purse.balance(conn, (purse.FOLK, real_cty))
        cg1 = int(_one(conn, "MATCH (c:Character {id: 'we_f_claimer'}) RETURN c.gold")[0])
        coin_ok = bool(cl_r.get("ok") and cg1 == 90 and f1 == f0 + 60)
    _item(conn, "we_f_witch", "we_f_unpl", "Slow Poison Phial", 40, bonus="slow_poison",
          blob={"kind": "witch_item", "craft": "slow_poison", "maker": "we_f_witch"})
    _unw_acc = ws.npc_accepts_craft_offer(conn, "we_f_da_unw", "we_f_witch", "slow_poison", t_f)
    check("F8a (B9) claim_hideout conserves coin to county FOLK & unwilling NPC declines dark craft offer",
          coin_ok and _unw_acc[0] is False, f"coin={coin_ok} unw={_unw_acc}")

    # F9 (I2, I3, I4, I5, I6, I8, M1, M2): Important & minor regressions
    _loc(conn, "we_f_vhut", "Swamp Witch's Hut", "Structure", {"kind": "Swamp Witch's Hut", "open_country": True}, parent="we_f_cty")
    _loc(conn, "we_f_vhrm", "Visitor Room", "Room", {"room_role": "hut"}, parent="we_f_vhut")
    _soul(conn, "we_f_vis", "Passing Traveller", gender="Male", room_id="we_f_vhrm")
    death_engine.kill(conn, "we_f_vis", "probe", at_minute=t_f)
    vh_blob = json.loads(_one(conn, "MATCH (s:LocationNode {id: 'we_f_vhut'}) RETURN s.blob")[0] or "{}")
    hint_dark = scene_context.witch_volatile_hint(conn, {"room_id": "we_f_vhrm"}, {"id": "we_f_king", "hidden_traits": []}, {"id": pid, "hidden_traits": []}, lit=False)
    # I4 reverse order: rite + simples first, then book_herbal study
    _soul(conn, "we_f_rev", "Tilda Reverse", room_id="we_f_kit")
    rev_bk = _item(conn, "we_f_rev", "we_f_rev_bk", "Herbal of Dioscorides", 96, blob={"kind": "book", "book_key": "book_herbal"})
    _item(conn, "we_f_rev", "we_f_rev_sp", "Wild Simples", 5, blob={"good_key": "wild_simples"})
    wp.record_moonlit_rite(conn, "we_f_rev", {"kind": "Burial Mound", "name": "Barrow"}, fm_day.toordinal(), True, "success")
    books.read_sitting(conn, "we_f_rev", rev_bk, advance=False); books.read_sitting(conn, "we_f_rev", rev_bk, advance=False)
    # I5 witnesses: exclude dead & unconscious, include awake & record Deed
    _soul(conn, "we_f_deadw", "Corpse Wit", room_id="we_f_vhrm")
    death_engine.kill(conn, "we_f_deadw", "probe", at_minute=t_f)
    _soul(conn, "we_f_uncon", "Sleeping Wit", room_id="we_f_vhrm")
    tte.add_temp_trait(conn, "we_f_uncon", "Unconscious", 120, t_f, source="probe")
    _soul(conn, "we_f_awake", "Awake Wit", room_id="we_f_vhrm")
    wits_f = wp.non_witch_witnesses(conn, "we_f_witch", "we_f_vhrm", {"we_f_witch": "we_f_vhrm", "we_f_deadw": "we_f_vhrm", "we_f_uncon": "we_f_vhrm", "we_f_awake": "we_f_vhrm"}, now_min=t_f)
    rite_w = wp.record_moonlit_rite(conn, "we_f_witch", {"kind": "Burial Mound", "name": "Barrow", "sid": "we_f_vhut"}, fm_day.toordinal(), True, "success", witnesses=wits_f, room_id="we_f_vhrm", now_min=t_f)
    # I6 good_key, I8 gaoled witch skipped, M1 kept past tense, M2 room_items craft key
    ev_gk = search.witch_evidence_kind(name="Unlabelled Jar", blob={"good_key": "fen_nightshade"})
    _soul(conn, "we_f_gw", "Gaoled Witch", hidden=["Witch"], traits=["Compassionate"], room_id="we_f_kit")
    conn.execute("MATCH (c:Character {id: 'we_f_gw'}) SET c.gaoled_until_day = $d", {"d": fm_day.toordinal() + 10})
    gw_blk = "we_f_gw" in ws._gaoled_cids(conn, ["we_f_gw"], fm_day.toordinal())
    cov_did = wl.record_witch_deed(conn, "witch_coven", "we_f_da_w1", partner_cid="we_f_da_w2", witnesses=("we_f_awake",), county_id="we_f_cty", now_min=t_f)
    cov_txt = deeds.render_known(conn, "we_f_awake", deeds.get(conn, cov_did), "told", t_f + 10) if cov_did else ""
    ri_p = RI.items_in_room(conn, "we_f_pbed", lit=True)
    has_cr = any(it.get("id") == "we_f_hx_pop" and it.get("craft") == "hex_poppet" for it in ri_p)
    check("F9 (I2-I6, I8, M1-M2) dark hideout silent, visitor death safe, reverse awakening, awake witness deed, good_key, gaol skip, kept & craft",
          hint_dark == "" and not vh_blob.get("witch_hut_vacant") and wp.is_witch_character(conn, "we_f_rev")
          and wits_f == ["we_f_awake"] and bool(rite_w.get("deed_id")) and ev_gk == "fen_nightshade"
          and gw_blk and " kept " in cov_txt and has_cr,
          f"hd={hint_dark!r} vh={vh_blob.get('witch_hut_vacant')} rev={wp.is_witch_character(conn, 'we_f_rev')} wits={wits_f} rd={rite_w.get('deed_id')} gk={ev_gk} gw={gw_blk} cov={cov_txt!r} cr={has_cr}")


def section_f_api(pid, fm_day):
    t_f = fm_day.toordinal() * 1440 + 600
    orig_locs, orig_lit = dict(_m.character_locations), _m._room_lit_for_viewer
    try:
        _m.character_locations[pid] = "we_f_kit"
        _m.character_locations["we_f_witch"] = "we_f_kit"
        _m.character_locations["we_f_da_unw"] = "we_f_kit"
        _unk_w = _m._dispatch_witch_social(pid, "commission", witch_cid="we_f_witch", craft_id="herbal_remedy", now_min=t_f, enforce_reach=True)
        _m.character_locations[pid] = ""
        _dest_blk = _m.post_witch_destroy(_m.WitchReq(item_id="we_f_unpl"))
        _m.character_locations[pid] = "we_f_gh"
        _reach_blk = _m.post_witch_craft(_m.WitchReq(craft_id="herbal_remedy", room_id="we_f_kit"))
        _claim_blk = _m.post_witch_hideout_claim(_m.WitchReq(struct_id="we_f_hut"))
        _div_blk = _m.post_witch_divine(_m.WitchReq(target_cid="we_f_stranger", room_id="we_f_kit"))
        _del_blk = _m.post_witch_deliver(_m.WitchReq(item_id="we_f_unpl", target_cid="we_f_witch", room_id="we_f_gh"))
        # M3: get_witch_station masks items[i].owner_name when not lit
        _m.character_locations[pid] = "we_f_kit"
        sj.enqueue(_m.conn, "we_f_kit", "witchcraft", item_id="wjob_m3_test", owner_cid="we_f_witch", return_room="we_f_kit", from_room="we_f_kit", work_min=30, now_min=t_f, meta={"craft": "herbal_remedy", "name": "Herbal Remedy", "maker": "we_f_witch"})
        _m._room_lit_for_viewer = lambda _p, _r: False
        _st_dark = _m.get_witch_station("we_f_kit")
        _it_dark = next((it for it in (_st_dark.get("queue") or {}).get("items") or () if it.get("item_id") == "wjob_m3_test"), {})
        sj.cancel_job(_m.conn, "we_f_kit", item_id="wjob_m3_test", kind="witchcraft")
    finally:
        _m._room_lit_for_viewer = orig_lit
        _m.character_locations.clear(); _m.character_locations.update(orig_locs)
    check("F8b (B9 & M3) /api/witch/* oracle, empty-cr destroy, reach guards & dark owner_name masking",
          _unk_w.get("reason") == "not_known_witch" and _dest_blk.get("reason") == "not_accessible"
          and _reach_blk.get("reason") == "not_in_room" and _claim_blk.get("reason") == "not_at_structure"
          and _div_blk.get("reason") == "not_in_room" and _del_blk.get("reason") == "target_not_in_room"
          and _it_dark.get("owner_name") == "someone in the dark",
          f"unk={_unk_w} dest={_dest_blk} reach={_reach_blk} claim={_claim_blk} div={_div_blk} del={_del_blk} m3={_it_dark.get('owner_name')!r}")


def main():
    print("=== Witch Experience & Wild POI integration probe ===")
    conn = _m.conn
    sj.configure(conn); je.configure(conn); wc.configure(conn); conditions.configure(conn)
    skills.ensure_schema(conn); workplace.ensure_schema(conn); clergy_gen.ensure_schema(conn)
    prow = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
    pid = prow[0] if prow else ""; check("found player character in world", bool(pid))
    fm_day, dm_day = _moon_days()
    section_a(conn, pid, fm_day); section_b(conn, fm_day, dm_day); section_c(conn, pid, fm_day); section_d(conn, pid, fm_day); section_e(conn, pid, fm_day); section_f(conn, pid, fm_day, dm_day)
    if pid and fm_day:
        section_f_api(pid, fm_day)
    print(f"\n=== {PASS} passed, {FAIL} failed ==="); sys.exit(0 if FAIL == 0 else 1)

if __name__ == "__main__": main()
