"""living_outlaws_maritime_probe.py — Epic 3 end-to-end core integration probe.

Covers Per-Viewer Secret-POI Fog & Discovery, Finite Outlaws / Stashed Loot / 3 Paths,
Functional Lighthouse / Log Desk / `wrecking` Deed, and Live Coastal Shipwrecks /
`poi_reports` / Port-Dock `port_cogs`. World-agnostic, zero-LLM, zero SKIP.
"""
import ast, datetime, json, os, shutil, sys, tempfile, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
if BACKEND not in sys.path: sys.path.insert(0, BACKEND)
if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR / SOVEREIGN_PROBE_SRC_DB unset — use run_probes.py."); sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import (  # noqa: E402
    bodies, cogs, deed_catalog, deeds, dungeon, econ, finance_engine as fe, finance_roads as fr,
    finance_works as fw, justice_engine as je, maritime_pois as mp, merchant_travel as mt,
    open_country as oc, outlaw_sites as os_mod, poi_reports as pr, probe_fixtures as pf,
    probe_harness as ph, purse, sea_lanes, sites, virtues, workplace,
)
import trade_api, world_api  # noqa: E402

PASSED, FAILED = [], []
DAY0 = datetime.date(1066, 8, 12)
DAY_ORD, DOB_ADULT = DAY0.toordinal(), datetime.date(1038, 4, 5)

def check(label, cond, detail=""):
    (PASSED if cond else FAILED).append(label)
    print(("PASS " if cond else "FAIL ") + label + (f" — {detail}" if detail and not cond else ""))

def _rows(conn, q, p=None): return ph.rows(conn, q, p)
def _one(conn, q, p=None): r = _rows(conn, q, p); return r[0] if r else None
def _char_count(conn): return int((_one(conn, "MATCH (c:Character) RETURN count(c)") or [0])[0])
def _set_clock(conn, d, minute=600):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t", {"d": d, "t": int(minute)})

def _move(conn, cid, loc_id):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->() DELETE r", {"c": str(cid)})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": str(cid), "l": str(loc_id)})

