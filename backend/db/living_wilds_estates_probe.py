"""living_wilds_estates_probe.py — Epic 4 end-to-end core integration probe.

Covers Mine/Mine Shaft unification, southern-slope Vineyard POI, purpose-built
Toll House & Mountain Pass Tollgate (OI-4248), Crossing open-air scene, real
Farmstead families, Extractive/Frontier/Barter/Clandestine wild verbs, Estate
monthly larder & on-site actions, poi_reports badges & API wiring.
World-agnostic, zero-LLM, zero SKIP.
"""
import datetime, json, os, shutil, sys, tempfile, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
if BACKEND not in sys.path: sys.path.insert(0, BACKEND)
if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR / SOVEREIGN_PROBE_SRC_DB unset — use run_probes.py."); sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import (  # noqa: E402
    carts, deeds, econ, econ_catalog as ec, estate, estate_yields as ey,
    generate_on_demand as god, justice_engine as je, keeper_franchises as kf,
    kin_web, open_country as oc, outlaw_sites as os_mod,
    placeholder_generator as pg, poi_generator, poi_reports as pr,
    probe_fixtures as pf, probe_harness as ph, purse, room_items,
    site_rarity, sites, weather, wild_verbs as wv, workplace,
)
import move_engine as me, trade_api, world_api  # noqa: E402

PASSED, FAILED = [], []
DAY0 = datetime.date(1066, 8, 12)
DAY_ORD, DOB_ADULT = DAY0.toordinal(), datetime.date(1038, 4, 5)

def check(label, cond, detail=""):
    (PASSED if cond else FAILED).append(label)
    print(("PASS " if cond else "FAIL ") + label + (f" — {detail}" if detail and not cond else ""))

def _rows(conn, q, p=None): return ph.rows(conn, q, p)
def _one(conn, q, p=None): r = _rows(conn, q, p); return r[0] if r else None
def _jloads(raw):
    if isinstance(raw, dict): return raw
    try: d = json.loads(raw) if raw else {}; return d if isinstance(d, dict) else {}
    except Exception: return {}
def _set_clock(conn, d, minute=600):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t", {"d": d, "t": int(minute)})

def _move(conn, cid, loc_id):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->() DELETE r", {"c": str(cid)})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": str(cid), "l": str(loc_id)})

def _loc(conn, lid, name, ltype, blob=None, parent=None, x=140.0, y=140.0):
    conn.execute("MATCH (l:LocationNode {id: $i}) DETACH DELETE l", {"i": lid})
    pf.create_full(conn, "LocationNode", {
        "id": lid, "name": name, "type": ltype, "x": float(x), "y": float(y), "elevation": 14.0,
        "local_x": 50.0, "local_y": 50.0, "width": 12.0, "height": 12.0, "z_level": 0,
        "blob": json.dumps(blob) if isinstance(blob, dict) else str(blob or ""),
    })
    if parent: conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) CREATE (p)-[:CONTAINS]->(c)", {"p": parent, "c": lid})

def _soul(conn, cid, name, *, roles=None, gold=200, loc_id=None, works_at=None, traits=None):
    conn.execute("MATCH (c:Character {id: $i}) DETACH DELETE c", {"i": cid})
    pf.create_full(conn, "Character", {
        "id": cid, "name": name, "gender": "Male", "dob": DOB_ADULT, "is_noble": False,
        "roles": list(roles or ["Peasant"]), "gold": int(gold), "visible_traits": list(traits or ["Honest", "Just"]),
        "hidden_traits": [], "physical_traits": [], "home_id": str(loc_id or ""),
    })
    if loc_id: _move(conn, cid, loc_id)
    if works_at: workplace.set_workplace(conn, cid, works_at, role=(roles[0] if roles else "Keeper"))

def _coin_pool(conn, cids, county_ids):
    est = econ.load(conn)
    return sum(int(purse.balance(conn, (purse.CHAR, c)) or 0) for c in cids) + sum(int(econ.county(est, cid).get("folk_purse") or 0) for cid in county_ids)

def _set_weather(conn, cid, *, sky="clear", storm=False, strength=0.0, temp=12.0, lying=0.0):
    if not weather.has_state(conn): weather.init_world(conn, DAY0)
    ws = {"sky": sky, "storm": bool(storm), "strength": float(strength), "temp": float(temp), "lying": float(lying), "wind": 0.8 if storm else 0.1}
    weather._e4_ov = {**getattr(weather, "_e4_ov", {}), cid: ws}
    weather.weather_at = lambda _conn, node_id=None, county_id=None, _orig=weather._orig_wa: (
        dict(weather._e4_ov[str(county_id)]) if county_id and str(county_id) in weather._e4_ov
        else (dict(weather._e4_ov[cid]) if node_id and str(node_id).startswith("e4_") and cid in weather._e4_ov
              else _orig(_conn, node_id=node_id, county_id=county_id))
    )

def _write_estate_layout(fort_id, features):
    path = estate.layout_path(fort_id); os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh: json.dump({"fort_id": fort_id, "features": features}, fh)

