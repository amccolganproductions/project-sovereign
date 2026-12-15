"""living_construction_probe.py — end-to-end core integration probe for Epic 1:
Living Construction, Honest Town Plots & Zero-Omniscience POI Reports.

Run via runner (pristine world copy, works on ANY world, zero LLM):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe living_construction_probe
"""
import contextlib, copy, datetime, io, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py."); sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu, trade_api, world_api  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from db import (  # noqa: E402
    castle_fixtures as cfx, castle_grounds as cg, castle_plan as cp, conditions,
    construction_jobs as cj, council_division as cdiv, deed_catalog, deeds, econ,
    finance_engine as fe, finance_sweep, finance_works as fw, foreman,
    generate_on_demand as god, justice_engine as je, knights, mill_drive, petitions,
    poi_reports, probe_fixtures as pf, schedule_model as sm, station_jobs as sj,
    town_layout, weather, workplace, world_paths,
)

PASSED, FAILED = [], []
DAY0 = datetime.date(1066, 7, 10)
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
def _gold(conn, table, nid):
    r = _one(conn, f"MATCH (x:{table} {{id: $i}}) RETURN coalesce(x.gold, 0)", {"i": nid})
    return int(r[0]) if r else 0
def _wp_all(conn, cids, target):
    m = workplace.bulk_workplaces(conn, cids); return bool(cids) and all(m.get(c) == target for c in cids)

def _loc(conn, lid, name, ltype, blob=None, parent=None, x=120.0, y=120.0):
    conn.execute("MATCH (l:LocationNode {id: $i}) DETACH DELETE l", {"i": lid})
    pf.create_full(conn, "LocationNode", {
        "id": lid, "name": name, "type": ltype, "x": float(x), "y": float(y),
        "blob": json.dumps(blob) if isinstance(blob, dict) else str(blob or ""),
    })
    if parent:
        conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) CREATE (p)-[:CONTAINS]->(c)", {"p": parent, "c": lid})

def _soul(conn, cid, name, *, roles=None, noble=False, room_id=None, works_at=None, gold=200, council_of="", traits=None):
    conn.execute("MATCH (c:Character {id: $i}) DETACH DELETE c", {"i": cid})
    pf.create_full(conn, "Character", {
        "id": cid, "name": name, "gender": "Male", "dob": DOB_ADULT, "is_noble": bool(noble),
        "roles": list(roles or ["Resident"]), "gold": int(gold), "visible_traits": list(traits or []),
        "hidden_traits": [], "physical_traits": [], "council_of": str(council_of or ""),
    })
    if room_id:
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": room_id})
    if works_at:
        workplace.set_workplace(conn, cid, works_at, role=(roles[0] if roles else "Artisan"))