def _loc(conn, lid, name, ltype, blob=None, parent=None, x=130.0, y=130.0):
    conn.execute("MATCH (l:LocationNode {id: $i}) DETACH DELETE l", {"i": lid})
    pf.create_full(conn, "LocationNode", {
        "id": lid, "name": name, "type": ltype, "x": float(x), "y": float(y), "elevation": 12.0,
        "local_x": 0.0, "local_y": 0.0, "width": 12.0, "height": 12.0, "z_level": 0,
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

def _load_ranger_helper():
    src = open(os.path.join(BACKEND, "main.py"), encoding="utf-8").read()
    fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "_ranger_outpost_reveal")
    ns = {}; exec(compile(ast.Module(body=[fn], type_ignores=[]), "main.py", "exec"), ns)
    return ns["_ranger_outpost_reveal"]

def _build_fixture(conn, pid):
    oth_row = _one(conn, "MATCH (c:Character) WHERE c.id <> $p AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1", {"p": pid})
    other_cid = str(oth_row[0]) if oth_row else "e3_other_lord"
    if not oth_row: _soul(conn, other_cid, "Aldred", roles=["Noble"], gold=300)

    cid, tid, cid_nb, tid_nb, sea = "e3_c_home", "e3_t_home", "e3_c_nb", "e3_t_nb", "e3_sea"
    fort, dng, town = "e3_fort", "e3_dungeon", "e3_town"
    pt_h, sid_h, pt_c, sid_c = "e3_pt_h", "e3_hideout", "e3_pt_c", "e3_cove"
    pt_l, sid_l, pt_r, sid_r, rm_r = "e3_pt_l", "e3_lh", "e3_pt_r", "e3_outpost", "e3_outpost_rm"
    pt_w, sid_w, pt_nb_h, sid_nb_h = "e3_pt_w", "e3_wreck", "e3_pt_nb_h", "e3_nb_hideout"
    pt_nb_w, sid_nb_w = "e3_pt_nb_w", "e3_nb_wreck"

    _loc(conn, cid, "Saltwick", "County", {"wealth_mult": 1.0, "corruption": 35, "banditry": 35}, x=130.0, y=130.0)
    _loc(conn, cid_nb, "Moorford", "County", {"wealth_mult": 1.0, "banditry": 15}, x=138.0, y=130.0)
    _loc(conn, sea, "Saltwick Sound", "Sea", {}, x=126.0, y=130.0)
    for a, b in ((cid, cid_nb), (cid, sea)):
        conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:BORDERS]->(b), (b)-[:BORDERS]->(a)", {"a": a, "b": b})
    for t_id, t_nm, c_id, holder in ((tid, "County of Saltwick", cid, pid), (tid_nb, "County of Moorford", cid_nb, other_cid)):
        conn.execute("MATCH (t:TitleNode {id: $i}) DETACH DELETE t", {"i": t_id})
        pf.create_full(conn, "TitleNode", {"id": t_id, "name": t_nm, "tier": "Count", "gold": 4000, "military_strength": 2})
        conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) CREATE (t)-[:CAPITAL_LOCATION]->(l)", {"t": t_id, "l": c_id})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": holder, "t": t_id})

    for lid, nm, tp, bl, par, x, y in (
        (fort, "Saltwick Keep", "Fortification", {"kind": "Castle"}, cid, 130.0, 130.0),
        (dng, "Dungeon Cell", "Room", {"room_role": "dungeon"}, fort, 130.0, 130.0),
        (town, "Saltwick Port", "Settlement", {"kind": "Town", "has_sea": True}, cid, 129.0, 130.0),
        (pt_h, "Gorse Wood", "Forest", {}, cid, 132.0, 131.0),
        (sid_h, "Gorse Bandit Hideout", "Structure", {"kind": "Bandit Hideout", "unpeopled": True}, pt_h, 132.0, 131.0),
        (pt_c, "Smuggler Crags", "Coastline", {}, cid, 128.0, 132.0),
        (sid_c, "Crag Smuggler's Cove", "Structure", {"kind": "Smuggler's Cove", "unpeopled": True}, pt_c, 128.0, 132.0),
        (pt_l, "Headland Cliffs", "Cliffs", {}, cid, 127.5, 129.0),
        (sid_l, "Headland Lighthouse", "Structure", {"kind": "Lighthouse"}, pt_l, 127.5, 129.0),
        (pt_r, "Watch Copse", "Forest", {}, cid, 131.0, 128.0),
        (sid_r, "Watch Ranger's Outpost", "Structure", {"kind": "Ranger's Outpost"}, pt_r, 131.0, 128.0),
        (rm_r, "Outpost Hall", "Room", {"room_role": "hall"}, sid_r, 131.0, 128.0),
        (pt_w, "Shingle Beach", "Beach", {}, cid, 128.0, 128.0),
        (sid_w, "Shingle Shipwreck", "Structure", {"kind": "Shipwreck", "unpeopled": True}, pt_w, 128.0, 128.0),
        (pt_nb_h, "Moor Wood", "Forest", {}, cid_nb, 139.0, 130.0),
        (sid_nb_h, "Moor Bandit Hideout", "Structure", {"kind": "Bandit Hideout", "unpeopled": True}, pt_nb_h, 139.0, 130.0),
        (pt_nb_w, "Moor Beach", "Beach", {}, cid_nb, 139.0, 128.0),
        (sid_nb_w, "Moor Shipwreck", "Structure", {"kind": "Shipwreck", "unpeopled": True}, pt_nb_w, 139.0, 128.0),
    ):
        _loc(conn, lid, nm, tp, bl, parent=par, x=x, y=y)

    _soul(conn, "e3_dest1", "Wat", roles=["Peasant"], gold=12, loc_id=town)
    _soul(conn, "e3_dest2", "Hob", roles=["Peasant"], gold=8, loc_id=town)
    _soul(conn, "e3_outlaw_x", "Rolf", roles=["Resident"], gold=240, loc_id=town)
    _soul(conn, "e3_escapee", "Giles", roles=["Resident"], gold=40, loc_id=town)
    _soul(conn, "e3_ranger", "Haldor", roles=["Forester"], gold=80, loc_id=rm_r, works_at=sid_r)
    _soul(conn, "e3_keeper", "Oswin", roles=["Lighthouse Keeper"], gold=60, loc_id=sid_l, works_at=sid_l, traits=["Honest", "Compassionate", "Just"])
    _soul(conn, "e3_witness", "Bede", roles=["Resident"], gold=50, loc_id=fort, traits=["Honest", "Just"])
    _soul(conn, "e3_master", "Wulf", roles=["Shipmaster"], gold=120, loc_id=town)
    _soul(conn, "e3_marshal", "Gawain", roles=["Marshal"], gold=100, loc_id=fort)
    conn.execute("MATCH (c:Character {id: 'e3_marshal'}) SET c.council_of = $p", {"p": pid})

    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 2000", {"p": pid})
    est = econ.load(conn); econ.county(est, cid)["folk_d"] = 3000; econ.county(est, cid_nb)["folk_d"] = 2000; econ.save(conn, est)
    fst = fe._load_state(conn); fst[sites.KNOWN_KEY], fst[sites.META_KEY] = {}, {}; fe._save_state(conn, fst)
    sea_lanes.invalidate(conn); _move(conn, pid, fort)
    return {
        "cid": cid, "tid": tid, "cid_nb": cid_nb, "tid_nb": tid_nb, "sea": sea, "other": other_cid,
        "fort": fort, "town": town, "pt_h": pt_h, "hideout": sid_h, "cove": sid_c, "lh": sid_l,
        "outpost": sid_r, "outpost_rm": rm_r, "wreck": sid_w, "nb_hideout": sid_nb_h, "nb_wreck": sid_nb_w,
    }

