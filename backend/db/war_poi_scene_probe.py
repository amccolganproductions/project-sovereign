"""war_poi_scene_probe.py — Epic W2b end-to-end battleground routing, 3D siege camp & bailey works probe (0 skips)."""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING: SOVEREIGN_WORLD_DIR unset."); sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu, numpy as np  # noqa: E402
from shapely.geometry import Point, Polygon  # noqa: E402
from db import probe_fixtures as pf, world_paths  # noqa: E402
from db.war_probe import _craft_war, _one, _rows, _teleport_player, _today  # noqa: E402

PASS = FAIL = 0

def check(label, ok, detail=""):
    global PASS, FAIL
    if ok: PASS += 1; print(f"  ok    {label}")
    else: FAIL += 1; print(f"  FAIL  {label}  {detail}")

def _loc_count(conn): return int(_one(conn, "MATCH (l:LocationNode) RETURN count(l)")[0])

def _mk_loc(conn, lid, name, ltype, parent=None, blob=None):
    _rows(conn, "MATCH (l:LocationNode {id: $id}) DETACH DELETE l", {"id": lid})
    pf.create_full(conn, "LocationNode", {"id": lid, "name": name, "type": ltype, "blob": json.dumps(blob if isinstance(blob, dict) else {})})
    if parent:
        conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) CREATE (p)-[:CONTAINS]->(c)", {"p": parent, "c": lid})
    return lid

def _set_works(conn, county_id, built_map, active=None):
    row = _one(conn, "MATCH (l:LocationNode {id: $c}) RETURN l.blob", {"c": county_id})
    blob = json.loads(row[0]) if (row and row[0]) else {}
    blob["works"] = {"built": dict(built_map), "active": active}
    conn.execute("MATCH (l:LocationNode {id: $c}) SET l.blob = $b", {"c": county_id, "b": json.dumps(blob)})

def _wipe_wars(conn, we, wl, d0):
    for q in ("MATCH (w:WarNode) DELETE w", "MATCH (h:HostNode) DELETE h",
              "MATCH (:TitleNode)-[r:OCCUPIED_BY]->(:TitleNode) DELETE r",
              "MATCH (:TitleNode)-[r:TRUCE_WITH]->(:TitleNode) DELETE r",
              "MATCH (:Character)-[r:PRISONER_OF]->(:TitleNode) DELETE r"):
        _rows(conn, q)
    st = we._load_state(conn)
    for k in ("field", "leaguer", "captivity", "ward"): st.pop(k, None)
    st["cursor"] = d0; we._save_state(conn, st); we._EVAL_CACHE.clear(); wl.clear_besieged_cache()

def _make_siege(conn, we, wl, atk_t, def_t, goal_t, fort, d0, extra=None, banners=480):
    w = _craft_war(conn, we, "cb_claim", atk_t, def_t, goal_t, "", d0)
    we._complete_muster(conn, we.WarContext(conn, d0), w, "attacker", d0)
    ha = we._hosts_of(conn, w["id"])["attacker"]
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.state = 'besieging', h.loc_id = $l, h.target_loc = $l, h.banners = $b",
                 {"id": ha["id"], "l": fort, "b": int(banners)})
    det = we._det(w["detail"])
    sg = {"invest_day": d0, "garrison": 40, "civ_mouths": 10, "wall_level": 2, "supply": 30, "days_left": 20, "setback": 0,
          "ration_tier": "full", "atk_morale": 75.0, "def_morale": 75.0, "recent_events": [],
          "stage": "castle", "target_loc": fort, "target_title": goal_t, "camp_food_pd": banners * 6}
    if extra: sg.update(extra)
    det["siege"] = sg
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w["id"], "d": json.dumps(det)})
    wl.clear_besieged_cache()
    return next(x for x in we.active_wars(conn) if x["id"] == w["id"]), det, sg

