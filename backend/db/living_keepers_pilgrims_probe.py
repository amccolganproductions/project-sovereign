"""living_keepers_pilgrims_probe.py — Epic 2 end-to-end core integration probe.

Covers Finite Keepers & Non-Respawn, Franchises/Bribery/Migrants, 10-Faith Player
Pilgrimages & Shrine Relics, Coin-Conserving NPC Pilgrims & Parley Chips, and
Isolated Monastery & Hermitage life. World-agnostic, zero-LLM, zero SKIP.
"""
import datetime, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py."); sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu, main as app_main, tick_engine as te, trade_api, travel_api, world_api  # noqa: E402
from db import (  # noqa: E402
    books, crime_actions as ca, current_thread as ct, death_engine, deed_catalog, deeds, econ,
    econ_step, finance_engine as fe, generate_on_demand as god, holy_sites as hs,
    justice_engine as je, keeper_franchises as kf, knights, landmark_plans as lp,
    merchant_stay as ms, merchant_travel as mt, monastery_life as ml, outfit_store as os_,
    petitions, pilgrimage_vows as pv, placeholder_generator as pg, poi_reports as pr,
    probe_fixtures as pf, purse, religion, religion_catalog as rc, religion_mechanics as rm, station_jobs as sj,
    tolls, virtues, visits, witch_pois, workplace, world_paths,
)

PASSED, FAILED = [], []
DAY0 = datetime.date(1066, 8, 12)
DAY_ORD, DOB_ADULT = DAY0.toordinal(), datetime.date(1038, 4, 5)


def check(label, cond, detail=""):
    (PASSED if cond else FAILED).append(label)
    print(("PASS " if cond else "FAIL ") + label + (f" — {detail}" if detail and not cond else ""))

def _rows(conn, q, p=None):
    res, out = conn.execute(q, p or {}), []
    while res.has_next(): out.append(res.get_next())
    return out
def _one(conn, q, p=None): r = _rows(conn, q, p); return r[0] if r else None
def _set_clock(conn, d, minute=600):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t", {"d": d, "t": int(minute)})
def _char_count(conn):
    return int((_one(conn, "MATCH (c:Character) RETURN count(c)") or [0])[0])
def _move(conn, cid, loc_id):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->() DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc_id})
    app_main.character_locations[str(cid)] = str(loc_id)
def _loc(conn, lid, name, ltype, blob=None, parent=None, x=140.0, y=140.0):
    conn.execute("MATCH (l:LocationNode {id: $i}) DETACH DELETE l", {"i": lid})
    pf.create_full(conn, "LocationNode", {
        "id": lid, "name": name, "type": ltype, "x": float(x), "y": float(y),
        "blob": json.dumps(blob) if isinstance(blob, dict) else str(blob or ""),
    })
    if parent:
        conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) CREATE (p)-[:CONTAINS]->(c)", {"p": parent, "c": lid})
def _soul(conn, cid, name, *, gender="Male", roles=None, noble=False, loc_id=None, works_at=None,
          gold=400, faith="rel_catholic", traits=None, hidden=None):
    conn.execute("MATCH (c:Character {id: $i}) DETACH DELETE c", {"i": cid})
    pf.create_full(conn, "Character", {
        "id": cid, "name": name, "gender": gender, "dob": DOB_ADULT, "is_noble": bool(noble),
        "roles": list(roles or ["Resident"]), "gold": int(gold), "visible_traits": list(traits or []),
        "hidden_traits": list(hidden or []), "physical_traits": [], "home_id": str(loc_id or ""),
    })
    if loc_id: _move(conn, cid, loc_id)
    if works_at: workplace.set_workplace(conn, cid, works_at, role=(roles[0] if roles else "Resident"))
    if faith:
        conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": cid, "r": faith})
def _ensure_rel(conn, rid="rel_catholic"):
    if not _one(conn, "MATCH (r:ReligionNode {id: $r}) RETURN r.id", {"r": rid}):
        pf.create_full(conn, "ReligionNode", {"id": rid, "name": "Catholic"})