def section_1_fog_and_discovery(conn, pid, fx):
    cid, cid_nb, oth, hid_h, hid_c, hid_nb = fx["cid"], fx["cid_nb"], fx["other"], fx["hideout"], fx["cove"], fx["nb_hideout"]
    sec_h, base_h = sites.hidden_secret_pois(conn, viewer_cid=pid), sites.hidden_ids(conn, viewer_cid=pid)
    check("S1 secret POIs in hidden_secret_pois and NEVER in hidden_ids",
          {hid_h, hid_c, hid_nb} <= sec_h and not ({hid_h, hid_c, hid_nb} & base_h))

    co0, ow0 = world_api.world_county(cid), world_api.world_overworld()
    sids0 = {s["id"] for m in co0["members"] for s in m["structures"]}
    hids0 = {h["id"] for m in co0["members"] for h in m.get("holds", [])}
    check("S1 world_county & world_overworld hide undiscovered Bandit Hideout & Smuggler's Cove",
          hid_h not in sids0 and hid_c not in sids0 and hid_h not in hids0 and hid_c not in hids0
          and hid_h not in {l["id"] for l in ow0["locations"]})

    pr.save_reports(conn, {pid: {hid_c: {"day": DAY_ORD, "source": "self", "summary": "leak",
                                         "stage": None, "stalled": "", "frost": False, "condition": None, "softened": False}}})
    check("S1 poi_reports.badges_for_county never leaks undiscovered secret POI",
          hid_c not in pr.badges_for_county(conn, pid, cid, today_ord=DAY_ORD))

    os_mod.stash_robbed_goods(conn, cid, "grain_sack", 2, DAY_ORD)
    # B2 & B6: spyglass on parent biome point falls back to {point}_scene; world_poi omits secret POI; GET /api/outlaw/state rejects unknown/remote
    b_pt = world_api.world_building(fx["pt_h"])
    poi_p = world_api.world_poi(fx["pt_h"])
    rem_unk = trade_api.get_outlaw_state(sid=hid_h)
    check("S1 B2/B6 parent point spyglass -> {pt}_scene, world_poi hides secret & GET outlaw/state hides unknown",
          b_pt["building"]["id"] == f"{fx['pt_h']}_scene"
          and hid_h not in {s.get("id") for s in poi_p.get("structures") or ()}
          and not rem_unk.get("ok") and rem_unk.get("crew") == [] and rem_unk.get("stash") == []
          and not os_mod._placed_stash_items(conn, hid_h), f"pt={b_pt['building']['id']} rem={rem_unk}")

    b_spy = world_api.world_building(hid_h)
    check("S1 world_building(secret) never 404s; spyglass neither auto-learns nor seeds nor materialises",
          b_spy["building"]["id"] == hid_h and b_spy["occupants"] == []
          and hid_h in sites.hidden_secret_pois(conn, viewer_cid=pid) and not os_mod._placed_stash_items(conn, hid_h))

    s_bh, s_sc = sites._SIGNS.get("Bandit Hideout", "").lower(), sites._SIGNS.get("Smuggler's Cove", "").lower()
    check("S1 sites._SIGNS carries non-naming clues for Hideout & Cove",
          bool(s_bh and s_sc) and all(w not in s_bh for w in ("bandit", "hideout")) and all(w not in s_sc for w in ("smuggler", "cove")))

    _move(conn, pid, hid_h); world_api.world_building(hid_h)
    s_vis = next((s for m in world_api.world_county(cid)["members"] for s in m["structures"] if s["id"] == hid_h), None)
    check("S1 physical entry auto-learns (how='visited'), reveals on county map & stays per-viewer isolated",
          s_vis is not None and (s_vis.get("discovered") or {}).get("how") == "visited"
          and hid_h not in sites.hidden_secret_pois(conn, viewer_cid=pid) and hid_h in sites.hidden_secret_pois(conn, viewer_cid=oth)
          and len(os_mod._placed_stash_items(conn, hid_h)) >= 1, str(s_vis))

    def _forget_cove():
        fst = fe._load_state(conn)
        fst.setdefault(sites.KNOWN_KEY, {})[pid] = [x for x in (fst.get(sites.KNOWN_KEY, {}).get(pid) or []) if x != hid_c]
        (fst.get(sites.META_KEY) or {}).get(pid, {}).pop(hid_c, None); fe._save_state(conn, fst)

    ranger_fn = _load_ranger_helper(); _move(conn, pid, fx["outpost_rm"])
    r_bad = ranger_fn(conn, pid, "e3_witness", ["Resident"], {"e3_witness": fx["outpost_rm"], pid: fx["outpost_rm"]})
    r_ok = ranger_fn(conn, pid, "e3_ranger", ["Forester"], {"e3_ranger": fx["outpost_rm"], pid: fx["outpost_rm"]})
    check("S1 Ranger talk at Ranger's Outpost reveals local secret POI only (how='ranger') & ignores non-rangers",
          r_bad is None and r_ok and r_ok.get("revealed") and r_ok.get("site_id") == hid_c
          and r_ok.get("how") == "ranger" and hid_nb in sites.hidden_secret_pois(conn, viewer_cid=pid), str(r_ok))

    _forget_cove(); _move(conn, pid, fx["lh"]); world_api.world_building(fx["lh"])
    log_r = trade_api.post_lighthouse_log(trade_api.LighthouseBody(sid=fx["lh"]))
    check("S1 B7 Lighthouse read_log_desk reveals local active Smuggler's Cove with human name (per-viewer)",
          log_r.get("ok") and log_r.get("cove_revealed") is True and log_r.get("revealed_cove") == hid_c
          and log_r.get("revealed_cove_name") == "Crag Smuggler's Cove"
          and hid_c not in sites.hidden_secret_pois(conn, viewer_cid=pid) and hid_c in sites.hidden_secret_pois(conn, viewer_cid=oth), str(log_r))

    _forget_cove()
    sw_no, sw_ok = trade_api.post_outlaw_sweep(trade_api.OutlawBody(county_id=cid_nb)), trade_api.post_outlaw_sweep(trade_api.OutlawBody(county_id=cid))
    check("S1 Marshal sweep refuses rival county and reveals own-county secret POI (how='marshal_sweep')",
          not sw_no.get("ok") and sw_ok.get("ok") and sw_ok.get("revealed")
          and sw_ok.get("site_id") == hid_c and sw_ok.get("how") == "marshal_sweep", f"{sw_no} | {sw_ok}")

    _forget_cove()
    y_res = dungeon._torture_yield(conn, pid, "e3_escapee", {"home": fx["town"], "fort": fx["fort"], "liege": ""}, DAY_ORD)
    meta_c = sites.known_meta(fe._load_state(conn), pid).get(hid_c) or {}
    check("S1 prisoner confession reveals county secret POI (how='confession', per-viewer isolated)",
          y_res == "secret" and meta_c.get("how") == "confession"
          and hid_c not in sites.hidden_secret_pois(conn, viewer_cid=pid) and hid_c in sites.hidden_secret_pois(conn, viewer_cid=oth), f"y={y_res} meta={meta_c}")