def _build_fixture(conn, pid):
    oth_row = _one(conn, "MATCH (c:Character) WHERE c.id <> $p AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1", {"p": pid})
    rival_cid = str(oth_row[0]) if oth_row else "e4_rival_lord"
    if not oth_row: _soul(conn, rival_cid, "Odo", roles=["Noble"], gold=400)
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 600", {"p": pid})

    cid, tid, cid_r, tid_r = "e4_c_home", "e4_t_home", "e4_c_rival", "e4_t_rival"
    fort, fort_empty, fort_r = "e4_fort_home", "e4_fort_empty", "e4_fort_rival"
    _loc(conn, cid, "Southvale", "County", {"wealth_mult": 1.2, "corruption": 65, "works": {"built_sites": ["e4_mine_poi"], "built": {}}}, x=140.0, y=140.0)
    _loc(conn, cid_r, "Northmarch", "County", {"wealth_mult": 1.0, "corruption": 10}, x=150.0, y=140.0)
    for t_id, t_nm, c_id, holder in ((tid, "County of Southvale", cid, pid), (tid_r, "County of Northmarch", cid_r, rival_cid)):
        conn.execute("MATCH (t:TitleNode {id: $i}) DETACH DELETE t", {"i": t_id})
        pf.create_full(conn, "TitleNode", {"id": t_id, "name": t_nm, "tier": "Count", "gold": 5000, "military_strength": 2})
        conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) CREATE (t)-[:CAPITAL_LOCATION]->(l)", {"t": t_id, "l": c_id})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": holder, "t": t_id})

    for lid, nm, tp, bl, par, x, y in (
        (fort, "Southvale Keep", "Fortification", {"kind": "Castle"}, cid, 140.0, 140.0),
        ("e4_fort_hall", "Great Hall", "Room", {"room_role": "hall"}, fort, 140.0, 140.0),
        (fort_empty, "Bare Keep", "Fortification", {"kind": "Keep"}, cid, 140.5, 140.5),
        (fort_r, "Northmarch Keep", "Fortification", {"kind": "Castle"}, cid_r, 150.0, 140.0),
        ("e4_fort_r_hall", "Rival Hall", "Room", {"room_role": "hall"}, fort_r, 150.0, 140.0),
        ("e4_mine_poi", "Southvale Iron Mine", "Mine", {"vein": "iron", "kind": "Mine"}, cid, 141.0, 141.0),
        ("e4_pt_vine", "Southvale Sunny Hills", "Hills", {}, cid, 141.5, 139.0),
        ("e4_vine", "Southvale Vineyard", "Structure", {"kind": "Vineyard", "charter_subcategory": "Vineyard"}, "e4_pt_vine", 141.6, 139.1),
        ("e4_x_tolled", "Southvale Bridge", "Crossing", {}, cid, 142.0, 140.0),
        ("e4_toll_h", "Southvale Bridge Toll House", "Structure", {"kind": "Toll House", "toll": {"kind": "bridge", "per_head": 2, "county": cid}}, "e4_x_tolled", 142.0, 140.0),
        ("e4_x_open", "Reed Ford Crossing", "Crossing", {}, cid, 142.5, 140.2),
        ("e4_pt_pass", "High Crag Pass", "Highland Pass", {}, cid, 143.0, 141.0),
        ("e4_toll_gate", "High Crag Mountain Pass Tollgate", "Structure", {"kind": "Mountain Pass Tollgate", "toll": {"kind": "pass", "per_head": 2, "county": cid}}, "e4_pt_pass", 143.0, 141.0),
        ("e4_pt_farm", "Southvale Meadow", "Plains", {}, cid, 139.5, 139.5),
        ("e4_farm", "Southvale Farmstead", "Structure", {"kind": "Farmstead", "charter_subcategory": "Farmstead"}, "e4_pt_farm", 139.6, 139.6),
        ("e4_pt_hunt", "Southvale Woods", "Forest", {}, cid, 139.0, 141.0),
        ("e4_hunt", "Southvale Hunter's Cabin", "Structure", {"kind": "Hunter's Cabin", "charter_subcategory": "Hunter's Cabin"}, "e4_pt_hunt", 139.1, 141.1),
        ("e4_pt_rhunt", "Northmarch Woods", "Forest", {}, cid_r, 151.0, 141.0),
        ("e4_rhunt", "Northmarch Hunter's Cabin", "Structure", {"kind": "Hunter's Cabin", "charter_subcategory": "Hunter's Cabin"}, "e4_pt_rhunt", 151.1, 141.1),
        ("e4_pt_rng", "Southvale Pines", "Forest", {}, cid, 138.5, 140.0),
        ("e4_ranger_outpost", "Southvale Ranger's Outpost", "Structure", {"kind": "Ranger's Outpost", "charter_subcategory": "Ranger's Outpost"}, "e4_pt_rng", 138.6, 140.1),
        ("e4_rng_rm", "Outpost Hall", "Room", {"room_role": "hall"}, "e4_ranger_outpost", 138.6, 140.1),
        ("e4_pt_hide", "Deep Thicket", "Forest", {}, cid, 138.2, 140.8),
        ("e4_hideout", "Thicket Bandit Hideout", "Structure", {"kind": "Bandit Hideout", "unpeopled": True}, "e4_pt_hide", 138.3, 140.9),
        ("e4_pt_ferry", "Southvale Bank", "Riverbank", {}, cid, 140.2, 138.5),
        ("e4_ferry", "Southvale Ferry Crossing", "Structure", {"kind": "Ferry Crossing", "charter_subcategory": "Ferry Crossing"}, "e4_pt_ferry", 140.3, 138.6),
        ("e4_pt_nomad", "Dry Heath", "Scrubland", {}, cid, 142.8, 138.8),
        ("e4_nomad", "Dry Heath Nomad Camp", "Structure", {"kind": "Nomad Camp", "charter_subcategory": "Nomad Camp"}, "e4_pt_nomad", 142.9, 138.9),
        ("e4_pt_ruins", "Shattered Heath", "Scrubland", {}, cid, 143.5, 139.2),
        ("e4_ruins", "Shattered Overgrown Ruins", "Structure", {"kind": "Overgrown Ruins", "unpeopled": True}, "e4_pt_ruins", 143.6, 139.3),
        ("e4_pt_barrow", "Old Barrow Downs", "Hills", {}, cid, 143.8, 139.8),
        ("e4_barrow", "Old Burial Mound", "Structure", {"kind": "Burial Mound", "unpeopled": True}, "e4_pt_barrow", 143.9, 139.9),
    ):
        _loc(conn, lid, nm, tp, bl, parent=par, x=x, y=y)

    for scid, snm, sroles, sgold, sloc, swk in (
        ("e4_comp", "Wulfric", ["Knight"], 100, "e4_fort_hall", None),
        ("e4_rival_wit", "Bram", ["Forester"], 40, "e4_rhunt", "e4_rhunt"),
        ("e4_rival_g", "Edric", ["Guard"], 40, "e4_fort_r_hall", None),
        ("e4_ranger", "Aldwin", ["Forester"], 60, "e4_rng_rm", "e4_ranger_outpost"),
        ("e4_ferryman", "Hugh", ["Ferryman"], 50, "e4_ferry", "e4_ferry"),
        ("e4_ferry_wit", "Milo", ["Peasant"], 20, "e4_ferry", None),
        ("e4_nomad_npc", "Sable", ["Peddler"], 70, "e4_nomad", "e4_nomad"),
        ("e4_partner", "Elaine", ["Noble"], 90, "e4_fort_hall", None),
        ("e4_steward", "Gervase", ["Steward"], 120, "e4_fort_hall", None),
    ):
        _soul(conn, scid, snm, roles=sroles, gold=sgold, loc_id=sloc, works_at=swk)

    est = econ.load(conn)
    hc = econ.county(est, cid); hc.setdefault("stock", {}).update({"iron_bar": 10.0, "stone_load": 10.0, "timber_load": 10.0, "wine_cask": 10.0})
    hc["folk_purse"] = max(200, int(hc.get("folk_purse") or 0))
    econ.county(est, cid_r)["folk_purse"] = max(200, int(econ.county(est, cid_r).get("folk_purse") or 0))
    c_rec = {"home_cid": cid, "carter": "e4_carter", "last": {"day": DAY_ORD, "from": cid, "to": cid_r, "good": "iron_bar", "units": 3.0, "outcome": "arrived"}}
    carts._stamp_stopover(c_rec, "Wat Carter"); est.setdefault("carts", {})["e4_cart_1"] = c_rec
    econ.save(conn, est)

    _write_estate_layout(fort, {"fishponds": {"kind": "fishponds", "ponds": [{}, {}, {}]}, "deer_park": {"kind": "deer_park"}, "dovecote": {"kind": "dovecote"}})
    _write_estate_layout(fort_r, {"deer_park": {"kind": "deer_park"}, "dovecote": {"kind": "dovecote"}})
    return {"cid": cid, "cid_r": cid_r, "rival_cid": rival_cid, "fort": fort, "fort_empty": fort_empty, "fort_r": fort_r}