def _build_fixture(conn, pid):
    cid, tid, sid, fid = "lc_00_county", "lc_00_title", "lc_00_town", "lc_00_fort"
    shop, room, froom = "lc_00_shop", "lc_00_room", "lc_00_froom"
    _loc(conn, cid, "Oakhaven", "County", {"wealth_mult": 1.0, "has_river": True})
    conn.execute("MATCH (t:TitleNode {id: $i}) DETACH DELETE t", {"i": tid})
    pf.create_full(conn, "TitleNode", {"id": tid, "name": "County of Oakhaven", "tier": "Count", "gold": 80000, "military_strength": 1})
    conn.execute("MATCH (c:Character {id: $p}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"p": pid, "t": tid})
    conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) CREATE (t)-[:CAPITAL_LOCATION]->(l)", {"t": tid, "l": cid})
    _loc(conn, fid, "Oakhaven Keep", "Fortification", {"seat": True}, parent=cid)
    _loc(conn, froom, "Keep Hall", "Room", {}, parent=fid)
    _loc(conn, sid, "Oakstead", "Settlement", {"layout_version": 2, "kind": "Town", "seat": True, "has_river": True}, parent=cid)
    _loc(conn, shop, "Old Smithy", "Structure", {"charter_subcategory": "Blacksmith"}, parent=sid)
    _loc(conn, room, "Smithy Floor", "Room", {}, parent=shop)
    god.save_layout(sid, {
        "version": 2, "kind": "Town", "size": 120.0,
        "walls": {"built": False, "kind": "ditch", "line": [[-40, -40], [40, -40], [40, 40], [-40, 40]]},
        "buildings": [
            {"name": "Smithy", "label": "Smithy", "shape": "shop", "x": 0.0, "z": 0.0, "w": 8.0, "l": 10.0, "angle": 0.0, "plot_state": "built", "structure_id": shop},
            {"name": "Vacant Plot", "label": "Vacant Plot", "shape": "house", "x": 16.0, "z": 0.0, "w": 8.0, "l": 10.0, "angle": 0.0, "plot_state": "spare", "structure_id": None, "work_key": "ind:bakery", "work_name": "Bakery", "work_label": "Bakery", "work_district": "trade", "work_shape": "shop"},
            {"name": "Vacant Plot", "label": "Vacant Plot", "shape": "house", "x": -16.0, "z": 0.0, "w": 8.0, "l": 10.0, "angle": 0.0, "plot_state": "spare", "structure_id": None, "work_key": "granary", "work_name": "Granary", "work_label": "Granary", "work_district": "trade", "work_shape": "hall"},
            {"name": "Vacant Plot", "label": "Vacant Plot", "shape": "house", "x": 32.0, "z": 0.0, "w": 8.0, "l": 10.0, "angle": 0.0, "plot_state": "spare", "structure_id": None, "work_key": "ind:bakery", "work_name": "Bakery", "work_label": "Bakery", "work_district": "trade", "work_shape": "shop"},
        ],
        "plots": [{"building": 0, "state": "built"}, {"building": 1, "state": "spare"}, {"building": 2, "state": "spare"}, {"building": 3, "state": "spare"}],
        "roads": [], "entries": [],
    })
    w_ids = ["lc_00_w1", "lc_00_w2", "lc_00_w3"]
    for wid, wname, role in zip(w_ids, ("Aldwin", "Bram", "Cuthbert"), ("Mason", "Carpenter", "Labourer")):
        _soul(conn, wid, wname, roles=[role], room_id=room, works_at=shop, gold=100)
    stw, chn, npc_l = "lc_00_steward", "lc_00_chancellor", "lc_00_npclord"
    _soul(conn, stw, "Steward Odo", roles=["Steward"], room_id=froom, council_of=pid, traits=["Greedy"])
    _soul(conn, chn, "Chancellor Hugh", roles=["Chancellor"], room_id=froom, council_of=pid)
    _soul(conn, npc_l, "Baron Ralf", roles=["Noble"], noble=True, room_id=froom, gold=10000)
    est = econ.load(conn)
    econ.county(est, cid).setdefault("stock", {}).update({"stone_load": 200.0, "timber_load": 200.0, "iron_bar": 80.0, "cloth_bolt": 80.0})
    econ.save(conn, est)
    return {"cid": cid, "tid": tid, "sid": sid, "fid": fid, "shop": shop, "room": room, "froom": froom,
            "workers": w_ids, "steward": stw, "chancellor": chn, "npc_lord": npc_l}

def _week(conn, state, tid, cid, d, econ_st):
    _set_clock(conn, d, 600)
    title = {"id": tid, "tier": "Count", "gold": _gold(conn, "TitleNode", tid), "holder_cid": knights.player_id(conn), "county_ids": [cid]}
    ctx = {"day_ord": d.toordinal(), "date": d, "year": d.year, "month": d.month, "county_ids": [cid], "county_blobs": {}, "econ": econ_st}
    return fw.week_step(conn, state, title, ctx)

def _set_weather(conn, cid, day_ord, *, snow_lying=0.0):
    if hasattr(weather, "_CLIMATE_CACHE"): weather._CLIMATE_CACHE.clear()
    st = weather._load_state(conn) or {}
    st["cursor"], st["fronts"] = int(day_ord), []
    st.setdefault("snow", {})[cid] = float(snow_lying)
    weather._save_state(conn, st)

