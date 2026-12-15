"""Milestone 2 probe: WORKS_AT, commuter/trader housing, boot heal, castle beds, Hamlet.
World-agnostic, NO_LLM, runs on a pristine world copy (Kuzu Law #10 safe)."""
import datetime as _dt, json, os, shutil, sys, tempfile

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import move_engine as me
from db import (crime_actions as ca, current_thread as ct, door_locks, econ, econ_step, estate,
                generate_on_demand as god, home_doctor, household_generator as hg, merchant_purse as mp,
                outings, placeholder_generator as pg, post_engine as pe, presence_seed, probe_fixtures as pf,
                probe_harness as ph, schedule_model as sm, town_fair, trade_engine as te, venue_life,
                workplace as wp, world_doctors as wd)

PASSED, FAILED = [], []

def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(f"{'PASS' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail and not cond else ""))

def _one(conn, q, p=None):
    r = ph.rows(conn, q, p or {})
    return r[0] if r else None

def _loc(conn, lid, name, ltype, parent=None, blob=None, x=0.0, y=0.0):
    pf.create_full(conn, "LocationNode", {"id": lid, "name": name, "type": ltype, "x": float(x), "y": float(y), "blob": json.dumps(blob or {})})
    if parent:
        conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) CREATE (p)-[:CONTAINS]->(c)", {"p": parent, "c": lid})

def _char(conn, cid, name, dob, gender, roles, loc_id, *, home_id="", bed_id="", ph_flag=True, gold=0):
    pg.insert_placeholder_char(conn, cid, name, dob, gender, roles=list(roles))
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = $p, c.home_id = $h, c.gold = $g",
                 {"c": cid, "p": bool(ph_flag), "h": str(home_id or loc_id), "g": int(gold)})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc_id})
    if bed_id:
        conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) CREATE (c)-[:SLEEPS_AT]->(r)", {"c": cid, "r": bed_id})

def _setup_towns(conn, co_a, co_b):
    sid_a, sid_b = "loc_m2_town_a", "loc_m2_town_b"
    house_a, house_bed = "loc_m2_house_a", "loc_m2_house_bed"
    mkt_a, mkt_grd = "loc_m2_mkt_a", "loc_m2_mkt_grd"
    smithy_a, smithy_rm, inn_b = "loc_m2_smithy_a", "loc_m2_smithy_rm", "loc_m2_inn_b"
    _loc(conn, sid_a, "Aldbury", "Settlement", co_a, {"kind": "town"}, 5.0, 5.0)
    _loc(conn, house_a, "Small House", "Structure", sid_a, {"charter_category": "Residential", "charter_subcategory": "Small House"}, 5.0, 5.0)
    _loc(conn, house_bed, "Bedroom", "Room", house_a, {"room_role": "bedroom", "beds": 4})
    _loc(conn, mkt_a, "Market", "Structure", sid_a, {"charter_category": "Civic", "charter_subcategory": "Market"}, 5.0, 5.0)
    _loc(conn, mkt_grd, "Market Ground", "Room", mkt_a, {"room_role": "market", "style": {"kind": "plaza"}})
    _loc(conn, smithy_a, "Smithy", "Structure", sid_a, {"charter_category": "Craft", "charter_subcategory": "Smithy"}, 5.0, 5.0)
    _loc(conn, smithy_rm, "Smithy Floor", "Room", smithy_a, {"room_role": "workshop"})
    _loc(conn, sid_b, "Westport", "Settlement", co_b, {"kind": "town"}, 25.0, 25.0)
    _loc(conn, inn_b, "Traveler's Inn", "Structure", sid_b, {"charter_category": "Hospitality", "charter_subcategory": "Inn"}, 25.0, 25.0)
    return sid_a, sid_b, house_a, house_bed, mkt_a, mkt_grd, smithy_a, smithy_rm, inn_b