def section_1_world_interiors(conn, pid, fx):
    mp1 = world_api.world_poi("e4_mine_poi"); mine_sid = (mp1.get("structures") or [{}])[0].get("id", "")
    mp2 = world_api.world_poi("e4_mine_poi")
    mrow = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.name, s.blob", {"id": mine_sid}) if mine_sid else None
    mblob = _jloads(mrow[1]) if mrow else {}
    mrooms = _rows(conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode {type: 'Room'}) RETURN r.id, r.name, r.z_level ORDER BY r.id", {"id": mine_sid}) if mine_sid else []
    check("S1a Mine unification emits 7-room Mine Shaft with z=-1 Ore Face preserving id & charter_subcategory='Mine'",
          bool(mine_sid) and (mp2.get("structures") or [{}])[0].get("id") == mine_sid and mblob.get("charter_subcategory") == "Mine"
          and (mblob.get("landmark_plan") or {}).get("kind") == "Mine Shaft"
          and len(mrooms) == 7 and any(int(r[2] or 0) == -1 and "ore" in str(r[1] or "").lower() for r in mrooms),
          f"sid={mine_sid} rooms={len(mrooms)}")
    mb_pay = world_api.world_building(mine_sid)
    check("S1a world_building on unified Mine Works serves wild grounds, Mine parent & roofs",
          (mb_pay.get("parent") or {}).get("type") == "Mine" and (mb_pay.get("scene") or {}).get("kind") == "Mine Shaft"
          and (mb_pay.get("scene") or {}).get("biome") in ("Hills", "Mountainside")
          and any((r.get("blob") or {}).get("room_role") == "wild" for r in mb_pay.get("rooms") or ())
          and bool(mb_pay.get("wild_layout")) and bool((mb_pay.get("building") or {}).get("landmark_roofs")),
          f"parent={mb_pay.get('parent')} scene={mb_pay.get('scene')}")
    fx["mine_sid"] = mine_sid

    seeded = ec.seed_industries("c_vtest", [{"id": "s_v", "name": "Valton", "tier": 2, "x": 10, "y": 10}],
                                {"hills": True}, landmarks=[{"id": "lm_v1", "kind": "Vineyard", "blob": {"kind": "Vineyard", "hidden_at_forge": False}}], warm_land=True)
    v_rows = [r for r in seeded if r.get("kind") == "vineyard"]
    v_pay = world_api.world_building("e4_vine")
    v_rnames = [str(r.get("name") or "").lower() for r in v_pay.get("rooms") or ()]
    check("S1b Vineyard tables, <=1 row bound to site_id, len(GOODS)==19 & v2 press/cellar/cottage interior",
          "Vineyard" in site_rarity.FORGED_KINDS and "Vineyard" in sites.ECON_KINDS and "Vineyard" in kf.TIER1_FRANCHISE_KINDS
          and ec.INDUSTRIES["vineyard"]["faces"] == ("Vineyard",) and pg.OCCUPATIONS.get("Vineyard", ("", 0))[0] == "Vintner"
          and "Vineyard" not in {k for lst in poi_generator.BIOME_LOCATIONS.values() for k, _ in lst}
          and len(ec.GOODS) == 19 and len(v_rows) == 1 and v_rows[0].get("site_id") == "lm_v1"
          and ((v_pay.get("building") or {}).get("blob") or {}).get("landmark_plan", {}).get("kind") == "Vineyard"
          and any("press" in n for n in v_rnames) and any("cellar" in n for n in v_rnames)
          and (v_pay.get("wild_layout") or {}).get("landmark", {}).get("kind") == "Vineyard", f"v_rows={v_rows} rnames={v_rnames}")

    th_pay, tg_pay = world_api.world_building("e4_toll_h"), world_api.world_building("e4_toll_gate")
    th_assets = {str(a.get("name") or "") for a in th_pay.get("asset_points") or ()}
    tg_assets = {str(a.get("name") or "") for a in tg_pay.get("asset_points") or ()}
    check("S1c Toll House & Mountain Pass Tollgate purpose-built v2 interiors (OI-4248)",
          oc.is_purpose_built("Southvale Bridge Toll House", "Toll House") is True
          and oc.is_purpose_built("High Crag Mountain Pass Tollgate", "Mountain Pass Tollgate") is True
          and oc.is_purpose_built("Kingsmarket Tannery", "Tannery") is False
          and ((th_pay.get("building") or {}).get("blob") or {}).get("landmark_plan", {}).get("kind") == "Toll House"
          and bool(th_assets & {"Chest", "Tally Board", "Tool Rack"})
          and ((tg_pay.get("building") or {}).get("blob") or {}).get("landmark_plan", {}).get("kind") == "Mountain Pass Tollgate"
          and "Watch Post" in tg_assets and "Weapon Rack" in tg_assets, f"th={th_assets} tg={tg_assets}")

    xt_pay, xt_poi = world_api.world_building("e4_x_tolled"), world_api.world_poi("e4_x_tolled")
    xo_pay, xo_poi = world_api.world_building("e4_x_open"), world_api.world_poi("e4_x_open")
    me_locs = {}; me.configure(conn, lambda: me_locs)
    rt_open = me.resolve_target("e4_x_open")
    rt_toll = me.resolve_target("e4_x_tolled")
    pl_open = me.place_player("e4_x_open", reason="e4_b1")
    in_open = me.player_inside("e4_x_open_scene")
    pl_toll = me.place_player("e4_x_tolled", reason="e4_b1")
    in_toll = me.player_inside("e4_toll_h")
    check("S1c Crossing visits cleanly (tolled->Toll House, untolled->riverbank scene) & move_engine lands inside (B1)",
          len(oc.BIOMES) == 12 and "Crossing" not in oc.BIOMES
          and (xt_pay.get("building") or {}).get("id") == "e4_toll_h" and [s["id"] for s in xt_poi.get("structures") or ()] == ["e4_toll_h"]
          and (xo_pay.get("building") or {}).get("id") == "e4_x_open_scene"
          and ((xo_pay.get("building") or {}).get("blob") or {}).get("point_scene") is True
          and (xo_pay.get("parent") or {}).get("type") == "Crossing" and (xo_pay.get("scene") or {}).get("biome") == "Riverbank"
          and (xo_pay.get("scene") or {}).get("water") == "river" and (xo_pay.get("rooms") or [{}])[0].get("blob", {}).get("room_role") == "wild"
          and xo_pay.get("occupants") == [] and [s["id"] for s in xo_poi.get("structures") or ()] == ["e4_x_open_scene"]
          and rt_open == ("e4_x_open_scene_ground", "Room", "e4_x_open") and pl_open == "e4_x_open_scene_ground" and in_open
          and rt_toll[1] == "Room" and rt_toll[2] == "e4_x_tolled" and pl_toll == rt_toll[0] and in_toll,
          f"rt_open={rt_open} in_open={in_open} rt_toll={rt_toll} in_toll={in_toll}")

    world_api.world_building("e4_farm")
    fm_chars = [r[0] for r in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: 'e4_farm'}) RETURN c.id ORDER BY c.id")]
    fm_kin = _rows(conn, "MATCH (a:Character)-[r:MARRIED_TO|IS_PARENT_OF|IS_CHILD_OF]->(b:Character) WHERE a.id IN $ids AND b.id IN $ids RETURN count(r)", {"ids": fm_chars})
    kw_h_mem = kin_web._load(conn, DAY0)[-3]
    conn.execute("MATCH (c:Character)-[r:LOCATED_IN]->(s:LocationNode {id: 'e4_farm'}) DELETE r")
    conn.execute("MATCH (c:Character)-[r:WORKS_AT]->(s:LocationNode {id: 'e4_farm'}) DELETE r")
    god.backfill_structure_occupants(conn, "e4_farm")
    after_vac = _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: 'e4_farm'}) RETURN c.id")
    check("S1d Farmstead raises real Farmer family with kin edges, loads in kin_web & honors ever_staffed",
          len(fm_chars) >= 2 and int((fm_kin[0][0] if fm_kin else 0) or 0) >= 1 and "e4_farm" in kw_h_mem and len(after_vac) == 0,
          f"chars={len(fm_chars)} kin={fm_kin} in_kw={'e4_farm' in kw_h_mem} after_vac={len(after_vac)}")