def _build_fixture(conn, pid):
    _ensure_rel(conn, "rel_catholic"); _ensure_rel(conn, "rel_norse")
    if not religion.religion_of(conn, pid)[0]:
        conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: 'rel_catholic'}) CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": pid})
    pf_faith = rc.resolve_id(religion.religion_of(conn, pid)[0] or "rel_catholic")
    clergy_cfg = (rc.get(pf_faith) or {}).get("clergy") or {}
    if not bool(clergy_cfg.get("celibate")) or not (clergy_cfg.get("monk") or clergy_cfg.get("nun")):
        pf_faith = "rel_catholic"; clergy_cfg = (rc.get(pf_faith) or {}).get("clergy") or {}
        conn.execute("MATCH (c:Character {id: $c})-[r:FOLLOWS_RELIGION]->() DELETE r", {"c": pid})
        conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": pid, "r": pf_faith})
    _ensure_rel(conn, pf_faith)
    monk_role = clergy_cfg.get("monk") or clergy_cfg.get("nun") or "Monk"
    monastic_role = clergy_cfg.get("monastic") or clergy_cfg.get("parish") or monk_role
    vow_gender = "Female" if (clergy_cfg.get("nun") and not clergy_cfg.get("monk")) else "Male"
    wrong_faith = "rel_norse" if pf_faith != "rel_norse" else "rel_catholic"
    _ensure_rel(conn, wrong_faith)
    cid, tid, cid_nb, tid_nb = "e2_c_home", "e2_t_home", "e2_c_nb", "e2_t_nb"
    town, bp_mill, mill, mroom = "e2_town", "e2_bp_mill", "e2_mill", "e2_mill_rm"
    toll, troom, shop, sroom = "e2_toll", "e2_toll_rm", "e2_smith", "e2_smith_rm"
    cabin, croom, mon, mon_ch, mon_dm, mon_sc = "e2_cabin", "e2_cabin_rm", "e2_mon", "e2_mon_ch", "e2_mon_dm", "e2_mon_sc"
    herm, hroom, house, h_nb, town_nb = "e2_herm", "e2_herm_rm", "e2_house", "e2_house_nb", "e2_town_nb"
    _loc(conn, cid, "Weymere", "County", {"wealth_mult": 1.0, "corruption": 45}, x=140.0, y=140.0)
    _loc(conn, cid_nb, "Bracken", "County", {"wealth_mult": 1.0}, x=145.0, y=140.0)
    conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:BORDERS]->(b), (b)-[:BORDERS]->(a)", {"a": cid, "b": cid_nb})
    for t_id, t_nm, c_id, holder in ((tid, "County of Weymere", cid, pid), (tid_nb, "County of Bracken", cid_nb, None)):
        conn.execute("MATCH (t:TitleNode {id: $i}) DETACH DELETE t", {"i": t_id})
        pf.create_full(conn, "TitleNode", {"id": t_id, "name": t_nm, "tier": "Count", "gold": 5000, "military_strength": 1})
        conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) CREATE (t)-[:CAPITAL_LOCATION]->(l)", {"t": t_id, "l": c_id})
        conn.execute("MATCH (t:TitleNode {id: $t}), (r:ReligionNode {id: $r}) CREATE (t)-[:STATE_RELIGION]->(r)", {"t": t_id, "r": pf_faith})
        if holder: conn.execute("MATCH (c:Character {id: $p}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"p": holder, "t": t_id})
    _loc(conn, town, "Weymouth", "Settlement", {"kind": "Town", "seat": True}, parent=cid, x=140.0, y=140.0)
    _loc(conn, house, "Cottager's House", "Structure", {"charter_subcategory": "Cottage"}, parent=town)
    _loc(conn, bp_mill, "Wey River", "River", {"kind": "Watermill"}, parent=cid, x=141.0, y=140.0)
    _loc(conn, mill, "Wey Watermill", "Structure", {"charter_subcategory": "Watermill", "kind": "Watermill"}, parent=bp_mill)
    _loc(conn, mroom, "Mill Floor", "Room", {"room_role": "work"}, parent=mill)
    _loc(conn, toll, "Wey Bridge Toll", "Structure", {"charter_subcategory": "Toll House", "kind": "Toll House", "toll_kind": "bridge"}, parent=cid)
    _loc(conn, troom, "Toll Room", "Room", {"room_role": "work"}, parent=toll)
    _loc(conn, shop, "Wey Smithy", "Structure", {"charter_subcategory": "Blacksmith", "kind": "Blacksmith"}, parent=town)
    _loc(conn, sroom, "Forge Floor", "Room", {"room_role": "work"}, parent=shop)
    _loc(conn, cabin, "Pine Hunter's Cabin", "Structure", {"charter_subcategory": "Hunter's Cabin", "kind": "Hunter's Cabin"}, parent=cid)
    _loc(conn, croom, "Cabin Room", "Room", {"room_role": "hall"}, parent=cabin)
    _loc(conn, mon, "St Chad's Priory", "Structure", {"charter_subcategory": "Isolated Monastery", "religious_plan": "monastery"}, parent=cid)
    _loc(conn, mon_ch, "Priory Church", "Room", {"plan_key": "church", "room_role": "chapel"}, parent=mon)
    _loc(conn, mon_dm, "Priory Dormitory", "Room", {"plan_key": "dormitory", "room_role": "bedroom"}, parent=mon)
    _loc(conn, mon_sc, "Priory Scriptorium", "Room", {"plan_key": "scriptorium", "room_role": "work"}, parent=mon)
    _loc(conn, herm, "Mossy Hermitage", "Structure", {"charter_subcategory": "Hermitage", "kind": "Hermitage"}, parent=cid)
    _loc(conn, hroom, "Hermit's Cell", "Room", {"room_role": "hall"}, parent=herm)
    _loc(conn, town_nb, "Bracken Market", "Settlement", {"kind": "Town"}, parent=cid_nb, x=145.0, y=140.0)
    _loc(conn, h_nb, "Bracken Cottage", "Structure", {"charter_subcategory": "Cottage"}, parent=town_nb)
    est = econ.load(conn)
    for c_i in (cid, cid_nb):
        ec = econ.county(est, c_i); ec.setdefault("church_d", 1000); ec.setdefault("folk_d", 2000); ec["band"] = "enough"
    econ.save(conn, est)
    _soul(conn, "e2_c1", "Aelric Miller", roles=["Resident", "Labourer"], loc_id=house, gold=900, faith=pf_faith)
    _soul(conn, "e2_c2", "Bram Local", roles=["Resident", "Peasant"], loc_id=house, gold=800, faith=pf_faith)
    _soul(conn, "e2_c3", "Cedd Hand", roles=["Resident", "Labourer"], loc_id=house, gold=700, faith=pf_faith)
    _soul(conn, "e2_c4", "Doda Hand", roles=["Resident", "Labourer"], loc_id=house, gold=600, faith=pf_faith)
    _soul(conn, "e2_mig", "Dunn Migrant", roles=["Resident", "Peasant"], loc_id=h_nb, gold=300, faith=pf_faith)
    _soul(conn, "e2_stw", "Giles Steward", roles=["Resident", "Steward"], loc_id=house, gold=200, faith=pf_faith, traits=["Deceitful", "Greedy"])
    _soul(conn, "e2_monk", "Brother Oswin", gender=vow_gender, roles=list(dict.fromkeys([monastic_role, monk_role])), loc_id=mon_sc, works_at=mon, gold=100, faith=pf_faith)
    _soul(conn, "e2_hermit", "Father Bede", roles=["Hermit"], loc_id=hroom, works_at=herm, gold=80, faith=pf_faith)
    _soul(conn, "e2_pilg", "Wulf Pilgrim", roles=["Resident"], loc_id=house, gold=400, faith=pf_faith)
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = CASE WHEN coalesce(c.gold, 0) < 3000 THEN 3000 ELSE c.gold END", {"p": pid})
    return dict(cid=cid, tid=tid, cid_nb=cid_nb, tid_nb=tid_nb, town=town, bp_mill=bp_mill, mill=mill, mroom=mroom,
                toll=toll, troom=troom, shop=shop, sroom=sroom, cabin=cabin, croom=croom, mon=mon, mon_ch=mon_ch,
                mon_dm=mon_dm, mon_sc=mon_sc, herm=herm, hroom=hroom, house=house, h_nb=h_nb, town_nb=town_nb,
                faith=pf_faith, vow_gender=vow_gender, wrong_faith=wrong_faith)


def section_1_keepers(conn, pid, fx):
    print("S1: Finite Keepers & Non-Respawn")
    check("S1 Waystation pruned from OCCUPATIONS", "Waystation" not in pg.OCCUPATIONS)
    check("S1 Hunter's Cabin in Tier 3 marginal & CABIN_HIDEOUT_KINDS",
          "Hunter's Cabin" in kf.TIER3_MARGINAL_KINDS and "Hunter's Cabin" in witch_pois.CABIN_HIDEOUT_KINDS)
    for sid, kind in ((fx["mill"], "Watermill"), (fx["toll"], "Toll House"), (fx["shop"], "Blacksmith"), (fx["cabin"], "Hunter's Cabin")):
        res = kf.on_keeper_vacated(conn, sid, kind, "", DAY_ORD)
        check(f"S1 on_keeper_vacated marks {kind} vacant", res.get("ok") and kf.is_structure_vacant(conn, sid), str(res))
    n0 = _char_count(conn)
    for sid in (fx["mill"], fx["toll"], fx["shop"], fx["cabin"]):
        god.backfill_structure_occupants(conn, sid)
    check("S1 backfill_structure_occupants never respawns ever_staffed/vacant sites", _char_count(conn) == n0)
    wb = world_api.world_building(fx["mill"])
    check("S1 world_building keeps vacant Watermill empty (no magic respawn)", len(wb.get("occupants") or []) == 0 and _char_count(conn) == n0)
    pe = {"etype": "tollgate", "data": {"id": fx["toll"], "county": fx["cid"], "name": "Wey Bridge Toll", "kind": "bridge"}}
    kbar = travel_api._bring_keeper_to_bar({"char_id": pid, "state": "event", "pending_event": pe}, pe)
    check("S1 _bring_keeper_to_bar returns None on vacant Toll House (no respawn)", kbar is None and _char_count(conn) == n0)
    est = econ.load(conn)
    ec = econ.county(est, fx["cid"]); ec["industries"] = [{"id": "ind_e2_cab", "kind": "hunting_lodge", "subcat": "Hunter's Cabin", "level": 1, "structure_id": fx["cabin"], "master_cid": "", "vacant_since": DAY_ORD}]
    est.setdefault("succession", {})["ind_e2_cab"] = {"cid": "", "how": "vacant", "due": DAY_ORD - 1, "county": fx["cid"], "kind": "hunting_lodge", "subcat": "Hunter's Cabin", "structure_id": fx["cabin"]}
    econ_step._fill_due_successions(conn, est, DAY_ORD, {})
    check("S1 econ_step never mints master for finite-county Tier 3 vacancy", _char_count(conn) == n0)
    _move(conn, pid, fx["house"])
    rem_cl = trade_api.post_franchise_claim(trade_api.FranchiseBody(sid=fx["cabin"]))
    check("S1 B1 remote Tier 3 shelter claim refused without presence", not rem_cl.get("ok"), str(rem_cl))
    _move(conn, pid, fx["mroom"])
    sq_t1 = trade_api.post_franchise_claim(trade_api.FranchiseBody(sid=fx["mill"]))
    check("S1 squatting Tier 1 franchise refused", not sq_t1.get("ok") and sq_t1.get("refused") is True, str(sq_t1))
    _move(conn, pid, fx["croom"])
    cl_t3 = trade_api.post_franchise_claim(trade_api.FranchiseBody(sid=fx["cabin"]))
    check("S1 claiming vacant Tier 3 cabin succeeds when present", cl_t3.get("ok") is True and cl_t3.get("owner_cid") == pid, str(cl_t3))


def section_2_franchises_bribery_migrants(conn, pid, fx):
    print("S2: Franchises, Bribery, Migrants & POI Reports")
    st_f = kf.load_state(conn)
    pet_mill = (st_f["vacancies"].get(fx["mill"]) or {}).get("petition_id") or ""
    check("S2 Tier 1 vacancy opened franchise_grant petition", bool(pet_mill), str(st_f["vacancies"].get(fx["mill"])))
    p_ref = petitions.petition_by_id(conn, pet_mill)
    r_ref = petitions.answer(conn, pid, pet_mill, "refuse")
    vac_after_ref = (kf.load_state(conn)["vacancies"].get(fx["mill"]) or {})
    check("S2 refuse keeps franchise vacant and records refused_cids",
          r_ref.get("ok") and kf.is_structure_vacant(conn, fx["mill"]) and p_ref["cid"] in (vac_after_ref.get("refused_cids") or []), str(vac_after_ref))
    # Waive via API on mill (own county) -> 0 coin moved
    fs = trade_api.get_franchise_state(sid=fx["mill"])
    c_w = fs["candidates"][0]["cid"]
    pre_c = purse.balance(conn, (purse.CHAR, c_w))
    r_wv = trade_api.post_franchise_appoint(trade_api.FranchiseBody(sid=fx["mill"], candidate_cid=c_w, waive=True))
    check("S2 franchise appoint 'waive' installs keeper with 0 fine & 0 coin change",
          r_wv.get("ok") and r_wv.get("paid") == 0 and purse.balance(conn, (purse.CHAR, c_w)) == pre_c, str(r_wv))
    # Open toll petition for non-resting e2_c3 -> grant transfers entry fine penny-exact CHAR -> TITLE
    conn.execute("MATCH (c:Character {id: 'e2_c3'}) SET c.gold = 1200")
    v_tol = kf.on_keeper_vacated(conn, fx["toll"], "Toll House", "", DAY_ORD)
    pet_toll = v_tol.get("petition_id") or ""
    p_tol = petitions.petition_by_id(conn, pet_toll)
    c_tol, fine_tol = p_tol["cid"], int(p_tol.get("entry_fine_d") or 0)
    pre_sum = purse.balance(conn, (purse.CHAR, c_tol)) + purse.balance(conn, (purse.TITLE, fx["tid"]))
    pre_title = purse.balance(conn, (purse.TITLE, fx["tid"]))
    r_gr = petitions.answer(conn, pid, pet_toll, "grant")
    post_sum = purse.balance(conn, (purse.CHAR, c_tol)) + purse.balance(conn, (purse.TITLE, fx["tid"]))
    check("S2 franchise_grant 'grant' transfers entry fine penny-exact & staffs site",
          r_gr.get("ok") and fine_tol > 0 and post_sum == pre_sum and purse.balance(conn, (purse.TITLE, fx["tid"])) == pre_title + fine_tol
          and workplace.workplace_of(conn, c_tol) == fx["toll"] and not kf.is_structure_vacant(conn, fx["toll"]),
          f"fine={fine_tol} delta={purse.balance(conn, (purse.TITLE, fx['tid'])) - pre_title}")
    # Re-vacate mill for e2_c4 -> petitions.answer 'waive' transfers 0 coin & staffs mill
    conn.execute("MATCH (c:Character {id: 'e2_c4'}) SET c.gold = 1500")
    v_mw = kf.on_keeper_vacated(conn, fx["mill"], "Watermill", c_w, DAY_ORD + 1)
    p_mw = petitions.petition_by_id(conn, v_mw.get("petition_id") or "")
    pre_c4 = purse.balance(conn, (purse.CHAR, p_mw["cid"]))
    r_pw = petitions.answer(conn, pid, p_mw["id"], "waive")
    check("S2 franchise_grant 'waive' petition installs keeper with 0 coin change",
          r_pw.get("ok") and purse.balance(conn, (purse.CHAR, p_mw["cid"])) == pre_c4 and workplace.workplace_of(conn, p_mw["cid"]) == fx["mill"], str(r_pw))
    # Re-vacate mill to verify poi_reports vacant franchise badge + zero-omniscience
    kf.on_keeper_vacated(conn, fx["mill"], "Watermill", p_mw["cid"], DAY_ORD + 1)
    pr.save_reports(conn, {})
    check("S2 poi_reports zero-omniscience before visit/briefing", pr.badges_for_county(conn, pid, fx["cid"], DAY_ORD + 1) == {})
    pr.record_self_visit(conn, pid, fx["mill"], day_ord=DAY_ORD + 1)
    bdg = pr.badges_for_county(conn, pid, fx["cid"], today_ord=DAY_ORD + 1).get(fx["mill"]) or {}
    check("S2 poi_reports records Tier 1 vacant franchise badge", bdg.get("stalled") == "vacant franchise", str(bdg))
    # Dishonest steward bribe -> penny-exact CHAR->CHAR + bribery/embezzlement deeds + virtues.judge
    fst = fe._load_state(conn); fst.setdefault("steward", {})[fx["tid"]] = {"cid": "e2_stw", "honest": False}; fe._save_state(conn, fst)
    b_pre = purse.balance(conn, (purse.CHAR, "e2_c2")) + purse.balance(conn, (purse.CHAR, "e2_stw"))
    b_stw0 = purse.balance(conn, (purse.CHAR, "e2_stw"))
    br = kf.steward_bribe_hook(conn, fx["cid"], fx["mill"], "e2_c2", "e2_stw", 50, DAY_ORD + 1, witnesses=[pid])
    b_post = purse.balance(conn, (purse.CHAR, "e2_c2")) + purse.balance(conn, (purse.CHAR, "e2_stw"))
    check("S2 dishonest steward_bribe_hook conserves coin & logs bribery + embezzlement",
          br.get("ok") and br.get("accepted") and b_post == b_pre and purse.balance(conn, (purse.CHAR, "e2_stw")) == b_stw0 + 50
          and bool(br.get("bribery_deed")) and bool(br.get("embezzlement_deed")), str(br))
    # B3 regressions: Tier 2 fee=0, occupied/residential/religious/ineligible appoint refused, promotion vacates old shop
    fs_t2 = trade_api.get_franchise_state(sid=fx["shop"])
    b_occ = trade_api.post_franchise_appoint(trade_api.FranchiseBody(sid=fx["toll"], candidate_cid="e2_c1"))
    b_res = trade_api.post_franchise_appoint(trade_api.FranchiseBody(sid=fx["house"], candidate_cid="e2_c1"))
    b_rel = trade_api.post_franchise_appoint(trade_api.FranchiseBody(sid=fx["mon"], candidate_cid="e2_c1"))
    b_inel = trade_api.post_franchise_appoint(trade_api.FranchiseBody(sid=fx["mill"], candidate_cid="e2_monk"))
    check("S2 B3 Tier-2 fine=0 & appoint rejects occupied/residential/religious/ineligible",
          fs_t2.get("entry_fine_d") == 0 and not b_occ.get("ok") and not b_res.get("ok") and not b_rel.get("ok") and not b_inel.get("ok"),
          f"t2={fs_t2.get('entry_fine_d')} occ={b_occ} res={b_res} rel={b_rel} inel={b_inel}")
    # Daily vacancy pass: Tier 2 local fill (day + 8), promotion vacates old shop, stale petition cleared & >45d migrant trickle
    n_pre_pass = _char_count(conn)
    dp_t2 = kf.daily_vacancy_pass(conn, DAY_ORD + 8)
    t2_keeper = next((x["cid"] for x in dp_t2["filled"] if x["struct_id"] == fx["shop"]), "")
    check("S2 daily_vacancy_pass fills Tier 2 from living locals (0 minted souls)",
          bool(t2_keeper) and _char_count(conn) == n_pre_pass, str(dp_t2))
    # Promoting Tier 2 keeper to Tier 1 mill marks vacated shop vacant (B3)
    kf.apply_franchise_grant(conn, pid, fx["mill"], t2_keeper, fine_d=0, waive=True, day_ord=DAY_ORD + 9)
    check("S2 B3 promoting Tier-2 keeper vacates their former workshop", kf.is_structure_vacant(conn, fx["shop"]))
    kf.on_keeper_vacated(conn, fx["mill"], "Watermill", t2_keeper, DAY_ORD + 9)
    # B5 stale petition_id cleared by daily_vacancy_pass + >45d unmarried migrant (skipping married border peasant)
    _soul(conn, "e2_mig_a", "Aed Married", roles=["Resident", "Peasant"], loc_id=fx["h_nb"], gold=200, faith=fx["faith"])
    _soul(conn, "e2_mig_sp", "Beda Spouse", gender="Female", roles=["Resident"], loc_id=fx["h_nb"], gold=100, faith=fx["faith"])
    conn.execute("MATCH (a:Character {id: 'e2_mig_a'}), (b:Character {id: 'e2_mig_sp'}) CREATE (a)-[:MARRIED_TO]->(b)")
    st_m = kf.load_state(conn); st_m["vacancies"][fx["mill"]].update(petition_id="pet_stale_ghost", status="petition", vacated_day=DAY_ORD); kf.save_state(conn, st_m)
    for c_loc in ("e2_c1", "e2_c2", "e2_c3", "e2_c4"):
        if not workplace.workplace_of(conn, c_loc): workplace.set_workplace(conn, c_loc, fx["toll"], role="Toll Keeper")
    n_pre_mig = _char_count(conn)
    dp_mig = kf.daily_vacancy_pass(conn, DAY_ORD + 50)
    check("S2 B5 stale petition cleared & >45d migrant moves unmarried soul (0 minted, skips married)",
          any(x["cid"] == "e2_mig" and x["to_county"] == fx["cid"] for x in dp_mig["migrated"])
          and not any(x["cid"] == "e2_mig_a" for x in dp_mig["migrated"]) and _char_count(conn) == n_pre_mig, str(dp_mig))


def section_3_pilgrimages(conn, pid, fx):
    print("S3: 10-Faith Player Pilgrimages, broken_vow & Shrine Relics")
    check("S3 deed_catalog has 167 entries including broken_vow, wrecking & virtues axis",
          len(deed_catalog.CATALOG) == 167 and "broken_vow" in deed_catalog.CATALOG and "broken_vow" in virtues.DEED_VIRTUES
          and "wrecking" in deed_catalog.CATALOG and "wrecking" in virtues.DEED_VIRTUES, str(len(deed_catalog.CATALOG)))
    # Register our priory as a holy site of player's faith for deterministic local presence & relic checks
    r_st = hs._load_state(conn); r_st.setdefault("holy_sites", {})[fx["mon"]] = {
        "faith": fx["faith"], "rank": hs.GREAT, "county": fx["cid"], "name": "St Chad's Priory",
        "relic": "the bones of Saint Chad", "x": 140.0, "y": 140.0}
    conn.execute("MATCH (g:GameState) SET g.religion_state = $s", {"s": json.dumps(r_st)})
    # Spyglass peek (not present) must NOT create shrine relic
    _move(conn, pid, fx["house"])
    world_api.world_building(fx["mon"])
    check("S3 non-present spyglass world_building does NOT mint shrine relic", pv._find_relic(conn, fx["mon"]) is None)
    # B1 remote relic steal refused BEFORE present visit (even passing player's own room); B2 unvowed complete refused
    rem_stl = trade_api.post_pilgrimage_relic_steal(trade_api.PilgrimBody(site_id=fx["mon"], room_id=fx["house"]))
    _move(conn, pid, fx["mon_ch"])
    unvowed_comp = trade_api.post_pilgrimage_complete(trade_api.PilgrimBody(site_id=fx["mon"], alms_d=0, seek_absolution=False))
    st_no_vow = trade_api.get_pilgrimage_state(site_id=fx["mon"])
    check("S3 B1/B2 remote relic steal & unvowed complete refused; at_vow_site False without vow",
          not rem_stl.get("ok") and pv._find_relic(conn, fx["mon"]) is None and not unvowed_comp.get("ok") and st_no_vow.get("at_vow_site") is False,
          f"stl={rem_stl} comp={unvowed_comp} st={st_no_vow}")
    _move(conn, pid, fx["house"])
    # Swear penitential vow + check current_thread + B2 remote relic_present False
    sw = trade_api.post_pilgrimage_swear(trade_api.PilgrimBody(site_id=fx["mon"], kind="penitential", style="humble"))
    st_rem_vow = trade_api.get_pilgrimage_state()
    th_v = ct.build_thread(conn, pid, DAY_ORD * 1440 + 600)
    check("S3 swear_vow + remote relic_present False + current_thread <=320 chars, 0 quotes",
          sw.get("ok") and st_rem_vow.get("relic_present") is False and st_rem_vow.get("at_vow_site") is False
          and "St Chad's Priory" in th_v["text"] and "bones of Saint Chad" in th_v["text"]
          and len(th_v["text"]) <= ct.MAX_CHARS and '"' not in th_v["text"], f"st={st_rem_vow} th={th_v['text']}")
    # Record a grave sin to test absolution, then move player to priory church & complete with alms
    sin_id = deeds.record(conn, "murder", pid, place_id=fx["house"], county_id=fx["cid"], minute=DAY_ORD * 1440, deed_id="e2_test_sin")
    _move(conn, pid, fx["mon_ch"])
    world_api.world_building(fx["mon"])
    check("S3 present world_building lazily ensures physical shrine relic", (pv._find_relic(conn, fx["mon"]) or {}).get("id") is not None)
    p0, ch0 = purse.balance(conn, (purse.CHAR, pid)), purse.balance(conn, (purse.CHURCH, fx["cid"]))
    pi0 = int((_one(conn, "MATCH (c:Character {id: $p}) RETURN coalesce(c.piety, 50)", {"p": pid}) or [50])[0])
    comp = trade_api.post_pilgrimage_complete(trade_api.PilgrimBody(site_id=fx["mon"], alms_d=24, seek_absolution=True))
    p1, ch1 = purse.balance(conn, (purse.CHAR, pid)), purse.balance(conn, (purse.CHURCH, fx["cid"]))
    sin_abs = bool((_one(conn, "MATCH (d:Deed {id: $d}) RETURN coalesce(d.absolved, false)", {"d": sin_id}) or [False])[0])
    worn_hang = ((os_.load_outfit(conn, pid) or {}).get("worn") or {}).get(pv.BADGE_SLOT) or {}
    check("S3 complete_pilgrimage conserves alms, grants piety, absolves sin, equips badge on hanging",
          comp.get("ok") and p0 - p1 == 24 and ch1 - ch0 == 24 and int(comp.get("piety") or 0) > pi0
          and sin_abs and pv.has_pilgrim_badge(conn, pid) and worn_hang.get("g") == pv.BADGE_GID and bool(comp.get("deed_id")), str(comp))
    comp2 = trade_api.post_pilgrimage_complete(trade_api.PilgrimBody(site_id=fx["mon"], alms_d=0))
    check("S3 B2 double complete_pilgrimage refused once vow is fulfilled", not comp2.get("ok"), str(comp2))
    # Overdue vow expiry via daily_vow_check -> broken_vow deed
    sw2 = pv.swear_vow(conn, pid, fx["mon"], kind="devotional", style="humble", day_ord=DAY_ORD)
    exp = pv.daily_vow_check(conn, DAY_ORD + pv.VOW_DAYS + 2)
    check("S3 daily_vow_check expires overdue vow & records broken_vow deed",
          sw2.get("ok") and len(exp.get("broken") or []) == 1 and bool(exp["broken"][0].get("deed_id")), str(exp))
    # Relic theft with witness in church -> theft_witness_check + OWNS_ITEM + church_seized/theft deeds + poi_reports relic missing
    _move(conn, "e2_monk", fx["mon_ch"])
    from db import sneak_state as _ss_p
    _tw_calls, _orig_tw = [], _ss_p.theft_witness_check
    def _spy_tw(*a, **kw): _tw_calls.append(a); return _orig_tw(*a, **kw)
    _ss_p.theft_witness_check = _spy_tw
    try:
        stl = trade_api.post_pilgrimage_relic_steal(trade_api.PilgrimBody(site_id=fx["mon"], room_id=fx["mon_ch"]))
    finally:
        _ss_p.theft_witness_check = _orig_tw
    owns_rel = bool(_one(conn, "MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.id", {"p": pid, "i": stl.get("item_id") or ""}))
    pr.record_self_visit(conn, pid, fx["mon"], day_ord=DAY_ORD + 2)
    rbdg = pr.badges_for_county(conn, pid, fx["cid"], today_ord=DAY_ORD + 2).get(fx["mon"]) or {}
    check("S3 steal_shrine_relic invokes theft_witness_check, transfers OWNS_ITEM, logs church_seized/theft & updates poi_reports",
          stl.get("ok") and len(_tw_calls) == 1 and owns_rel and bool(stl.get("sacrilege_deed_id")) and bool(stl.get("theft_deed_id"))
          and rbdg.get("relic_present") is False and rbdg.get("stalled") == "relic missing", f"stl={stl} bdg={rbdg} tw={len(_tw_calls)}")
    _move(conn, "e2_monk", fx["mon_sc"])


def section_4_npc_pilgrims_and_chips(conn, pid, fx):
    print("S4: Coin-Conserving NPC Pilgrims, Monastery Lodging & Parley Chips")
    check("S4 MAX_PILGRIMS == 12", mt.MAX_PILGRIMS == 12)
    # Real road tolls strictly from pilgrim's purse via tolls.credit_treasury
    est = econ.load(conn)
    j_toll = {"char_id": "e2_pilg", "kind": mt.PILGRIM_KIND, "tolls": [{"county": fx["cid"], "kind": "bridge", "own": False}],
              "trip_meta": {"site_loc": fx["mon"], "site_name": "St Chad's Priory", "site_county": fx["cid"], "budget": {"road_tolls_d": 20, "lodging_d": 20, "shrine_offering_d": 20}}}
    pg0, tg0 = purse.balance(conn, (purse.CHAR, "e2_pilg")), purse.balance(conn, (purse.TITLE, fx["tid"]))
    paid_t = mt._pay_trip_tolls(conn, j_toll, econ_st=est)
    pg1, tg1 = purse.balance(conn, (purse.CHAR, "e2_pilg")), purse.balance(conn, (purse.TITLE, fx["tid"]))
    check("S4 NPC pilgrim road tolls conserve coin (CHAR -> TITLE)", paid_t > 0 and pg0 - pg1 == paid_t and tg1 - tg0 == paid_t, f"paid={paid_t}")
    # Wild Isolated Monastery lodging: church by day, dormitory by night, coin-conserving lodging payment
    j_mon = {"char_id": "e2_pilg", "char_name": "Wulf Pilgrim", "kind": mt.PILGRIM_KIND, "from": fx["town_nb"], "to": fx["mon"],
             "trip_id": "plg_e2_1", "home_loc": fx["h_nb"], "trip_meta": j_toll["trip_meta"]}
    stayed = ms.begin_travel_stay(conn, j_mon, est, DAY_ORD)
    econ.save(conn, est)
    sp_day, sp_night = visits.staying_place_for(conn, "e2_pilg", 10.0, econ_st=est), visits.staying_place_for(conn, "e2_pilg", 23.0, econ_st=est)
    pg_n0, ch_n0 = purse.balance(conn, (purse.CHAR, "e2_pilg")), purse.balance(conn, (purse.CHURCH, fx["cid"]))
    paid_n = ms.pay_travel_nights(conn, "e2_pilg", ms.travel_stay_of(est, "e2_pilg"), DAY_ORD + 1, est)
    econ.save(conn, est)
    pg_n1, ch_n1 = purse.balance(conn, (purse.CHAR, "e2_pilg")), purse.balance(conn, (purse.CHURCH, fx["cid"]))
    check("S4 wild Isolated Monastery pilgrim stay: church day / dormitory night & CHAR->CHURCH lodging",
          stayed and sp_day == (fx["mon_ch"], "At the shrine") and sp_night == (fx["mon_dm"], "Asleep")
          and paid_n > 0 and pg_n0 - pg_n1 == paid_n and ch_n1 - ch_n0 == paid_n, f"day={sp_day} night={sp_night} paid={paid_n}")
    # current_thread for NPC pilgrim (with soul_spend goal reason) -> exact shrine, relic, reason, <=320, 0 quotes
    fst = fe._load_state(conn); fst.setdefault("soul_goals", {})["e2_pilg"] = ["pilgrimage", 120, 120, "pp:100", "", 0, 0, 0, 0]; fe._save_state(conn, fst)
    th_npc = ct.build_thread(conn, "e2_pilg", DAY_ORD * 1440 + 600)
    check("S4 NPC pilgrim current_thread shows shrine, relic & reason (<=320, 0 quotes)",
          th_npc["kind"] == "pilgrimage" and "St Chad's Priory" in th_npc["text"] and "bones of Saint Chad" in th_npc["text"]
          and "penance" in th_npc["text"] and len(th_npc["text"]) <= ct.MAX_CHARS and '"' not in th_npc["text"], th_npc["text"])
    # Parley chips: chip_menu_payload + _deed_chips sponsor_pilgrim (24d CHAR->CHAR) + join_pilgrim + 3-chip cap
    old_conn, old_locs, old_mems = app_main.conn, dict(app_main.character_locations), set(app_main.active_parley_members)
    try:
        app_main.conn = conn; app_main.character_locations.update({pid: fx["mon_ch"], "e2_pilg": fx["mon_ch"]})
        app_main.active_parley_members.clear(); app_main.active_parley_members.update({pid, "e2_pilg"})
        cm = app_main.chip_menu_payload(pid)
        pp = cm.get("pilgrim_parley") or {}
        check("S4 chip_menu_payload surfaces pilgrim_parley chips for active NPC pilgrim",
              any(t["cid"] == "e2_pilg" for t in (pp.get("targets") or []))
              and {c["verb"] for c in (pp.get("chips") or [])} == {"sponsor_pilgrim", "join_pilgrim"}, str(pp))
        sp_p0, sp_n0 = purse.balance(conn, (purse.CHAR, pid)), purse.balance(conn, (purse.CHAR, "e2_pilg"))
        out_ch = {}
        _, _, vds = app_main._deed_chips(conn, {"id": pid, "name": "Lord"}, [{"id": "e2_pilg", "name": "Wulf Pilgrim"}],
                                         [{"verb": "sponsor_pilgrim", "target_cid": "e2_pilg", "pence": 24},
                                          {"verb": "join_pilgrim", "target_cid": "e2_pilg"}], "", DAY_ORD * 1440 + 600, out=out_ch)
        sp_p1, sp_n1 = purse.balance(conn, (purse.CHAR, pid)), purse.balance(conn, (purse.CHAR, "e2_pilg"))
        k_cap, v_cap = app_main._cap_turn_tokens([{"verb": "sponsor_pilgrim", "target_cid": "e2_pilg"}, {"verb": "join_pilgrim", "target_cid": "e2_pilg"}, {"verb": "bow"}, {"verb": "curtsy"}], {"id": pid})
        check("S4 _deed_chips sponsor_pilgrim (24d conservation) & join_pilgrim + 3-chip turn cap",
              sp_p0 - sp_p1 == 24 and sp_n1 - sp_n0 == 24 and bool(out_ch.get("pilgrim_joined"))
              and len(vds) == 2 and all(v["outcome"] == "done" for v in vds) and len(k_cap) == 3 and len(v_cap) == 1, f"vds={vds} out={out_ch}")
    finally:
        app_main.conn = old_conn; app_main.character_locations.clear(); app_main.character_locations.update(old_locs)
        app_main.active_parley_members.clear(); app_main.active_parley_members.update(old_mems)


def section_5_monastery_and_hermitage(conn, pid, fx):
    print("S5: Isolated Monastery & Hermitage Life")
    _move(conn, pid, fx["house"])
    bk0 = next(iter(ml.commissions.BOOK_KINDS))
    check("S5 B1 remote scriptorium order & remote vows refused without presence",
          not trade_api.post_monastery_scriptorium_order(trade_api.MonasteryBody(sid=fx["mon"], book_key=bk0)).get("ok")
          and not trade_api.post_monastery_vows(trade_api.MonasteryBody(sid=fx["mon"], kin_cid="e2_c1")).get("ok"))
    _move(conn, pid, fx["mon_ch"])
    ms0 = trade_api.get_monastery_state(sid=fx["mon"])
    check("S5 GET /api/monastery/state wire contract",
          ms0.get("ok") and ms0.get("sid") == fx["mon"] and ms0.get("can_hospitality") is True
          and len(ms0.get("library_books") or []) in (2, 3) and bool(ms0.get("scriptorium_books")), str(ms0))
    # Scriptorium order -> cancel full refund -> order -> non-Span day pass completes + stall refund check (B8)
    bk = ms0["scriptorium_books"][0]["key"]
    p0, ch0 = purse.balance(conn, (purse.CHAR, pid)), purse.balance(conn, (purse.CHURCH, fx["cid"]))
    ord1 = trade_api.post_monastery_scriptorium_order(trade_api.MonasteryBody(sid=fx["mon"], book_key=bk))
    p1, ch1 = purse.balance(conn, (purse.CHAR, pid)), purse.balance(conn, (purse.CHURCH, fx["cid"]))
    can1 = trade_api.post_monastery_scriptorium_cancel(trade_api.MonasteryBody(sid=fx["mon"], job_id=ord1["job_id"]))
    p2, ch2 = purse.balance(conn, (purse.CHAR, pid)), purse.balance(conn, (purse.CHURCH, fx["cid"]))
    check("S5 scriptorium order & cancel refund conserve coin penny-exact",
          ord1.get("ok") and can1.get("ok") and p0 - p1 == ord1["paid"] == ch1 - ch0 and p2 == p0 and ch2 == ch0, f"{ord1}/{can1}")
    ord2 = trade_api.post_monastery_scriptorium_order(trade_api.MonasteryBody(sid=fx["mon"], book_key=bk))
    th_sc = ct.build_thread(conn, "e2_monk", DAY_ORD * 1440 + 600)
    check("S5 monk scriptorium current_thread shows manuscript copying",
          "scriptorium" in th_sc["text"].lower() and len(th_sc["text"]) <= ct.MAX_CHARS and '"' not in th_sc["text"], th_sc["text"])
    evs = []
    sq = sj._load_all(conn); qk = sj.queue_key(fx["mon"], "scriptorium")
    sq[qk]["last_min"] = (DAY_ORD - 30) * 1440 + 600
    for _it in sq[qk]["items"]: _it["enqueued_min"] = (DAY_ORD - 30) * 1440 + 600
    sj._save_all(conn, sq)
    _move(conn, pid, fx["house"])
    te.run_day_passes(DAY_ORD + 1, evs)
    done_ev = next((e for e in evs if isinstance(e, dict) and e.get("kind") == "scriptorium_done" and e.get("job_id") == ord2["job_id"]), None)
    owned = bool(_one(conn, "MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.id", {"p": pid, "i": done_ev["item_id"]})) if done_ev else False
    check("S5 B8 non-Span run_day_passes completes scriptorium copy away & mints owned book", bool(done_ev) and owned, str(evs))
    _move(conn, pid, fx["mon_ch"])
    ps0, chs0 = purse.balance(conn, (purse.CHAR, pid)), purse.balance(conn, (purse.CHURCH, fx["cid"]))
    ord3 = trade_api.post_monastery_scriptorium_order(trade_api.MonasteryBody(sid=fx["mon"], book_key=bk))
    conn.execute("MATCH (c:Character {id: 'e2_monk'}) SET c.gaoled_until_day = $d", {"d": DAY_ORD + 30})
    sevs = []
    sj.tick_station(conn, fx["mon"], DAY_ORD * 1440 + 600, events_out=sevs, kind="scriptorium")
    sj.tick_station(conn, fx["mon"], (DAY_ORD + ml.SCRIPTORIUM_TIMEOUT_DAYS + 1) * 1440 + 600, events_out=sevs, kind="scriptorium")
    conn.execute("MATCH (c:Character {id: 'e2_monk'}) SET c.gaoled_until_day = 0")
    ref_ev = next((e for e in sevs if isinstance(e, dict) and e.get("kind") == "scriptorium_refund" and e.get("job_id") == ord3["job_id"]), None)
    check("S5 B8 scriptorium 14-day stall timeout auto-refunds penny-exact",
          bool(ref_ev) and purse.balance(conn, (purse.CHAR, pid)) == ps0 and purse.balance(conn, (purse.CHURCH, fx["cid"])) == chs0, str(sevs))
    # Library study once-per-title latch
    lbk = ms0["library_books"][0]["key"]
    sits = books.sittings_for(lbk)
    last_st = None
    for _ in range(sits): last_st = trade_api.post_monastery_library_study(trade_api.MonasteryBody(sid=fx["mon"], book_key=lbk))
    again = trade_api.post_monastery_library_study(trade_api.MonasteryBody(sid=fx["mon"], book_key=lbk))
    check("S5 library_books + study_in_library enforces once-per-title latch",
          bool(last_st and last_st.get("finished")) and not again.get("ok") and again.get("state") == "read", f"{last_st}/{again}")
    # Monastery hospitality + optional alms conservation + B8 once-per-day latch
    hp0, hch0 = purse.balance(conn, (purse.CHAR, pid)), purse.balance(conn, (purse.CHURCH, fx["cid"]))
    hosp = trade_api.post_monastery_hospitality(trade_api.MonasteryBody(sid=fx["mon"], alms_d=12))
    hosp2 = trade_api.post_monastery_hospitality(trade_api.MonasteryBody(sid=fx["mon"], alms_d=0))
    check("S5 B8 monastery_hospitality restores needs, conserves alms & enforces once/day latch",
          hosp.get("ok") and hosp.get("energy_delta") == ml.HOSPITALITY_ENERGY and hosp.get("alms_paid") == 12
          and hp0 - purse.balance(conn, (purse.CHAR, pid)) == 12 and purse.balance(conn, (purse.CHURCH, fx["cid"])) - hch0 == 12
          and not hosp2.get("ok") and hosp2.get("already") is True, f"{hosp}/{hosp2}")
    # Widened is_sacred (incl. Norse Hof without religious_plan) + clergy_near sibling room fix
    _loc(conn, "e2_hof", "Skald's Hof", "Structure", {"kind": "Hof"}, parent=fx["cid"])
    check("S5 widened crime_actions.is_sacred covers Monastery, Hermitage & Norse Hof",
          ca.is_sacred(conn, fx["mon_dm"]) and ca.is_sacred(conn, fx["hroom"]) and ca.is_sacred(conn, "e2_hof"))
    _move(conn, pid, fx["mon_ch"]); _move(conn, "e2_monk", fx["mon_sc"])
    check("S5 religion_mechanics.clergy_near finds monk in sibling monastery room", rm.clergy_near(conn, pid, fx["faith"]) == "e2_monk")
    # Send kin to vows: wrong-faith, captive, minor & sole-heir refused; eligible adult succeeds + HEIR_TO refresh + vows deed
    _soul(conn, "e2_k_wrong", "Olaf Kin", gender=fx["vow_gender"], roles=["Resident"], loc_id=fx["house"], faith=fx["wrong_faith"])
    _soul(conn, "e2_k_one", "Edgar Heir", gender=fx["vow_gender"], roles=["Resident"], loc_id=fx["house"], faith=fx["faith"])
    _soul(conn, "e2_k_two", "Aldred Kin", gender=fx["vow_gender"], roles=["Resident"], loc_id=fx["house"], faith=fx["faith"])
    _soul(conn, "e2_k_gaol", "Captive Kin", gender=fx["vow_gender"], roles=["Resident"], loc_id=fx["house"], faith=fx["faith"])
    conn.execute("MATCH (c:Character {id: 'e2_k_gaol'}) SET c.gaoled_until_day = $d", {"d": DAY_ORD + 30})
    _soul(conn, "e2_k_kid", "Young Kin", gender=fx["vow_gender"], roles=["Resident"], loc_id=fx["house"], faith=fx["faith"])
    conn.execute("MATCH (c:Character {id: 'e2_k_kid'}) SET c.dob = $d", {"d": datetime.date(DAY0.year - 6, 1, 1)})
    for kcid in ("e2_k_wrong", "e2_k_one", "e2_k_two", "e2_k_gaol", "e2_k_kid"):
        conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": pid, "k": kcid})
    ek_ids = {k["cid"] for k in trade_api.get_monastery_state(sid=fx["mon"]).get("eligible_kin") or []}
    v_wf = trade_api.post_monastery_vows(trade_api.MonasteryBody(sid=fx["mon"], kin_cid="e2_k_wrong"))
    v_gaol = trade_api.post_monastery_vows(trade_api.MonasteryBody(sid=fx["mon"], kin_cid="e2_k_gaol"))
    v_kid = trade_api.post_monastery_vows(trade_api.MonasteryBody(sid=fx["mon"], kin_cid="e2_k_kid"))
    v_ok = trade_api.post_monastery_vows(trade_api.MonasteryBody(sid=fx["mon"], kin_cid="e2_k_two"))
    heirs_after = [r[0] for r in _rows(conn, "MATCH (c:Character)-[r:HEIR_TO]->(t:TitleNode {id: $t}) RETURN c.id ORDER BY r.line_of_succession, c.id", {"t": fx["tid"]})]
    _soul(conn, "e2_slord", "Baron Ulf", roles=["Noble"], noble=True, loc_id=fx["house"], faith=fx["faith"])
    _soul(conn, "e2_sheir", "Young Ulf", gender=fx["vow_gender"], roles=["Resident"], loc_id=fx["house"], faith=fx["faith"])
    conn.execute("MATCH (p:Character {id: 'e2_slord'}), (k:Character {id: 'e2_sheir'}) CREATE (p)-[:IS_PARENT_OF]->(k)")
    conn.execute("MATCH (p:Character {id: 'e2_slord'}), (t:TitleNode {id: $t}) CREATE (p)-[:HOLDS_TITLE]->(t)", {"t": fx["tid_nb"]})
    _move(conn, "e2_slord", fx["mon_ch"])
    v_sole = ml.send_kin_to_vows(conn, "e2_slord", "e2_sheir", fx["mon"])
    check("S5 B1 send_kin_to_vows enforces faith/captive/minor/sole-heir guards, refreshes HEIR_TO & logs vows deed",
          not v_wf.get("ok") and not v_gaol.get("ok") and not v_kid.get("ok") and "e2_k_gaol" not in ek_ids and "e2_k_kid" not in ek_ids
          and not v_sole.get("ok") and "sole heir" in str(v_sole.get("reason") or "").lower()
          and v_ok.get("ok") and bool(v_ok.get("deed_id")) and "e2_k_two" not in heirs_after
          and workplace.workplace_of(conn, "e2_k_two") == fx["mon"], f"gaol={v_gaol} kid={v_kid} sole={v_sole} ok={v_ok}")
    # Hermitage v2 landmark plan + hermitage_state + 4 acts + B8 once/day latch + B4 real death_engine.kill stays vacant
    hplan = lp.PLANNERS["Hermitage"]("e2_herm_key", 1, 0.0)
    check("S5 Hermitage v2 landmark planner emits Hermit's Cell", any(r.get("name") == "Hermit's Cell" for r in (hplan.get("rooms") or [])))
    th_h = ct.build_thread(conn, "e2_hermit", DAY_ORD * 1440 + 600)
    check("S5 hermit current_thread reflects solitary cell (<=320, 0 quotes)",
          "cell" in th_h["text"].lower() and len(th_h["text"]) <= ct.MAX_CHARS and '"' not in th_h["text"], th_h["text"])
    _move(conn, pid, fx["hroom"])
    hs_v = trade_api.get_hermitage_state(sid=fx["herm"])
    deeds.record(conn, "fornication", pid, place_id=fx["house"], county_id=fx["cid"], minute=DAY_ORD * 1440 + 10, deed_id="e2_minor_sin")
    conn.execute("MATCH (d:Deed {id: 'e2_minor_sin'}) SET d.severity = 2, d.forum = 'church', d.absolved = false, d.rumour = false")
    a_c = trade_api.post_hermitage_act(trade_api.MonasteryBody(sid=fx["herm"], act="counsel"))
    a_f = trade_api.post_hermitage_act(trade_api.MonasteryBody(sid=fx["herm"], act="confession"))
    a_b = trade_api.post_hermitage_act(trade_api.MonasteryBody(sid=fx["herm"], act="blessing"))
    a_b2 = trade_api.post_hermitage_act(trade_api.MonasteryBody(sid=fx["herm"], act="blessing"))
    ha0, hch_a0 = purse.balance(conn, (purse.CHAR, pid)), purse.balance(conn, (purse.CHURCH, fx["cid"]))
    a_a = trade_api.post_hermitage_act(trade_api.MonasteryBody(sid=fx["herm"], act="alms", alms_d=16))
    a_a2 = trade_api.post_hermitage_act(trade_api.MonasteryBody(sid=fx["herm"], act="alms", alms_d=16))
    check("S5 B8 hermitage_act counsel/confession/blessing/alms work, conserve alms & cap daily piety",
          hs_v.get("ok") and hs_v.get("hermit_cid") == "e2_hermit" and a_c.get("ok") and a_f.get("ok")
          and a_f.get("absolved_deed_id") == "e2_minor_sin" and a_b.get("ok") and not a_b2.get("ok") and a_b2.get("already") is True
          and a_a.get("ok") and a_a2.get("ok") and a_a2.get("piety_delta") == 0
          and ha0 - purse.balance(conn, (purse.CHAR, pid)) == 32 and purse.balance(conn, (purse.CHURCH, fx["cid"])) - hch_a0 == 32,
          f"b2={a_b2} a2={a_a2}")
    # B4: real death_engine.kill on hermit + daily_vacancy_pass keeps Hermitage vacant (never ordains lay peasant!)
    death_engine.kill(conn, "e2_hermit", cause="probe", at_minute=DAY_ORD * 1440 + 700)
    kf.daily_vacancy_pass(conn, DAY_ORD + 100)
    hs_vac = trade_api.get_hermitage_state(sid=fx["herm"])
    _set_clock(conn, DAY0 + datetime.timedelta(days=1), 600)
    vb = trade_api.post_hermitage_act(trade_api.MonasteryBody(sid=fx["herm"], act="blessing"))
    vc = trade_api.post_hermitage_act(trade_api.MonasteryBody(sid=fx["herm"], act="counsel"))
    check("S5 B4 real hermit death + daily_vacancy_pass keeps Hermitage vacant (quiet prayer only)",
          hs_vac.get("vacant") is True and hs_vac.get("hermit_cid") is None and vb.get("ok") and vb.get("vacant") is True
          and not vc.get("ok") and vc.get("vacant") is True, f"vac={hs_vac} vb={vb} vc={vc}")


def main():
    global DAY0, DAY_ORD, DOB_ADULT
    conn = app_main.conn
    try:
        sj.configure(conn); je.configure(conn); deeds.configure(conn); pr.configure(conn)
        kf.configure(conn); pv.configure(conn); ml.configure(conn); ml.register_hooks()
        world_api.configure(conn); trade_api.configure(conn); travel_api._conn = conn
        grow = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        if grow and grow[0]:
            DAY0 = grow[0].date() if hasattr(grow[0], "date") else grow[0]
            DAY_ORD, DOB_ADULT = DAY0.toordinal(), datetime.date(DAY0.year - 28, 4, 5)
        _set_clock(conn, DAY0, 600)
        pid = knights.player_id(conn)
        check("0. found player character in world", bool(pid))
        fx = _build_fixture(conn, pid)
        section_1_keepers(conn, pid, fx)
        section_2_franchises_bribery_migrants(conn, pid, fx)
        section_3_pilgrimages(conn, pid, fx)
        section_4_npc_pilgrims_and_chips(conn, pid, fx)
        section_5_monastery_and_hermitage(conn, pid, fx)
    finally:
        try: app_main.conn.close()
        except Exception: pass
        try: app_main.db.close()
        except Exception: pass
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED: print("FAILED:\n  " + "\n  ".join(FAILED))
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
