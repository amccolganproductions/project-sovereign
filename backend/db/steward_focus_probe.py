"""Commodities P5 probe — the steward's levers, the AI, the Span (db/steward_focus_probe.py).

A   Envelopes & helpers: focus in ('accounts', 'trade', 'stores') and trade_good
    in GOODS keys or '', hysteresis via set_policy / promote, focus_steward_stat,
    focus_coin_share, focus_dues_mult, and finance_api.PolicyBody.
B   Focus 'trade': rank_trade_runs shrinks margin-pick noise with stewardship
    (0 error at stw=20); week_step sponsors at most one train a week for
    trade_good through merchant_travel.sponsor within 5% of the treasury.
C   Focus 'stores': week_step buys food into the seat's barn from the lord's
    best-fed held county whose band is Enough or better up to 8 weeks of
    household need; buys nothing and pushes a tiding when none can spare it.
D   Works & officer_goal: ind:<kind> family in WORKS; completion calls
    econ.add_industry_level; officer_goal names a mill when grain piles up
    without one, and a poor steward sometimes picks the cheapest work instead.
E   ruler_ai: never chooses harsh tax in Dearth/Famine; ECON_WORKS includes
    ind:<kind> and ruler_ai.month picks ind:<kind> by need.
F   span_engine._while_away_ledger: reports the lord's sponsored trains still
    riding and held counties in Dearth or Famine.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe steward_focus_probe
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
    """First row of a query or None (probe_harness has rows(), no one())."""
    r = ph.rows(conn, q, p)
    return r[0] if r else None

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="steward_focus_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "steward_focus_probe"))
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


def _ensure_market_structure(conn, settlement_id, sid_tag):
    from db import merchant_travel as mt
    msid = mt.market_structure_of(conn, settlement_id)
    if msid:
        return msid
    msid = f"probe_mkt_{sid_tag}"
    conn.execute(
        "CREATE (n:LocationNode {id: $id, name: $nm, type: 'Structure', polygon: '', "
        "footprint: '', blob: $b, visual_buildings: '', visual_roads: ''})",
        {"id": msid, "nm": "Probe Market",
         "b": json.dumps({"charter_subcategory": "Market",
                          "parent_settlement_id": settlement_id})})
    conn.execute("MATCH (s:LocationNode {id: $s}), (m:LocationNode {id: $m}) "
                 "CREATE (s)-[:CONTAINS]->(m)", {"s": settlement_id, "m": msid})
    return msid


def run(conn):
    import finance_api
    from db import econ
    from db import econ_catalog as ec
    from db import finance_engine as fe
    from db import finance_model as fm
    from db import finance_policy as fp
    from db import finance_works as fw
    from db import merchant_travel as mt
    from db import ruler_ai as ra
    from db import span_engine as se

    fe.ensure_schema(conn)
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

    # ---- A: Envelopes & helpers ---------------------------------------------
    check("A default focus is 'accounts' and trade_good is ''",
          fp.POLICY_DEFAULTS.get("focus") == "accounts"
          and fp.POLICY_DEFAULTS.get("trade_good") == "")
    check("A _CHOICES has focus and all 16 GOODS keys for trade_good",
          fp._CHOICES.get("focus") == ("accounts", "trade", "stores")
          and set(ec.GOODS).issubset(set(fp._CHOICES.get("trade_good") or ()))
          and "" in (fp._CHOICES.get("trade_good") or ()))

    bad = fp.set_policy(conn, pid, tid, focus="invalid_focus")
    check("A invalid focus rejected by set_policy", not bad.get("ok"))
    bad_g = fp.set_policy(conn, pid, tid, trade_good="not_a_good")
    check("A invalid trade_good rejected by set_policy", not bad_g.get("ok"))

    res_pol = fp.set_policy(conn, pid, tid, focus="trade", trade_good="grain_sack")
    state = fe._load_state(conn)
    check("A set_policy stages focus and trade_good in policy_next (hysteresis)",
          res_pol.get("ok")
          and fp.policy_of(state, tid)["focus"] == "accounts"
          and (state.get("policy_next") or {}).get(tid, {}).get("focus") == "trade"
          and (state.get("policy_next") or {}).get(tid, {}).get("trade_good") == "grain_sack")
    moved = fp.promote(state, tid)
    fe._save_state(conn, state)
    check("A promote moves focus and trade_good into active policy",
          moved and fp.policy_of(state, tid)["focus"] == "trade"
          and fp.policy_of(state, tid)["trade_good"] == "grain_sack")
    check("A focus_steward_stat halves stewardship under trade focus",
          fp.focus_steward_stat(state, tid, 14) == 7
          and abs(fp.focus_dues_mult(state, tid) - 1.10) < 1e-9)

    state["policy"][tid]["focus"] = "stores"
    check("A focus_coin_share is 0.40 under stores focus and COIN_SHARE otherwise",
          abs(fp.focus_coin_share(state, tid) - 0.40) < 1e-9
          and fp.focus_steward_stat(state, tid, 14) == 14)

    # Economy round 2 (S0/R7): his skill no longer scales the render's take, so the trade focus's
    # half-skill cost now lands on the home-estate levers (works weeks and materials), not on the render.
    from db import finance_works as fw
    from db import graft as _graft
    _hb = fw.WORKS["harbour"]
    state["policy"][tid]["focus"] = "stores"
    eff_full = fp.focus_steward_stat(state, tid, 18)
    state["policy"][tid]["focus"] = "trade"
    eff_half = fp.focus_steward_stat(state, tid, 18)
    check("A S0 the render's take does not move with the steward's skill",
          fe._render_month("x", {"county": "x"}, 1066, 6, "customary", 0)[0]
          == fe._render_month("x", {"county": "x"}, 1066, 6, "customary", 18)[0])
    check("A R7 trade focus halves the steward's reach on works: more weeks, more materials than under stores",
          eff_half == 9 and eff_full == 18
          and fw.work_weeks_for(_hb, eff_half) > fw.work_weeks_for(_hb, eff_full)
          and sum(fw.work_materials_for("harbour", eff_half).values())
          > sum(fw.work_materials_for("harbour", eff_full).values())
          and fw.work_weeks_for(_hb, 0) == _hb["weeks"]
          and fw.work_materials_for("harbour", 0) == {g: int(u) for g, u in fw.WORK_MATERIALS["harbour"].items()})
    snap_ok = {"cid": "s", "stw": 18, "honest": True}
    check("A S4 graft relief: only above STEWARD_OK, none for a dishonest or absent steward",
          _graft.steward_relief(snap_ok, 18) == 18 - _graft.STEWARD_OK
          and _graft.steward_relief(snap_ok, 8) == 0
          and _graft.steward_relief({"cid": "s", "stw": 18, "honest": False}, 18) == 0
          and _graft.steward_relief(None, 18) == 0)
    state["policy"][tid]["focus"] = "stores"

    body = finance_api.PolicyBody(title_id=tid, focus="trade", trade_good="grain_sack")
    check("A finance_api.PolicyBody accepts focus and trade_good",
          body.focus == "trade" and body.trade_good == "grain_sack")

    # ---- B: Focus 'trade' ---------------------------------------------------
    all_cids = sorted(econ_st.get("counties") or {})
    c_high = next((c for c in all_cids if c != cap_cid), all_cids[0])
    c_low = next((c for c in all_cids if c not in (cap_cid, c_high)), c_high)
    econ.county(econ_st, cap_cid)["stock"]["grain_sack"] = 500.0
    econ.reprice_county(econ_st, cap_cid)
    econ.county(econ_st, c_high)["stock"]["grain_sack"] = 0.0
    econ.reprice_county(econ_st, c_high)
    econ.county(econ_st, c_low)["stock"]["grain_sack"] = 400.0
    econ.reprice_county(econ_st, c_low)

    r_stw20 = fp.rank_trade_runs(
        econ_st, "grain_sack", cap_cid,
        [(cap_cid, c_high), (cap_cid, c_low)], stw=20, seed_key="probe_seed",
    )
    r_stw10 = fp.rank_trade_runs(
        econ_st, "grain_sack", cap_cid,
        [(cap_cid, c_high), (cap_cid, c_low)], stw=10, seed_key="probe_seed",
    )
    r_stw0 = fp.rank_trade_runs(
        econ_st, "grain_sack", cap_cid,
        [(cap_cid, c_high), (cap_cid, c_low)], stw=0, seed_key="probe_seed",
    )
    err20 = sum(x["error"] for x in r_stw20)
    err10 = sum(x["error"] for x in r_stw10)
    err0 = sum(x["error"] for x in r_stw0)
    check("B rank_trade_runs error shrinks with stewardship and is 0 at stw=20",
          err20 == 0.0 and err0 > err10 > err20
          and r_stw20[0]["dest_cid"] == c_high,
          f"err0={err0:.2f}, err10={err10:.2f}, err20={err20:.2f}")

    w = mt.hop_table(conn)
    mkt_counties = sorted((w.get("market") or {}).keys())
    origin_cid = cap_cid if cap_cid in (w.get("market") or {}) else mkt_counties[0]
    origin_sid = w["market"][origin_cid]
    _ensure_market_structure(conn, origin_sid, "origin")

    reach_dest = next(
        (d for d in sorted((w["hops"].get(origin_cid) or {}).keys()) if d != origin_cid),
        None,
    )
    if reach_dest:
        d_blob = mt._county_blob(conn, reach_dest)
        d_blob.setdefault("works", {}).setdefault("built", {})["market_charter"] = {
            "condition": 100, "day_done": day_ord
        }
        conn.execute("MATCH (c:LocationNode {id: $c}) SET c.blob = $b",
                     {"c": reach_dest, "b": json.dumps(d_blob)})
        econ.county(econ_st, reach_dest)["stock"]["grain_sack"] = 0.0
        # v2.19 P1: the market is the folk's - a train goes only where the commons can pay for its cargo
        econ.county(econ_st, reach_dest)["folk_d"] = 40000
        econ.reprice_county(econ_st, reach_dest)
    econ.county(econ_st, origin_cid)["stock"]["grain_sack"] = 800.0
    econ.reprice_county(econ_st, origin_cid)
    econ.save(conn, econ_st)

    conn.execute("MATCH (g:GameState) SET g.journeys = '[]'")
    state["policy"][tid] = {**fp.policy_of(state, tid),
                            "focus": "trade", "trade_good": "grain_sack"}
    state.pop("focus_trade_week", None)

    # Budget too small (5% of 100d = 5d < train stake) -> must not sponsor
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 100", {"t": tid})
    title_dict = {"id": tid, "tier": "Count", "gold": 100,
                  "holder": pid, "holder_cid": pid, "capital_cid": origin_cid}
    ctx_trade = {"day_ord": day_ord, "county_ids": [origin_cid],
                 "county_blobs": {}, "econ": econ_st,
                 "steward": {"cid": "", "stw": 18}}
    out_poor = fp.week_focus(conn, state, title_dict, ctx_trade)
    check("B focus trade refuses train exceeding 5% of treasury",
          "focus_trade" not in (out_poor.get("flags") or {}))

    # Sufficient treasury (5% of 40,000d = 2,000d >= grain train stake)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 40000", {"t": tid})
    title_dict["gold"] = 40000
    out_ok = fp.week_focus(conn, state, title_dict, ctx_trade)
    tr_info = (out_ok.get("flags") or {}).get("focus_trade") or {}
    jrow = _ph_one(conn, "MATCH (g:GameState) RETURN g.journeys")
    jlist = json.loads(jrow[0]) if jrow and jrow[0] else []
    sponsored = [j for j in jlist if j.get("kind") == "merchant_run"
                 and (j.get("cargo") or {}).get("sponsor_cid") == pid]
    check("B focus trade sponsors a merchant train for trade_good within 5% of treasury",
          bool(tr_info.get("ok"))
          and tr_info.get("good") == "grain_sack"
          and 0 < int(tr_info.get("stake_d") or 0) <= int(40000 * 0.05)
          and len(sponsored) == 1,
          f"tr_info={tr_info}, sponsored={len(sponsored)}")

    out_dup = fp.week_focus(conn, state, title_dict, ctx_trade)
    check("B focus trade sponsors at most one train per week",
          "focus_trade" not in (out_dup.get("flags") or {}))

    # ---- C: Focus 'stores' --------------------------------------------------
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

    state["policy"][tid] = {**fp.policy_of(state, tid),
                            "focus": "stores", "trade_good": ""}
    state.pop("focus_stores_week", None)
    state["tidings"] = []
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 10000", {"t": tid})

    store_before = float(econ.county(econ_st, cap_cid)["stock"]["grain_sack"])
    folk_before = int(econ.county(econ_st, cap_cid).get("folk_d") or 0)
    unit_p = econ.price_d(econ_st, cap_cid, "grain_sack")
    title_stores = {"id": tid, "tier": "Count", "gold": 10000,
                    "holder": pid, "holder_cid": pid, "capital_cid": cap_cid,
                    "_seat": fort_id, "household_size": 8, "is_player": True}
    ctx_stores = {"day_ord": day_ord + 7, "county_ids": [cap_cid],
                  "county_blobs": {}, "econ": econ_st,
                  "fort_id": fort_id, "household_heads": 8, "is_player": True}
    out_stores = fp.week_focus(conn, state, title_stores, ctx_stores)
    sb = (out_stores.get("flags") or {}).get("focus_stores") or {}
    store_after = float(econ.county(econ_st, cap_cid)["stock"]["grain_sack"])
    barn_units = float(econ.barn(econ_st, fort_id).get("grain_sack", 0.0))
    bought_u = int(sb.get("units") or 0)
    barn_pd = econ.barn_food_pd(econ_st, fort_id)
    target_pd = int(round(8 * 8 * (fm.EAT_DAYS_PER_HEAD_M / 4.0)))
    check("C focus stores takes grain out of county store (store falls by what barn gains)",
          bool(sb.get("ok"))
          and bought_u > 0
          and abs((store_before - store_after) - barn_units) < 1e-6
          and abs(barn_units - bought_u) < 1e-6
          and barn_pd >= target_pd
          and int(sb.get("paid_d") or 0) == bought_u * unit_p,
          f"sb={sb}, store_before={store_before}, store_after={store_after}, barn_units={barn_units}")

    from db import merchant_travel as _mtr
    check("C ... and the steward's purchase is paid to the county's FOLK, less the Count's market dues on the sale "
          "(v2.19 P3: every sale out of a county's stock pays dues; the lord buying of his own county keeps them), "
          "never to nowhere (scarcity v2.15 B)",
          int(econ.county(econ_st, cap_cid).get("folk_d") or 0) - folk_before
          == int(sb.get("paid_d") or 0) - _mtr.market_dues(int(sb.get("paid_d") or 0)) > 0,
          f"folk {folk_before} -> {econ.county(econ_st, cap_cid).get('folk_d')} paid {sb.get('paid_d')}")

    state.pop("focus_stores_week", None)
    out_stores_full = fp.week_focus(conn, state, title_stores, ctx_stores)
    check("C focus stores buys nothing once barn holds 8 weeks of need",
          "focus_stores" not in (out_stores_full.get("flags") or {}))

    # Now set all held counties to Lean so none can spare grain
    for hc in held_cids:
        econ.county(econ_st, hc)["band"] = ec.BAND_LEAN
        econ.county(econ_st, hc)["stock"]["grain_sack"] = 0.0
        econ.reprice_county(econ_st, hc)
    econ_st["barns"][fort_id] = {}
    econ.save(conn, econ_st)
    state["tidings"] = []
    state.pop("focus_stores_week", None)
    ctx_stores_none = dict(ctx_stores, day_ord=day_ord + 14)
    out_none = fp.week_focus(conn, state, title_stores, ctx_stores_none)
    check("C focus stores buys nothing and pushes tiding when no county can spare grain",
          "focus_stores" not in (out_none.get("flags") or {})
          and float(econ.barn(econ_st, fort_id).get("grain_sack", 0.0)) == 0.0
          and "The steward finds no grain to spare in your counties." in (state.get("tidings") or []),
          f"out_none={out_none}, tidings={state.get('tidings')}")

    # ---- D: Works & officer_goal --------------------------------------------
    ind_keys = [f"ind:{k}" for k in sorted(ec.INDUSTRIES)]
    check("D all 13 ind:<kind> works exist in WORKS with valid cost and weeks",
          # scarcity v2.4 / F07: camps 1,300-1,950d, workshops 2,600-3,900d, the mine 6,500d
          all(k in fw.WORKS and 1300 <= fw.WORKS[k]["cost_d"] <= 6500
              and 4 <= fw.WORKS[k]["weeks"] <= 12 for k in ind_keys))

    # Set up cap_cid with grain piling up and no mill
    c_rec = econ.county(econ_st, cap_cid)
    c_rec["industries"] = [i for i in (c_rec.get("industries") or [])
                           if i.get("kind") != "mill"]
    # grain is the ONE input piling up: a world whose capital also piles another
    # industry's inputs (iron for a smith) would rightly rank that work first
    for _g in list(c_rec["stock"]):
        c_rec["stock"][_g] = 0.0
    c_rec["stock"]["grain_sack"] = 300.0
    c_rec["stock"]["flour_sack"] = 0.0
    econ.reprice_county(econ_st, cap_cid)
    econ.save(conn, econ_st)

    # Clear active/built works on cap_cid
    cblob = fw._county_blob(conn, cap_cid)
    cblob["works"] = {"active": None, "built": {}, "corvee_month": None, "corvee_months": []}
    conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                 {"id": cap_cid, "b": json.dumps(cblob)})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 20000", {"t": tid})

    title_w = {"id": tid, "tier": "Count", "gold": 20000, "holder_cid": pid}
    ctx_w = {"county_ids": [cap_cid], "treasury_start": 20000, "expenses_est": 100,
             "econ": econ_st, "day_ord": day_ord, "year": 1066, "month": 1,
             "steward": {"cid": "", "stw": 16}}
    goal = fw.officer_goal(state, title_w, ctx_w, conn)
    check("D officer_goal names a mill when grain piles up without one",
          isinstance(goal, dict)
          and goal.get("args", {}).get("key") in ("ind:mill", "mill"),
          f"goal={goal}")

    # Poor steward (stw=2) sometimes picks the cheapest work instead. Keep the
    # setup above (grain piling up, no mill): emptying the industries would
    # remove every demand, so no work would be needed and only the cheapest
    # could ever be picked.
    picks_poor = set()
    for step_i in range(60):
        ctx_poor = dict(ctx_w, day_ord=day_ord + step_i, seed=f"poor{step_i}",
                        steward={"cid": "", "stw": 2})
        g_p = fw.officer_goal(state, title_w, ctx_poor, conn)
        if g_p:
            picks_poor.add(g_p["args"]["key"])
    # the cheapest work this county can START (a world whose capital has no woodland
    # site cannot start the woodcutter's camp, the cheapest of all)
    _spare = ctx_w["treasury_start"] - fw.AUTO_RESERVE_MONTHS * ctx_w["expenses_est"]
    _startable = sorted((fw.WORKS[k]["cost_d"], k) for k in fw.WORKS
                        if fw.WORKS[k]["cost_d"] <= _spare
                        and (k != "granary" or fw._is_seeded_county(econ_st, cap_cid))
                        and fw.can_start(conn, state, title_w, cap_cid, k)[0])
    _cheapest = _startable[0][1] if _startable else None
    check("D a poor steward sometimes picks the cheapest work instead",
          _cheapest is not None and _cheapest != "ind:mill"
          and _cheapest in picks_poor and len(picks_poor) >= 2,
          f"picks_poor={picks_poor} cheapest={_cheapest}")

    # Start and complete ind:mill -> adds industry level in econ_st
    econ.give(econ_st, cap_cid, "stone_load", 20.0)
    econ.give(econ_st, cap_cid, "timber_load", 30.0)
    econ.save(conn, econ_st)
    st_res = fw.start_work(conn, pid, tid, cap_cid, "ind:mill", econ_st=econ_st)
    check("D start_work opens ind:mill", bool(st_res.get("ok")), f"st_res={st_res}")
    state_w = fe._load_state(conn)
    for wk in range(1, 12):
        w_out = fw.week_step(conn, state_w, title_w,
                             {"day_ord": day_ord + wk * 7, "year": 1066, "month": 2,
                              "county_ids": [cap_cid], "county_blobs": {},
                              "econ": econ_st})
        if (w_out.get("flags") or {}).get("works_built"):
            break
    mill_lvls = sum(int(i.get("level") or 0)
                    for i in (econ.county(econ_st, cap_cid).get("industries") or [])
                    if i.get("kind") == "mill")
    check("D completing ind:mill calls econ.add_industry_level (+1 mill level)",
          mill_lvls == 1, f"mill_lvls={mill_lvls}")

    # ---- E: ruler_ai --------------------------------------------------------
    greedy_vals = {"greed": 60, "compassion": 0, "rationality": 40,
                   "boldness": 0, "ambition": 0}
    check("E ruler_ai.tax_choice chooses harsh in enough but never in dearth/famine",
          ra.tax_choice(greedy_vals, 10, [10, 10, 10], 100, 500, band="enough") == "harsh"
          and ra.tax_choice(greedy_vals, 10, [10, 10, 10], 100, 500, band="dearth") != "harsh"
          and ra.tax_choice(greedy_vals, 10, [10, 10, 10], 100, 500, band="famine") != "harsh")
    check("E ruler_ai.ECON_WORKS includes ind:<kind> works",
          all(f"ind:{k}" in ra.ECON_WORKS for k in ec.INDUSTRIES))

    titles_all, lieges_all, demesne_all = fe._bulk_world(conn)
    npc_tid = next(
        (t_id for t_id, t_row in sorted(titles_all.items())
         if not t_row.get("is_player") and t_row.get("holder")
         and t_row.get("tier") == "Count" and demesne_all.get(t_id, {}).get("county")),
        None,
    )
    if npc_tid:
        npc_cid = demesne_all[npc_tid]["county"]
        npc_c = econ.county(econ_st, npc_cid)
        npc_c["band"] = ec.BAND_DEARTH
        npc_c["industries"] = [i for i in (npc_c.get("industries") or [])
                               if i.get("kind") != "mill"]
        npc_c["stock"]["grain_sack"] = 300.0
        npc_c["stock"]["flour_sack"] = 0.0
        econ.reprice_county(econ_st, npc_cid)
        econ.save(conn, econ_st)

        ai_state = fe._load_state(conn)
        ai_state.setdefault("tax", {})[npc_tid] = "harsh"
        ai_state.pop("ruler_ai", None)
        titles_all[npc_tid]["gold"] = 30000
        c_blobs = {cid_: fw._county_blob(conn, cid_)
                   for cid_ in {d["county"] for d in demesne_all.values() if d.get("county")}}
        c_blobs[npc_cid]["works"] = {"active": None, "built": {}}
        ra.month(conn, {
            "titles": titles_all,
            "lieges": lieges_all,
            "demesne": demesne_all,
            "gold_delta": {t_id: 0 for t_id in titles_all},
            "county_blobs": c_blobs,
            "module_stmts": [],
            "state": ai_state,
            "day": datetime.date(1066, 3, 1),
            "today_ord": datetime.date(1066, 3, 1).toordinal(),
            "econ": econ_st,
        })
        check("E ruler_ai.month steps down harsh tax in a Dearth county",
              ai_state.get("tax_next", {}).get(npc_tid) != "harsh")

    # ---- E1: an NPC duke's / king's steward counts (world-titles) -----------
    # A duke's or king's TOP title is no Count, so it has no steward snapshot of its own; the monthly
    # pass aliases the holder's council steward onto it in state["steward_top"] (a separate key nothing
    # iterates, so no skim roll, audit or letter doubles). The skill lookups must now see him.
    e1_state = fe._load_state(conn)
    e1_econ = econ.load(conn)
    nm_e1 = datetime.date(cur_d.year, cur_d.month, 1) + datetime.timedelta(days=95)
    nm_e1 = nm_e1.replace(day=1)   # a month no earlier section struck (the idempotence gate returns at once)
    fe._run_month(conn, nm_e1, nm_e1.toordinal(), [], e1_state, econ=e1_econ)
    tops = dict(e1_state.get("steward_top") or {})
    tier_by = {t_id: t_row.get("tier") for t_id, t_row in titles_all.items()}
    ruler_tops = sorted(t_id for t_id in tops if tier_by.get(t_id) in ("Duke", "King"))
    # which NPC holders SHOULD get an alias: top title a Duke/King and a Count title with a demesne
    # (a world made before world-titles has dukes with no county: nothing to alias there)
    _rk = {"Count": 1, "Duke": 2, "King": 3}
    _top_by_h = {}
    for t_id, t_row in titles_all.items():
        h_ = t_row.get("holder")
        if h_ and not t_row.get("is_player") and (h_ not in _top_by_h
                or _rk.get(t_row.get("tier"), 0) > _rk.get(titles_all[_top_by_h[h_]].get("tier"), 0)):
            _top_by_h[h_] = t_id
    _expect = sorted(tp for h_, tp in _top_by_h.items()
                     if _rk.get(titles_all[tp].get("tier"), 0) > 1
                     and any(titles_all[x].get("holder") == h_ and titles_all[x].get("tier") == "Count"
                             and demesne_all.get(x, {}).get("county") for x in titles_all))
    if _expect:
        check("E1 the monthly pass snapshots a steward onto NPC duke/king top titles",
              bool(ruler_tops), f"expected={_expect[:4]} steward_top={sorted(tops)[:6]}")
    else:
        print("[probe] E1 this world has no duke/king holding a county: aliasing checked on a synthetic title")
        _cnt = next((x for x, r_ in sorted(titles_all.items())
                     if r_.get("tier") == "Count" and (e1_state.get("steward") or {}).get(x)), None)
        if _cnt:
            tops = {"title_synthetic_duchy": dict(e1_state["steward"][_cnt])}
            titles_all = dict(titles_all)
            titles_all["title_synthetic_duchy"] = {"tier": "Duke", "holder": titles_all[_cnt].get("holder")}
            ruler_tops = ["title_synthetic_duchy"]
    if ruler_tops:
        top_id = ruler_tops[0]
        tops[top_id]["stw"] = 16          # a skilled steward on a duke/king (the alias is a copy)
        e1_state["steward_top"] = tops
        # (the synthetic title has no payer chain: the lookup then falls back to the title id itself)
        holder_top = None if top_id == "title_synthetic_duchy" else titles_all[top_id].get("holder")
        check("E1 ruler_ai._steward_eff reads a duke's/king's steward (was 0 for every duke and king)",
              ra._steward_eff(e1_state, top_id) == 16, f"eff={ra._steward_eff(e1_state, top_id)}")
        check("E1 finance_works._eff_skill reads it too: works weeks fall for the duke",
              fw._eff_skill(conn, e1_state, holder_top, top_id, "") == 16
              and fw.work_weeks_for({"weeks": 20}, 16) < 20,
              f"eff={fw._eff_skill(conn, e1_state, holder_top, top_id, '')}")
        check("E1 no steward snapshot was written under the top title itself (no skim/audit/letter double)",
              top_id not in (e1_state.get("steward") or {}))
        e1_state["steward_top"] = {}
        check("E1 without the alias a duke's steward is neutral (0)",
              ra._steward_eff(e1_state, top_id) == 0)

    # ---- F: span_engine._while_away_ledger ----------------------------------
    econ.county(econ_st, cap_cid)["band"] = ec.BAND_DEARTH
    econ.save(conn, econ_st)
    synth_train = {
        "trip_id": "probe_sponsored_train_1",
        "kind": "merchant_run",
        "char_id": "probe_merchant_1",
        "leg_index": 0,
        "itinerary": [{"m0": 0, "m1": 100}, {"m0": 100, "m1": 200}],
        "cargo": {
            "good": "grain_sack",
            "lots": 5,
            "value_d": 400,
            "origin_county": origin_cid,
            "dest_county": cap_cid,
            "sponsor_cid": pid,
        },
    }
    conn.execute("MATCH (g:GameState) SET g.journeys = $j",
                 {"j": json.dumps([synth_train])})
    ledger = se._while_away_ledger(conn, pid, day_ord, day_ord * 1440 + 480)
    check("F _while_away_ledger lists sponsored trains still riding",
          len(ledger.get("trains") or []) == 1
          and ledger["trains"][0]["trip_id"] == "probe_sponsored_train_1"
          and any("grain" in ln for ln in (ledger.get("lines") or [])),
          f"trains={ledger.get('trains')}")
    check("F _while_away_ledger lists held counties in dearth or famine",
          any(c["county_id"] == cap_cid and c["band"] == "dearth"
              for c in (ledger.get("dearth_counties") or []))
          and any("dearth" in ln for ln in (ledger.get("lines") or [])),
          f"dearth_counties={ledger.get('dearth_counties')}")


if __name__ == "__main__":
    sys.exit(main())