def section_2_extractive_and_frontier(conn, pid, fx):
    mine_sid, cid, cid_r = fx["mine_sid"], fx["cid"], fx["cid_r"]
    _soul(conn, "e4_miner", "Hob", roles=["Miner"], gold=60, loc_id=mine_sid, works_at=mine_sid, traits=["Greedy", "Deceitful"])
    locs = {pid: "e4_fort_hall", "e4_comp": "e4_fort_hall", "e4_rival_wit": "e4_rhunt", "e4_ferry_wit": "e4_ferry"}
    trade_api._live_locations = lambda: locs; _move(conn, pid, "e4_fort_hall")

    v_away = trade_api.get_wild_verbs_state(mine_sid)
    r_away = trade_api.post_wild_verbs_inspect(trade_api.WildVerbBody(sid=mine_sid))
    check("S2a wild_verbs GET read-only shows extractive + carter_note; remote inspect refused",
          v_away.get("ok") and v_away.get("archetype") == "extractive" and v_away.get("present") is False
          and v_away.get("own_county") is True and bool(v_away.get("carter_note")) and not r_away.get("ok"),
          f"view={v_away} away={r_away}")

    locs[pid] = mine_sid; _move(conn, pid, mine_sid)
    ins1 = trade_api.post_wild_verbs_inspect(trade_api.WildVerbBody(sid=mine_sid))
    ins2 = trade_api.post_wild_verbs_inspect(trade_api.WildVerbBody(sid=mine_sid))
    check("S2a inspect_extractive_tally catches graft -> embezzlement/false_measure + once/day latch",
          ins1.get("ok") and ins1.get("caught") and ins1.get("crime") in ("embezzlement", "false_measure")
          and bool(ins1.get("deed_id")) and bool(ins1.get("case_id")) and not ins2.get("ok") and ins2.get("already_checked"),
          f"ins1={ins1} ins2={ins2}")

    c_before = _coin_pool(conn, [pid, "e4_miner"], [cid])
    req1 = trade_api.post_wild_verbs_requisition(trade_api.WildVerbBody(sid=mine_sid, good="iron_bar", qty=2))
    req2 = trade_api.post_wild_verbs_requisition(trade_api.WildVerbBody(sid=mine_sid, good="iron_bar", qty=1))
    c_after = _coin_pool(conn, [pid, "e4_miner"], [cid])
    _loc(conn, "e4_r_mine_pt", "North Hills", "Hills", {}, parent=cid_r, x=151.5, y=140.5)
    _loc(conn, "e4_r_mine", "North Mine Shaft", "Structure", {"kind": "Mine Shaft"}, parent="e4_r_mine_pt", x=151.5, y=140.5)
    _loc(conn, "e4_salt_pt", "Salt Marsh", "Coastline", {}, parent=cid, x=140.4, y=139.2)
    _loc(conn, "e4_salt", "Southvale Salt Pans", "Structure", {"kind": "Salt Pans", "charter_subcategory": "Salt Pans"}, parent="e4_salt_pt", x=140.4, y=139.2)
    _loc(conn, "e4_hid_pt", "Secret Slope", "Hills", {}, parent=cid, x=141.9, y=139.3)
    _loc(conn, "e4_hid_vine", "Hidden Vineyard", "Structure", {"kind": "Vineyard", "hidden_at_forge": True}, parent="e4_hid_pt", x=141.9, y=139.3)
    # B5: hidden forged site & foreign carter/weather masked on remote GET
    locs[pid] = "e4_fort_hall"; _move(conn, pid, "e4_fort_hall")
    hv_away = trade_api.get_wild_verbs_state("e4_hid_vine")
    rm_away = trade_api.get_wild_verbs_state("e4_r_mine")
    locs[pid] = "e4_r_mine"; _move(conn, pid, "e4_r_mine")
    req_for = trade_api.post_wild_verbs_requisition(trade_api.WildVerbBody(sid="e4_r_mine", good="iron_bar", qty=1))
    # B3: Salt Pans exposes requisition_goods=['salt_sack']
    locs[pid] = "e4_salt"; _move(conn, pid, "e4_salt")
    sv_salt = trade_api.get_wild_verbs_state("e4_salt")
    check("S2a requisition_materials auth/weekly/0-coin, Salt Pans goods (B3) & hidden/foreign GET masking (B5)",
          req1.get("ok") and req1.get("qty") == 2 and c_before == c_after and not req2.get("ok") and req2.get("already_requisitioned")
          and not req_for.get("ok") and sv_salt.get("requisition_goods") == ["salt_sack"]
          and not hv_away.get("ok") and rm_away.get("ok") and rm_away.get("carter_note") is None and rm_away["weather_status"]["label"] == "Passable",
          f"req1={req1} salt={sv_salt.get('requisition_goods')} hv={hv_away.get('ok')} rm={rm_away}")

    _set_weather(conn, cid, sky="rain", storm=True, strength=0.8, temp=8.0, lying=0.0)
    w_raw0 = (_one(conn, "MATCH (g:GameState) RETURN coalesce(g.weather_state, '')") or [""])[0]
    ws_flood = wv.crossing_weather_status(conn, cid, "e4_x_open")
    w_raw1 = (_one(conn, "MATCH (g:GameState) RETURN coalesce(g.weather_state, '')") or [""])[0]
    _set_weather(conn, cid, sky="snow", storm=False, strength=0.2, temp=-4.0, lying=0.5)
    ws_ice = wv.crossing_weather_status(conn, cid, "e4_x_open")
    check("S2b crossing_weather_status derives flood/ice purely on read with 0 bytes added to weather_state",
          ws_flood["flood"] is True and ws_flood["label"] == "Flooded" and ws_ice["ice"] is True
          and ws_ice["label"] == "Frozen" and len(w_raw0) == len(w_raw1),
          f"flood={ws_flood} ice={ws_ice} bytes={len(w_raw0)}->{len(w_raw1)}")

    locs[pid] = "e4_hunt"; locs["e4_comp"] = "e4_hunt"; _move(conn, pid, "e4_hunt"); _move(conn, "e4_comp", "e4_hunt")
    # B4: Frontier cabin storm shelter works during freeze (ice) and advertises storm_shelter
    hv_ice = trade_api.get_wild_verbs_state("e4_hunt")
    sh_ice = trade_api.post_wild_verbs_shelter(trade_api.WildVerbBody(sid="e4_hunt"))
    h_ok = trade_api.post_wild_verbs_hunt(trade_api.WildVerbBody(sid="e4_hunt", companion_cid="e4_comp"))
    h_dup = trade_api.post_wild_verbs_hunt(trade_api.WildVerbBody(sid="e4_hunt"))
    locs[pid] = "e4_rhunt"; _move(conn, pid, "e4_rhunt")
    h_poach = trade_api.post_wild_verbs_hunt(trade_api.WildVerbBody(sid="e4_rhunt"))
    check("S2b wild_hunt permitted/poaching & frontier cabin freeze shelter contract (B4)",
          "storm_shelter" in (hv_ice.get("actions") or ()) and sh_ice.get("ok")
          and h_ok.get("ok") and h_ok.get("permitted") and h_ok.get("deed_kind") == "hunt" and not h_dup.get("ok")
          and h_poach.get("ok") and h_poach.get("poaching") and h_poach.get("poached")
          and h_poach.get("witnessed") and h_poach.get("deed_kind") in ("theft", "trespass"), f"ice={sh_ice} ok={h_ok} poach={h_poach}")

    locs[pid] = "e4_rng_rm"; _move(conn, pid, "e4_rng_rm")
    rg = trade_api.post_wild_verbs_ranger(trade_api.WildVerbBody(sid="e4_ranger_outpost"))
    # Polish: vacant Ranger's Outpost refuses ranger_intel; sightings format human good names
    _loc(conn, "e4_vrng_pt", "Empty Pines", "Forest", {}, parent=cid, x=138.9, y=140.2)
    _loc(conn, "e4_vrng", "Empty Ranger's Outpost", "Structure", {"kind": "Ranger's Outpost"}, parent="e4_vrng_pt", x=138.9, y=140.2)
    locs[pid] = "e4_vrng"; _move(conn, pid, "e4_vrng")
    rg_vac = trade_api.post_wild_verbs_ranger(trade_api.WildVerbBody(sid="e4_vrng"))
    check("S2b ranger_intel reveals local secret POI, formats human good names & refuses vacant outpost",
          rg.get("ok") and rg.get("revealed") is True and rg.get("revealed_site_id") == "e4_hideout"
          and all(isinstance(s, str) and "iron_bar" not in s for s in rg.get("sightings") or ())
          and not rg_vac.get("ok"), f"rg={rg} vac={rg_vac}")

    _set_weather(conn, cid, sky="rain", storm=True, strength=0.8, temp=8.0, lying=0.0)
    locs[pid] = "e4_ferry"; _move(conn, pid, "e4_ferry")
    cb0 = _coin_pool(conn, [pid, "e4_ferryman"], [cid])
    br = trade_api.post_wild_verbs_crossing(trade_api.WildVerbBody(sid="e4_ferry", act="night_bribe", bribe_d=20))
    cb1 = _coin_pool(conn, [pid, "e4_ferryman"], [cid])
    sh1 = trade_api.post_wild_verbs_crossing(trade_api.WildVerbBody(sid="e4_ferry", act="shelter"))
    sh2 = trade_api.post_wild_verbs_crossing(trade_api.WildVerbBody(sid="e4_ferry", act="shelter"))
    sg = trade_api.post_wild_verbs_crossing(trade_api.WildVerbBody(sid="e4_ferry", act="sightings"))
    locs[pid] = "e4_x_open_scene_ground"; _move(conn, pid, "e4_x_open_scene_ground")
    xv = trade_api.get_wild_verbs_state("e4_x_open_scene")
    check("S2b ferry/crossing night bribe conserves coin + witnessed bribery, storm shelter once/day & untolled crossing view",
          br.get("ok") and br.get("paid_d") == 20 and cb0 == cb1 and br.get("witnessed") and bool(br.get("deed_id"))
          and sh1.get("ok") and not sh2.get("ok") and sh2.get("already_sheltered")
          and sg.get("ok") and all(isinstance(s, str) for s in sg.get("sightings") or ())
          and xv.get("ok") and xv.get("kind") == "Crossing" and xv.get("present") is True,
          f"br={br} coin={cb0}->{cb1} sh1={sh1} xv={xv}")

