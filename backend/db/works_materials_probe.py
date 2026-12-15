"""Commodities W2, A4 probe — works that need materials, real mills/mines,
granary, cog, and honest steward stores purchases (db/works_materials_probe.py).

A   WORK_MATERIALS & WORKS catalogue: all 17 material-requiring works, granary
    (1200d, 4w) and cog (2400d, 8w, port required).
B   Material stall & purchase: starting ind:mill sets materials, got, and
    extra_want; week_step stalls when stone_load is missing (recording lacks),
    buys timber_load and then stone_load from the county store (store falls,
    purse pays price_d x units), and finishes once all materials are in,
    clearing extra_want and raising the mill industry level.
C   Pre-wave compatibility: an active work record without a "materials" key
    advances and finishes without stalling even when the store is empty.
D   Legacy mill and mine_works: completion raises the real industry level
    (mill / mine) while keeping their render adders.
E   Granary & cog: completing granary sets county["granary"] == 1 and
    can_start refuses a second ("already_built"); cog is refused without a port
    ("no_port") and completes when a port exists.
F   Honest _week_focus_stores: buys grain from the best-fed held county whose
    band is Enough or better (county store falls by the exact units the barn
    gains, purse pays price_d x units); when no held county is Enough or
    better, buys nothing and pushes the tiding.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe works_materials_probe
"""
import datetime
import json
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402


def _ph_one(conn, q, p=None):
    r = ph.rows(conn, q, p)
    return r[0] if r else None


PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="works_materials_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "works_materials_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