def _setup(conn):
    import world_api
    from db import war_engine as we, war_leaguer as wl
    we._configured["done"] = False; we.configure(conn); world_api.configure(conn)
    d0 = _today(conn); _wipe_wars(conn, we, wl, d0)
    pid, ptitles = we._player_and_titles(conn); mine = we._player_war_title(conn)[1] or ptitles[0]
    ctx = we.WarContext(conn, d0)
    p_ct = next((t for t in ptitles if ctx._title.get(t, ("",))[0] == "Count" and we._county_fort(conn, t)), None)
    if not p_ct:
        p_ct = next(t for t in sorted(ctx._title) if ctx._title[t][0] == "Count" and we._county_fort(conn, t))
        _rows(conn, "MATCH (:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"t": p_ct})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": pid, "t": p_ct})
        we._EVAL_CACHE.clear(); ctx = we.WarContext(conn, d0)
    p_fort = we._county_fort(conn, p_ct); p_cid = we._county_of(conn, p_fort); p_top = ctx.realm_top(mine)
    foes = [(t, m, ff, we._county_of(conn, ff))
            for t in sorted({ctx.realm_top(e) for e in we._evaluators(conn) if not e.startswith("probe_")})
            if t not in (mine, p_top) and ctx.ruler_of(t) and ctx.ruler_of(t) != pid
            for m in sorted(ctx.members(t))
            if ctx._title.get(m, ("",))[0] == "Count" and (ff := we._county_fort(conn, m)) and ff != p_fort]
    assert foes, "no enemy fort found on world"
    return {"d0": d0, "pid": pid, "mine": mine, "p_ct": p_ct, "p_fort": p_fort, "p_cid": p_cid,
            "foe_t": foes[0][0], "foe_ct": foes[0][1], "foe_fort": foes[0][2], "foe_cid": foes[0][3], "foes": foes[:8]}

def _servable(conn, bg):
    from db import open_country as oc
    if not isinstance(bg, dict) or not bg.get("loc_id"): return False
    r = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": bg["loc_id"]})
    if not r: return False
    return (r[0] in ("Fortification", "Settlement", "Village")) if bg["tier"] == "settlement" else (r[0] in ("Structure", "Crossing") or r[0] in oc.BIOMES)