def section_3_barter_and_clandestine(conn, pid, fx):
    cid = fx["cid"]
    locs = {pid: "e4_fort_hall", "e4_partner": "e4_fort_hall"}
    trade_api._live_locations = lambda: locs; _move(conn, pid, "e4_fort_hall")

    b_away = trade_api.post_wild_verbs_barter(trade_api.WildVerbBody(sid="e4_nomad", item_key="nomad_saddle"))
    locs[pid] = "e4_nomad"; _move(conn, pid, "e4_nomad")
    c0 = _coin_pool(conn, [pid, "e4_nomad_npc"], [cid])
    b_ok = trade_api.post_wild_verbs_barter(trade_api.WildVerbBody(sid="e4_nomad", item_key="nomad_saddle"))
    c1 = _coin_pool(conn, [pid, "e4_nomad_npc"], [cid])
    irow = _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id, i.name, i.bonus, i.blob", {"i": b_ok.get("item_id", "")}) if b_ok.get("ok") else None
    check("S3a barter_buy refuses remote, transfers penny-exact coin & creates non-null ItemNode STRING cols",
          not b_away.get("ok") and b_ok.get("ok") and b_ok.get("paid_d") == 28 and c0 == c1
          and irow is not None and all(v is not None for v in irow), f"away={b_away} ok={b_ok} coin={c0}->{c1}")

    oc.mint_scene_room(conn, "e4_ruins"); oc.mint_scene_room(conn, "e4_barrow")
    ruins_rm = oc.scene_room_id("e4_ruins")
    main_src = open(os.path.join(BACKEND, "main.py"), encoding="utf-8").read()
    drop_idx = main_src.find("def post_room_items_drop(")
    check("S3b is_stash_room allows clandestine wild room while _NON_FLOOR_ROLES keeps 'wild' & main.py drop uses is_stash_room",
          "wild" in room_items._NON_FLOOR_ROLES and room_items.is_floor_room(conn, ruins_rm) is False
          and room_items.is_stash_room(conn, ruins_rm) is True
          and drop_idx >= 0 and "is_stash_room" in main_src[drop_idx:drop_idx + 600])

    locs[pid] = "e4_fort_hall"; _move(conn, pid, "e4_fort_hall")
    rem_checks = (
        trade_api.post_wild_verbs_stash(trade_api.WildVerbBody(sid="e4_ruins", action="deposit", item_id=b_ok["item_id"])),
        trade_api.post_wild_verbs_rendezvous(trade_api.WildVerbBody(sid="e4_ruins", partner_cid="e4_partner")),
        trade_api.post_wild_verbs_salvage(trade_api.WildVerbBody(sid="e4_ruins")),
        trade_api.post_wild_verbs_shelter(trade_api.WildVerbBody(sid="e4_ruins")),
    )
    check("S3b all clandestine verbs refuse remote calls", all(not r.get("ok") for r in rem_checks), str(rem_checks))

    locs[pid] = ruins_rm; locs["e4_partner"] = ruins_rm; _move(conn, pid, ruins_rm); _move(conn, "e4_partner", ruins_rm)
    # B2: reject keys, letters, bonus chests, tinderbox/light, remote in_station & stored non-carried items
    bad_items = (
        ("key_e4_1", "Keep Key", "key", {}), ("ltr_e4_1", "Sealed Letter", "", {"kind": "letter"}),
        ("e4_box_1", "Iron Strongbox", "strongbox", {}), ("e4_tind_1", "Tinderbox", "tinderbox", {"starter_kit": True}),
        ("e4_tub_1", "Soaking Tunic", "", {"in_station": {"room": "e4_fort_hall"}}),
        ("e4_ward_1", "Stored Cloak", "", {"kept": "e4_fort_hall"}),
    )
    for bi_id, bi_nm, bi_bon, bi_bl in bad_items:
        conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: 10, bonus: $bn, blob: $bl})", {"id": bi_id, "n": bi_nm, "bn": bi_bon, "bl": json.dumps(bi_bl)})
        conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": pid, "i": bi_id})
    bad_res = [trade_api.post_wild_verbs_stash(trade_api.WildVerbBody(sid="e4_ruins", action="deposit", item_id=x[0])) for x in bad_items]
    check("S3b stash_deposit rejects keys, letters, strongbox, tinderbox, in_station & remotely kept items (B2)",
          all(not r.get("ok") for r in bad_res), str(bad_res))

    st_dep = trade_api.post_wild_verbs_stash(trade_api.WildVerbBody(sid="e4_ruins", action="deposit", item_id=b_ok["item_id"]))
    st_view = trade_api.get_wild_verbs_state("e4_ruins")
    st_take = trade_api.post_wild_verbs_stash(trade_api.WildVerbBody(sid="e4_ruins", action="take", item_id=b_ok["item_id"]))
    rnd1 = trade_api.post_wild_verbs_rendezvous(trade_api.WildVerbBody(sid="e4_ruins", partner_cid="e4_partner"))
    rnd2 = trade_api.post_wild_verbs_rendezvous(trade_api.WildVerbBody(sid="e4_ruins", partner_cid="e4_partner"))
    c_s0 = _coin_pool(conn, [pid], [cid])
    sal1 = trade_api.post_wild_verbs_salvage(trade_api.WildVerbBody(sid="e4_ruins"))
    sal2 = trade_api.post_wild_verbs_salvage(trade_api.WildVerbBody(sid="e4_ruins"))
    sh_c = trade_api.post_wild_verbs_shelter(trade_api.WildVerbBody(sid="e4_ruins"))
    # B5: remote salvaged status masked when not present
    locs[pid] = "e4_fort_hall"; _move(conn, pid, "e4_fort_hall")
    sal_away = trade_api.get_wild_verbs_state("e4_ruins")
    check("S3b dead-drop stash, rendezvous, once-per-site salvage (0 coin, B5 remote mask) & storm shelter",
          st_dep.get("ok") and any(it["id"] == b_ok["item_id"] for it in st_view.get("stash_items") or ())
          and st_take.get("ok") and rnd1.get("ok") and rnd1.get("out_of_earshot") and not rnd2.get("ok")
          and sal1.get("ok") and bool(sal1.get("item_id")) and not sal2.get("ok") and sal2.get("already_salvaged")
          and sh_c.get("ok") and _coin_pool(conn, [pid], [cid]) == c_s0 and sal_away.get("salvaged") is False,
          f"dep={st_dep} take={st_take} sal_away={sal_away.get('salvaged')}")

    barrow_rm = oc.scene_room_id("e4_barrow")
    locs[pid] = barrow_rm; _move(conn, pid, barrow_rm)
    bar_sal = trade_api.post_wild_verbs_salvage(trade_api.WildVerbBody(sid="e4_barrow"))
    bar_deed = deeds.get(conn, bar_sal.get("deed_id", "")) if bar_sal.get("deed_id") else None
    check("S3b Burial Mound salvage records church_seized sacrilege deed, stress & zero minted coin",
          bar_sal.get("ok") and bar_sal.get("sacrilege") is True and isinstance(bar_deed, dict) and bar_deed.get("kind") == "church_seized"
          and _coin_pool(conn, [pid], [cid]) == c_s0, f"bar={bar_sal} deed={bar_deed}")