def test_workplace_and_boot_heal(conn, co_a, co_b, nodes, day):
    sid_a, sid_b, house_a, _bed, mkt_a, mkt_grd, smithy_a, _srm, inn_b = nodes
    dob = _dt.date(day.year - 32, 4, 10)
    check("WORKS_AT table migrated by ensure_migrations", wp.has_table(conn))
    _char(conn, "ch_m2_wp1", "Wulf Probe", dob, "Male", ["Resident", "Watchman"], house_a)
    wp.set_workplace(conn, "ch_m2_wp1", smithy_a, role="Watchman")
    check("workplace helpers round-trip (set/of/workers/or_loc/bulk/occupied/clear)",
          wp.workplace_of(conn, "ch_m2_wp1") == smithy_a
          and [w["id"] for w in wp.workers_at(conn, smithy_a)] == ["ch_m2_wp1"]
          and any(w["id"] == "ch_m2_wp1" for w in wp.workers_or_located(conn, smithy_a))
          and wp.bulk_workplaces(conn, ["ch_m2_wp1"]).get("ch_m2_wp1") == smithy_a
          and wp.is_workplace_occupied(conn, smithy_a))
    wp.clear_workplace(conn, "ch_m2_wp1")
    check("clear_workplace removes WORKS_AT edge cleanly",
          wp.workplace_of(conn, "ch_m2_wp1") is None and not wp.is_workplace_occupied(conn, smithy_a))

    _char(conn, "ch_m2_mw", "Eadric Warden", dob, "Male", ["Resident", "Market Warden"], mkt_a, home_id=mkt_a, bed_id=mkt_grd)
    _char(conn, "ch_m2_mb", "Oswin Bare", dob, "Male", ["Resident", "Merchant"], sid_a, home_id=sid_a)
    _char(conn, "ch_m2_ms", "Godwin Abroad", dob, "Male", ["Resident", "Merchant", "Visiting"], inn_b, home_id=inn_b, gold=12400)
    est = econ.load_state(conn) or {}
    est.setdefault("merchants", {})[sid_a] = ["ch_m2_mb", "ch_m2_ms"]
    est.setdefault("merchant_stays", {})["ch_m2_ms"] = {"home_sid": sid_a, "dst_sid": sid_b, "inn_sid": inn_b}
    econ.save_state(conn, est)
    wd._rt_workplace_homes(conn)
    _loc_of = lambda cid: (_one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"c": cid}) or [""])[0]
    _hid_of = lambda cid: (_one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')", {"c": cid}) or [""])[0]
    mw_bed = (_one(conn, "MATCH (c:Character {id: 'ch_m2_mw'})-[:SLEEPS_AT]->(l:LocationNode) RETURN l.id") or [""])[0]
    check("boot heal moves stranded Market Warden off Market/Market Ground into real house + WORKS_AT",
          _loc_of("ch_m2_mw") == house_a and _hid_of("ch_m2_mw") == house_a and mw_bed != mkt_grd and wp.workplace_of(conn, "ch_m2_mw") == mkt_a,
          f"loc={_loc_of('ch_m2_mw')} hid={_hid_of('ch_m2_mw')} bed={mw_bed} wp={wp.workplace_of(conn, 'ch_m2_mw')}")
    check("boot heal houses bare-Settlement & foreign-Inn Merchants and sets WORKS_AT -> Market",
          _loc_of("ch_m2_mb") == house_a and wp.workplace_of(conn, "ch_m2_mb") == mkt_a
          and _loc_of("ch_m2_ms") == inn_b and _hid_of("ch_m2_ms") == house_a and wp.workplace_of(conn, "ch_m2_ms") == mkt_a,
          f"mb={_loc_of('ch_m2_mb')} ms={_loc_of('ch_m2_ms')}/{_hid_of('ch_m2_ms')} wp={wp.workplace_of(conn, 'ch_m2_ms')}")
    tr_map = {cid: cty for cid, _g, cty in mp._traders(conn)}
    est_mp = econ.load_state(conn) or {}
    fa0 = int((est_mp.get("counties", {}).get(co_a) or {}).get("folk_d") or 0)
    fb0 = int((est_mp.get("counties", {}).get(co_b) or {}).get("folk_d") or 0)
    burned, dues = mp.month_step(conn, {}, day.toordinal(), "m2_probe_mo", econ_st=est_mp)
    fa1 = int((est_mp.get("counties", {}).get(co_a) or {}).get("folk_d") or 0)
    fb1 = int((est_mp.get("counties", {}).get(co_b) or {}).get("folk_d") or 0)
    check("merchant_purse resolves staying abroad Merchant to home county and pays dues there",
          tr_map.get("ch_m2_ms") == co_a and (burned + dues) > 0 and fa1 > fa0 and fb1 == fb0,
          f"cty={tr_map.get('ch_m2_ms')} want={co_a} folk_a={fa0}->{fa1} folk_b={fb0}->{fb1}")
    wd._rt_workplace_homes(conn)
    check("workplace-homes boot heal is idempotent", _hid_of("ch_m2_ms") == house_a and wp.workplace_of(conn, "ch_m2_mw") == mkt_a)
    live_locs = {}
    me.configure(conn, lambda: live_locs)
    conn.execute("MATCH (g:GameState) SET g.current_time = 660")
    me.seed_plaza_staff(mkt_a)
    day_snap = dict(live_locs)
    live_locs.clear()
    conn.execute("MATCH (g:GameState) SET g.current_time = 60")
    me.seed_plaza_staff(mkt_a)
    check("seed_plaza_staff seats daytime Market Warden but never yanks Visiting/at-home Merchants or midnight wardens",
          day_snap.get("ch_m2_mw") == mkt_grd and "ch_m2_ms" not in day_snap and "ch_m2_mb" not in day_snap
          and "ch_m2_mw" not in live_locs and "ch_m2_ms" not in live_locs,
          f"day={day_snap} night={live_locs}")

def test_commuters_and_banish(conn, co_a, nodes, pid, day):
    sid_a, _sid_b, house_a, house_bed, _mkt_a, _mkt_grd, smithy_a, smithy_rm, _inn_b = nodes
    d_ord, bs, ap = day.toordinal(), "ch_m2_smith", "ch_m2_app"
    _char(conn, bs, "Aldwin Smith", _dt.date(day.year - 38, 3, 2), "Male", ["Resident", "Blacksmith"], house_a, home_id=house_a, bed_id=house_bed, ph_flag=False)
    _char(conn, ap, "Leofric App", _dt.date(day.year - 20, 6, 4), "Male", ["Resident", "Blacksmith's Apprentice"], house_a, home_id=house_a, bed_id=house_bed, ph_flag=False)
    wp.set_workplace(conn, bs, smithy_a, role="Blacksmith")
    wp.set_workplace(conn, ap, smithy_a, role="Blacksmith's Apprentice")
    m, keys = te._master_of(conn, smithy_a, "Smithy"), door_locks._town_keys(conn, smithy_a)
    mkt_before = sorted(w["id"] for w in wp.workers_or_located(conn, nodes[4]))
    god._backfill_unpopulated(conn, sid_a)
    kt1 = god.ensure_keepers_and_titles(conn, sid_a)
    kt2 = god.ensure_keepers_and_titles(conn, sid_a)
    bf_dup = god.backfill_structure_occupants(conn, smithy_a)
    s_workers = sorted(w["id"] for w in wp.workers_or_located(conn, smithy_a))
    mkt_after = sorted(w["id"] for w in wp.workers_or_located(conn, nodes[4]))
    check("commuter staff in trade_engine._master_of, door_locks._town_keys, _backfill_unpopulated, ensure_keepers_and_titles",
          bool(m) and m["cid"] == bs and bs in keys and ap in keys and s_workers == [ap, bs]
          and kt1["staffed"] == 0 and kt2["staffed"] == 0 and not bf_dup and mkt_after == mkt_before,
          f"m={m} keys={bs in keys}/{ap in keys} workers={s_workers} kt={kt1}/{kt2} bf={bf_dup} mkt={mkt_before}->{mkt_after}")

    est = {"counties": {co_a: {"industries": [{"id": "ind_m2_sm", "kind": "smith", "level": 1, "settlement_id": sid_a, "site_id": smithy_a, "structure_id": "", "master_cid": "", "vacant_since": 0}]}}, "succession": {}}
    bound, ind = econ_step.bind_masters(conn, est), est["counties"][co_a]["industries"][0]
    st_map = econ_step.read_master_status(conn, est)
    econ_step.roll_call_day(conn, est, d_ord, status=st_map)
    ok_bind = bound == 1 and ind["master_cid"] == bs and ind["structure_id"] == smithy_a and st_map[bs]["workplace_id"] == smithy_a and ind["vacant_since"] == 0
    ca.banish(conn, bs, d_ord)
    cleared = wp.workplace_of(conn, bs) is None
    st_map2 = econ_step.read_master_status(conn, est)
    econ_step.roll_call_day(conn, est, d_ord + 1, status=st_map2)
    econ_step._fill_due_successions(conn, est, d_ord + 100)
    check("econ_step binds commuter (NOT banished_now), banish clears WORKS_AT, succession promotes commuter apprentice",
          ok_bind and cleared and ind["master_cid"] == ap and wp.workplace_of(conn, ap) == smithy_a,
          f"bind={ok_bind} cleared={cleared} ind={ind} ap_wp={wp.workplace_of(conn, ap)}")

    conn.execute("MATCH (g:GameState) SET g.current_time = 660")
    s_day, locs_w, locs_h = sm.resolve_schedule(conn, ap) or {}, {}, {}
    presence_seed.seed_structure_presence(conn, smithy_a, locs_w, player_id=pid)
    presence_seed.seed_structure_presence(conn, house_a, locs_h, player_id=pid)
    conn.execute("MATCH (g:GameState) SET g.current_time = 1350")
    s_night, roots, th = sm.resolve_schedule(conn, ap) or {}, ct.roots_for_enrichment(conn, ap), ct.build_thread(conn, ap, d_ord * 1440 + 660)
    check("commuter schedule (workplace by day, house by night), presence_seed, and current_thread (home+workplace)",
          (s_day.get("node") or {}).get("id") == smithy_a and (s_night.get("node") or {}).get("id") in (house_a, house_bed)
          and locs_w.get(ap) == smithy_rm and ap not in locs_h
          and roots.get("home_name") == "Small House" and roots.get("workplace_name") == "Smithy"
          and 0 < len(th.get("text") or "") <= ct.MAX_CHARS,
          f"day={s_day} night={s_night} lw={locs_w.get(ap)} lh={locs_h.get(ap)} roots={roots}")

def test_castle_and_hamlet(conn, day):
    co_h, fort_h, vil_h, town_h = "loc_m2_co_h", "loc_m2_fort_h", "loc_m2_vil_h", "loc_m2_town_h"
    ham_h, cot_h, cot_t = estate.hamlet_place_id(fort_h), "loc_m2_cot_h", "loc_m2_cot_t"
    _loc(conn, co_h, "M2 Shire", "County", None, {}, 50.0, 50.0)
    _loc(conn, fort_h, "M2 Keep", "Fortification", co_h, {"tier": 2, "setting": {"manor_village": {"village_id": vil_h, "rim_gap_m": 40.0}}}, 50.0, 50.0)
    _loc(conn, vil_h, "M2 Manor Village", "Village", co_h, {"manor_of": {"fort_id": fort_h, "rim_gap_m": 40.0}}, 50.4, 50.0)
    _loc(conn, town_h, "M2 Market Town", "Settlement", co_h, {"kind": "town"}, 51.0, 50.0)
    _loc(conn, ham_h, "The hamlet of M2 Keep", "Hamlet", co_h, {"kind": "hamlet", "fort_id": fort_h}, 50.1, 50.1)
    _loc(conn, cot_h, "Cottage", "Structure", ham_h, {"charter_category": "Residential", "charter_subcategory": "Cottage", "fort_id": fort_h}, 50.1, 50.1)
    _loc(conn, cot_t, "Small House", "Structure", town_h, {"charter_category": "Residential", "charter_subcategory": "Small House"}, 51.0, 50.0)

    cook, sp_c, ch_c = "ch_m2_cook", "ch_m2_cook_sp", "ch_m2_cook_ch"
    _char(conn, cook, "Aelfric Cook", _dt.date(day.year - 36, 2, 1), "Male", ["Resident", "Household", "Cook"], fort_h)
    _char(conn, sp_c, "Edith Wife", _dt.date(day.year - 33, 5, 1), "Female", ["Resident", "Household"], fort_h)
    _char(conn, ch_c, "Leo Child", _dt.date(day.year - 8, 7, 1), "Male", ["Resident", "Household"], fort_h)
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO]->(b)", {"a": cook, "b": sp_c})
    conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (p)-[:IS_PARENT_OF]->(c)", {"p": sp_c, "c": ch_c})
    conn.execute("MATCH (c:Character {id: $c}), (p:Character {id: $p}) CREATE (c)-[:IS_CHILD_OF]->(p)", {"c": ch_c, "p": sp_c})
    man = hg.household_manifest(conn, fort_h)
    dorm_owners = {cid for req in man["requirements"] if req.get("kind") == "servant_dorm" for cid in (req.get("owners") or ())}
    check("castle household_manifest routes servant spouse & transitive child into servant_dorm beds",
          {cook, sp_c, ch_c} <= dorm_owners, f"dorm_owners={dorm_owners}")

    hf, tf = "ch_m2_ham_fh", "ch_m2_town_fh"
    _char(conn, hf, "Hilda Hamlet", _dt.date(day.year - 24, 3, 5), "Female", ["Resident", "Farmhand"], cot_h)
    _char(conn, tf, "Tova Townsfolk", _dt.date(day.year - 24, 3, 6), "Female", ["Resident"], cot_t)
    conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (p)-[:IS_PARENT_OF]->(c)", {"p": cook, "c": hf})
    conn.execute("MATCH (c:Character {id: $c}), (p:Character {id: $p}) CREATE (c)-[:IS_CHILD_OF]->(p)", {"c": hf, "p": cook})
    c_ids = [c["cid"] for c in hg._local_candidates(conn, fort_h, day)]
    kin_h = outings._kin_houses(conn, fort_h, [cook])
    mkt_day = next((day + _dt.timedelta(days=i) for i in range(7) if town_fair.day_kind(conn, town_h, day + _dt.timedelta(days=i))["market"]), day)
    vis, pool_ids = town_fair.visitors(conn, town_h, mkt_day), {b for b, _free in home_doctor._family_home_pool(conn, co_h)}
    mv_c, mv_d = estate.manor_village(conn, fort_h), estate.manor_village({"blob": json.dumps({"setting": {"manor_village": {"village_id": vil_h}}})})
    mo_c, mo_d = estate.manor_of(conn, vil_h), estate.manor_of({"blob": json.dumps({"manor_of": {"fort_id": fort_h}})})
    check("Hamlet first-class across household_generator, outings, town_fair, venue_life, post_engine, home_doctor, estate",
          hf in c_ids and tf in c_ids and c_ids.index(hf) < c_ids.index(tf)
          and (kin_h.get(cook) or {}).get("town") == ham_h and hf in vis
          and "Hamlet" in venue_life.SETTLEMENT_TYPES and "Hamlet" in pe._PLACE_TYPE_SET and pe.place_of_char(conn, hf) == ham_h
          and cot_h in pool_ids and estate.hamlet_of_fort(conn, fort_h) == ham_h
          and (mv_c or {}).get("village_id") == vil_h and (mv_d or {}).get("village_id") == vil_h
          and (mo_c or {}).get("fort_id") == fort_h and (mo_d or {}).get("fort_id") == fort_h,
          f"cands={c_ids} kin={kin_h} vis={vis} place={pe.place_of_char(conn, hf)} pool={pool_ids} mv={mv_c} mo={mo_c}")

def main():
    work = tempfile.mkdtemp(prefix="homes_work_estates_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        db, conn = ph.open_world(ph.fresh_world(work, ph.resolve_src_db(), "homes_work_estates"))
        ph.assert_single_identity()
        day = pf.step_to_ordinary_day(conn, "homes_work_estates") or _dt.date(1066, 10, 14)
        pid = (_one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1") or [""])[0]
        counties = [r[0] for r in ph.rows(conn, "MATCH (c:LocationNode {type: 'County'}) RETURN c.id ORDER BY c.id LIMIT 2")]
        check("world-agnostic counties & player found", bool(pid) and len(counties) == 2, f"pid={pid} counties={counties}")
        if pid and len(counties) == 2:
            nodes = _setup_towns(conn, counties[0], counties[1])
            test_workplace_and_boot_heal(conn, counties[0], counties[1], nodes, day)
            test_commuters_and_banish(conn, counties[0], nodes, pid, day)
            test_castle_and_hamlet(conn, day)
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(0 if not FAILED else 1)

if __name__ == "__main__":
    main()