def section_1_battleground_routing(conn, fx):
    print("1. Open-Ground POI Battleground Routing, CRAMPED_EXCLUSIONS & Servable Wire Surfaces")
    import world_api
    from db import war_engine as we, war_field as wf, war_leaguer as wl
    d0 = fx["d0"]; cid = _mk_loc(conn, "w2b_c_test", "W2b Test Shire", "County")
    cramped = [
        ("w2b_cave", "Bear Cave", "Cave", {}), ("w2b_mine", "Iron Mine", "Mine", {}),
        ("w2b_dung", "Old Dungeon", "Dungeon", {}), ("w2b_toll", "North Toll House", "Toll House", {}),
        ("w2b_th", "Highmoor Tollhouse", "Structure", {}), ("w2b_bc", "Ashfield Bandit Camp", "Structure", {}),
        ("w2b_wt", "Old Watchtower", "Structure", {}), ("w2b_sh", "Hill Shrine", "Structure", {}),
        ("w2b_br", "Stone Barrow", "Structure", {}), ("w2b_tav", "Red Boar Tavern", "Tavern", {}),
        ("w2b_inn", "Crossroads Inn", "Traveler's Inn", {}), ("w2b_shop", "Baker Shop", "Shop", {}),
        ("w2b_house", "Miller House", "House", {}), ("w2b_chapel", "Wayside Chapel", "Chapel", {}),
        ("w2b_ruin", "Sunken Ruin", "Landmark", {}), ("w2b_bare_lm", "Green Meadow", "Landmark", {}),
        ("w2b_x_tolled", "Tolled Ford", "Crossing", {}),
    ]
    for lid, nm, lt, bl in cramped: _mk_loc(conn, lid, nm, lt, parent=cid, blob=bl)
    _mk_loc(conn, "w2b_x_tollhouse", "Bridge Toll House", "Structure", parent="w2b_x_tolled", blob={"toll": True})
    fake_war = {"id": "w2b_w_fake", "goal_title": None, "detail": "{}"}
    bg_cramped = wf.select_battleground(conn, fake_war, county_id=cid)
    check("CRAMPED_EXCLUSIONS rejects Cave/Mine/Dungeon/Tollhouse/BanditCamp/Watchtower/Shrine/Barrow/bare Landmark",
          bg_cramped is None and wf._is_cramped("Structure", "Highmoor Tollhouse", {})
          and wf._is_cramped("Structure", "Ashfield Bandit Camp", {}), f"got={bg_cramped}")

    _mk_loc(conn, "w2b_fort", "W2b Keep", "Fortification", parent=cid)
    bg_fort = wf.select_battleground(conn, fake_war, county_id=cid)
    check("falls back to fort_outskirts (tier='settlement', servable) when only fort exists",
          bg_fort and bg_fort["loc_id"] == "w2b_fort" and bg_fort["kind"] == "fort_outskirts"
          and bg_fort["tier"] == "settlement" and _servable(conn, bg_fort), str(bg_fort))

    _mk_loc(conn, "w2b_vill", "W2b Village", "Village", parent=cid)
    bg_vill = wf.select_battleground(conn, fake_war, county_id=cid)
    check("prefers village_outskirts (tier='settlement', servable) over fort_outskirts",
          bg_vill and bg_vill["loc_id"] == "w2b_vill" and bg_vill["kind"] == "village_outskirts"
          and bg_vill["tier"] == "settlement" and _servable(conn, bg_vill), str(bg_vill))

    _mk_loc(conn, "w2b_plains", "W2b Plains", "Plains", parent=cid)
    _mk_loc(conn, "w2b_pasture", "Green Grazing Pasture", "Structure", parent="w2b_plains", blob={"kind": "Grazing Pasture"})
    bg_land = wf.select_battleground(conn, fake_war, county_id=cid)
    check("prefers servable open-ground POI Structure (open_landmark) over village_outskirts",
          bg_land and bg_land["loc_id"] == "w2b_pasture" and bg_land["kind"] == "open_landmark"
          and bg_land["tier"] == "interior" and _servable(conn, bg_land), str(bg_land))

    _mk_loc(conn, "w2b_x_open", "Silver River Crossing", "Crossing", parent=cid)
    bg_cross = wf.select_battleground(conn, fake_war, county_id=cid)
    x_served = False
    if bg_cross:
        try: x_served = bool(world_api.world_building(bg_cross["loc_id"]).get("building"))
        except Exception: x_served = False
    check("prefers untolled Crossing over open_landmark (riverbank, servable via world_building without HTTP 400)",
          bg_cross and bg_cross["loc_id"] == "w2b_x_open" and bg_cross["kind"] == "crossing"
          and bg_cross["terrain"] == "riverbank" and _servable(conn, bg_cross) and x_served, f"{bg_cross} served={x_served}")

    _mk_loc(conn, "w2b_ab_b", "Ashfield Ancient Battlefield", "Structure", parent="w2b_plains", blob={"kind": "Ancient Battlefield"})
    _mk_loc(conn, "w2b_ab_a", "Redmoor Ancient Battlefield", "Structure", parent="w2b_plains", blob={"kind": "Ancient Battlefield"})
    bg_ab1, bg_ab2 = wf.select_battleground(conn, fake_war, county_id=cid), wf.select_battleground(conn, fake_war, county_id=cid)
    check("prefers Ancient Battlefield deterministically (ORDER BY l.id, servable Structure) over Crossing",
          bg_ab1 == bg_ab2 and bg_ab1["loc_id"] == "w2b_ab_a" and bg_ab1["kind"] == "ancient_battlefield" and _servable(conn, bg_ab1), str(bg_ab1))

    siege_war = {"id": "w2b_w_sg", "goal_title": fx["foe_ct"],
                 "detail": json.dumps({"siege": {"invest_day": d0, "stage": "castle", "target_loc": fx["foe_fort"]}})}
    bg_sg, bg_hb = wf.select_battleground(conn, siege_war, is_siege=True), we.host_battleground(conn, siege_war, is_siege=True)
    check("active siege routes directly to besieged Fortification (tier='settlement', is_siege=True) via host_battleground",
          bg_sg == bg_hb and bg_sg and bg_sg["loc_id"] == fx["foe_fort"] and _servable(conn, bg_sg)
          and bg_sg["tier"] == "settlement" and bg_sg["kind"] == "siege_fort" and bg_sg["is_siege"] is True, str(bg_sg))

    min_sid = wf.ensure_field(conn, {"id": "w2b_syn_min", "goal_title": None, "detail": "{}"})
    min_row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": min_sid})
    check("ensure_field handles minimal synthetic war dict cleanly",
          bool(min_row) and json.loads(min_row[0]).get("war_field") is True, str(min_row))

    w_live, det_live, _sg = _make_siege(conn, we, wl, fx["mine"], fx["foe_t"], fx["foe_ct"], fx["foe_fort"], d0)
    det_live["battle_pending"] = {"day": d0}
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w_live["id"], "d": json.dumps(det_live)})
    w_live = next(x for x in we.active_wars(conn) if x["id"] == w_live["id"])
    we._complete_muster(conn, we.WarContext(conn, d0), w_live, "defender", d0)
    _teleport_player(conn, fx["pid"], fx["foe_fort"])
    sid_live = wf.ensure_field(conn, w_live)
    sblob = json.loads(_one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": sid_live})[0])
    desc, fstate = wf.describe(conn), wf.front_state(conn)
    check("ensure_field, describe & front_state all surface consistent servable battleground metadata",
          isinstance(sblob.get("battleground"), dict) and isinstance(desc.get("battleground"), dict)
          and isinstance((fstate or {}).get("battleground"), dict) and _servable(conn, desc["battleground"])
          and desc["battleground"]["loc_id"] == sblob["battleground"]["loc_id"] == fstate["battleground"]["loc_id"],
          f"blob={sblob.get('battleground')} desc={desc.get('battleground')} front={(fstate or {}).get('battleground')}")
    _wipe_wars(conn, we, wl, d0)

def _synthetic_castle_payload(fort_id, *, flooded=False, steep_ring=False, town_castle=False, rule1_moat=False):
    size = 140
    hf = np.full((size + 1, size + 1), 0.1 if flooded else 4.0, dtype=np.float32)
    if not flooded:
        hf[:, :16] = 0.05
        if steep_ring:
            for z in range(34): hf[z, :] = 4.0 + (34 - z) * 0.6
    keep = {"name": "Keep", "shape": "keep", "x": 70.0, "z": 70.0, "w": 12.0, "l": 12.0, "angle": 0.0}
    walls = [
        {"name": "North Wall", "shape": "wall", "x": 70.0, "z": 52.0, "w": 36.0, "l": 3.0, "angle": 0.0},
        {"name": "South Wall", "shape": "wall", "x": 70.0, "z": 88.0, "w": 36.0, "l": 3.0, "angle": 0.0},
        {"name": "West Wall", "shape": "wall", "x": 52.0, "z": 70.0, "w": 3.0, "l": 36.0, "angle": 0.0},
        {"name": "East Wall", "shape": "wall", "x": 88.0, "z": 70.0, "w": 3.0, "l": 36.0, "angle": 0.0},
        {"name": "NE Tower", "shape": "tower", "x": 88.0, "z": 52.0, "w": 6.0, "l": 6.0, "angle": 0.0},
        {"name": "South Gate", "shape": "gate", "x": 70.0, "z": 88.0, "w": 6.0, "l": 4.0, "angle": 0.0},
    ]
    roads = [{"x1": 70.0, "z1": 88.0, "x2": 70.0, "z2": 138.0, "type": "kings_road"}]
    water = {"river": {"line": [[20.0, 2.0], [20.0, 138.0]], "width": 10.0}}
    moat = {"line": [[46.0, 46.0], [94.0, 46.0], [94.0, 94.0], [46.0, 94.0]], "width": 6.0, "closed": True}
    layout = {"size": size, "kind": "castle_grounds", "has_coast": flooded,
              "buildings": [keep] + walls, "roads": roads, "water": water, "moat": moat}
    if town_castle or rule1_moat:
        pal_pts = [[52.0, 52.0], [88.0, 52.0], [88.0, 88.0], [52.0, 88.0]]
        cf = {"kind": "castle", "fort_id": fort_id, "keep": keep,
              "palisade": [{"pts": pal_pts, "closed": True}], "lots": []}
        tw = None
        if rule1_moat:
            moat_ext = [[42.0, 42.0], [98.0, 42.0], [98.0, 98.0], [42.0, 98.0], [42.0, 42.0]]
            moat_hole = [[50.0, 50.0], [90.0, 50.0], [90.0, 90.0], [50.0, 90.0], [50.0, 50.0]]
            cf["moat"] = [[moat_ext, moat_hole], [[[0.0, 0.0]]]]
            cf["moat_band"] = [[moat_ext, moat_hole]]
            cf["towers"] = [[88.0, 52.0, 6.0], [52.0, 52.0, 6.0]]
            cf["gate_towers"] = [[70.0, 88.0, 6.0]]
            cf["lots"] = [{"name": "Hall", "footprint": [[56.0, 56.0], [62.0, 56.0], [62.0, 62.0], [56.0, 62.0]]}]
            tw = {"built": True, "line": [[[40.0, 40.0], [100.0, 40.0], [100.0, 100.0], [40.0, 100.0]]],
                  "towers": [{"x": 100.0, "z": 100.0, "kind": "corner"}]}
        layout = {"size": size, "version": 2, "has_coast": False, "buildings": [], "roads": roads, "water": water, "features": [cf]}
        if tw: layout["walls"] = tw
    return {"settlement": {"id": fort_id, "name": "Synth Castle",
                           "type": "Settlement" if (town_castle or rule1_moat) else "Fortification", "blob": {}}, "layout": layout}, hf

def section_2_siege_camp_overlay(conn, fx):
    print("2. Serve-Time 3D Siege Camp Overlay, Polygon-Moat/Terrain Masking & Zero Cache Mutation")
    import world_api
    from db import generate_on_demand as god, war_engine as we, war_leaguer as wl
    d0, fort = fx["d0"], fx["foe_fort"]; _wipe_wars(conn, we, wl, d0)

    peace_pay = world_api.world_settlement(fort)
    check("peacetime world_settlement has siege_camp=None", peace_pay.get("siege_camp") is None, str(peace_pay.get("siege_camp")))

    w_low, det_low, _sg = _make_siege(conn, we, wl, fx["mine"], fx["foe_t"], fx["foe_ct"], fort, d0)
    syn_pay, syn_hf = _synthetic_castle_payload(fort, steep_ring=True)
    ov_low = world_api._siege_camp_overlay(conn, fort, syn_pay, hf=syn_hf)
    check("active siege produces valid camp with pavilion, watchfires, banners, pickets, cavalry_posts & idle resting_share>=0.65",
          ov_low is not None and ov_low["active"] is True and ov_low["war_id"] == w_low["id"]
          and any(t["kind"] == "pavilion" for t in ov_low["tents"])
          and len(ov_low["watchfires"]) >= 2 and len(ov_low["banners"]) >= 3
          and len(ov_low["pickets"]) >= 6 and len(ov_low["cavalry_posts"]) >= 3
          and ov_low["battle_ongoing"] is False and ov_low["resting_share"] >= 0.65, str(ov_low))

    defense = Polygon([(50.5, 50.5), (89.5, 50.5), (89.5, 89.5), (50.5, 89.5)])
    excl = world_api._overlay_excl(syn_pay["layout"], syn_pay, None)
    _pts = lambda ov: [tuple(ov["camp_center"])] + [(t["x"], t["z"]) for t in ov["tents"]] + \
        [tuple(p) for p in ov["watchfires"]] + [(e["x"], e["z"]) for e in ov["engines"]] + \
        [(p["x"], p["z"]) for p in ov["pickets"]] + [(b["x"], b["z"]) for b in ov["banners"]] + \
        [(c["x"], c["z"]) for c in ov["cavalry_posts"]]
    bad_pts = [(px, pz) for px, pz in _pts(ov_low) if defense.contains(Point(px, pz))
               or (excl is not None and excl.contains(Point(px, pz)))
               or not world_api._hf_dry_flat(syn_hf, px, pz, 0.25, 0.25)]
    check("all camp points strictly outside walls, clear of water/moat/river/roads/buildings & on gentle dry slope<=0.25",
          len(_pts(ov_low)) >= 15 and not bad_pts, f"bad={bad_pts[:5]}")

    # Rule-1 nested polygon-ring cf["moat"] / cf["moat_band"] + towers + malformed ring + line-only walls.
    r1_pay, r1_hf = _synthetic_castle_payload(fort, rule1_moat=True)
    ov_r1 = world_api._siege_camp_overlay(conn, "town_r1", r1_pay, hf=r1_hf)
    moat_ring = Polygon([(42.0, 42.0), (98.0, 42.0), (98.0, 98.0), (42.0, 98.0)],
                        [[(50.0, 50.0), (90.0, 50.0), (90.0, 90.0), (50.0, 90.0)]])
    r1_excl = world_api._overlay_excl(r1_pay["layout"], r1_pay, r1_pay["layout"]["features"][0])
    r1_bad = [(px, pz) for px, pz in (_pts(ov_r1) if ov_r1 else [])
              if moat_ring.contains(Point(px, pz)) or (r1_excl is not None and r1_excl.contains(Point(px, pz)))]
    check("rule-1 polygon cf['moat']/cf['moat_band']/towers/malformed-ring excluded cleanly without dropping camp",
          ov_r1 is not None and not r1_bad, f"ov={bool(ov_r1)} bad={r1_bad[:5]}")

    det_low["siege"]["invest_day"] = d0 - 120
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w_low["id"], "d": json.dumps(det_low)})
    wl.clear_besieged_cache()
    st = we._load_state(conn)
    st["leaguer"] = {"war_id": w_low["id"], "day": d0, "phase": "esc_station", "done": False}
    we._save_state(conn, st)
    ov_hi = world_api._siege_camp_overlay(conn, fort, syn_pay, hf=syn_hf)
    ekinds = {e["kind"] for e in (ov_hi or {}).get("engines") or []}
    check("high works_prog deploys engines (mantlet/ram/tower/trebuchet) & real esc_station sets battle_ongoing/resting_share<=0.25",
          ov_hi is not None and ov_hi["works_prog"] >= 75.0
          and {"mantlet", "ram", "tower", "trebuchet"}.issubset(ekinds)
          and ov_hi["battle_ongoing"] is True and ov_hi["resting_share"] <= 0.25,
          f"prog={(ov_hi or {}).get('works_prog')} ekinds={ekinds} bo={(ov_hi or {}).get('battle_ongoing')} rs={(ov_hi or {}).get('resting_share')}")

    flood_pay, flood_hf = _synthetic_castle_payload(fort, flooded=True)
    check("flooded rock-isle payload returns siege_camp=None",
          world_api._siege_camp_overlay(conn, fort, flood_pay, hf=flood_hf) is None)

    # Real world_settlement siege-lift cache immutability: pick a dry enemy fort where a real camp lands (non-vacuous!).
    live_fort, had_live_camp = fort, False
    for ft, fct, ffort, _fcid in fx["foes"]:
        _wipe_wars(conn, we, wl, d0)
        _make_siege(conn, we, wl, fx["mine"], ft, fct, ffort, d0)
        if world_api.world_settlement(ffort).get("siege_camp") is not None:
            live_fort, had_live_camp = ffort, True; break
    _wipe_wars(conn, we, wl, d0)
    after_pay = world_api.world_settlement(live_fort)
    disk_lay = god.load_cached_layout(live_fort) or {}
    check("lifting siege on a real dry fort immediately clears siege_camp with zero layout cache mutation (non-vacuous)",
          had_live_camp is True and after_pay.get("siege_camp") is None
          and "siege_camp" not in disk_lay and "bailey_works" not in disk_lay,
          f"fort={live_fort} had={had_live_camp} after={after_pay.get('siege_camp')}")