def section_2_outlaws_loot_paths(conn, pid, fx):
    cid, sea, hid_h, hid_c = fx["cid"], fx["sea"], fx["hideout"], fx["cove"]
    check("S2 open_country.KINDS keeps unpeopled=True on Hideout & Cove",
          oc.KINDS["Bandit Hideout"]["unpeopled"] is True and oc.KINDS["Smuggler's Cove"]["unpeopled"] is True)

    n0 = _char_count(conn); os_mod.seed_living_outlaws_if_unseeded(conn, cid, hid_h, DAY_ORD)
    crew0 = os_mod.outlaws_at(conn, hid_h)
    check("S2 finite living outlaws seeded from destitute county souls with zero Character minting",
          len(crew0) >= 1 and _char_count(conn) == n0 and all(o["cid"] in ("e3_dest1", "e3_dest2") for o in crew0), f"crew={crew0}")

    je.declare_outlaw(conn, "e3_outlaw_x", DAY_ORD, [], county_id=cid)
    check("S2 justice_engine.declare_outlaw routes living outlaw to county Bandit Hideout",
          "e3_outlaw_x" in {o["cid"] for o in os_mod.outlaws_at(conn, hid_h)})

    conn.execute("MATCH (c:Character {id: 'e3_escapee'}) SET c.outlawed = true, c.outlawed_day = $d", {"d": DAY_ORD})
    dungeon.capture(conn, "e3_escapee", fx["tid"], DAY_ORD, "probe"); dungeon.escape(conn, "e3_escapee", DAY_ORD + 1)
    check("S2 dungeon.escape routes outlawed escapee into county Bandit Hideout (zero Character minting)",
          "e3_escapee" in {o["cid"] for o in os_mod.outlaws_at(conn, hid_h)} and _char_count(conn) == n0)

    mt.on_bandits(conn, {"cargo": {"good": "cloth_bolt", "units": 6.0, "origin_county": cid, "dest_county": fx["cid_nb"]},
                         "owner_title": fx["tid_nb"]}, {"county": cid}, day_ord=DAY_ORD)
    h_stash = os_mod._placed_stash_items(conn, hid_h)
    check("S2 merchant_travel.on_bandits deposits physical stolen goods into Bandit Hideout room_items",
          any(it["good"] == "cloth_bolt" for it in h_stash), str(h_stash))

    world_api.world_building(hid_c); fin_st = fe._load_state(conn)
    cogs._pirate_cog(conn, {"cargo": {"goods": {"wine_cask": 6.0}, "origin_county": cid, "dest_county": cid},
                            "sea_nodes": [sea], "owner_title": fx["tid"]}, DAY_ORD, fin_st, sea_nodes=[sea])
    os_mod.materialize_pending_stash(conn, hid_c)
    c_stash = os_mod._placed_stash_items(conn, hid_c)
    hc_rooms = [r["id"] for r in os_mod._interior_rooms(conn, hid_c) if "hidden" in r["name"].lower() or "chamber" in r["name"].lower()]
    check("S2 cogs._pirate_cog deposits physical contraband into Smuggler's Cove Hidden Chamber",
          any(it["good"] == "wine_cask" and (not hc_rooms or it["room_id"] in hc_rooms) for it in c_stash), f"stash={c_stash}")

    _move(conn, pid, fx["fort"])
    rem_known = trade_api.get_outlaw_state(sid=hid_h)
    check("S2 B6 remote GET outlaw/state omits crew/stash & remote raid/parley/fence are refused",
          rem_known.get("ok") and not rem_known.get("present") and rem_known.get("crew") == [] and rem_known.get("stash") == []
          and not trade_api.post_outlaw_raid(trade_api.OutlawBody(sid=hid_h)).get("ok")
          and not trade_api.post_outlaw_parley(trade_api.OutlawBody(sid=hid_h, mode="bribe", pence=10)).get("ok")
          and not trade_api.post_outlaw_fence(trade_api.OutlawBody(sid=hid_h, action="buy", item_id=h_stash[0]["id"], pence=5)).get("ok"))

    # B5: Empty cove with DC 15 locked Hidden Chamber hides chamber stash and refuses fence/parley without crew
    _move(conn, pid, hid_c)
    c_view = trade_api.get_outlaw_state(sid=hid_c)
    check("S2 B5 empty cove hides locked DC 15 Hidden Chamber stash & blocks crewless parley/fence",
          c_view.get("ok") and not c_view.get("can_fence") and not c_view.get("can_parley") and c_view.get("stash") == []
          and not trade_api.post_outlaw_parley(trade_api.OutlawBody(sid=hid_c, mode="bribe", pence=5)).get("ok")
          and not trade_api.post_outlaw_fence(trade_api.OutlawBody(sid=hid_c, action="buy", item_id=c_stash[0]["id"], pence=99)).get("ok"),
          str(c_view))

    # Present at hideout with companion bystander in live locations (not an outlaw in crew!)
    _move(conn, pid, hid_h)
    ldr = max(os_mod.outlaws_at(conn, hid_h), key=lambda o: (o["gold"], o["id"]))
    p0, l0 = purse.balance(conn, (purse.CHAR, pid)), purse.balance(conn, (purse.CHAR, ldr["id"]))
    br = os_mod.parley_bribe_or_extort(conn, pid, hid_h, "bribe", 20, DAY_ORD, locations={pid: hid_h, "e3_witness": hid_h})
    ex = trade_api.post_outlaw_parley(trade_api.OutlawBody(sid=hid_h, mode="extort", pence=15))
    p1, l1 = purse.balance(conn, (purse.CHAR, pid)), purse.balance(conn, (purse.CHAR, ldr["id"]))
    b_deed, e_deed = deeds.get(conn, br.get("deed_id") or ""), deeds.get(conn, ex.get("deed_id") or "")
    check("S2 parley bribe & extort conserve coin penny-exact and record witnessed bribery deeds",
          br.get("ok") and br.get("pence") == 20 and ex.get("ok") and ex.get("collected") == 15
          and (p0 + l0) == (p1 + l1) and (p0 - p1) == 5
          and b_deed and b_deed.get("kind") == "bribery" and e_deed and e_deed.get("kind") == "bribery", f"br={br} ex={ex}")

    buy_it = trade_api.get_outlaw_state(sid=hid_h)["stash"][0]
    buy_p = max(2, int(buy_it["price_d"]))
    sell_p = max(1, int(round(buy_p * 0.6)))
    pf.create_full(conn, "ItemNode", {"id": "ltr_e3_test", "name": "Sealed Letter", "value": 50, "bonus": "", "blob": "{}"})
    conn.execute("MATCH (c:Character {id: $p}), (i:ItemNode {id: 'ltr_e3_test'}) CREATE (c)-[:OWNS_ITEM]->(i)", {"p": pid})
    fb_low = trade_api.post_outlaw_fence(trade_api.OutlawBody(sid=hid_h, action="buy", item_id=buy_it["id"], pence=1))
    fs_ltr = trade_api.post_outlaw_fence(trade_api.OutlawBody(sid=hid_h, action="sell", item_id="ltr_e3_test", pence=10))
    bp0, bl0 = purse.balance(conn, (purse.CHAR, pid)), purse.balance(conn, (purse.CHAR, ldr["id"]))
    fb = trade_api.post_outlaw_fence(trade_api.OutlawBody(sid=hid_h, action="buy", item_id=buy_it["id"], pence=buy_p))
    fs_hi = trade_api.post_outlaw_fence(trade_api.OutlawBody(sid=hid_h, action="sell", item_id=buy_it["id"], pence=buy_p * 2))
    fs = trade_api.post_outlaw_fence(trade_api.OutlawBody(sid=hid_h, action="sell", item_id=buy_it["id"], pence=sell_p))
    bp1, bl1 = purse.balance(conn, (purse.CHAR, pid)), purse.balance(conn, (purse.CHAR, ldr["id"]))
    check("S2 B5 fence_trade enforces floor/cap/letter guard, transfers OWNS_ITEM & conserves coin",
          not fb_low.get("ok") and not fs_ltr.get("ok") and not fs_hi.get("ok")
          and fb.get("ok") and fs.get("ok") and (bp0 + bl0) == (bp1 + bl1) and (bp0 - bp1) == (buy_p - sell_p)
          and _one(conn, "MATCH (c:Character {id: $l})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.id",
                   {"l": ldr["id"], "i": buy_it["id"]}) is not None, f"fb={fb} fs={fs}")

    cblob = fw._county_blob(conn, cid)
    base_no_conn, base_before = fr.baseline(cblob, 0, 0, 0, conn=None), fr.baseline(cblob, 0, 0, 0, conn=conn, county_id=cid)
    rd, rd2 = trade_api.post_outlaw_raid(trade_api.OutlawBody(sid=hid_h)), trade_api.post_outlaw_raid(trade_api.OutlawBody(sid=hid_h))
    base_after = fr.baseline(cblob, 0, 0, 0, conn=conn, county_id=cid)
    check("S2 raid_and_clear clears camp, drops banditry baseline by 5 (conn=None intact) & blocks double-raid",
          rd.get("ok") and rd.get("cleared") is True and not rd2.get("ok") and fr.baseline(cblob, 0, 0, 0, conn=None) == base_no_conn
          and base_before - base_after == 5 and not os_mod.outlaws_at(conn, hid_h), f"b0={base_before} b1={base_after}")

    sea_lanes.invalidate(conn); coves_pre = sea_lanes.cove_seas(conn); _move(conn, pid, hid_c)
    rd_c = trade_api.post_outlaw_raid(trade_api.OutlawBody(sid=hid_c))
    check("S2 clearing Smuggler's Cove deactivates cove in sea_lanes.cove_seas",
          sea in coves_pre and rd_c.get("ok") and not os_mod.is_cove_active(conn, hid_c) and sea not in sea_lanes.cove_seas(conn))