def section_1_and_2(conn, pid, fx):
    print("S1+S2: Plot lifecycle, 410 guard, finite crews, Span & foreman commute")
    cid, tid, sid, shop = fx["cid"], fx["tid"], fx["sid"], fx["shop"]
    _set_clock(conn, DAY0, 600); _set_weather(conn, cid, DAY_ORD, snow_lying=0.0)
    for (oc,) in _rows(conn, "MATCH (l:LocationNode {type: 'County'}) RETURN l.id ORDER BY l.id"):
        if oc != cid:
            b = fw._county_blob(conn, oc)
            if isinstance(b.get("works"), dict) and b["works"].get("active"):
                b["works"]["active"] = None
                conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": oc, "b": json.dumps(b)})

    state, est = fe._load_state(conn), econ.load(conn)
    n0 = _one(conn, "MATCH (c:Character) RETURN count(c)")[0]
    res = fw.start_work(conn, pid, tid, cid, "ind:bakery", econ_st=est, place_id=sid)
    econ.save(conn, est)
    n1 = _one(conn, "MATCH (c:Character) RETURN count(c)")[0]
    check("S1 start_work opens bakery on spare slot", res.get("ok") is True, str(res))
    check("S2 zero synthetic Characters conjured", n1 == n0, f"{n0} -> {n1}")

    sl1 = god.load_cached_layout(sid)["buildings"][1]
    check("S1 plot spare -> building, doorless, work_name applied",
          sl1.get("plot_state") == "building" and sl1.get("build_stage") == 0
          and sl1.get("name") == "Bakery" and not town_layout.has_door(sl1), str(sl1))
    crew = list((fw.works_of(fw._county_blob(conn, cid))["active"] or {}).get("crew_cids") or [])
    check("S2 recruited living county adults", len(crew) >= 2 and set(crew) <= set(fx["workers"]), str(crew))
    check("S2 crew WORKS_AT moved to active site", _wp_all(conn, crew, sid), str(workplace.bulk_workplaces(conn, crew)))
    ov_sl = world_api.world_settlement(sid)["layout"]["buildings"][1]
    check("S1 world_settlement overlays build_stage & work_key",
          ov_sl.get("build_stage") == 0 and ov_sl.get("work_key") == "ind:bakery", str(ov_sl))

    foreman.ensure_player_foreman(conn)
    fm = foreman.of_lord(conn, pid)
    check("S2 player has Master of Works", bool(fm and fm.get("cid")), str(fm))
    if fm:
        _set_clock(conn, DAY0, 9 * 60)
        sched = sm.resolve_schedule(conn, fm["cid"], roles=["Master of Works"])
        check("S2 Master of Works commutes to active site in daylight",
              isinstance(sched, dict) and (sched.get("node") or {}).get("id") == sid, str(sched))
    span_res = sj.daily_span_settle(conn, DAY_ORD + 1, (DAY_ORD + 1) * 1440 + 18 * 60)
    _, job_c = cj._find_job(conn, county_id=cid)
    check("S2 daily_span_settle advances construction shift",
          bool(job_c and (int((job_c.get("meta") or {}).get("shifts_done") or 0) >= 1 or int(job_c.get("done_min") or 0) > 0)), f"span={span_res}")

    d = DAY0 + datetime.timedelta(days=7); _week(conn, state, tid, cid, d, est)
    d += datetime.timedelta(days=7); _week(conn, state, tid, cid, d, est); econ.save(conn, est)
    act2 = fw.works_of(fw._county_blob(conn, cid))["active"]
    check("S1 weeks_done == 2 & build_stage >= 1", bool(act2 and act2["weeks_done"] == 2 and act2["build_stage"] >= 1), str(act2))

    # Unpaid stall -> abandoned + prior_wp restored
    all_t = [(r[0], int(r[1])) for r in _rows(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id, coalesce(t.gold, 0) ORDER BY t.id", {"p": pid})]
    try:
        for t_id, _ in all_t: conn.execute("MATCH (t:TitleNode {id: $i}) SET t.gold = 0", {"i": t_id})
        b_st = fw._county_blob(conn, cid)
        b_st["works"]["active"].update(weeks_done=b_st["works"]["active"]["weeks"], weeks_prog=float(b_st["works"]["active"]["weeks"]),
                                       paid_half=0, stalled=fw.STALL_LIMIT - 1)
        conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": cid, "b": json.dumps(b_st)})
        d += datetime.timedelta(days=7); _week(conn, state, tid, cid, d, est)
    finally:
        for t_id, g0 in all_t: conn.execute("MATCH (t:TitleNode {id: $i}) SET t.gold = $g", {"i": t_id, "g": g0})
    w_ab = fw.works_of(fw._county_blob(conn, cid))
    check("S1 unpaid stall archives abandoned & sets plot -> abandoned",
          w_ab["active"] is None and len(w_ab.get("abandoned") or []) == 1
          and god.load_cached_layout(sid)["buildings"][1].get("plot_state") == "abandoned")
    check("S2 crew prior_wp restored on abandon", _wp_all(conn, crew, shop))

    # Salvage 40% -> spare; resume -> finish -> built
    t0 = float((econ.county(econ.load(conn), cid).get("stock") or {}).get("timber_load", 0.0))
    salv = trade_api.post_works_site_abandoned(trade_api.WorkAbandonedBody(county_id=cid, index=0, action="salvage"))
    t1 = float((econ.county(econ.load(conn), cid).get("stock") or {}).get("timber_load", 0.0))
    check("S1 salvage returns 40% materials & reverts plot -> spare",
          salv.get("ok") is True and salv.get("remaining") == 0 and t1 > t0
          and god.load_cached_layout(sid)["buildings"][1].get("plot_state") == "spare", f"salv={salv} t={t0}->{t1}")

    est = econ.load(conn)
    fw.start_work(conn, pid, tid, cid, "ind:bakery", econ_st=est, place_id=sid)
    d += datetime.timedelta(days=7); _week(conn, state, tid, cid, d, est)
    fw.abandon_work(conn, pid, tid, cid, econ_st=est); econ.save(conn, est)
    res_r = trade_api.post_works_site_abandoned(trade_api.WorkAbandonedBody(county_id=cid, index=0, action="resume"))
    act_r = fw.works_of(fw._county_blob(conn, cid))["active"]
    lay_r = god.load_cached_layout(sid)
    check("S1 resume restores progress on abandoned slot 1 without orphaning spare slot 3 (B3)",
          res_r.get("ok") is True and act_r and act_r["weeks_done"] == 1 and act_r.get("slot_index") == 1
          and lay_r["buildings"][1].get("plot_state") == "building"
          and lay_r["buildings"][3].get("plot_state") == "spare", str(act_r))
    est = econ.load(conn)
    for _ in range(int(act_r["weeks"]) + 1):
        d += datetime.timedelta(days=7); _week(conn, state, tid, cid, d, est)
        if not fw.works_of(fw._county_blob(conn, cid))["active"]: break
    econ.save(conn, est)
    w_fin = fw.works_of(fw._county_blob(conn, cid))
    check("S1 resumed work finishes -> built & plot -> built",
          w_fin["active"] is None and "ind:bakery" in w_fin["built"]
          and god.load_cached_layout(sid)["buildings"][1].get("plot_state") == "built")
    check("S2 crew prior_wp restored on finish", _wp_all(conn, crew, shop))

    b410 = "lc_00_b410"; _loc(conn, b410, "Blocked House", "Structure", {}, parent=sid); codes = []
    for ps in ("building", "abandoned", "fallen", "burnt"):
        conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": b410, "b": json.dumps({"plot_state": ps})})
        try: world_api.world_building(b410); codes.append(200)
        except HTTPException as he: codes.append(he.status_code)
    conn.execute("MATCH (l:LocationNode {id: $i}) DETACH DELETE l", {"i": b410})
    check("S1 world_building returns 410 on building/abandoned/fallen/burnt", codes == [410, 410, 410, 410], str(codes))
    from db import deed_menu, street_crowd, town_arrival
    check("S1 NO_DOOR_STATES synced in street_crowd, town_arrival & deed_menu (B5)",
          {"building", "abandoned"} <= set(street_crowd._NO_DOOR_STATES)
          and {"building", "abandoned"} <= set(town_arrival._NO_DOOR)
          and {"building", "abandoned"} <= set(deed_menu._NO_DOOR_PLOT_STATES))
    return d

def section_3(conn, pid, fx):
    print("S3: Winter frost half-speed on stone vs full speed on timber")
    cid, tid, sid = fx["cid"], fx["tid"], fx["sid"]
    state, est, d_win = fe._load_state(conn), econ.load(conn), datetime.date(1067, 1, 14)
    _set_clock(conn, d_win, 600); _set_weather(conn, cid, d_win.toordinal(), snow_lying=0.7)
    check("S3 frost active at county", weather.weather_at(conn, county_id=cid)["lying"] >= 0.4)
    fw.start_work(conn, pid, tid, cid, "granary", econ_st=est, place_id=sid)
    d_win += datetime.timedelta(days=7); _set_weather(conn, cid, d_win.toordinal(), snow_lying=0.7); _week(conn, state, tid, cid, d_win, est)
    a1 = fw.works_of(fw._county_blob(conn, cid))["active"]
    d_win += datetime.timedelta(days=7); _set_weather(conn, cid, d_win.toordinal(), snow_lying=0.7); _week(conn, state, tid, cid, d_win, est)
    a2 = fw.works_of(fw._county_blob(conn, cid))["active"]
    check("S3 stone work advances 0.5x in frost (frost_slow=True)",
          bool(a1 and a1.get("frost_slow") and a1.get("weeks_prog") == 0.5 and a1.get("weeks_done") == 0
               and a2 and a2.get("weeks_prog") == 1.0 and a2.get("weeks_done") == 1), f"a1={a1} a2={a2}")
    fw.abandon_work(conn, pid, tid, cid, econ_st=est)
    fw.start_work(conn, pid, tid, cid, "stables", econ_st=est)
    d_win += datetime.timedelta(days=7); _set_weather(conn, cid, d_win.toordinal(), snow_lying=0.7); _week(conn, state, tid, cid, d_win, est)
    at = fw.works_of(fw._county_blob(conn, cid))["active"]
    check("S3 timber work advances 1.0x in same frost (frost_slow=False)",
          bool(at and not at.get("frost_slow") and at.get("weeks_prog") == 1.0 and at.get("weeks_done") == 1), str(at))
    fw.abandon_work(conn, pid, tid, cid, econ_st=est); econ.save(conn, est)
    _set_weather(conn, cid, d_win.toordinal(), snow_lying=0.0)
    return d_win

def section_4_and_5(conn, pid, fx, d):
    print("S4+S5: On-site tally inspection, corvee petitions & site injury")
    cid, tid, sid, stw = fx["cid"], fx["tid"], fx["sid"], fx["steward"]
    cat_n = len(deed_catalog.CATALOG)
    check("S4 deed catalog size at baseline (>= 164)", cat_n >= 164, str(cat_n))
    est = econ.load(conn); _set_clock(conn, d, 600)
    check("S4 started town_walls", fw.start_work(conn, pid, tid, cid, "town_walls", econ_st=est, place_id=sid).get("ok") is True)
    econ.save(conn, est)
    b = fw._county_blob(conn, cid); b["corruption"] = 85
    conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": cid, "b": json.dumps(b)})
    st_f = fe._load_state(conn); st_f.setdefault("steward", {})[tid] = {"cid": stw, "honest": False, "stw": 8}; fe._save_state(conn, st_f)

    far_r = trade_api.post_works_site_inspect(trade_api.WorkSiteBody(county_id=cid))
    check("S4 non-present HTTP inspect refused", far_r.get("ok") is False and "person" in (far_r.get("reason") or "").lower(), str(far_r))
    hit_day = next((d + datetime.timedelta(days=o) for o in range(0, 70, 7)
                    if cj._h01("work_inspect", cid, stw, (d + datetime.timedelta(days=o)).toordinal() // 7) < 0.90), d)
    _set_clock(conn, hit_day, 600)
    i1 = cj.inspect_site(conn, pid, cid, locations={pid: sid})
    check("S4 present inspect catches skim (embezzlement/false_measure) & records deed",
          i1.get("ok") is True and i1.get("found") is True and i1.get("kind") in ("embezzlement", "false_measure")
          and bool(i1.get("deed")) and deeds.via_of(conn, pid, i1["deed"]) == "saw", str(i1))
    check("S4 second inspect same day refused", cj.inspect_site(conn, pid, cid, locations={pid: sid}).get("ok") is False)
    unauth = cj.inspect_site(conn, fx["npc_lord"], cid, locations={fx["npc_lord"]: sid})
    check("S4 non-owner inspect_site refused (B6)", unauth.get("ok") is False and "not your" in (unauth.get("reason") or "").lower(), str(unauth))
    check("S4 zero new deed kinds added", len(deed_catalog.CATALOG) == cat_n)

    d_ord = hit_day.toordinal()
    b_cv = fw._county_blob(conn, cid); ym = f"{hit_day.year:04d}-{hit_day.month:02d}"
    b_cv["works"].update(corvee_month=ym, corvee_months=[ym])
    conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": cid, "b": json.dumps(b_cv)})
    p1 = petitions.open_petition(conn, "corvee_relief", fx["workers"][0], d_ord, pid=pid,
                                 matter="the town walls corvee", extra={"county_id": cid, "work_key": "town_walls", "site_id": sid})
    ag = petitions.answer(conn, pid, p1["id"], "grant") if p1 else {}
    est_cv = econ.load(conn)
    _week(conn, fe._load_state(conn), tid, cid, hit_day + datetime.timedelta(days=7), est_cv)
    econ.save(conn, est_cv)
    check("S5 corvee_relief grant clears dock & stays eased on next week (B2)",
          bool(p1 and ag.get("ok") and not (fw._county_blob(conn, cid).get("works") or {}).get("corvee_months")), str(ag))
    p2 = petitions.open_petition(conn, "corvee_relief", fx["workers"][1], d_ord, pid=pid,
                                 matter="the town walls corvee", extra={"county_id": cid, "work_key": "town_walls", "site_id": sid})
    ar = petitions.answer(conn, pid, p2["id"], "refuse") if p2 else {}
    check("S5 corvee_relief refuse succeeds", bool(p2 and ar.get("ok")), str(ar))

    qk, job = cj._find_job(conn, county_id=cid)
    w0, w1 = fx["workers"][0], fx["workers"][1]
    conditions.add(conn, w0, "wound", 3, d_ord * 1440 + 600, source="construction_accident", detail="hurt at town walls")
    raw_tt = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.temp_traits, '')", {"c": w0})[0]
    check("S5 sev-3 wound marks worker abed", sj._is_abed_traits(raw_tt), str(raw_tt))
    cj._update_job_meta(conn, qk, job["id"], lambda m: m.__setitem__("injury", {"cid": w0, "name": "Aldwin", "role": "Mason", "day": d_ord, "resolved": False}))
    st_child = cj.site_state(conn, pid, fx["room"], locations={pid: fx["room"]})
    check("S5 child Room resolves parent construction job & injury (B1)",
          st_child.get("ok") is True and st_child.get("present") is True and isinstance(st_child.get("injury"), dict), str(st_child))
    c_pre = _gold(conn, "TitleNode", tid) + _gold(conn, "Character", w0)
    cr = trade_api.post_works_site_injury(trade_api.WorkSiteBody(site_id=fx["room"], county_id=cid, choice="care"))
    c_post = _gold(conn, "TitleNode", tid) + _gold(conn, "Character", w0)
    check("S5 resolve_injury('care') from child node conserves 12d coin & judges witnesses",
          cr.get("ok") is True and cr.get("paid_d") == 12 and c_pre == c_post and int(cr.get("witnesses") or 0) >= 1,
          f"care={cr} coin={c_pre}->{c_post}")
    cj._update_job_meta(conn, qk, job["id"], lambda m: m.__setitem__("injury", {"cid": w1, "name": "Bram", "role": "Carpenter", "day": d_ord, "resolved": False}))
    pr = trade_api.post_works_site_injury(trade_api.WorkSiteBody(county_id=cid, choice="press"))
    check("S5 resolve_injury('press') costs 0d & judges witnesses",
          pr.get("ok") is True and pr.get("paid_d") == 0 and int(pr.get("witnesses") or 0) >= 1, str(pr))
    # B1 toll_house crossing token presence + B4 _wild_work_state sibling & settlement isolation
    check("S5 settlement building ignores town_walls in _wild_work_state (B4)", world_api._wild_work_state(fx["shop"]) is None)
    _loc(conn, "lc_00_bio", "Oak Woods", "Forest", {}, parent=cid)
    _loc(conn, "lc_00_q1", "Oak Quarry", "Structure", {"kind": "Quarry"}, parent="lc_00_bio")
    _loc(conn, "lc_00_q2", "Oak Lodge", "Structure", {"kind": "Hunting Lodge"}, parent="lc_00_bio")
    b_sav = fw._county_blob(conn, cid)
    b_tmp = copy.deepcopy(b_sav); b_tmp["works"]["active"] = {"key": "ind:quarry", "site_id": "lc_00_q1", "place_id": "lc_00_bio", "weeks_done": 1, "weeks": 4, "build_stage": 1}
    conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": cid, "b": json.dumps(b_tmp)})
    check("S5 _wild_work_state isolates sibling wild structures under same biome (B4)",
          (world_api._wild_work_state("lc_00_q1") or {}).get("key") == "ind:quarry" and world_api._wild_work_state("lc_00_q2") is None)
    b_tmp["works"]["active"] = {"key": "toll_house", "site_id": None, "place_id": "xing:oak_bridge", "weeks_done": 1, "weeks": 6, "build_stage": 1}
    conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": cid, "b": json.dumps(b_tmp)})
    check("S5 toll_house crossing token resolves present inside county (B1)",
          cj.site_state(conn, pid, cid, locations={pid: fx["room"]}).get("present") is True)
    conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": cid, "b": json.dumps(b_sav)})
    return hit_day + datetime.timedelta(days=7)

def section_6(conn, pid, fx, d):
    print("S6: Zero-omniscience GameState.poi_reports (Doors 1-3 & corrupt softening)")
    cid, sid, stw, chn = fx["cid"], fx["sid"], fx["steward"], fx["chancellor"]
    d_ord = d.toordinal()
    poi_reports.save_reports(conn, {})
    b = fw._county_blob(conn, cid); b["works"]["active"]["stalled"] = 1
    conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": cid, "b": json.dumps(b)})

    check("S6 unreported county has empty badges", poi_reports.badges_for_county(conn, pid, cid, d_ord) == {})
    check("S6 world_county omits report on unreported places", all("report" not in m for m in world_api.world_county(cid)["members"]))
    if not world_api._player_present_in(sid):
        world_api.world_settlement(sid)
        check("S6 spyglass visit does NOT write Door 1 report", sid not in (poi_reports.load_reports(conn).get(pid) or {}))

    poi_reports.refresh_from_officer(conn, pid, stw, "steward", day_ord=d_ord)
    e_stw = (poi_reports.load_reports(conn).get(pid) or {}).get(sid) or {}
    check("S6 Door 3 corrupt steward softens stall",
          e_stw.get("softened") is True and e_stw.get("stalled") == "" and e_stw.get("summary") == poi_reports.SOFTENED_SUMMARY, str(e_stw))
    poi_reports.refresh_from_officer(conn, pid, chn, "chancellor", day_ord=d_ord)
    e_chn = (poi_reports.load_reports(conn).get(pid) or {}).get(sid) or {}
    check("S6 Door 3 honest Chancellor overwrites with real stall",
          e_chn.get("softened") is False and e_chn.get("stalled") == "unpaid", str(e_chn))

    poi_reports.save_reports(conn, {})
    poi_reports.council_briefing(conn, pid, [stw], day_ord=d_ord + 1)
    e_cs = (poi_reports.load_reports(conn).get(pid) or {}).get(sid) or {}
    br_c = poi_reports.council_briefing(conn, pid, [stw, chn], day_ord=d_ord + 1)
    check("S6 Door 2 council_briefing softens steward-only & tells truth with Chancellor",
          e_cs.get("softened") is True and br_c.get("updated", 0) >= 1 and "chancellor" in br_c.get("sources", []) and bool(br_c.get("digest")), str(br_c))

    captured = []
    class _C:
        class _K:
            @staticmethod
            def create(**kw):
                captured.append(kw["messages"])
                return type("R", (), {"choices": [type("X", (), {"message": type("M", (), {"content": '{"said": "Be seated."}', "reasoning_content": ""})()})()]})()
        chat = type("Ch", (), {"completions": _K()})()
    cdiv.open_sitting(_C(), {"name": "Hugh"}, "the tax", "my lord")
    cdiv.open_sitting(_C(), {"name": "Hugh"}, "the tax", "my lord", briefing="")
    cdiv.open_sitting(_C(), {"name": "Hugh"}, "the tax", "my lord", briefing=br_c["digest"])
    check("S6 open_sitting prompt byte-identical when briefing=='' & appends when non-empty",
          len(captured) == 3 and captured[0] == captured[1]
          and "County works word:" not in captured[0][1]["content"] and "County works word:" in captured[2][1]["content"])

    poi_reports.save_reports(conn, {})
    poi_reports.refresh_from_officer(conn, pid, stw, "steward", day_ord=d_ord + 2)
    poi_reports.record_self_visit(conn, pid, sid, day_ord=d_ord + 2)
    bdg = poi_reports.badges_for_county(conn, pid, cid, today_ord=d_ord + 2).get(sid) or {}
    check("S6 Door 1 record_self_visit overwrites steward softening truthfully",
          bdg.get("source") == "self" and bdg.get("stalled") == "unpaid" and bdg.get("label") == "Seen yourself: today", str(bdg))

def section_7(conn, pid, fx, d):
    print("S7: Lone-castle walls, mill functional decay & NPC-heir orphan cleanup")
    cid, tid, sid, npc_l = fx["cid"], fx["tid"], fx["sid"], fx["npc_lord"]
    unwalled = None
    for f in cfx.load()["forts"]:
        env = dict(f["envelope"])
        with contextlib.redirect_stdout(io.StringIO()):
            p = cp.solve_plan(f["id"], cp.synthetic_manifest(int(f["setting"]["tier"])), {}, envelope=env,
                              site_src={"setting": f["setting"], "joint": f["town_joint"]})
            lay = cg.build_castle_grounds_layout(f["id"], f["id"], 0.0, 0.0, plan=p, envelope=env)
        if not p.get("curtain") and lay.get("reserved_curtain") and not lay.get("reserved_curtain_fallback"):
            unwalled = (f["id"], p, lay); break
    check("S7 found unwalled castle fixture", unwalled is not None)
    if unwalled:
        ufid, uplan, ulay0 = unwalled
        orig = (god.castle_link, god.ensure_poi_grounds_layout, god.save_layout, god.load_cached_layout, cp.load_cached_plan)
        box = [copy.deepcopy(ulay0)]
        try:
            god.castle_link = lambda c, n: None
            god.ensure_poi_grounds_layout = lambda c, n: (box[0], False)
            god.save_layout = lambda n, data: box.__setitem__(0, data)
            god.load_cached_layout = lambda n: box[0]
            cp.load_cached_plan = lambda n: uplan
            check("S7 raise_castle_walls(None, fid) stays False", god.raise_castle_walls(None, ufid) is False)
            oks = (god.raise_lone_castle_walls(None, ufid, 1), god.raise_lone_castle_walls(None, ufid, 2), god.raise_lone_castle_walls(None, ufid, 3))
            check("S7 raise_lone_castle_walls L1->L2->L3 & drops reserved_curtain",
                  all(oks) and box[0].get("curtain_level") == 3 and "reserved_curtain" not in box[0], f"oks={oks}")
        finally:
            god.castle_link, god.ensure_poi_grounds_layout, god.save_layout, god.load_cached_layout, cp.load_cached_plan = orig

    mw, mwi = "lc_00_wmill", "lc_00_windm"
    _loc(conn, mw, "Oak Watermill", "Structure", {"landmark_plan": {"kind": "watermill"}, "machine": {"kind": "watermill"}}, parent=cid)
    _loc(conn, mwi, "Oak Windmill", "Structure", {"landmark_plan": {"kind": "windmill"}, "machine": {"kind": "windmill"}}, parent=cid)
    b = fw._county_blob(conn, cid)
    b.setdefault("works", {}).setdefault("built", {})["mill"] = {"condition": 0, "day_done": DAY_ORD}
    conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": cid, "b": json.dumps(b)})
    w_mild = {"sky": "clear", "storm": False, "strength": 0.4, "lying": 0.0, "temp": 14.0}
    dw0, dwi0 = mill_drive.drive(conn, mw, kind="watermill", weather=w_mild, when=(DAY0, 600)), mill_drive.drive(conn, mwi, kind="windmill", weather=w_mild, when=(DAY0, 600))
    check("S7 ruined mill (cond=0) shuts sluice & reefs sails at drive 0.0",
          dw0.get("drive") == 0.0 and dw0.get("sluice") == "shut" and dw0.get("drive_reason") == "ruined"
          and dwi0.get("drive") == 0.0 and dwi0.get("reefed") is True and dwi0.get("drive_reason") == "ruined", f"w={dw0} wi={dwi0}")
    b["works"]["built"]["mill"]["condition"] = 20
    conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": cid, "b": json.dumps(b)})
    dw20 = mill_drive.drive(conn, mw, kind="watermill", weather=w_mild, when=(DAY0, 600))
    check("S7 decaying mill (cond=20) scales drive down", 0.0 < float(dw20.get("drive") or 0) < 1.0 and "disrepair" in (dw20.get("drive_reason") or ""), str(dw20))

    est = econ.load(conn)
    fw.abandon_work(conn, pid, tid, cid, econ_st=est)
    b_cl = fw._county_blob(conn, cid); b_cl.setdefault("works", {})["abandoned"] = []
    conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": cid, "b": json.dumps(b_cl)})
    from db import town_plots as _tp_7
    _tp_7.set_plot_state(conn, sid, 2, "spare")
    wp_all_pre = dict(workplace.bulk_workplaces(conn, [r[0] for r in _rows(conn, "MATCH (c:Character) RETURN c.id")]))
    fw.start_work(conn, pid, tid, cid, "granary", econ_st=est, place_id=sid)
    econ.county(est, cid).setdefault("extra_want", {})["work:granary"] = {"stone_load": 10.0}
    econ.save(conn, est)
    crew_pre = list((fw.works_of(fw._county_blob(conn, cid))["active"] or {}).get("crew_cids") or [])
    check("S7c active granary on building plot before transfer",
          god.load_cached_layout(sid)["buildings"][2].get("plot_state") == "building" and len(crew_pre) >= 1)
    conn.execute("MATCH (c:Character {id: $p})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"p": pid, "t": tid})
    conn.execute("MATCH (c:Character {id: $n}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"n": npc_l, "t": tid})
    d_sw = d + datetime.timedelta(days=14); _set_clock(conn, d_sw, 600)
    finance_sweep.weekly(conn, fe, fe._load_state(conn), d_sw, d_sw.toordinal(), econ=None)
    w_npc = fw.works_of(fw._county_blob(conn, cid))
    ew_after = (econ.county(econ.load(conn), cid).get("extra_want") or {})
    st_slot2 = god.load_cached_layout(sid)["buildings"][2].get("plot_state")
    wp_after = workplace.bulk_workplaces(conn, crew_pre)
    check("S7c NPC-heir weekly sweep releases work, clears extra_want, reverts plot & restores crew",
          w_npc["active"] is None and "work:granary" not in ew_after and st_slot2 == "spare"
          and all(wp_after.get(c) == wp_all_pre.get(c) for c in crew_pre),
          f"act={w_npc['active']} ew={ew_after} slot={st_slot2} wp={wp_after} want={ {c: wp_all_pre.get(c) for c in crew_pre} }")

def main():
    db = kuzu.Database(world_paths.db_file(), auto_checkpoint=False)
    conn = None
    try:
        conn = kuzu.Connection(db)
        sj.configure(conn); je.configure(conn); deeds.configure(conn); poi_reports.configure(conn)
        world_api.configure(conn); trade_api.configure(conn)
        pid = knights.player_id(conn)
        check("found player character in world", bool(pid))
        fx = _build_fixture(conn, pid)
        d = section_1_and_2(conn, pid, fx)
        d = section_3(conn, pid, fx)
        d = section_4_and_5(conn, pid, fx, d)
        section_6(conn, pid, fx, d)
        section_7(conn, pid, fx, d)
    finally:
        if conn is not None: conn.close()
        db.close()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED: print("FAILED:\n  " + "\n  ".join(FAILED))
    sys.exit(1 if FAILED else 0)

if __name__ == "__main__":
    main()