def section_3_bailey_works_overlay(conn, fx):
    print("3. Serve-Time Castle Bailey Military Works Overlay (Inside Ward, 2-County Isolation, Zero POIs)")
    import world_api
    p_fort, p_cid, foe_fort, foe_cid = fx["p_fort"], fx["p_cid"], fx["foe_fort"], fx["foe_cid"]
    _set_works(conn, p_cid, {}, active=None); _set_works(conn, foe_cid, {}, active=None)
    syn_pay, syn_hf = _synthetic_castle_payload(p_fort); locs0 = _loc_count(conn)
    check("empty military works returns bailey_works=None",
          world_api._bailey_works_overlay(conn, p_fort, syn_pay, works={"built": {}, "active": None}, hf=syn_hf) is None)

    works_mix = {"built": {"armoury": {"condition": 100, "place_id": p_fort}, "stables": {"condition": 100, "place_ids": [p_fort]}},
                 "active": {"key": "barracks", "weeks": 8, "weeks_done": 4, "place_id": p_fort}}
    bw = world_api._bailey_works_overlay(conn, p_fort, syn_pay, works=works_mix, hf=syn_hf)
    ward = world_api._castle_ward_poly(syn_pay["layout"], None)
    excl = world_api._overlay_excl(syn_pay["layout"], syn_pay, None)
    anchors_ok = bool(bw) and set(bw.keys()) == {"barracks", "armoury", "stables"} and all(
        ward.contains(Point(v["x"], v["z"])) and (excl is None or not excl.contains(Point(v["x"], v["z"])))
        and world_api._hf_dry_flat(syn_hf, v["x"], v["z"], 0.25, 0.25) for v in bw.values())
    check("barracks(active)/armoury(built)/stables(built) anchor strictly inside ward, clear of keep/walls/towers/roads, 0 POIs",
          anchors_ok and bw["barracks"]["built"] is False and bw["barracks"]["stage"] >= 1
          and bw["armoury"]["built"] is True and bw["armoury"]["stage"] == 3
          and bw["stables"]["built"] is True and bw["stables"]["stage"] == 3 and _loc_count(conn) == locs0,
          f"bw={bw} loc_delta={_loc_count(conn) - locs0}")

    # Rule-1 polygon moat with interior bailey hole + towers + lot footprint + foreign place_id filtering.
    r1_pay, r1_hf = _synthetic_castle_payload(p_fort, rule1_moat=True)
    r1_cf = r1_pay["layout"]["features"][0]
    bw_r1 = world_api._bailey_works_overlay(conn, "town_r1", r1_pay, works={
        "built": {"barracks": {"condition": 100}, "stables": {"condition": 100, "place_id": "other_village_id"}}, "active": None}, hf=r1_hf)
    r1_excl = world_api._overlay_excl(r1_pay["layout"], r1_pay, r1_cf)
    check("rule-1 polygon moat hole keeps bailey open, clears lot footprint/towers & filters foreign village stables",
          bw_r1 is not None and "barracks" in bw_r1 and "stables" not in bw_r1
          and not r1_excl.contains(Point(bw_r1["barracks"]["x"], bw_r1["barracks"]["z"])), str(bw_r1))

    # 2-county isolation + real world_settlement cache immutability.
    _set_works(conn, p_cid, {"barracks": {"condition": 100}, "armoury": {"condition": 100}}, active=None)
    p1, other_p = world_api.world_settlement(p_fort), world_api.world_settlement(foe_fort)
    _set_works(conn, p_cid, {}, active=None)
    p2 = world_api.world_settlement(p_fort)
    check("county A barracks never leaks to county B fort & clearing works immediately clears bailey_works",
          isinstance(p1.get("bailey_works"), dict) and other_p.get("bailey_works") is None and p2.get("bailey_works") is None,
          f"p1={p1.get('bailey_works')} other={other_p.get('bailey_works')} p2={p2.get('bailey_works')}")