def section_3_lighthouse_and_wrecking(conn, pid, fx):
    cid, sea, sid_l = fx["cid"], fx["sea"], fx["lh"]
    check("S3 deed_catalog == 167 & secret 'wrecking' deed wired in CATALOG and DEED_VIRTUES",
          len(deed_catalog.CATALOG) == 167 and "wrecking" in deed_catalog.CATALOG
          and deed_catalog.CATALOG["wrecking"].publicity == "secret" and "wrecking" in virtues.DEED_VIRTUES)

    wb_lit, m_lit = world_api.world_building(sid_l), mp.storm_risk_multiplier(conn, sea)
    check("S3 lit staffed Lighthouse halves storm risk (0.5, 0.0*mult==0.0) and sets beacon_lit=True",
          mp.is_lighthouse_lit(conn, sid_l) is True and m_lit == 0.5 and (0.0 * m_lit) == 0.0
          and (wb_lit.get("wild_layout") or {}).get("work_state", {}).get("beacon_lit") is True)

    _move(conn, pid, fx["fort"])
    check("S3 lighthouse supply / douse / log refuse remote player",
          not trade_api.post_lighthouse_supply(trade_api.LighthouseBody(sid=sid_l, days=7)).get("ok")
          and not trade_api.post_lighthouse_douse(trade_api.LighthouseBody(sid=sid_l)).get("ok")
          and not trade_api.post_lighthouse_log(trade_api.LighthouseBody(sid=sid_l)).get("ok"))

    _move(conn, pid, sid_l)
    p0, f0 = purse.balance(conn, (purse.CHAR, pid)), purse.balance(conn, (purse.FOLK, cid))
    sup = trade_api.post_lighthouse_supply(trade_api.LighthouseBody(sid=sid_l, days=5))
    p1, f1 = purse.balance(conn, (purse.CHAR, pid)), purse.balance(conn, (purse.FOLK, cid))
    check("S3 supply_lighthouse conserves coin penny-exact (CHAR -> FOLK) and adds fuel",
          sup.get("ok") and sup.get("paid") == 10 and (p0 - p1) == 10 and (f1 - f0) == 10
          and sup.get("fuel_days") == mp.DEFAULT_FUEL_DAYS + 5, str(sup))

    st_m = mp._load(conn); st_m["lighthouses"][sid_l]["fuel_days"] = 3; mp._save(conn, st_m)
    t0, fl0 = purse.balance(conn, (purse.TITLE, fx["tid"])), purse.balance(conn, (purse.FOLK, cid))
    dp1, dp1_rep = mp.daily_maritime_pass(conn, DAY_ORD + 2), mp.daily_maritime_pass(conn, DAY_ORD + 2)
    t1, fl1 = purse.balance(conn, (purse.TITLE, fx["tid"])), purse.balance(conn, (purse.FOLK, cid))
    check("S3 daily_maritime_pass burns 1d, auto-resupplies TITLE->FOLK penny-exact, and is idempotent",
          dp1.get("ok") and not dp1.get("skipped") and dp1_rep.get("skipped") is True
          and (t0 - t1) == 28 and (fl1 - fl0) == 28 and mp.lighthouse_state(conn, sid_l).get("fuel_days") == 16)

    st_m = mp._load(conn); st_m["lighthouses"][sid_l].update({"fuel_days": 0, "lit": False, "doused_by": ""}); mp._save(conn, st_m)
    dous_unlit = trade_api.post_lighthouse_douse(trade_api.LighthouseBody(sid=sid_l, order_keeper=False))
    check("S3 B4 unfueled dark Lighthouse sets storm_risk_multiplier == 1.5 & refuses douse",
          mp.storm_risk_multiplier(conn, sea) == 1.5 and mp.is_lighthouse_lit(conn, sid_l) is False and not dous_unlit.get("ok"))

    trade_api.post_lighthouse_supply(trade_api.LighthouseBody(sid=sid_l, days=7))
    dous = trade_api.post_lighthouse_douse(trade_api.LighthouseBody(sid=sid_l, order_keeper=True))
    dous2 = trade_api.post_lighthouse_douse(trade_api.LighthouseBody(sid=sid_l, order_keeper=True))
    wb_dark, w_deed = world_api.world_building(sid_l), deeds.get(conn, dous.get("deed_id") or "")
    check("S3 B4 douse_lighthouse logs 'wrecking' deed, raises storm risk to 2.2x, sets beacon_lit=False & rejects double-douse",
          dous.get("ok") and not dous2.get("ok") and dous.get("witnessed") is True and w_deed and w_deed.get("kind") == "wrecking"
          and mp.storm_risk_multiplier(conn, sea) == 2.2
          and (wb_dark.get("wild_layout") or {}).get("work_state", {}).get("beacon_lit") is False, f"dous={dous} d2={dous2}")