def section_4_estates_and_reports(conn, pid, fx):
    cid, fort, fort_empty, fort_r = fx["cid"], fx["fort"], fx["fort_empty"], fx["fort_r"]
    est = econ.load(conn); c0 = _coin_pool(conn, [pid], [cid])
    res_empty = ey.strike_estate_larder(conn, est, fort_empty, cid, "1066-08")
    res_m1 = ey.strike_estate_larder(conn, est, fort, cid, "1066-08")
    barn1 = dict((est.get("barns") or {}).get(fort) or {})
    res_m2 = ey.strike_estate_larder(conn, est, fort, cid, "1066-08")
    barn2 = dict((est.get("barns") or {}).get(fort) or {})
    # B6: besieged fort blocks monthly larder strike, estate_act & requisition barn credit
    est["siege_forts"] = [fort, fort_empty]; econ.save(conn, est)
    res_bsg = ey.strike_estate_larder(conn, est, fort, cid, "1066-09")
    locs = {pid: "e4_fort_hall", "e4_comp": "e4_fort_hall", "e4_rival_g": "e4_fort_r_hall"}
    trade_api._live_locations = lambda: locs; _move(conn, pid, "e4_fort_hall")
    ea_bsg = trade_api.post_estate_act(trade_api.EstateBody(fort_id=fort, feature="fishponds"))
    est_s = econ.load(conn); econ.county(est_s, cid).setdefault("stock", {})["salt_sack"] = 5.0; econ.save(conn, est_s)
    locs[pid] = "e4_salt"; _move(conn, pid, "e4_salt")
    req_bsg = trade_api.post_wild_verbs_requisition(trade_api.WildVerbBody(sid="e4_salt", good="salt_sack", qty=2))
    salt_after_bsg = float((econ.county(econ.load(conn), cid).get("stock") or {}).get("salt_sack") or 0.0)
    est = econ.load(conn); est["siege_forts"] = []; econ.save(conn, est)
    check("S4a strike_estate_larder read-only/idempotent/real barn deposit (B7) & besieged guards (B6)",
          res_empty == {} and not os.path.exists(estate.layout_path(fort_empty))
          and bool(res_m1.get("credited")) and set(res_m1["credited"]) <= set(ec.GOODS) and len(ec.GOODS) == 19
          and barn1.get("fresh_fish_load", 0) > 0 and barn1.get("fish_barrel", 0) > 0 and barn1.get("bread_batch", 0) > 0
          and res_m2 == {} and barn1 == barn2 and _coin_pool(conn, [pid], [cid]) == c0
          and res_bsg == {} and not ea_bsg.get("ok") and not req_bsg.get("ok") and salt_after_bsg == 5.0,
          f"barn1={barn1} res_bsg={res_bsg} ea_bsg={ea_bsg} req_bsg={req_bsg} salt={salt_after_bsg}")

    locs[pid] = "e4_nomad"; _move(conn, pid, "e4_nomad")
    es_away = trade_api.get_estate_state(fort)
    es_riv_away = trade_api.get_estate_state(fort_r)
    ea_away = trade_api.post_estate_act(trade_api.EstateBody(fort_id=fort, feature="fishponds"))
    locs[pid] = "e4_fort_hall"; _move(conn, pid, "e4_fort_hall"); _move(conn, "e4_comp", "e4_fort_hall")
    es_here = trade_api.get_estate_state(fort)
    ef1 = trade_api.post_estate_act(trade_api.EstateBody(fort_id=fort, feature="fishponds"))
    ef2 = trade_api.post_estate_act(trade_api.EstateBody(fort_id=fort, feature="fishponds"))
    ed1 = trade_api.post_estate_act(trade_api.EstateBody(fort_id=fort, feature="deer_park", companion_cid="e4_comp"))
    ed2 = trade_api.post_estate_act(trade_api.EstateBody(fort_id=fort, feature="deer_park"))
    ev1 = trade_api.post_estate_act(trade_api.EstateBody(fort_id=fort, feature="dovecote"))
    ev2 = trade_api.post_estate_act(trade_api.EstateBody(fort_id=fort, feature="dovecote"))
    locs[pid] = "e4_fort_r_hall"; _move(conn, pid, "e4_fort_r_hall")
    er_poach = trade_api.post_estate_act(trade_api.EstateBody(fort_id=fort_r, feature="deer_park"))
    r_barn0 = dict((econ.load(conn).get("barns") or {}).get(fort_r) or {})
    er_dove = trade_api.post_estate_act(trade_api.EstateBody(fort_id=fort_r, feature="dovecote"))
    r_barn1 = dict((econ.load(conn).get("barns") or {}).get(fort_r) or {})
    check("S4b estate_act presence/latch/poaching, B5 rival GET mask & B6 foreign dovecote no barn credit",
          es_away.get("ok") and es_away.get("present") is False and not ea_away.get("ok")
          and es_riv_away.get("ok") and not any(es_riv_away["features"].values()) and es_riv_away.get("pond_count") == 0
          and es_here.get("present") is True and all(es_here["features"].values())
          and ef1.get("ok") and not ef2.get("ok") and ef2.get("already_used")
          and ed1.get("ok") and ed1.get("deed_kind") == "hunt" and not ed2.get("ok")
          and ev1.get("ok") and bool(ev1.get("tidings")) and not ev2.get("ok")
          and er_poach.get("ok") and er_poach.get("poached") and er_poach.get("witnessed")
          and er_poach.get("deed_kind") in ("theft", "trespass")
          and er_dove.get("ok") and er_dove.get("larder_credited") == {} and r_barn0 == r_barn1,
          f"riv_away={es_riv_away} er_dove={er_dove} r_barn={r_barn0}->{r_barn1}")

    _set_weather(conn, cid, sky="rain", storm=True, strength=0.8, temp=8.0, lying=0.0)
    pr.refresh_from_officer(conn, pid, "e4_steward", "steward", day_ord=DAY_ORD)
    b_flood = pr.badges_for_county(conn, pid, cid, today_ord=DAY_ORD)
    _set_weather(conn, cid, sky="snow", storm=False, strength=0.2, temp=-4.0, lying=0.5)
    pr.refresh_from_officer(conn, pid, "e4_steward", "steward", day_ord=DAY_ORD + 1)
    b_ice = pr.badges_for_county(conn, pid, cid, today_ord=DAY_ORD + 1)
    st_flood = {k: (v.get("stalled") or "") for k, v in b_flood.items()}
    st_ice = {k: (v.get("stalled") or "") for k, v in b_ice.items()}
    rival_badges = pr.badges_for_county(conn, fx["rival_cid"], cid, today_ord=DAY_ORD + 1)
    check("S4c poi_reports surfaces vineyard thriving, mine active, flooded/frozen, estate stocked & hides secret POI",
          st_flood.get("e4_vine") == "vineyard thriving"
          and (st_flood.get("e4_mine_poi") == "mine active" or st_flood.get(fx["mine_sid"]) == "mine active")
          and (st_flood.get("e4_x_open") == "flooded" or st_flood.get("e4_ferry") == "flooded")
          and (st_ice.get("e4_x_open") == "frozen" or st_ice.get("e4_ferry") == "frozen")
          and st_flood.get(fort) == "estate stocked" and "e4_hideout" not in rival_badges,
          f"flood={st_flood} ice={st_ice}")