def run(conn):
    from db import econ
    from db import econ_catalog as ec
    from db import finance_engine as fe
    from db import finance_matters as fmat
    from db import finance_policy as fp
    from db import finance_works as fw

    fe.ensure_schema(conn)
    # Economy round 2 (S3/S5): a steward's skill now shortens works and trims their materials. This probe
    # tests the works' plain mechanics, so the copied world's steward snapshots are cleared (no steward =
    # skill 0 = no bonus); steward_focus_probe covers the levers themselves.
    _st0 = fe._load_state(conn)
    _st0["steward"] = {}
    _st0["steward_top"] = {}
    fe._save_state(conn, _st0)
    econ_st = econ.load(conn)
    drow = _ph_one(conn, "MATCH (g:GameState) RETURN g.current_date")
    cur_d = drow[0] if drow and drow[0] else datetime.date(1066, 1, 1)
    if hasattr(cur_d, "date"):
        cur_d = cur_d.date()
    day_ord = cur_d.toordinal()
    econ.ensure_seeded(conn, econ_st, today_ord=day_ord, d=cur_d)
    econ.save(conn, econ_st)

    prow = _ph_one(
        conn,
        "MATCH (p:Character)-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'})"
        "-[:CAPITAL_LOCATION]->(c:LocationNode {type: 'County'}) "
        "WHERE 'Player' IN p.roles "
        "RETURN p.id, t.id, c.id ORDER BY t.id LIMIT 1",
    )
    if not prow:
        prow = _ph_one(
            conn,
            "MATCH (p:Character)-[:HOLDS_TITLE]->(t:TitleNode)"
            "-[:CAPITAL_LOCATION]->(c:LocationNode {type: 'County'}) "
            "RETURN p.id, t.id, c.id ORDER BY t.id LIMIT 1",
        )
    pid, tid, cap_cid = prow[0], prow[1], prow[2]
    fort_id = fe._seat_fort(conn, tid) or cap_cid

    def tgold(t_id):
        r = _ph_one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)",
                    {"t": t_id})
        return int(r[0]) if r else 0

    def set_tgold(t_id, g):
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g",
                     {"t": t_id, "g": int(g)})

    def reset_works(cid):
        b = fw._county_blob(conn, cid)
        b["works"] = {"active": None, "built": {}, "corvee_month": None, "corvee_months": []}
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                     {"id": cid, "b": json.dumps(b)})

    # Ensure no other held title tops up unexpectedly during isolated title gold checks
    for r in ph.rows(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                           "RETURN t.id ORDER BY t.id", {"p": pid}):
        if r[0] != tid:
            set_tgold(r[0], 0)

    # ---- A: WORK_MATERIALS & WORKS catalogue --------------------------------
    # Scarcity v2.2d (F02): no iron in the first-tier extraction works, so none of timber,
    # stone, charcoal, ore or iron is a deadlock to build first.
    expected_mats = {
        "mill": {"stone_load": 20, "timber_load": 30},
        "ind:mill": {"stone_load": 20, "timber_load": 30},
        "ind:bakery": {"stone_load": 15, "timber_load": 10},
        "ind:brewery": {"timber_load": 20},
        "ind:smith": {"stone_load": 15, "timber_load": 15},
        "ind:kiln": {"timber_load": 10, "stone_load": 10},
        "mine_works": {"timber_load": 40, "stone_load": 20},
        "ind:mine": {"timber_load": 40, "stone_load": 20},
        "ind:quarry": {"timber_load": 15},
        "ind:weaver": {"timber_load": 15},
        "ind:fishery": {"timber_load": 25},
        "ind:saltern": {"stone_load": 10, "timber_load": 10},
        "ind:salter": {"timber_load": 15},
        "ind:woodcutter": {},
        "ind:shepherds": {"timber_load": 10},
        "granary": {"stone_load": 40, "timber_load": 30},
        "harbour": {"timber_load": 60, "stone_load": 40},     # scarcity v2.4 / F08
        "cog": {"timber_load": 120, "iron_bar": 15, "cloth_bolt": 20},
        "town_walls": {"stone_load": 40, "timber_load": 30},   # P10 (town_walls_work_probe T1)
        # fe671354 (PLAN_CT2 X2: the toll house as a buildable work): 2,600d, stone 15, timber 10
        "toll_house": {"stone_load": 15, "timber_load": 10},
        "walls": {"stone_load": 50, "timber_load": 25},
        "barracks": {"stone_load": 20, "timber_load": 30},
        "armoury": {"stone_load": 15, "timber_load": 15},
        "stables": {"timber_load": 25},
        "muster_yard": {"timber_load": 20},
    }
    check("A WORK_MATERIALS matches the spec for all 25 material works",
          fw.WORK_MATERIALS == expected_mats, str(fw.WORK_MATERIALS))
    check("A granary, harbour and cog exist in WORKS with expected cost and weeks "
          "(scarcity v2.4 / F07)",
          "granary" in fw.WORKS
          and (fw.WORKS["granary"]["cost_d"], fw.WORKS["granary"]["weeks"]) == (3000, 6)
          and "harbour" in fw.WORKS
          and (fw.WORKS["harbour"]["cost_d"], fw.WORKS["harbour"]["weeks"]) == (7000, 14)
          and "cog" in fw.WORKS
          and (fw.WORKS["cog"]["cost_d"], fw.WORKS["cog"]["weeks"]) == (6500, 12))

    # ---- B: ind work stalls without stone and finishes once stone arrives ---
    reset_works(cap_cid)
    c_rec = econ.county(econ_st, cap_cid)
    c_rec["industries"] = [i for i in (c_rec.get("industries") or [])
                           if i.get("kind") != "mill"]
    c_rec["stock"]["grain_sack"] = 300.0
    c_rec["stock"]["flour_sack"] = 0.0
    c_rec["stock"]["timber_load"] = 50.0
    c_rec["stock"]["stone_load"] = 0.0
    econ.reprice_county(econ_st, cap_cid)
    econ.save(conn, econ_st)

    set_tgold(tid, 20000)
    st_res = fw.start_work(conn, pid, tid, cap_cid, "ind:mill")
    econ_st = econ.load(conn)
    act = fw.works_of(fw._county_blob(conn, cap_cid))["active"] or {}
    check("B start_work on ind:mill records materials and got={}",
          bool(st_res.get("ok"))
          and act.get("materials") == {"stone_load": 20, "timber_load": 30}
          and act.get("got") == {}
          and tgold(tid) == 20000 - 1400,          # 2800d over 2 months: 1400d now
          f"act={act}, gold={tgold(tid)}")

    ew = (econ.county(econ_st, cap_cid).get("extra_want") or {}).get("work:ind:mill")
    check("B start_work sets extra_want for work:ind:mill",
          ew == {"stone_load": 20, "timber_load": 30}, f"ew={ew}")

    state = fe._load_state(conn)
    title_w = {"id": tid, "tier": "Count", "gold": tgold(tid), "holder_cid": pid,
               "county_ids": [cap_cid]}
    wk_day = day_ord + 7
    timber_price = econ.price_d(econ_st, cap_cid, "timber_load")
    gold_before_w1 = tgold(tid)
    w1_out = fw.week_step(conn, state, title_w,
                          {"day_ord": wk_day, "year": 1066, "month": 2,
                           "county_ids": [cap_cid], "county_blobs": {},
                           "econ": econ_st})
    act_w1 = fw.works_of(fw._county_blob(conn, cap_cid))["active"] or {}
    timber_left = float(econ.county(econ_st, cap_cid)["stock"].get("timber_load", 0.0))
    ew_w1 = (econ.county(econ_st, cap_cid).get("extra_want") or {}).get("work:ind:mill")
    check("B week 1 buys timber_load, sets mat_wait=1 and lacks=['stone_load'], leaves stalled=0",
          act_w1.get("weeks_done") == 0
          and act_w1.get("stalled") == 0
          and act_w1.get("mat_wait") == 1
          and act_w1.get("lacks") == ["stone_load"]
          and act_w1.get("got", {}).get("timber_load") == 30
          and ew_w1 == {"stone_load": 20}
          and abs(timber_left - 20.0) < 1e-6
          and tgold(tid) == gold_before_w1 - 30 * timber_price
          and "works_stalled" not in (w1_out.get("flags") or {}),
          f"act_w1={act_w1}, ew_w1={ew_w1}, timber_left={timber_left}, gold={tgold(tid)}")

    matters_w1 = fmat.all_acute_matters(
        conn, state, title_w, {cap_cid: fw._county_blob(conn, cap_cid)},
        wk_day, include_claims=False,
    )
    stalled_matters = [m for m in matters_w1 if str(m[0]).startswith("stalled_work:")]
    check("B material wait raises no stalled_work coin matter",
          not stalled_matters, f"stalled_matters={stalled_matters}")

    v_stalled = fw.view(conn, state, title_w)["counties"][0]["active"]
    check("B view carries lacks=['stone_load'] and mat_wait=1 while waiting",
          isinstance(v_stalled, dict)
          and v_stalled.get("lacks") == ["stone_load"]
          and v_stalled.get("mat_wait") == 1
          and v_stalled.get("stalled") == 0,
          f"v_stalled={v_stalled}")

    # Supply stone_load into the county store and advance through completion
    econ.give(econ_st, cap_cid, "stone_load", 25.0)
    stone_price = econ.price_d(econ_st, cap_cid, "stone_load")
    gold_before_w2 = tgold(tid)
    wk_day += 7
    fw.week_step(conn, state, title_w,
                 {"day_ord": wk_day, "year": 1066, "month": 2,
                  "county_ids": [cap_cid], "county_blobs": {},
                  "econ": econ_st})
    act_w2 = fw.works_of(fw._county_blob(conn, cap_cid))["active"] or {}
    stone_left = float(econ.county(econ_st, cap_cid)["stock"].get("stone_load", 0.0))
    check("B week 2 buys 20 stone_load from store, pays purse, and advances weeks_done",
          act_w2.get("weeks_done") == 1
          and act_w2.get("stalled") == 0
          and not act_w2.get("lacks")
          and not act_w2.get("mat_wait")
          and act_w2.get("got") == {"stone_load": 20, "timber_load": 30}
          and abs(stone_left - 5.0) < 1e-6
          and tgold(tid) == gold_before_w2 - 20 * stone_price,
          f"act_w2={act_w2}, stone_left={stone_left}, gold={tgold(tid)}")

    for _ in range(6):
        wk_day += 7
        out_fin = fw.week_step(conn, state, title_w,
                               {"day_ord": wk_day, "year": 1066, "month": 2,
                                "county_ids": [cap_cid], "county_blobs": {},
                                "econ": econ_st})
        if (out_fin.get("flags") or {}).get("works_built"):
            break
    w_after = fw.works_of(fw._county_blob(conn, cap_cid))
    mill_lvls = sum(int(i.get("level") or 0)
                    for i in (econ.county(econ_st, cap_cid).get("industries") or [])
                    if i.get("kind") == "mill")
    ew_after = (econ.county(econ_st, cap_cid).get("extra_want") or {}).get("work:ind:mill")
    check("B ind:mill finishes after stone is supplied, clears extra_want, and raises mill level",
          w_after["active"] is None
          and "ind:mill" in w_after["built"]
          and ew_after is None
          and mill_lvls == 1,
          f"w_after={w_after}, ew_after={ew_after}, mill_lvls={mill_lvls}")

    # Test abandon_work clearing extra_want (both in-memory econ_st and None)
    set_tgold(tid, 20000)
    fw.start_work(conn, pid, tid, cap_cid, "granary", econ_st=econ_st)
    ew_ab_before = (econ.county(econ_st, cap_cid).get("extra_want") or {}).get("work:granary")
    fw.abandon_work(conn, pid, tid, cap_cid, econ_st=econ_st)
    ew_ab_after = (econ.county(econ_st, cap_cid).get("extra_want") or {}).get("work:granary")
    check("B abandon_work clears extra_want for the abandoned work",
          ew_ab_before == {"stone_load": 40, "timber_load": 30}
          and ew_ab_after is None,
          f"before={ew_ab_before}, after={ew_ab_after}")

    # ---- C: Pre-wave work (no 'materials' key) finishes as before -----------
    b_pre = fw._county_blob(conn, cap_cid)
    b_pre["works"] = {
        "active": {"key": "ind:kiln", "paid_half": 450, "weeks_done": 0,
                   "stalled": 0, "started_day": wk_day},
        "built": {}, "corvee_month": None, "corvee_months": [],
    }
    conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                 {"id": cap_cid, "b": json.dumps(b_pre)})
    econ.county(econ_st, cap_cid)["stock"]["stone_load"] = 0.0
    set_tgold(tid, 10000)
    for _ in range(6):
        wk_day += 7
        fw.week_step(conn, state, title_w,
                     {"day_ord": wk_day, "year": 1066, "month": 2,
                      "county_ids": [cap_cid], "county_blobs": {},
                      "econ": econ_st})
        if fw.works_of(fw._county_blob(conn, cap_cid))["active"] is None:
            break
    check("C pre-wave work without 'materials' key finishes without stalling",
          "ind:kiln" in fw.works_of(fw._county_blob(conn, cap_cid))["built"])

    # ---- D: Legacy mill and mine_works raise real industry + keep adders ----
    b_mill = fw._county_blob(conn, cap_cid)
    b_mill["has_river"] = True
    b_mill["works"] = {"active": None, "built": {}, "corvee_month": None, "corvee_months": []}
    conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                 {"id": cap_cid, "b": json.dumps(b_mill)})
    if not fw._mines(conn, cap_cid):
        conn.execute(
            "CREATE (m:LocationNode {id: 'probe_iron_mine', name: 'Probe Iron Mine', "
            "type: 'Mine', polygon: '', footprint: '', blob: $b, "
            "visual_buildings: '', visual_roads: ''})",
            {"b": json.dumps({"richness": 0.2, "ore": "iron"})},
        )
        conn.execute(
            "MATCH (c:LocationNode {id: $c}), (m:LocationNode {id: 'probe_iron_mine'}) "
            "CREATE (c)-[:CONTAINS]->(m)",
            {"c": cap_cid},
        )
    c_rec = econ.county(econ_st, cap_cid)
    c_rec["industries"] = [i for i in (c_rec.get("industries") or [])
                           if i.get("kind") not in ("mill", "mine")]
    c_rec["stock"]["stone_load"] = 100.0
    c_rec["stock"]["timber_load"] = 200.0
    c_rec["stock"]["iron_bar"] = 50.0
    econ.reprice_county(econ_st, cap_cid)
    econ.save(conn, econ_st)

    set_tgold(tid, 20000)
    res_lm = fw.start_work(conn, pid, tid, cap_cid, "mill", econ_st=econ_st)
    for _ in range(10):
        wk_day += 7
        fw.week_step(conn, state, title_w,
                     {"day_ord": wk_day, "year": 1066, "month": 3,
                      "county_ids": [cap_cid], "county_blobs": {},
                      "econ": econ_st})
        if fw.works_of(fw._county_blob(conn, cap_cid))["active"] is None:
            break
    mill_lvls_legacy = sum(int(i.get("level") or 0)
                           for i in (econ.county(econ_st, cap_cid).get("industries") or [])
                           if i.get("kind") == "mill")
    ra_mill = fw.render_adders(fw._county_blob(conn, cap_cid), 2)
    check("D legacy mill raises mill industry level and keeps render adder",
          bool(res_lm.get("ok")) and mill_lvls_legacy == 1 and ra_mill["base_add"] > 0,
          f"mill_lvls={mill_lvls_legacy}, ra_mill={ra_mill}")

    res_mw = fw.start_work(conn, pid, tid, cap_cid, "mine_works", econ_st=econ_st)
    # a work's weeks stretch with the county's crafts share (manpower.multipliers crafts_weeks, up
    # to x2), so 12 nominal weeks can take 24: loop to completion with a generous bound
    for _ in range(30):
        wk_day += 7
        fw.week_step(conn, state, title_w,
                     {"day_ord": wk_day, "year": 1066, "month": 3,
                      "county_ids": [cap_cid], "county_blobs": {},
                      "econ": econ_st})
        if fw.works_of(fw._county_blob(conn, cap_cid))["active"] is None:
            break
    mine_lvls_legacy = sum(int(i.get("level") or 0)
                           for i in (econ.county(econ_st, cap_cid).get("industries") or [])
                           if i.get("kind") == "mine")
    ra_mine = fw.render_adders(fw._county_blob(conn, cap_cid), 2,
                               fw.mine_richness_of(conn, cap_cid))
    check("D legacy mine_works raises mine industry level and keeps render adder",
          bool(res_mw.get("ok")) and mine_lvls_legacy == 1
          and "produces_ore" in ra_mine["flags"],
          f"mine_lvls={mine_lvls_legacy}, ra_mine={ra_mine}")

    # ---- E: Granary and Cog -------------------------------------------------
    c_rec["granary"] = 0
    c_rec["stock"]["stone_load"] = 100.0
    c_rec["stock"]["timber_load"] = 100.0
    econ.reprice_county(econ_st, cap_cid)
    econ.save(conn, econ_st)
    set_tgold(tid, 20000)

    res_gr = fw.start_work(conn, pid, tid, cap_cid, "granary", econ_st=econ_st)
    for _ in range(20):
        wk_day += 7
        fw.week_step(conn, state, title_w,
                     {"day_ord": wk_day, "year": 1066, "month": 4,
                      "county_ids": [cap_cid], "county_blobs": {},
                      "econ": econ_st})
        if fw.works_of(fw._county_blob(conn, cap_cid))["active"] is None:
            break
    check("E completing granary sets county['granary'] == 1",
          bool(res_gr.get("ok"))
          and econ.county(econ_st, cap_cid).get("granary") == 1
          and "granary" in fw.works_of(fw._county_blob(conn, cap_cid))["built"])
    check("E granary is refused a second time ('already_built')",
          fw.can_start(conn, state, title_w, cap_cid, "granary") == (False, "already_built")
          and not fw.start_work(conn, pid, tid, cap_cid, "granary", econ_st=econ_st).get("ok"))

    # Cog requires a port in the county
    check("E cog refused when county has no port ('no_port')",
          fw.can_start(conn, state, title_w, "nonexistent_inland_county", "cog")
          == (False, "no_port"))

    # ---- F: _week_focus_stores buys from county store or pushes tiding ------
    held_cids = [
        r[0] for r in ph.rows(
            conn,
            "MATCH (c:Character {id: $h})-[:HOLDS_TITLE]->(:TitleNode)"
            "-[:CAPITAL_LOCATION]->(l:LocationNode {type: 'County'}) "
            "RETURN DISTINCT l.id ORDER BY l.id",
            {"h": pid},
        )
    ]
    if cap_cid not in held_cids:
        held_cids.append(cap_cid)
    for hc in held_cids:
        econ.county(econ_st, hc)["band"] = ec.BAND_LEAN
        econ.county(econ_st, hc)["stock"]["grain_sack"] = 0.0
        econ.reprice_county(econ_st, hc)

    econ.county(econ_st, cap_cid)["band"] = ec.BAND_ENOUGH
    econ.county(econ_st, cap_cid)["stock"]["grain_sack"] = 200.0
    econ.reprice_county(econ_st, cap_cid)
    econ_st["barns"][fort_id] = {}
    econ.save(conn, econ_st)

    state["policy"] = {tid: {**fp.policy_of(state, tid), "focus": "stores", "trade_good": ""}}
    state.pop("focus_stores_week", None)
    state["tidings"] = []
    set_tgold(tid, 20000)

    store_before = float(econ.county(econ_st, cap_cid)["stock"]["grain_sack"])
    price_before = econ.price_d(econ_st, cap_cid, "grain_sack")
    gold_before = tgold(tid)

    wk_day += 7
    title_stores = {"id": tid, "tier": "Count", "gold": gold_before,
                    "holder": pid, "holder_cid": pid, "capital_cid": cap_cid,
                    "_seat": fort_id, "household_size": 8, "is_player": True}
    ctx_stores = {"day_ord": wk_day, "county_ids": [cap_cid],
                  "county_blobs": {}, "econ": econ_st,
                  "fort_id": fort_id, "household_heads": 8, "is_player": True}
    out_st = fp.week_focus(conn, state, title_stores, ctx_stores)
    sb = (out_st.get("flags") or {}).get("focus_stores") or {}
    store_after = float(econ.county(econ_st, cap_cid)["stock"]["grain_sack"])
    barn_units = float(econ.barn(econ_st, fort_id).get("grain_sack", 0.0))
    bought_u = int(sb.get("units") or 0)
    # v2.19 P3 (cb8c0a2b): the grain is bought from the county's folk and the county's Count takes
    # market dues on it; a lord buying in his OWN county keeps them, so his net outlay is the price
    # less those dues (finance_policy._week_focus_stores).
    from db import merchant_travel as _mt
    _price_total = bought_u * price_before
    _own = _mt.county_titles(conn).get(cap_cid, "") == tid
    _dues = _mt.market_dues(_price_total, _mt.charter_mult(econ_st, cap_cid)) if _own else 0
    check("F stores focus takes grain out of the county store (store falls by what barn gains)",
          bool(sb.get("ok"))
          and bought_u > 0
          and abs((store_before - store_after) - barn_units) < 1e-6
          and abs(barn_units - bought_u) < 1e-6
          and tgold(tid) == gold_before - _price_total + _dues,
          f"sb={sb}, store_before={store_before}, store_after={store_after}, barn_units={barn_units}")

    # Now set all held counties to Lean so none can spare grain
    for hc in held_cids:
        econ.county(econ_st, hc)["band"] = ec.BAND_LEAN
    econ_st["barns"][fort_id] = {}
    state["tidings"] = []
    wk_day += 7
    ctx_stores_none = dict(ctx_stores, day_ord=wk_day)
    out_none = fp.week_focus(conn, state, title_stores, ctx_stores_none)
    check("F stores focus buys nothing and pushes tiding when no county can spare grain",
          "focus_stores" not in (out_none.get("flags") or {})
          and float(econ.barn(econ_st, fort_id).get("grain_sack", 0.0)) == 0.0
          and "The steward finds no grain to spare in your counties." in (state.get("tidings") or []),
          f"out_none={out_none}, tidings={state.get('tidings')}")

    # ---- G: FX2 review fixes (F03 scoped econ cache & view ctx; F04 _payers) -
    reset_works(cap_cid)
    stale_econ = json.loads(json.dumps(econ_st))
    econ.county(stale_econ, cap_cid)["granary"] = 1
    econ.county(econ_st, cap_cid)["granary"] = 0
    econ.save(conn, econ_st)
    set_tgold(tid, 20000)
    wk_day += 7
    fw.week_step(conn, state, title_w,
                 {"day_ord": wk_day, "year": 1066, "month": 4,
                  "county_ids": [cap_cid], "county_blobs": {},
                  "econ": stale_econ})
    fw.officer_goal(state, title_w,
                    {"county_ids": [cap_cid], "treasury_start": 20000,
                     "expenses_est": 0, "econ": stale_econ,
                     "day_ord": wk_day, "year": 1066, "month": 4},
                    conn)
    no_leak = ("_sov_last_ctx_econ" not in conn.__dict__
               and "_sov_econ_live" not in conn.__dict__)
    fresh_ok = fw.can_start(conn, state, title_w, cap_cid, "granary") == (True, None)
    orig_load = econ.load
    load_calls = [0]

    def _counted_load(c):
        load_calls[0] += 1
        return orig_load(c)

    econ.load = _counted_load
    try:
        v_ctx = fw.view(conn, state, title_w, {"econ": econ_st})
        calls_with_ctx = load_calls[0]
        load_calls[0] = 0
        v_plain = fw.view(conn, state, title_w)
        calls_plain = load_calls[0]
    finally:
        econ.load = orig_load
    check("G F03 week_step/officer_goal pop _sov_last_ctx_econ and view(ctx) loads econ at most once",
          no_leak
          and fresh_ok
          and calls_with_ctx == 0
          and calls_plain == 1
          and v_ctx["counties"][0]["startable"]["granary"]["ok"] is True
          and v_plain["counties"][0]["startable"]["granary"]["ok"] is True
          and "_sov_econ_live" not in conn.__dict__,
          f"no_leak={no_leak}, fresh_ok={fresh_ok}, calls=({calls_with_ctx}, {calls_plain})")

    _, _cur_top = fw._payers(conn, pid, tid, cap_cid)
    if _cur_top and _cur_top != tid:
        top_tid = _cur_top
        already_held = True
    else:
        d_row = _ph_one(
            conn,
            "MATCH (t:TitleNode) WHERE t.tier IN ['Duke', 'King', 'Emperor'] AND t.id <> $t "
            "RETURN t.id ORDER BY t.id LIMIT 1",
            {"t": tid},
        )
        top_tid = d_row[0]
        already_held = bool(_ph_one(
            conn,
            "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN t.id",
            {"p": pid, "t": top_tid},
        ))
    if not already_held:
        conn.execute(
            "MATCH (c:Character {id: $p}), (t:TitleNode {id: $t}) "
            "CREATE (c)-[:HOLDS_TITLE]->(t)",
            {"p": pid, "t": top_tid},
        )
    try:
        reset_works(cap_cid)
        g_rec = econ.county(econ_st, cap_cid)
        g_rec["industries"] = [i for i in (g_rec.get("industries") or []) if i.get("kind") != "kiln"]
        g_rec["stock"]["charcoal_load"] = 0.0
        g_rec["stock"]["stone_load"] = 10.0
        econ.reprice_county(econ_st, cap_cid)
        econ.save(conn, econ_st)
        # P5b/H3 (work_sites._row_fallback): on forged-sites worlds ind:kiln needs a visible kiln site
        # or a worked settlement kiln row; stage a level-1 settlement row when cap_cid has no kiln site.
        from db import work_sites as _ws_g
        if not _ws_g.resolve(conn, state, cap_cid, "ind:kiln", lord_cid=pid).get("ok"):
            s_row = _ph_one(
                conn,
                "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
                "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id ORDER BY s.id LIMIT 1",
                {"c": cap_cid},
            )
            if s_row:
                g_rec["industries"].append({
                    "id": f"ind|{cap_cid}|kiln|probe_g", "kind": "kiln", "level": 1,
                    "settlement_id": s_row[0], "worked": 0, "master_cid": "", "vacant_since": 0,
                })
                econ.reprice_county(econ_st, cap_cid)
                econ.save(conn, econ_st)
        # ind:kiln costs 1700d (two instalments of 850d), 5 weeks base, needs 10 timber_load + 10 stone_load
        # (scarcity v2.2d). The timber is delivered up front below, so the coin arithmetic
        # that follows stays about the stone.
        set_tgold(tid, 200)
        set_tgold(top_tid, 5000)
        st_k = fw.start_work(conn, pid, tid, cap_cid, "ind:kiln", econ_st=econ_st)
        started_topup_ok = (bool(st_k.get("ok"))
                            and tgold(tid) == 0
                            and tgold(top_tid) == 5000 - 650)
        w_pre = fw.works_of(fw._county_blob(conn, cap_cid))
        w_pre["active"]["got"] = {"timber_load": 10}
        fw._save_works(conn, cap_cid, w_pre)
        # Read stone_p after start_work sets extra_want and reprices stone_load
        stone_p = econ.price_d(econ_st, cap_cid, "stone_load")
        # Week 1: combined coin covers only 4 of the 10 stone_load -> takes only 4
        set_tgold(tid, 0)
        set_tgold(top_tid, 4 * stone_p)
        wk_day += 7
        fw.week_step(conn, state, title_w,
                     {"day_ord": wk_day, "year": 1066, "month": 5,
                      "county_ids": [cap_cid], "county_blobs": {},
                      "econ": econ_st})
        act_k1 = fw.works_of(fw._county_blob(conn, cap_cid))["active"] or {}
        short_mat_ok = (tgold(top_tid) == 0
                        and act_k1.get("got") == {"timber_load": 10, "stone_load": 4}
                        and abs(float(econ.county(econ_st, cap_cid)["stock"]["stone_load"]) - 6.0) < 1e-6
                        and act_k1.get("lacks") == ["stone_load"]
                        and act_k1.get("mat_wait") == 1
                        and act_k1.get("stalled") == 0)
        # Week 2: county title has 2*stone_p2, top_tid tops up the remaining 4*stone_p2
        stone_p2 = econ.price_d(econ_st, cap_cid, "stone_load")
        set_tgold(tid, 2 * stone_p2)
        set_tgold(top_tid, 1000)
        wk_day += 7
        fw.week_step(conn, state, title_w,
                     {"day_ord": wk_day, "year": 1066, "month": 5,
                      "county_ids": [cap_cid], "county_blobs": {},
                      "econ": econ_st})
        act_k2 = fw.works_of(fw._county_blob(conn, cap_cid))["active"] or {}
        topup_mat_ok = (tgold(tid) == 0
                        and tgold(top_tid) == 1000 - 4 * stone_p2
                        and act_k2.get("got") == {"timber_load": 10, "stone_load": 10}
                        and act_k2.get("weeks_done") == 1
                        and act_k2.get("stalled") == 0)
        # Remaining weeks to completion: owed 850d paid county-first (100d) + top_tid (750d)
        set_tgold(tid, 100)
        set_tgold(top_tid, 1000)
        for _ in range(10):
            wk_day += 7
            fw.week_step(conn, state, title_w,
                         {"day_ord": wk_day, "year": 1066, "month": 5,
                          "county_ids": [cap_cid], "county_blobs": {},
                          "econ": econ_st})
            if fw.works_of(fw._county_blob(conn, cap_cid))["active"] is None:
                break
        w_k3 = fw.works_of(fw._county_blob(conn, cap_cid))
        topup_done_ok = (w_k3["active"] is None
                         and "ind:kiln" in w_k3["built"]
                         and tgold(tid) == 0
                         and tgold(top_tid) == 1000 - 750)
        check("G F04 week_step pays materials and completion county-first with top-up and takes only what was paid for",
              started_topup_ok and short_mat_ok and topup_mat_ok and topup_done_ok,
              f"start={started_topup_ok}, short_mat={short_mat_ok}, topup_mat={topup_mat_ok}, done={topup_done_ok}")
    finally:
        set_tgold(top_tid, 0)
        if not already_held:
            conn.execute(
                "MATCH (c:Character {id: $p})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
                {"p": pid, "t": top_tid},
            )

    # ---- H: scarcity v2.2c/d - one track per kind, no iron in the first works, the piles ------
    check("H no iron in the first-tier extraction works (woodcutter, quarry, kiln, smith, mines)",
          all("iron_bar" not in fw.WORK_MATERIALS[k]
              for k in ("ind:woodcutter", "ind:quarry", "ind:kiln", "ind:smith",
                        "ind:mine", "mine_works")))
    st_h = econ.load(conn)
    econ.ensure_seeded(conn, st_h, today_ord=day_ord, d=cur_d)
    h_rec = econ.county(st_h, cap_cid)
    h_rec["works_n"] = 0
    h_rec["extra_want"] = {}
    h_rec["industries"] = [i for i in (h_rec.get("industries") or []) if i.get("kind") != "quarry"]
    h_rec["industries"].append({"id": f"ind|{cap_cid}|quarry|h", "kind": "quarry", "level": 1,
                                "settlement_id": "", "worked": 0, "master_cid": "",
                                "vacant_since": 0})
    h_rec["stock"]["stone_load"] = 0.0
    econ.reprice_county(st_h, cap_cid)
    check("H stone nobody asks for yet is still not 'wanted' (the old rule alone would refuse)",
          "stone_load" not in econ.wanted_goods(st_h, cap_cid))
    check("H a raw producer under its production ceiling may be upgraded wanted or not",
          fw._ind_saturated(st_h, cap_cid, "quarry") is True)
    h_rec["stock"]["stone_load"] = econ.prod_ceiling(st_h, cap_cid, "stone_load") + 10.0
    econ.reprice_county(st_h, cap_cid)
    check("H ... but not once its stone fills the ceiling",
          fw._ind_saturated(st_h, cap_cid, "quarry") is False)
    h_rec["stock"]["stone_load"] = 0.0
    h_rec["industries"][-1]["level"] = 3
    check("H a kind whose levels sum to 3 is maxed: 'already_built', never saturated",
          fw._ind_saturated(st_h, cap_cid, "quarry") is False
          and fw._kind_maxed(st_h, cap_cid, "quarry") is True
          and fw.WORKS["ind:quarry"]["needs"](conn, {"_econ": st_h}, cap_cid) == "already_built")
    n_before = sum(1 for i in h_rec["industries"] if i.get("kind") == "quarry")
    got_h = econ.add_industry_level(st_h, cap_cid, "quarry")
    n_after = sum(1 for i in h_rec["industries"] if i.get("kind") == "quarry")
    check("H add_industry_level on a level-3 kind adds no second row and leaves it at 3",
          n_after == n_before and int(got_h.get("level")) == 3,
          f"{n_before} -> {n_after}, level {got_h.get('level')}")
    st_boot = econ.load(conn)
    boot_ok = all(float(c.get("stock", {}).get("timber_load", 0)) >= ec.BOOTSTRAP_PILE["timber_load"]
                  and float(c.get("stock", {}).get("stone_load", 0)) >= ec.BOOTSTRAP_PILE["stone_load"]
                  for k_b, c in st_boot["counties"].items() if k_b != cap_cid)
    check("H every county store holds the bootstrap pile (25 timber, 15 stone) once, replay-safe",
          boot_ok and int(st_boot.get("bootstrap_seeded") or 0) == 1
          and econ._topup_bootstrap_piles(st_boot) is False)


if __name__ == "__main__":
    sys.exit(main())