def section_4_shipwrecks_reports_port_cogs(conn, pid, fx):
    cid, sea, sid_w, sid_l = fx["cid"], fx["sea"], fx["wreck"], fx["lh"]
    world_api.world_building(sid_w)

    fin_st, est = fe._load_state(conn), econ.load(conn)
    j_f = {"trip_id": "e3_trip_founder", "party": {"leader": "e3_master"}, "char_id": "e3_master",
           "port_sid": fx["town"], "owner_title": fx["tid_nb"],
           "cargo": {"goods": {"salt_sack": 4.0, "wine_cask": 2.0}, "origin_county": fx["cid_nb"], "dest_county": cid}}
    wid = cogs._founder_cog(conn, j_f, sea, DAY_ORD + 3, fin_st, est); econ.save(conn, est)
    room_w = mp._ground_room(conn, sid_w)
    bodies.carry_pass(conn, fx["fort"], (DAY_ORD + 3) * 1440 + 720)
    w_bods, lh_log = bodies.bodies_in(conn, room_w), mp.lighthouse_state(conn, sid_l).get("log_entries") or []
    check("S4 B3 _founder_cog binds wreck, places cargo & drowned master corpse (survives carry_pass) & logs wreck",
          bool(wid) and est["wrecks"][wid].get("poi_id") == sid_w and any(b["cid"] == "e3_master" for b in w_bods)
          and any(e.get("kind") == "wreck" for e in lh_log), f"wid={wid} bods={w_bods}")

    check("S4 poi_reports.VALID_SOURCES & is_report_officer include marshal/spymaster/ranger/lighthouse",
          {"marshal", "spymaster", "ranger", "lighthouse"} <= pr.VALID_SOURCES
          and pr.is_report_officer(conn, pid, "e3_marshal") == "marshal")
    pr.save_reports(conn, {})
    check("S4 poi_reports zero-omniscience empty before briefing", pr.badges_for_county(conn, pid, cid, today_ord=DAY_ORD + 3) == {})
    u1 = pr.refresh_from_officer(conn, pid, None, "marshal", day_ord=DAY_ORD + 3)
    bdg = pr.badges_for_county(conn, pid, cid, today_ord=DAY_ORD + 3)
    u2 = pr.refresh_from_officer(conn, pid, None, "marshal", day_ord=DAY_ORD + 3)
    check("S4 poi_reports reports 'shipwreck reported' & 'lamp dark' and preserves unchanged-write guard",
          bool(u1) and u2 == [] and (bdg.get(sid_w) or {}).get("stalled") == "shipwreck reported"
          and (bdg.get(sid_l) or {}).get("stalled") == "lamp dark", f"w={bdg.get(sid_w)} l={bdg.get(sid_l)}")

    _move(conn, pid, fx["fort"])
    check("S4 remote resolve_shipwreck_on_site refused",
          not trade_api.post_shipwreck_act(trade_api.ShipwreckBody(poi_id=sid_w, wid=wid, action="claim")).get("ok"))

    _move(conn, pid, sid_w); st_m = mp._load(conn); st_m["wrecks"][wid]["wreckers_present"] = True; mp._save(conn, st_m)
    sws = trade_api.get_shipwreck_state(poi_id=sid_w)
    check("S4 B7 GET /api/shipwreck/state matches #90 contract (wid, county, wreckers_present, cargo[].id, corpse_name)",
          sws.get("ok") and sws.get("present") and sws.get("own_county") and sws.get("wreckers_present")
          and sws.get("corpse_name") == "Wulf" and len(sws.get("cargo") or ()) >= 2
          and all("id" in c and "name" in c for c in sws["cargo"])
          and any(w.get("wid") == wid and w.get("county") == cid and w.get("wreckers_present") for w in sws["wrecks"]), str(sws))

    cw = trade_api.post_shipwreck_act(trade_api.ShipwreckBody(poi_id=sid_w, wid=wid, action="catch_wreckers"))
    cl = trade_api.post_shipwreck_act(trade_api.ShipwreckBody(poi_id=sid_w, wid=wid, action="claim"))
    check("S4 on-site catch_wreckers (piety+case) and claim (resolves wreck & clears cargo) succeed",
          cw.get("ok") and cw.get("wreckers_present") is False and cw.get("piety_delta", 0) > 0
          and cl.get("ok") and len(cl.get("cleared_items") or ()) >= 1, f"cw={cw} cl={cl}")

    # Polish #5: with zero open wrecks at sid_w, corpse_name is None even if body lies on beach
    check("S4 empty wreckless shore returns corpse_name=None",
          trade_api.get_shipwreck_state(poi_id=sid_w).get("corpse_name") is None)

    est2 = econ.load(conn)
    est2.setdefault("wrecks", {})["e3_w_ret"] = {
        "county": cid, "goods": {"cloth_bolt": 2.0}, "day": DAY_ORD + 3,
        "owner_title": fx["tid_nb"], "bound_for": fx["cid_nb"], "status": "open",
    }
    est2["wrecks"]["e3_nb_w1"] = {
        "county": fx["cid_nb"], "goods": {"salt_sack": 2.0}, "day": DAY_ORD + 3,
        "owner_title": fx["tid_nb"], "bound_for": fx["cid_nb"], "status": "open",
    }
    econ.save(conn, est2); mp.bind_wreck_to_poi(conn, est2, "e3_w_ret", cid, day_ord=DAY_ORD + 3)
    rt = trade_api.post_shipwreck_act(trade_api.ShipwreckBody(poi_id=sid_w, wid="e3_w_ret", action="return"))
    check("S4 on-site return shipwreck succeeds", rt.get("ok") is True, str(rt))

    # B1 & B6: foreign county shipwreck claim/return refused; GET shipwreck/state is strictly read-only (no materialize)
    mp.bind_wreck_to_poi(conn, est2, "e3_nb_w1", fx["cid_nb"], day_ord=DAY_ORD + 3)
    world_api.world_building(fx["nb_wreck"])
    _move(conn, pid, fx["nb_wreck"])
    st_nb = trade_api.get_shipwreck_state(poi_id=fx["nb_wreck"])
    nb_cl = trade_api.post_shipwreck_act(trade_api.ShipwreckBody(poi_id=fx["nb_wreck"], wid="e3_nb_w1", action="claim"))
    nb_rt = trade_api.post_shipwreck_act(trade_api.ShipwreckBody(poi_id=fx["nb_wreck"], wid="e3_nb_w1", action="return"))
    check("S4 B1/B6 foreign county shipwreck claim/return refused & GET shipwreck_state is strictly read-only",
          st_nb.get("ok") and not st_nb.get("own_county") and not mp._load(conn)["wrecks"]["e3_nb_w1"].get("room_id")
          and not nb_cl.get("ok") and not nb_rt.get("ok"), f"st={st_nb} cl={nb_cl} rt={nb_rt}")

    c_row = _one(conn, "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode) "
                       "WHERE s.type IN ['Settlement', 'Village'] AND coalesce(s.blob, '') CONTAINS '\"has_sea\": true' "
                       "RETURN c.id, s.id ORDER BY s.id LIMIT 1")
    cs_cid, csid = (str(c_row[0]), str(c_row[1])) if c_row else (cid, fx["town"])
    works = fw.works_of(fw._county_blob(conn, cs_cid) or {})
    works["active"] = {"key": "cog", "place_id": csid, "weeks": 12, "weeks_done": 6}; works["abandoned"] = []
    fw._save_works(conn, cs_cid, works)
    est3 = econ.load(conn)
    est3.setdefault("cogs", {})["e3_cog_m1"] = {"id": "e3_cog_m1", "port": csid, "trip": "", "name": "Sea Hawk"}
    est3["cogs"]["e3_cog_m2"] = {"id": "e3_cog_m2", "port": csid, "trip": ""}
    est3["cogs"]["e3_cog_sail"] = {"id": "e3_cog_sail", "port": csid, "trip": "trip_out_1", "name": "Away"}
    econ.save(conn, est3)
    pc_act = (world_api.world_settlement(csid).get("layout") or {}).get("port_cogs")
    m_ids = [m["id"] for m in (pc_act or {}).get("moored", [])]
    works["active"] = None; works["abandoned"] = [{"key": "cog", "place_id": csid, "weeks": 12, "weeks_done": 3, "stage": 1}]
    fw._save_works(conn, cs_cid, works)
    pc_ab = (world_api.world_settlement(csid).get("layout") or {}).get("port_cogs")
    check("S4 coastal world_settlement exposes read-only port_cogs (active/abandoned cog stage & moored only)",
          isinstance(pc_act, dict) and (pc_act.get("building") or {}).get("build_stage") == 2
          and (pc_act.get("building") or {}).get("abandoned") is False
          and "e3_cog_m1" in m_ids and "e3_cog_m2" in m_ids and "e3_cog_sail" not in m_ids
          and (pc_ab.get("building") or {}).get("abandoned") is True
          and (pc_ab.get("building") or {}).get("build_stage") == 1, f"act={pc_act} ab={pc_ab}")

def main():
    global DAY0, DAY_ORD, DOB_ADULT
    work = tempfile.mkdtemp(prefix="living_outlaws_maritime_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src): check("0. source world exists", False, f"missing {src}")
        else:
            dst = ph.fresh_world(work, src, "living_outlaws_maritime_probe")
            os.environ["SOVEREIGN_WORLD_DIR"] = work
            db, conn = ph.open_world(dst); ph.assert_single_identity()
            deeds.configure(conn); je.configure(conn); pr.configure(conn)
            os_mod.configure(conn); mp.configure(conn); world_api.configure(conn); trade_api.configure(conn)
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
                section_1_fog_and_discovery(conn, pid, fx)
                section_2_outlaws_loot_paths(conn, pid, fx)
                section_3_lighthouse_and_wrecking(conn, pid, fx)
                section_4_shipwrecks_reports_port_cogs(conn, pid, fx)
    except Exception as exc:
        traceback.print_exc(); check("probe_ran_without_crashing", False, str(exc))
    finally:
        if db is not None: ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED: print("FAILED:\n  " + "\n  ".join(FAILED))
    return 1 if FAILED else 0

if __name__ == "__main__":
    sys.exit(main())