def main():
    global DAY0, DAY_ORD, DOB_ADULT
    work = tempfile.mkdtemp(prefix="living_wilds_estates_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None; weather._orig_wa = weather.weather_at
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src): check("0. source world exists", False, f"missing {src}")
        else:
            dst = ph.fresh_world(work, src, "living_wilds_estates_probe")
            os.environ["SOVEREIGN_WORLD_DIR"] = work
            db, conn = ph.open_world(dst); ph.assert_single_identity()
            for mod in (deeds, je, pr, os_mod, wv, ey, world_api, trade_api): mod.configure(conn)
            grow = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
            if grow and grow[0]:
                DAY0 = grow[0].date() if hasattr(grow[0], "date") else grow[0]
                DAY_ORD, DOB_ADULT = DAY0.toordinal(), datetime.date(DAY0.year - 28, 4, 5)
            _set_clock(conn, DAY0, 600)
            pid_row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
            pid = str(pid_row[0]) if pid_row else ""
            check("0. found player character in world", bool(pid))
            if pid:
                fx = _build_fixture(conn, pid)
                section_1_world_interiors(conn, pid, fx)
                section_2_extractive_and_frontier(conn, pid, fx)
                section_3_barter_and_clandestine(conn, pid, fx)
                section_4_estates_and_reports(conn, pid, fx)
    except Exception as exc:
        traceback.print_exc(); check("probe_ran_without_crashing", False, str(exc))
    finally:
        weather.weather_at = weather._orig_wa
        if db is not None: ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED: print("FAILED:\n  " + "\n  ".join(FAILED))
    return 1 if FAILED else 0

if __name__ == "__main__":
    sys.exit(main())