def section_4_client_wire_contract():
    print("4. Client 3D Props, Retired Droplet Lathe, Smoke/Light Polish & Wire Contract Check")
    _read = lambda *p: open(os.path.join(ROOT, *p), "r", encoding="utf-8").read()
    fd, sc = _read("game", "src", "tiers", "fieldDress.ts"), _read("game", "src", "render", "siegeCampProps.ts")
    st, wb = _read("game", "src", "tiers", "SettlementTier.ts"), _read("game", "src", "ui", "WarBar.ts")
    ba = _read("game", "src", "net", "BackendAPI.ts")
    check("fieldDress.ts retired PROFILE/CreateLathe and uses createCloakedTemplate (ghostFigure) + buildRoadHerd (roadHorse)",
          "CreateLathe" not in fd and "PROFILE" not in fd
          and "createCloakedTemplate" in fd and "buildRoadHerd" in fd and "battleground" in fd)
    smoke_fn = sc.split("const tickSmoke = () => {")[1].split("const ob =")[0] if "const tickSmoke = () => {" in sc else ""
    check("siegeCampProps.ts exports buildSiegeCamp + buildBaileyWorks, writes puffBuf allocation-free & scopes fireLight",
          "export function buildSiegeCamp" in sc and "export function buildBaileyWorks" in sc
          and "makeFigureMesh" in sc and "buildRoadHerd" in sc and "thinInstanceRefreshBoundingInfo" in sc
          and "mat4(" not in smoke_fn and "puffBuf[o + 12]" in smoke_fn
          and "includedOnlyMeshes" in sc and "atmosphereOf(scene)" in sc)
    check("SettlementTier.ts mounts buildSiegeCamp + buildBaileyWorks with groundAt, refreshes on warfield & disposes cleanly",
          "buildSiegeCamp" in st and "buildBaileyWorks" in st and "syncMilitaryOverlays" in st
          and "sovereign:warfield" in st and "this.siegeCampHandle?.dispose()" in st)
    check("WarBar.ts excludes 'camp', keeps pitched battles on st.building_id (only is_siege/fallback -> settlement) & BackendAPI types",
          "'camp'" in wb and "(!!bg.is_siege || !st.building_id)" in wb
          and "interface SiegeCampOverlay" in ba and "interface BaileyWorksOverlay" in ba
          and "interface WarBattleground" in ba and "battleground?: WarBattleground | null;" in ba)

def main():
    db = kuzu.Database(world_paths.db_file(), auto_checkpoint=False); conn = kuzu.Connection(db)
    try:
        fx = _setup(conn)
        section_1_battleground_routing(conn, fx); section_2_siege_camp_overlay(conn, fx)
        section_3_bailey_works_overlay(conn, fx); section_4_client_wire_contract()
    finally: conn.close(); db.close()
    print(f"=== {PASS} passed, {FAIL} failed ==="); sys.exit(1 if FAIL else 0)

if __name__ == "__main__": main()
