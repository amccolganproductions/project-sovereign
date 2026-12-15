"""Milestone 3 probe: kin web, cross-place matchmaking, Layer-A keep errands/rites, Layer-B trips & current_thread.
World-agnostic, NO_LLM, runs on a pristine world copy (Kuzu Law #10 safe)."""
import datetime as _dt, json, os, shutil, sys, tempfile, time
_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path: sys.path.insert(0, _BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
import tick_engine as te
from db import (current_thread as ct, econ, estate, keep_errands as ke, kin, kin_web as kw, matchmaking as mm,
                merchant_stay as ms, merchant_travel as mt, outings, placeholder_generator as pg, probe_fixtures as pf,
                probe_harness as ph, schedule_model as sm, seekers, soul_spend as ss, town_rites as tr, travel_events as tev, visits, workplace as wp)

PASSED, FAILED = [], []
def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(f"{'PASS' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail and not cond else ""))
def _one(conn, q, p=None): r = ph.rows(conn, q, p or {}); return r[0] if r else None
def _loc_of(conn, cid): return (_one(conn, "MATCH (c:Character {id:$c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": cid}) or [""])[0]
def _loc(conn, lid, name, ltype, parent=None, blob=None, x=0.0, y=0.0):
    pf.create_full(conn, "LocationNode", {"id": lid, "name": name, "type": ltype, "x": float(x), "y": float(y), "blob": json.dumps(blob or {})})
    if parent: conn.execute("MATCH (p:LocationNode {id:$p}),(c:LocationNode {id:$c}) CREATE (p)-[:CONTAINS]->(c)", {"p": parent, "c": lid})
def _char(conn, cid, name, dob, gender, roles, loc_id, *, faith="rel_catholic", ph_flag=True, noble=False):
    pg.insert_placeholder_char(conn, cid, name, dob, gender, roles=list(roles))
    conn.execute("MATCH (c:Character {id:$c}) SET c.is_placeholder=$p, c.home_id=$h, c.is_noble=$n", {"c": cid, "p": bool(ph_flag), "h": str(loc_id), "n": bool(noble)})
    conn.execute("MATCH (c:Character {id:$c}),(l:LocationNode {id:$l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc_id})
    if faith: conn.execute("MATCH (c:Character {id:$c}),(r:ReligionNode {id:$r}) CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": cid, "r": faith})
def _pc(conn, p, c):
    conn.execute("MATCH (p:Character {id:$p}),(c:Character {id:$c}) CREATE (p)-[:IS_PARENT_OF]->(c)", {"p": p, "c": c})
    conn.execute("MATCH (c:Character {id:$c}),(p:Character {id:$p}) CREATE (c)-[:IS_CHILD_OF]->(p)", {"c": c, "p": p})
def _dead(conn, cid, name, day):
    pg.insert_placeholder_char(conn, cid, name, _dt.date(day.year - 55, 2, 2), "Male", roles=["Resident"])
    pg.mark_dead_or_defer(conn, cid, day - _dt.timedelta(days=400), "a winter fever")
def _pick_h(pre, pred, tag): return next((f"{pre}{i}" for i in range(1, 500) if pred(kw._h01(f"{tag}|{pre}{i}"))), f"{pre}0")
def _loc_snap(conn): return {r[0]: r[1] for r in ph.rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) RETURN c.id, l.id")}

def _find_road_pair(conn):
    near, eng, (_, _, adj) = sorted(visits._player_near_counties(conn)), mt._engine_for(conn), mm._neighbor_places(conn)
    g, by_co = getattr(eng, "G", None), {}
    for co, sid in ph.rows(conn, "MATCH (c:LocationNode {type:'County'})-[:CONTAINS]->(s:LocationNode) WHERE s.type IN ['Settlement','Village'] RETURN c.id, s.id ORDER BY c.id, s.id"):
        if g is not None and sid in g: by_co.setdefault(str(co), []).append(str(sid))
    lord_cos = sorted(ms.lord_counties(conn)) or near[:1]
    for wb in (True, False):
        for c1 in lord_cos:
            c2s = [c for c in sorted(adj.get(c1, ())) if c in near] if wb else near
            hit = next(((c1, s1, c2, s2) for s1 in by_co.get(c1, ()) for c2 in c2s for s2 in by_co.get(c2, ())
                        if s2 != s1 and (not wb or c2 != c1) and mt._carriage_itinerary(eng, s1, s2, min_minutes=0) is not None), None)
            if hit: return hit
    all_s = [(co, s) for co, ss_ in sorted(by_co.items()) for s in ss_]
    return next(((c1, s1, c2, s2) for i, (c1, s1) in enumerate(all_s) for c2, s2 in all_s[i + 1:] if mt._carriage_itinerary(eng, s1, s2, min_minutes=0) is not None), None)

def test_placeholder_and_kin_web(conn, day, co_a, co_b):
    st_ev = ph.rows(conn, "MATCH (e:EventNode {id:'__kin_web_stamp__'}) RETURN e.id")
    t0 = time.perf_counter(); r_warm = kw.weave_world(conn, current_date=day); dt_ms = (time.perf_counter() - t0) * 1000.0
    r_idem = kw.weave_world(conn, current_date=day, force=True)
    check("2a. kin_web econ_state stamp (pure EventNode), warm skip < 20ms, force rerun = 0",
          not st_ev and int((econ.load(conn) or {}).get(kw.STAMP_KEY) or 0) >= kw.STAMP_VERSION and r_warm.get("skipped") is True and dt_ms < 20.0 and r_idem.get("linked") == 0,
          f"ev={st_ev} dt={dt_ms:.2f}ms warm={r_warm} idem={r_idem}")
    st_t, dob30 = "loc_m3_pg_t", _dt.date(day.year - 30, 5, 1)
    _loc(conn, st_t, "M3 GenTown", "Settlement", co_a, {"kind": "town"}, 60.0, 60.0)
    before = {r[0] for r in ph.rows(conn, "MATCH (c:Character) RETURN c.id")}
    for i in range(10):
        _loc(conn, f"loc_m3_pg_h_{i}", "Small House", "Structure", st_t, {"charter_category": "Residential", "charter_subcategory": "Small House"}, 60.0, 60.0)
        pg.generate_placeholder_household(conn, f"loc_m3_pg_h_{i}", current_date=day)
    liv_new = {r[0] for r in ph.rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead,false)=false RETURN c.id")} - before
    housed = {r[0] for r in ph.rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(:LocationNode) RETURN DISTINCT c.id")}
    check("1. placeholder_generator mints zero living homeless connection kin", bool(liv_new) and not (liv_new - housed), f"homeless={len(liv_new - housed)}")
    fort, ham, mv, tb = "loc_m3_kw_f", estate.hamlet_place_id("loc_m3_kw_f"), "loc_m3_kw_mv", "loc_m3_kw_tb"
    h_ham, h_cross = _pick_h("loc_m3_hh_", lambda u: u < 0.65, "kw|c"), _pick_h("loc_m3_hx_", lambda u: u < 0.085, "kw|d")
    for args in ((fort, "M3 KinKeep", "Fortification", co_a, {"tier": 2, "setting": {"manor_village": {"village_id": mv}}}, 61.0, 61.0),
                 (ham, "The hamlet of M3 KinKeep", "Hamlet", co_a, {"kind": "hamlet", "fort_id": fort}, 61.1, 61.1),
                 (mv, "M3 ManorVil", "Village", co_a, {"manor_of": {"fort_id": fort}}, 61.4, 61.1), (tb, "M3 FarTown", "Settlement", co_b, {"kind": "town"}, 72.0, 72.0)): _loc(conn, *args)
    for hid, par, nm, cat in ((h_ham, ham, "Cottage", "Residential"), ("loc_m3_hmv", mv, "Small House", "Residential"),
                              (h_cross, st_t, "Small House", "Residential"), ("loc_m3_htb", tb, "Small House", "Residential"), ("loc_m3_shop", st_t, "Bakery", "Craft")):
        _loc(conn, hid, nm, "Structure", par, {"charter_category": cat, "charter_subcategory": nm})
    sv, wk = _pick_h("ch_m3_sv_", lambda u: u < 0.50, "kw|a"), _pick_h("ch_m3_wk_", lambda u: u < 0.50, "kw|b")
    for cid, nm, rl, lid in ((sv, "Beda Serv", ["Resident", "Household", "Cook"], fort), (wk, "Cuthbert Baker", ["Resident", "Baker"], "loc_m3_shop"),
                             ("ch_m3_ha", "Hilda Ham", ["Resident"], h_ham), ("ch_m3_mva", "Alda Vil", ["Resident"], "loc_m3_hmv"),
                             ("ch_m3_xa", "Eadwin Cross", ["Resident"], h_cross), ("ch_m3_tba", "Oswin Far", ["Resident"], "loc_m3_htb"), ("ch_m3_mer", "Godric Merch", ["Resident", "Merchant"], "loc_m3_pg_h_0")):
        _char(conn, cid, nm, dob30, "Male", rl, lid)
    wp.set_workplace(conn, wk, "loc_m3_shop", role="Baker")
    prot = sorted({r[0] for r in ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")} | {r[0] for r in ph.rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) WHERE coalesce(c.is_dead,false)=false RETURN DISTINCT c.id")})
    kin_snap = lambda: {(a, b) for q in ("MATCH (a:Character)-[:IS_PARENT_OF]->(b:Character) WHERE a.id IN $p OR b.id IN $p RETURN a.id, b.id", "MATCH (a:Character)-[:MARRIED_TO]->(b:Character) WHERE a.id IN $p OR b.id IN $p RETURN a.id, b.id") for a, b in ph.rows(conn, q, {"p": prot})}
    k0, l0 = kin_snap(), _loc_snap(conn)
    est = econ.load(conn); est.pop(kw.STAMP_KEY, None); econ.save(conn, est)
    rw = kw.weave_world(conn, current_date=day); t1 = time.perf_counter(); rw2 = kw.weave_world(conn, current_date=day); dt2 = (time.perf_counter() - t1) * 1000.0
    check("2b. kin_web weaves all 4 passes, preserves rulers/Player kin & LOCATED_IN, zero EventNode stamp",
          all(rw[k] >= 1 for k in ("servants", "workers", "hamlets", "merchants", "cross")) and kin_snap() == k0 and _loc_snap(conn) == l0
          and rw2["skipped"] is True and dt2 < 20.0 and not ph.rows(conn, "MATCH (e:EventNode {id:'__kin_web_stamp__'}) RETURN e.id"), f"rw={rw} dt2={dt2:.2f}ms")
    _char(conn, "ch_m3_kip0", "Kip Base", dob30, "Male", ["Resident"], "loc_m3_htb")
    for cid, nm, fn in (("ch_m3_kip_sp", "Kip Wife", lambda: conn.execute("MATCH (a:Character {id:'ch_m3_kip0'}),(b:Character {id:'ch_m3_kip_sp'}) CREATE (a)-[:MARRIED_TO]->(b)")),
                        ("ch_m3_kip_pa", "Kip Dad", lambda: _pc(conn, "ch_m3_kip_pa", "ch_m3_kip0")), ("ch_m3_kip_ch", "Kip Son", lambda: _pc(conn, "ch_m3_kip0", "ch_m3_kip_ch")), ("ch_m3_kip_sb", "Kip Bro", lambda: _pc(conn, "ch_m3_kip_pa", "ch_m3_kip_sb"))):
        _char(conn, cid, nm, dob30, "Male", ["Resident"], "loc_m3_htb"); fn()
    kip = kw.kin_in_place(conn, "ch_m3_kip0", tb)
    check("2c. kin_in_place returns deterministic ordered kin dicts", [x["rel"] for x in kip[:4]] == ["spouse", "parent", "child", "sibling"] and all(x["house_id"] == "loc_m3_htb" for x in kip[:4]), f"kip={kip}")

def test_matchmaking(conn, day, s_a, s_b):
    d_ord, ha, hb, b_id, bro_id, dp = day.toordinal(), "loc_m3_mm_ha", "loc_m3_mm_hb", "00_m3_br_1", "ch_m3_br_bro", "ch_m3_br_par"
    for lid, par in ((ha, s_a), (hb, s_b)): _loc(conn, lid, "Small House", "Structure", par, {"charter_category": "Residential", "charter_subcategory": "Small House"})
    _loc(conn, "loc_m3_mm_sh", "Bakery", "Structure", s_b, {"charter_category": "Craft", "charter_subcategory": "Bakery"})
    _char(conn, b_id, "Aelgifu Bride", _dt.date(day.year - 45, 3, 2), "Female", ["Resident"], hb); _char(conn, bro_id, "Wulfstan Bro", _dt.date(day.year - 36, 4, 1), "Male", ["Resident"], hb)
    wp.set_workplace(conn, b_id, "loc_m3_mm_sh", role="Helper"); wp.set_workplace(conn, bro_id, "loc_m3_mm_sh", role="Baker")
    _char(conn, "ch_m3_mm_vis", "Vis Guest", _dt.date(day.year - 30, 1, 1), "Female", ["Resident", "Visiting"], hb)
    _char(conn, "ch_m3_mm_mer", "Seat Merch", _dt.date(day.year - 30, 1, 2), "Female", ["Resident", "Merchant"], hb)
    _char(conn, "ch_m3_mm_fg", "Free Groom", _dt.date(day.year - 31, 1, 2), "Male", ["Resident"], ha)
    _dead(conn, dp, "Old Wulf", day); _pc(conn, dp, b_id); _pc(conn, dp, bro_id)
    groups, (co_of, by_co, adj) = mm._census(conn, d_ord), mm._neighbor_places(conn); co_a = co_of.get(s_a)
    vis_in_c = any(p["cid"] == "ch_m3_mm_vis" for g in groups.values() for p in (g["m"] + g["w"]))
    nbrs = [s2 for _, s2 in sorted((0 if c2 == co_a else 1, s2) for c2 in ([co_a] + sorted(adj.get(co_a, ()))) for s2 in by_co.get(c2, ()) if s2 != s_a and (s2, "rel_catholic") in groups)]
    g_id = next((f"00_m3_gr_{i}" for i in range(1, 20000) if mm.h01(f"xmatch|00_m3_gr_{i}|{d_ord}") < mm.CROSS_PLACE_MATCH_P
                 and mm.h01(f"match|00_m3_gr_{i}|{b_id}|{d_ord}") < mm.rm.MATCH_ACCEPT_P
                 and (not nbrs or nbrs[int(mm.h01(f"xnbr|00_m3_gr_{i}|{d_ord}") * len(nbrs)) % len(nbrs)] == s_b)), "00_m3_gr_1")
    _char(conn, g_id, "Aethelstan Groom", _dt.date(day.year - 60, 3, 1), "Male", ["Resident"], ha)
    mm._pairing_pass(conn, d_ord, [], {})
    bet = [r[0] for r in ph.rows(conn, "MATCH (a:Character {id:$g})-[r:BETROTHED_TO]->(b:Character) RETURN b.id", {"g": g_id})]
    x_paired = b_id in bet
    for q in ("MATCH (a:Character {id:$g})-[r:BETROTHED_TO]->(b:Character {id:$b}) SET r.wed_day=$d", "MATCH (a:Character {id:$b})-[r:BETROTHED_TO]->(b:Character {id:$g}) SET r.wed_day=$d"):
        conn.execute(q, {"g": g_id, "b": b_id, "d": day})
    for a_, b_ in (("ch_m3_mm_fg", "ch_m3_mm_mer"), ("ch_m3_mm_mer", "ch_m3_mm_fg")):
        conn.execute("MATCH (a:Character {id:$a}),(b:Character {id:$b}) CREATE (a)-[:BETROTHED_TO {wed_day:$d, matrilineal:false}]->(b)", {"a": a_, "b": b_, "d": day})
    mt._save_journeys(conn, []); mm._wedding_scan(conn, d_ord, [], {})
    mm._relocate(conn, g_id, "ch_m3_mm_vis")
    b_hid = (_one(conn, "MATCH (c:Character {id:$b}) RETURN coalesce(c.home_id,'')", {"b": b_id}) or [""])[0]
    kv_wed = [j for j in mt._journeys(conn) if j.get("kind") == mt.KIN_VISIT_KIND and j.get("char_id") == bro_id]
    check("3. cross-place matchmaking (B1): pairs, preserves birth kin, dispatches wedding visit, guards Visiting/seat-bound, clears WORKS_AT",
          x_paired and _loc_of(conn, b_id) == ha and b_hid == ha and bro_id in kin.siblings_of(conn, b_id) and bool(kv_wed)
          and not vis_in_c and _loc_of(conn, g_id) == ha and wp.workplace_of(conn, b_id) is None
          and _loc_of(conn, "ch_m3_mm_mer") == hb and _loc_of(conn, "ch_m3_mm_fg") == hb,
          f"xpair={x_paired} vis={vis_in_c} wp={wp.workplace_of(conn, b_id)} mer={_loc_of(conn, 'ch_m3_mm_mer')} fg={_loc_of(conn, 'ch_m3_mm_fg')} kv={len(kv_wed)}")

def test_keep_errands_and_rites(conn, day, pid):
    sun = day + _dt.timedelta(days=(6 - day.weekday()) % 7)
    town = next(f"loc_m3_ke_t{i}" for i in range(1, 30) if any(sm._is_market_day(f"loc_m3_ke_t{i}", sun + _dt.timedelta(days=k)) for k in range(1, 7)))
    co, fort, mv, ham, dob = "loc_m3_ke_co", "loc_m3_ke_f", "loc_m3_ke_mv", estate.hamlet_place_id("loc_m3_ke_f"), _dt.date(day.year - 30, 4, 4)
    for args in ((co, "M3 ErrandShire", "County", None, {}, 80.0, 80.0), (fort, "M3 ErrandKeep", "Fortification", co, {"tier": 2, "setting": {"manor_village": {"village_id": mv}}}, 80.0, 80.0),
                 ("loc_m3_keep_s", "Keep", "Structure", fort, {"kind": "Keep"}, 80.0, 80.0), (ham, "The hamlet of M3 ErrandKeep", "Hamlet", co, {"kind": "hamlet", "fort_id": fort}, 80.1, 80.1),
                 (mv, "M3 ManorV", "Village", co, {"manor_of": {"fort_id": fort}}, 80.3, 80.0), (town, "M3 ErrandTown", "Settlement", co, {"kind": "town"}, 80.5, 80.0)): _loc(conn, *args)
    for rid, rr in (("loc_m3_rm_g", "gate_passage"), ("loc_m3_rm_y", "courtyard"), ("loc_m3_rm_k", "kitchen")): _loc(conn, rid, rr, "Room", "loc_m3_keep_s", {"room_role": rr, "plan_key": rr})
    for sid, par, nm, cat, sub in (("loc_m3_hc", ham, "Cottage", "Residential", "Cottage"), ("loc_m3_vc", mv, "Small House", "Residential", "Small House"), ("loc_m3_tc", town, "Small House", "Residential", "Small House"),
                                   ("loc_m3_mk", town, "Market", "Civic", "Market"), ("loc_m3_bk", town, "Bakery", "Craft", "Bakery"), ("loc_m3_bs", town, "Blacksmith", "Craft", "Blacksmith"),
                                   ("loc_m3_bt", town, "Butcher", "Craft", "Butcher"), ("loc_m3_ch", town, "St Jude Church", "Religious", "Church")):
        _loc(conn, sid, nm, "Structure", par, {"charter_category": cat, "charter_subcategory": sub})
    _loc(conn, "loc_m3_mkg", "Market Ground", "Room", "loc_m3_mk", {"room_role": "market"}); _loc(conn, "loc_m3_chrm", "Nave", "Room", "loc_m3_ch", {"room_role": "nave"})
    _char(conn, "ch_m3_lord", "Lord Errand", dob, "Male", ["Resident", "Noble"], "loc_m3_keep_s", noble=True)
    servs = [("ch_m3_s1", "Cook"), ("ch_m3_s2", "Pantler"), ("ch_m3_s3", "Groom"), ("ch_m3_s4", "Chambermaid"), ("ch_m3_s5", "Under-Cook"), ("ch_m3_s6", "Laundress")]
    for sc, rl in servs: _char(conn, sc, f"Serv {rl}", dob, "Male", ["Resident", "Household", rl], "loc_m3_keep_s")
    for i in range(10): _char(conn, f"ch_m3_kv_{i}", f"Kin {i}", dob, "Female", ["Resident"], "loc_m3_vc"); _pc(conn, f"ch_m3_kv_{i}", servs[i % len(servs)][0])
    for cid, nm, rl, lid, wps in (("ch_m3_eld", "Ealdred Elder", "Hamlet Elder", "loc_m3_hc", ""), ("ch_m3_ree", "Wulf Reeve", "Reeve", "loc_m3_vc", ""),
                                  ("ch_m3_bkm", "Master Baker", "Baker", "loc_m3_bk", "loc_m3_bk"), ("ch_m3_bka", "Baker App", "Baker's Apprentice", "loc_m3_bk", "loc_m3_bk"),
                                  ("ch_m3_bsm", "Solo Smith", "Blacksmith", "loc_m3_bs", "loc_m3_bs"), ("ch_m3_btm", "Master Butcher", "Butcher", "loc_m3_bt", "loc_m3_bt"), ("ch_m3_bta", "Butcher Hand", "Butcher's Hand", "loc_m3_bt", "loc_m3_bt")):
        _char(conn, cid, nm, dob, "Male", ["Resident", rl], lid)
        if wps: wp.set_workplace(conn, cid, wps, role=rl)
    pf.create_full(conn, "EventNode", {"id": "ev_m3_comm", "type": "commission", "state": "ready", "subject_id": "ch_m3_lord",
                                       "detail": json.dumps({"settlement": town, "shop_sid": "loc_m3_bk", "shop_title": "Bakery", "kind": "garment", "due_day": day.toordinal()})})
    outings.reset_memo(); ke.reset_memo(); snap = _loc_snap(conn)
    mkt_d = next(d for k in range(1, 7) if sm._is_market_day(town, d := sun + _dt.timedelta(days=k)))
    tue = next(d for k in range(1, 7) if (d := sun + _dt.timedelta(days=k)).weekday() in (1, 4))
    kv_am = [v for v in ke.visitors_at(conn, fort, sun, 10.5) if v["kind"] == "kin_visit"]
    kv_pm = [v for v in ke.visitors_at(conn, fort, sun, 15.5) if v["kind"] == "kin_visit"]
    prov = [v for v in ke.visitors_at(conn, town, mkt_d, 10.0) if v["kind"] == "provisioning"]
    sup = [v for v in ke.visitors_at(conn, fort, tue, 10.0) if v["kind"] in ("supply_delivery", "manor_tithe")]
    sup_cids, locs = {v["cid"] for v in sup}, {}
    ke.seed_visitors(conn, fort, sun, 10.5, locations=locs); ke.castle_tick(conn, fort, tue, 10.0, locations=locs); ke.town_tick(conn, town, mkt_d, 10.0, locations=locs)
    check("4. Layer-A keep_errands: kin visit cap 4/half, market provisioning, weekly supply/tithe cap 3 & >=2-staff guard, LOCATED_IN immutable",
          1 <= len(kv_am) <= ke.KIN_CAP_PER_HALF and 1 <= len(kv_pm) <= ke.KIN_CAP_PER_HALF and bool(prov) and prov[0]["cid"] in ke.away_cids(conn, fort, mkt_d, 10.0)
          and 1 <= len(sup) <= ke.SUPPLY_CAP and "ch_m3_bka" in sup_cids and "ch_m3_bkm" not in sup_cids and "ch_m3_bsm" not in sup_cids
          and any(v["kind"] == "manor_tithe" for v in sup) and snap == _loc_snap(conn), f"am={len(kv_am)} pm={len(kv_pm)} prov={prov} sup={sup}")
    class _OtherConn:
        def execute(self, *a, **k):
            class _Empty:
                def has_next(self): return False
            return _Empty()
    _had_day, _had_cid = bool(ke._DAY), bool(ke._CID_IDX)
    _miss_other = ke.schedule_for(_OtherConn(), kv_am[0]["cid"], sun, 10.5, place_id="loc_m3_other")
    _cleared_after_switch = (not ke._DAY) and (not ke._CID_IDX) and _miss_other is None
    _restored_hit = ke.schedule_for(conn, kv_am[0]["cid"], sun, 10.5) is not None
    check("4b. keep_errands cross-connection switch clears _DAY/_CID_IDX/_BLOCK_MEMO before reading",
          _had_day and _had_cid and _cleared_after_switch and _restored_hit,
          f"had={(_had_day, _had_cid)} cleared={_cleared_after_switch} hit={_restored_hit}")
    _char(conn, "ch_m3_tr_g", "Rite Groom", dob, "Male", ["Resident"], "loc_m3_tc"); _char(conn, "ch_m3_tr_b", "Rite Bride", dob, "Female", ["Resident"], "loc_m3_tc"); _pc(conn, "ch_m3_eld", "ch_m3_tr_g")
    tr.reset_memo(); _hosts, cast, _wr = tr._build_cast(conn, pid, town, "wedding", ["ch_m3_tr_g", "ch_m3_tr_b"], tue.toordinal()); st_r = tr.load(conn)
    st_r["rites"]["rite:wedding:m3_probe"] = {"id": "rite:wedding:m3_probe", "kind": "wedding", "town": town, "town_name": "M3 ErrandTown", "church": "loc_m3_ch", "church_name": "St Jude Church",
                                              "faith": "rel_catholic", "day": tue.toordinal(), "hour": 11, "principals": ["ch_m3_tr_g", "ch_m3_tr_b"], "hosts": _hosts, "cast": cast, "writer": _wr, "state": "planned"}
    tr.save(conn, st_r); aw_tr = tr.away_cids(conn, ham, tue, 11.25)
    conn.execute("MATCH (c:Character {id:'ch_m3_eld'}) SET c.gaoled_until_day=$g", {"g": tue.toordinal() + 5})
    aw_gaol, sc_gaol = tr.away_cids(conn, ham, tue, 11.25), tr.schedule_for(conn, "ch_m3_eld", tue, 11 * 60 + 15)
    conn.execute("MATCH (c:Character {id:'ch_m3_eld'}) SET c.gaoled_until_day=0")
    check("5. cross-home town_rites (B3): includes Hamlet kin in cast/away_cids, excludes gaoled/confined from away_cids/schedule_for",
          "ch_m3_eld" in cast and "ch_m3_eld" in aw_tr and _loc_of(conn, "ch_m3_eld") == "loc_m3_hc"
          and "ch_m3_eld" not in aw_gaol and sc_gaol is None, f"cast={cast} aw={aw_tr} gaol={aw_gaol}/{sc_gaol}")
    return {"kv": (kv_am[0]["cid"], sun, 10.5), "prov": (prov[0]["cid"], mkt_d, 10.0), "sup": ("ch_m3_bka", tue, 10.0), "tithe": (next(v["cid"] for v in sup if v["kind"] == "manor_tithe"), tue, 10.0)}

def test_layer_b_and_threads(conn, day, co_a, s_a, co_b, s_b, ke_samples, pid):
    d_ord, dob, ha, hb, inn_b, ch_b = day.toordinal(), _dt.date(day.year - 28, 6, 1), "loc_m3_lb_ha", "loc_m3_lb_hb", "loc_m3_lb_inn", "loc_m3_lb_ch"
    for lid, par, nm, cat, sub in ((ha, s_a, "Small House", "Residential", "Small House"), (hb, s_b, "Small House", "Residential", "Small House"), (inn_b, s_b, "Wayfarer Inn", "Hospitality", "Inn"), (ch_b, s_b, "Shrine Church", "Religious", "Church")):
        _loc(conn, lid, nm, "Structure", par, {"charter_category": cat, "charter_subcategory": sub})
    for cid, nm, rl in (("ch_m3_sf", "Seeker Horse", ["Resident", "Household", "Groom"]), ("ch_m3_sf_co", "Council Off", ["Resident", "Household"]),
                        ("ch_m3_sf_hk", "Sworn Knight", ["Resident", "Household Knight"]), ("ch_m3_sf_ca", "Castellan Off", ["Resident", "Knight"]),
                        ("ch_m3_sf_ma", "Wed Groom", ["Resident", "Household", "Groom"]), ("ch_m3_sf_sp", "Wed Wife", ["Resident"])):
        _char(conn, cid, nm, dob, "Male", rl, ha, ph_flag=False)
    conn.execute("MATCH (c:Character {id:'ch_m3_sf_co'}) SET c.council_of=$p", {"p": pid})
    conn.execute("MATCH (c:Character {id:'ch_m3_sf_hk'}) SET c.serves_cid=$p", {"p": pid})
    conn.execute("MATCH (a:Character {id:'ch_m3_sf_ma'}),(b:Character {id:'ch_m3_sf_sp'}) CREATE (a)-[:MARRIED_TO]->(b)")
    fin_st, est = {"castellans": {"f_m3_test": {"cid": "ch_m3_sf_ca"}}}, econ.load(conn)
    ss.apply_outlets(conn, {"done": True, "outlets": [{"kind": "seek_fortune", "cid": c, "lord": "", "day": d_ord}
                                                      for c in ("ch_m3_sf", "ch_m3_sf_co", "ch_m3_sf_hk", "ch_m3_sf_ca", "ch_m3_sf_ma")]}, day, est, fin_st)
    sk_s = fin_st.get(seekers.STORE_KEY) or {}; sf_rec = sk_s.get("ch_m3_sf") or {}
    check("6a. soul_spend horse (B2): seek_fortune leaves cleanly while council/knights/castellans/married stay",
          sf_rec.get("why") == "seek_fortune" and "seek_fortune" in seekers.EX_WHYS
          and not any(c in sk_s for c in ("ch_m3_sf_co", "ch_m3_sf_hk", "ch_m3_sf_ca", "ch_m3_sf_ma")), f"sk={list(sk_s)}")
    mt._save_journeys(conn, []); est = econ.load(conn); est["travel_stays"] = {}; est["merchant_stays"] = {}; econ.save(conn, est)
    cap_p = mt.MAX_PILGRIMS
    for i in range(cap_p + 1): _char(conn, f"ch_m3_plg_{i}", f"Pilgrim {i}", dob, "Male", ["Resident"], ha)
    p_out = {"done": True, "outlets": [{"kind": "pilgrimage_trip", "cid": "ch_m3_plg_0", "site_loc": ch_b, "site_county": co_b, "site_name": "Shrine Church", "origin_county": co_a, "home_loc": ha, "day": d_ord}]}
    te.SPAN_OPEN = True; ss.apply_outlets(conn, p_out, day, est, fin_st)
    span_blocked = not any(j.get("kind") == mt.PILGRIM_KIND for j in mt._journeys(conn))
    te.SPAN_OPEN = False; ss.apply_outlets(conn, p_out, day, est, fin_st)
    plgs = mt._journeys(conn) + [p for i in range(1, cap_p + 1) if (p := mt.dispatch_pilgrimage(conn, f"ch_m3_plg_{i}", ch_b, co_b, "Shrine Church", ha, co_a, d_ord))]
    th_road = ct.build_thread(conn, "ch_m3_plg_0", d_ord * 1440 + 600, g_date=day)
    j_b4 = dict(plgs[0], party={"leader": "ch_m3_plg_0", "companions": [], "guards": [], "wounded": []}, resolved=[], delay_min=0)
    b4_lots = tev._party_carried_lots(conn, j_b4)
    b4_res = tev.resolve(conn, j_b4, {"key": "m3_b4_band", "etype": "bandits", "leg": 1, "county": co_b, "win": True}, "pay")
    b4_ok = b4_lots == [] and j_b4.get("delay_min") == 60 and not j_b4["party"]["wounded"] and "slips aside" in (b4_res.get("narration") or "")
    mt.on_arrival(conn, plgs[0], day_ord=d_ord)
    sp_shrine, sp_sleep = visits.staying_place_for(conn, "ch_m3_plg_0", 10.0), visits.staying_place_for(conn, "ch_m3_plg_0", 23.0)
    th_plg = ct.build_thread(conn, "ch_m3_plg_0", d_ord * 1440 + 600, g_date=day)
    est = econ.load(conn); ret_p = ms.leave_travel_stay(conn, est, "ch_m3_plg_0", ms.travel_stay_of(est, "ch_m3_plg_0"), d_ord + 1); econ.save(conn, est)
    if ret_p: mt.on_arrival(conn, ret_p, day_ord=d_ord + 2)
    check(f"6b. pilgrimage_run/return (B4): Span guard, cap {cap_p}, non-lethal bandit delay, staying_place_for, exact home_loc restore",
          span_blocked and b4_ok and len(plgs) == cap_p and mt.dispatch_pilgrimage(conn, f"ch_m3_plg_{cap_p}", ch_b, co_b, "Shrine Church", ha, co_a, d_ord) is None
          and sp_shrine == (ch_b, "At the shrine") and sp_sleep == (inn_b, "Asleep") and bool(ret_p) and ret_p["kind"] == mt.PILGRIM_RETURN_KIND and _loc_of(conn, "ch_m3_plg_0") == ha,
          f"span={span_blocked} b4={b4_ok} n={len(plgs)} sp={sp_shrine}/{sp_sleep} loc={_loc_of(conn, 'ch_m3_plg_0')}")
    _char(conn, "ch_m3_mer_v", "Merch Stay", dob, "Male", ["Resident", "Merchant"], ha); _char(conn, "ch_m3_mer_k", "Merch Kin", dob, "Female", ["Resident"], hb)
    _dead(conn, "ch_m3_mer_p", "Merch Par", day); _pc(conn, "ch_m3_mer_p", "ch_m3_mer_v"); _pc(conn, "ch_m3_mer_p", "ch_m3_mer_k"); est = econ.load(conn)
    ok_m = ms.begin(conn, {"char_id": "ch_m3_mer_v", "trip_id": "m3_mer_stay", "from": s_a, "to": s_b, "kind": mt.KIND, "cargo": {"good": "wool", "origin_county": co_a, "dest_county": co_b, "dest_settlement": s_b}}, est, d_ord, {}, minute=600); econ.save(conn, est)
    ev_in, ev_out = ms.evening_kin_house(conn, "ch_m3_mer_v", 19.0), ms.evening_kin_house(conn, "ch_m3_mer_v", 14.0)
    with sm.clock_at(day, 19 * 60): sc_m = sm.resolve_schedule(conn, "ch_m3_mer_v") or {}
    th_mer = ct.build_thread(conn, "ch_m3_mer_v", d_ord * 1440 + 19 * 60, g_date=day)
    check("6c. merchant_stay.evening_kin_house (18:00-21:30) and schedule_model Visiting kin", ok_m and ev_in == hb and ev_out is None and (sc_m.get("node") or {}).get("id") == hb and sc_m.get("activity") == "Visiting kin", f"ok={ok_m} ev={ev_in}/{ev_out} sc={sc_m}")
    mt._save_journeys(conn, []); est = econ.load(conn); est["travel_stays"] = {}; econ.save(conn, est)
    _char(conn, "ch_m3_nob_s", "Noble Subj", dob, "Male", ["Resident", "Noble"], ha, noble=True)
    nob_refused, kvs = visits.maybe_dispatch_kin_visit(conn, "wedding", "ch_m3_nob_s", s_a, d_ord) is None, []
    for i in range(5):
        s_c, k_c, p_c = f"ch_m3_kv_s{i}", f"ch_m3_kv_k{i}", f"ch_m3_kv_p{i}"
        _char(conn, s_c, f"Subj {i}", dob, "Male", ["Resident"], ha); _char(conn, k_c, f"KinV {i}", dob, "Female", ["Resident"], hb); _dead(conn, p_c, f"DeadP {i}", day); _pc(conn, p_c, s_c); _pc(conn, p_c, k_c)
        kvs.append(visits.maybe_dispatch_kin_visit(conn, "birth", s_c, ha, d_ord))
    mt.on_arrival(conn, kvs[0], day_ord=d_ord); sp_kv = visits.staying_place_for(conn, "ch_m3_kv_k0", 18.0); th_kv = ct.build_thread(conn, "ch_m3_kv_k0", d_ord * 1440 + 18 * 60, g_date=day)
    conn.execute("MATCH (c:Character {id:'ch_m3_kv_k0'}) SET c.gaoled_until_day=$g", {"g": d_ord + 5})
    est = econ.load(conn); ms.daily(conn, fin_st, d_ord + 2, est)
    i4_ok = ms.travel_stay_of(est, "ch_m3_kv_k0") is not None and visits.staying_place_for(conn, "ch_m3_kv_k0", 18.0, econ_st=est) is None
    conn.execute("MATCH (c:Character {id:'ch_m3_kv_k0'}) SET c.gaoled_until_day=0")
    ret_k = ms.leave_travel_stay(conn, est, "ch_m3_kv_k0", ms.travel_stay_of(est, "ch_m3_kv_k0"), d_ord + 2); econ.save(conn, est)
    if ret_k: mt.on_arrival(conn, ret_k, day_ord=d_ord + 3)
    check("6d. visits.maybe_dispatch_kin_visit (I4): noble guard, cap 4, dead-parent sibling, gaoled stay dormant, exact home_loc restore",
          nob_refused and i4_ok and sum(1 for k in kvs if k) == visits.MAX_COMMONER_KIN_TRIPS and kvs[4] is None and sp_kv == (ha, "Visiting kin") and bool(ret_k) and ret_k["kind"] == mt.KIN_VISIT_RETURN_KIND and _loc_of(conn, "ch_m3_kv_k0") == hb,
          f"nob={nob_refused} i4={i4_ok} n={sum(1 for k in kvs if k)} sp={sp_kv} loc={_loc_of(conn, 'ch_m3_kv_k0')}")
    ke_ths = [ct.build_thread(conn, c, d_.toordinal() * 1440 + int(h_ * 60), g_date=d_) for c, d_, h_ in ke_samples.values()]
    all_ths = [(ke_ths[0], "keep_errand"), (ke_ths[1], "keep_errand"), (ke_ths[2], "keep_errand"), (ke_ths[3], "keep_errand"), (th_plg, "pilgrimage"), (th_kv, "kin_visit"), (th_mer, "merchant"), (th_road, "journey")]
    check("7. current_thread renders all M3 threads <= 320 chars with zero quoted dialogue",
          all(t.get("kind") == exp and 0 < len(t.get("text") or "") <= ct.MAX_CHARS and '"' not in (t.get("text") or "") for t, exp in all_ths) and "evening with" in (th_mer.get("text") or "").lower(),
          f"kinds={[(t.get('kind'), len(t.get('text') or '')) for t, _ in all_ths]}")

def main():
    work, db, conn = tempfile.mkdtemp(prefix="kin_trips_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None), None, None
    try:
        db, conn = ph.open_world(ph.fresh_world(work, ph.resolve_src_db(), "kin_trips_probe")); ph.assert_single_identity()
        day = (_one(conn, "MATCH (g:GameState) RETURN g.current_date") or [_dt.date(1066, 10, 14)])[0]
        day = day.date() if hasattr(day, "date") else day
        pid = (_one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1") or [""])[0]
        pair = _find_road_pair(conn)
        check("0. world-agnostic player & road-connected settlement pair found", bool(pid) and pair is not None, f"pid={pid} pair={pair}")
        if pid and pair:
            co_a, s_a, co_b, s_b = pair
            test_placeholder_and_kin_web(conn, day, co_a, co_b); test_matchmaking(conn, day, s_a, s_b)
            test_layer_b_and_threads(conn, day, co_a, s_a, co_b, s_b, test_keep_errands_and_rites(conn, day, pid), pid)
    finally:
        te.SPAN_OPEN = False
        if db is not None: ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(0 if not FAILED else 1)
if __name__ == "__main__": main()
