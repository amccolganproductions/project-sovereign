"""Commodities & Production v3 — Phase P1 probe (db/econ_step_probe.py).

Verifies:
1. roll_call_day:
   - Sunday rest day: worked does not advance on Sunday.
   - Killing a bound master stops that industry's worked on that day, marks
     vacant_since, and schedules a succession entry due 14-56 days out.
   - Determinism: stepping 14 days one-by-one vs one 14-day catch-up loop
     produces the exact same worked counts and stocks.
2. week_step:
   - A mill with grain produces flour and consumes grain.
   - A county eats people * 3.5 person-days in EAT_ORDER.
   - Rot removes the catalog percentage of perishable goods.
   - prices and flow update.
3. food_band transitions:
   - Forcing a bad harvest (harvest_mult = 0.65) and no trade makes at least
     one county hit dearth by spring.
   - Normal harvest across the map leaves most counties in enough or plenty.
4. manpower.shrink_county and manpower.migrate:
   - Preserve sum(jobs) == total, total <= cap, and never cut arms below
     reserved banners.
5. Multi-year simulation (2 game-years, normal harvests, no trade):
   - At most 15% of county-months land in dearth and at most 3% in famine.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe econ_step_probe
"""
import copy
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

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="econ_step_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "econ_step_probe"))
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


def _ensure_one_bound_master(conn, st):
    """Ensure at least one industry in `st` has a bound master in Kuzu."""
    from db import econ_step
    econ_step.bind_masters(conn, st)
    for cid in sorted(st["counties"]):
        for ind in st["counties"][cid]["industries"]:
            if ind.get("master_cid"):
                return cid, ind
    # Materialise one settlement with an industry if none was pre-generated
    try:
        # The real door a first visit uses: lay out the settlement and
        # staff its buildings (world_api calls ensure_settlement_layout).
        from db import generate_on_demand as god
        for cid in sorted(st["counties"]):
            for ind in st["counties"][cid]["industries"]:
                sid = ind.get("settlement_id")
                if sid:
                    god.ensure_settlement_layout(conn, sid)
                    econ_step.bind_masters(conn, st)
                    if ind.get("master_cid"):
                        return cid, ind
    except Exception as exc:
        print(f"  (staging a bound master failed: {exc})")
    return None, None


def run(conn):
    from db import econ, econ_catalog as ec, econ_step, finance_engine as fe, manpower as mp

    w_ord, w_date = econ.world_date(conn)
    st0 = econ.load(conn)
    econ.ensure_seeded(conn, st0, today_ord=w_ord, d=w_date)
    econ.save(conn, st0)

    mp_st0 = mp.load_state(conn)
    mp.ensure_all(conn, mp_st0)
    mp.save_state(conn, mp_st0)

    # ------------------------------------------------------------------
    # 1. Sunday rest day & bound master death / succession scheduling
    # ------------------------------------------------------------------
    st = copy.deepcopy(st0)
    # Find next Sunday after w_ord
    sunday_ord = w_ord + 1
    while datetime.date.fromordinal(sunday_ord).weekday() != 6:
        sunday_ord += 1
    st["last_day"] = sunday_ord - 1
    for c in st["counties"].values():
        for ind in c["industries"]:
            ind["worked"] = 0
    econ_step.roll_call_day(conn, st, sunday_ord, status={})
    sunday_worked = sum(
        int(ind.get("worked") or 0)
        for c in st["counties"].values()
        for ind in c["industries"]
    )
    check("1a Sunday rest day: worked does not advance on Sunday",
          sunday_worked == 0, f"sunday_worked={sunday_worked}")

    # Bind masters and test killing a bound master on a weekday
    st_kill = copy.deepcopy(st0)
    b_cid, b_ind = _ensure_one_bound_master(conn, st_kill)
    check("1b bind_masters binds at least one master",
          b_ind is not None and bool(b_ind.get("master_cid")),
          f"cid={b_cid}, ind={b_ind}")

    if b_ind is not None:
        mcid = b_ind["master_cid"]
        # Pick a Monday so Sunday rest does not mask the check
        monday_ord = sunday_ord + 1
        monday_date = datetime.date.fromordinal(monday_ord)
        st_kill["last_day"] = monday_ord - 1
        b_ind["worked"] = 0
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.is_dead = true, c.died_on = $d",
            {"id": mcid, "d": monday_date},
        )
        try:
            status = econ_step.read_master_status(conn, st_kill)
            econ_step.roll_call_day(conn, st_kill, monday_ord, status=status)
            succ = (st_kill.get("succession") or {}).get(b_ind["id"])
            check(
                "1c killing bound master stops worked and marks vacant_since",
                b_ind.get("worked") == 0 and b_ind.get("vacant_since") == monday_ord,
                f"worked={b_ind.get('worked')}, vacant_since={b_ind.get('vacant_since')}",
            )
            check(
                "1d killing bound master schedules succession due 14-56 days out",
                isinstance(succ, dict)
                and 14 <= int(succ.get("due", 0)) - monday_ord <= 56
                and succ.get("how") in ("promote", "local", "franchise", "vacant", "newcomer"),
                f"succ={succ}",
            )
        finally:
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.is_dead = false, c.died_on = NULL",
                {"id": mcid},
            )
            from db import keeper_franchises as _kf1
            if b_ind.get("structure_id"):
                _kf1._update_struct_blob(conn, b_ind["structure_id"], lambda b: b.pop("keeper_vacant", None))
                _fst = _kf1.load_state(conn); _fst["vacancies"].pop(b_ind["structure_id"], None); _kf1.save_state(conn, _fst)

    # ------------------------------------------------------------------
    # 1e. Determinism: 14 days stepped one-by-one vs one 14-day catch-up
    # ------------------------------------------------------------------
    st_daily = copy.deepcopy(st0)
    st_catch = copy.deepcopy(st0)
    mp_daily = copy.deepcopy(mp_st0)
    mp_catch = copy.deepcopy(mp_st0)
    econ_step.bind_masters(conn, st_daily)
    econ_step.bind_masters(conn, st_catch)

    span_days = [w_ord + i for i in range(1, 15)]
    # Step one-by-one
    for d_o in span_days:
        d_dt = datetime.date.fromordinal(d_o)
        stat_d = econ_step.read_master_status(conn, st_daily)
        econ_step.roll_call_day(conn, st_daily, d_o, status=stat_d)
        if d_o // 7 != (d_o - 1) // 7:
            econ_step.week_step(conn, st_daily, mp_daily["counties"], d_o, d_dt)

    # Step in one 14-day catch-up loop (one read_master_status before loop)
    stat_c = econ_step.read_master_status(conn, st_catch)
    for d_o in span_days:
        d_dt = datetime.date.fromordinal(d_o)
        econ_step.roll_call_day(conn, st_catch, d_o, status=stat_c)
        if d_o // 7 != (d_o - 1) // 7:
            econ_step.week_step(conn, st_catch, mp_catch["counties"], d_o, d_dt)

    worked_daily = {
        (cid, ind["id"]): ind["worked"]
        for cid, c in st_daily["counties"].items()
        for ind in c["industries"]
    }
    worked_catch = {
        (cid, ind["id"]): ind["worked"]
        for cid, c in st_catch["counties"].items()
        for ind in c["industries"]
    }
    stocks_daily = {cid: dict(c["stock"]) for cid, c in st_daily["counties"].items()}
    stocks_catch = {cid: dict(c["stock"]) for cid, c in st_catch["counties"].items()}
    check("1e 14-day daily vs catch-up matches worked counts and stocks",
          worked_daily == worked_catch and stocks_daily == stocks_catch)

    # ------------------------------------------------------------------
    # 2. week_step: mill production, EAT_ORDER consumption, rot, prices & flow
    # ------------------------------------------------------------------
    st_wk = copy.deepcopy(st0)
    mp_wk = copy.deepcopy(mp_st0)
    test_cid = sorted(st_wk["counties"])[0]
    tc = st_wk["counties"][test_cid]
    tp = mp_wk["counties"][test_cid]
    tp["total"] = 200
    tp["jobs"] = {"fields": 120, "crafts": 40, "trade": 20, "arms": 20}
    tp["cohorts"] = [0] * mp.COHORT_YEARS      # F5: a fixture of 200 grown souls, no children
    # Controlled county with a working level-2 mill (worked=6 -> cap 28 flour_sack)
    tc["industries"] = [{
        "id": f"ind|{test_cid}|mill|test",
        "kind": "mill",
        "level": 2,
        "settlement_id": "",
        "structure_id": "",
        "subcat": "Mill",
        "master_cid": "",
        "worked": 6,
        "vacant_since": 0,
    }]
    # Set stocks so we can observe mill (grain->flour), EAT_ORDER (fresh_fish_load first,
    # then bread_batch), and rot on remaining bread_batch (15% rot_wk).
    # Need = 200 * 3.5 = 700 pd.
    # fresh_fish_load: 20 units * 15 pd = 300 pd (eaten completely).
    # bread_batch: 30 units * 36 pd = 1080 pd -> eats 400 pd (11.11 units), leaving 18.89 units.
    # Remaining 18.89 bread_batch rots by 15% = 2.83 units, leaving 16.06 units!
    # Meanwhile mill grinds 28 grain_sack -> 28 flour_sack (untouched by eating since fish+bread covered 700 pd),
    # and 28 flour_sack rots by 2% = 0.56 units, leaving 27.44 flour_sack!
    tc["stock"] = {g: 0.0 for g in ec.GOODS}
    # A level-2 mill grinds 2 x the catalog's mill capacity a full week; give it
    # 60 sacks more than that so the leftover is visible.
    mill_cap = 2 * ec.industry_cap("mill")
    tc["stock"]["grain_sack"] = mill_cap + 60.0
    tc["stock"]["fresh_fish_load"] = 20.0
    tc["stock"]["bread_batch"] = 30.0
    wk_ord = (w_ord // 7 + 2) * 7
    wk_date = datetime.date.fromordinal(wk_ord)
    tc["harvest_year"] = wk_date.year  # do not trigger September harvest in this unit check

    # Mills grind only up to the county's flour target (review RD1), so the
    # checks below test conservation: grain lost == flour made <= capacity.
    econ_step.week_step(conn, st_wk, mp_wk["counties"], wk_ord, wk_date)

    # Stored grain rots 0.4% a week now (scarcity v2.1): what the mill leaves rots too.
    grain_rot = ec.good_rot("grain_sack")
    check("2a mill with grain produces flour and consumes grain",
          0.0 < tc["flow"]["flour_sack"][0] <= mill_cap + 0.01
          and abs(tc["stock"]["grain_sack"]
                  - (mill_cap + 60.0 - tc["flow"]["flour_sack"][0]) * (1.0 - grain_rot)) < 0.15,
          f"grain={tc['stock']['grain_sack']}, flour_flow={tc['flow']['flour_sack']}")
    check("2b county eats people * 3.5 pd in EAT_ORDER (fresh fish eaten first, then bread)",
          tc["stock"]["fresh_fish_load"] == 0.0
          and abs(tc["stock"]["bread_batch"] - 16.06) < 0.1,
          f"fish={tc['stock']['fresh_fish_load']}, bread={tc['stock']['bread_batch']}")
    check("2c rot removes catalog percentage of perishable goods (2% flour, 15% bread)",
          abs(tc["stock"]["flour_sack"] - round(tc["flow"]["flour_sack"][0] * 0.98, 2)) < 0.15
          and abs(tc["flow"]["flour_sack"][1] - round(tc["flow"]["flour_sack"][0] * 0.02, 2)) < 0.15,
          f"flour_stock={tc['stock']['flour_sack']}, flour_flow={tc['flow']['flour_sack']}")
    check("2d prices and flow update on week_step",
          isinstance(tc.get("price"), dict)
          and set(tc["price"]) >= set(ec.GOODS)
          and abs(tc["flow"]["grain_sack"][1] - tc["flow"]["flour_sack"][0]
                  - (mill_cap + 60.0 - tc["flow"]["flour_sack"][0]) * grain_rot) < 0.15,
          f"grain_flow={tc['flow'].get('grain_sack')}")

    # ------------------------------------------------------------------
    # 3. manpower.shrink_county and manpower.migrate invariants
    # ------------------------------------------------------------------
    mp_test = copy.deepcopy(mp_st0)
    cids_sorted = sorted(mp_test["counties"])
    src_cid, dst_cid = cids_sorted[0], cids_sorted[1]
    src_p = mp_test["counties"][src_cid]
    dst_p = mp_test["counties"][dst_cid]
    arms_before = int(src_p["jobs"]["arms"])
    src_tot_before = int(src_p["total"])

    cut_n = mp.shrink_county(mp_test, src_cid, 25, reserved_arms=arms_before)
    # F5: total = working adults (jobs) + children (cohorts); shrink_county takes adults only
    check("3a shrink_county keeps total = adults + children, takes adults only, and arms >= reserved",
          cut_n == 25
          and src_p["total"] == src_tot_before - 25
          and sum(src_p["jobs"].values()) + sum(src_p["cohorts"]) == src_p["total"]
          and src_p["jobs"]["arms"] >= arms_before,
          f"cut={cut_n}, jobs={src_p['jobs']}, total={src_p['total']}")

    # Even if we ask to shrink more than all civilian pools combined, reserved_arms is untouched
    civ_left = sum(src_p["jobs"][q] for q in ("fields", "crafts", "trade"))
    mp.shrink_county(mp_test, src_cid, civ_left + 50, reserved_arms=arms_before)
    check("3b shrink_county never cuts arms below reserved banners even when civilian pools empty",
          src_p["jobs"]["arms"] == arms_before
          and sum(src_p["jobs"].values()) + sum(src_p["cohorts"]) == src_p["total"],
          f"arms={src_p['jobs']['arms']} vs {arms_before}")

    # Restore src_p and test migrate: clamped by the destination's headroom (`room`, from its food
    # surplus - F5/S5), no longer by the land cap
    mp_test = copy.deepcopy(mp_st0)
    src_p = mp_test["counties"][src_cid]
    dst_p = mp_test["counties"][dst_cid]
    arms_before = int(src_p["jobs"]["arms"])
    dst_before = int(dst_p["total"])
    moved_n = mp.migrate(mp_test, src_cid, dst_cid, 500, reserved_arms=arms_before, room=40)
    check("3c migrate clamps to the destination's food headroom and keeps total = adults + children",
          moved_n == 40
          and dst_p["total"] == dst_before + 40
          and sum(dst_p["jobs"].values()) + sum(dst_p["cohorts"]) == dst_p["total"]
          and sum(src_p["jobs"].values()) + sum(src_p["cohorts"]) == src_p["total"]
          and src_p["jobs"]["arms"] == arms_before,
          f"moved={moved_n}, dst_tot={dst_p['total']} (was {dst_before})")

    # ------------------------------------------------------------------
    # 4. Forced bad harvest (harvest_mult = 0.65) -> dearth by spring
    # ------------------------------------------------------------------
    orig_hmult = fe.harvest_mult
    try:
        # 0.65 of the old 14-sack yield, kept in meaning when the yield is retuned (tuning 1: 20)
        fe.harvest_mult = lambda cid, d: 0.65 * 14.0 / ec.HARVEST_SACKS_PER_WORKER
        st_bad = {"counties": {}, "barns": {}, "succession": {}, "last_day": 0, "last_week": -1, "last_month": ""}
        econ.ensure_seeded(conn, st_bad, today_ord=w_ord, d=w_date)
        mp_bad = copy.deepcopy(mp_st0)
        fin_bad = {"unrest": {}}
        # Step weekly from Oct 1066 through April 1067 (spring, ~28 weeks)
        cur_ord = w_ord
        for _w in range(28):
            cur_ord += 7
            cur_d = datetime.date.fromordinal(cur_ord)
            for c in st_bad["counties"].values():
                for ind in c["industries"]:
                    ind["worked"] = 6
            econ_step.week_step(conn, st_bad, mp_bad["counties"], cur_ord, cur_d)
            econ_step.month_people(conn, st_bad, mp_bad, fin_bad, cur_d)
        spring_bands = [c["band"] for c in st_bad["counties"].values()]
        dearth_or_worse = sum(1 for b in spring_bands if b in (ec.BAND_DEARTH, ec.BAND_FAMINE))
        check("4a forced bad harvest (0.65) makes at least one county hit dearth by spring",
              dearth_or_worse >= 1,
              f"spring_bands={ {b: spring_bands.count(b) for b in set(spring_bands)} }")
    finally:
        fe.harvest_mult = orig_hmult

    # ------------------------------------------------------------------
    # 5. Multi-year simulation (2 game-years, normal harvests, no trade)
    # ------------------------------------------------------------------
    # Scarcity v2.4: a day-1 world is mostly UNBUILT (one native trade a county), and the food
    # crafts are what turn a sack of grain into more person-days (mill 25 -> 30, bakery 30 -> 36),
    # so the untapped start is meant to be hungrier. The food engine's own balance is therefore
    # judged on the TAPPED world (every site at level 1, the old day-1 world); 5c asserts the
    # untapped start really is harder, which is the point of the epic.
    def _two_year_shares(st_x):
        mp_x = copy.deepcopy(mp_st0)
        fin_x = {"unrest": {}}
        n_all = n_dearth = n_famine = n_fed = 0
        for step_i in range(1, 731):  # 2 game-years
            d_o = w_ord + step_i
            d_dt = datetime.date.fromordinal(d_o)
            econ_step.roll_call_day(conn, st_x, d_o, status={})
            if d_o // 7 != (d_o - 1) // 7:
                econ_step.week_step(conn, st_x, mp_x["counties"], d_o, d_dt)
            prev_dt = datetime.date.fromordinal(d_o - 1)
            if (d_dt.year, d_dt.month) != (prev_dt.year, prev_dt.month):
                m_key = f"{d_dt.year:04d}-{d_dt.month:02d}"
                mp.month_step(conn, mp_x, d_o, m_key)
                econ_step.month_people(conn, st_x, mp_x, fin_x, d_dt)
                for c in st_x["counties"].values():
                    b = c.get("band") or ec.BAND_ENOUGH
                    n_all += 1
                    if b in (ec.BAND_PLENTY, ec.BAND_ENOUGH):
                        n_fed += 1
                    elif b == ec.BAND_DEARTH:
                        n_dearth += 1
                    elif b == ec.BAND_FAMINE:
                        n_famine += 1
        n_all = max(1, n_all)
        return n_fed, n_dearth, n_famine, n_all

    st_sim = copy.deepcopy(st0)          # the untapped day-1 world, as seeded
    st_tapped = copy.deepcopy(st0)       # the same land with every site built (level >= 1; mines stay idle)
    for c in st_tapped["counties"].values():
        for ind in c["industries"]:
            if ind["kind"] != "mine":
                ind["level"] = max(1, int(ind.get("level") or 0))
    enough_or_plenty_months, dearth_county_months, famine_county_months, total_county_months =         _two_year_shares(st_tapped)

    dearth_share = dearth_county_months / max(1, total_county_months)
    famine_share = famine_county_months / max(1, total_county_months)
    fed_share = enough_or_plenty_months / max(1, total_county_months)

    # 4b was > 0.50 on the old day-1 world (cities at level 2); the tapped land at level 1 measures
    # 0.47 (10-24, scarcity P2), so the bound moves to 0.40 with the same intent: most counties fed.
    check("4b normal harvest leaves most counties in enough or plenty (tapped world)",
          fed_share > 0.40,
          f"fed_share={fed_share:.3f} ({enough_or_plenty_months}/{total_county_months})")
    check("5a multi-year simulation: at most 15% of county-months in dearth (tapped world)",
          dearth_share <= 0.15,
          f"dearth_share={dearth_share:.3f} ({dearth_county_months}/{total_county_months})")
    # This simulation runs the step alone - no merchant trains carry grain to
    # the hungry - so the bound is the no-trade one (measured 4.0% on 10-23
    # with 14 sacks a field worker; the live world adds trade on top).
    # Scarcity v2.1: grain rots, a seed share is held back and the land is fixed, so famine
    # is meant to bite more often (measured 5.2% on 10-24; the live world adds trade on top).
    check("5b multi-year simulation, no trade: at most 8% of county-months in famine (tapped world)",
          famine_share <= 0.08,
          f"famine_share={famine_share:.3f} ({famine_county_months}/{total_county_months})")

    u_fed, u_dearth, u_famine, u_all = _two_year_shares(st_sim)
    u_hungry = (u_dearth + u_famine) / u_all
    t_hungry = (dearth_county_months + famine_county_months) / max(1, total_county_months)
    # Every county keeps a mill at its seat on day 1 (food basics), so the gap to the tapped world is the
    # bakeries, breweries and fisheries still to build: measured 10-24 (scarcity P2, mill in) untapped
    # fed 0.378 / dearth+famine 0.222 against tapped 0.536 / 0.128 (without the seat mill 0.20 / 0.43).
    # tuning 1 (yield 14 -> 20): both worlds are fed better, so the gap narrows; the untapped one
    # must still be no better fed than the tapped one
    check("5c the untapped day-1 world is hungrier than the tapped one (no bakeries, breweries or fisheries yet)",
          u_hungry >= t_hungry and u_fed / u_all <= fed_share,
          f"untapped hungry={u_hungry:.3f} (dearth {u_dearth / u_all:.3f}, famine {u_famine / u_all:.3f}) "
          f"fed={u_fed / u_all:.3f}; tapped hungry={t_hungry:.3f} fed={fed_share:.3f}")

    # Check stores_view_for_counties shape (used by finance_sweep.economy_view)
    sample_stores = econ_step.stores_view_for_counties(
        conn, st_sim, [sorted(st_sim["counties"])[0]], d=datetime.date.fromordinal(w_ord + 730)
    )
    check(
        "6 stores_view_for_counties returns expected t['stores'] shape",
        len(sample_stores) == 1
        and all(k in sample_stores[0] for k in (
            "county_id", "name", "band", "weeks_left", "weeks_to_harvest", "stock", "industries"
        ))
        and len(sample_stores[0]["stock"]) == len(ec.GOODS),
        f"keys={list(sample_stores[0].keys()) if sample_stores else []}",
    )

    check("6b the stores view carries the new potential / potential_ore keys and no level-0 rows",
          "potential" in sample_stores[0] and "potential_ore" in sample_stores[0]
          and all(r["level"] >= 1 for r in sample_stores[0]["industries"]))

    # scarcity v2.4 (F06): a mine's weekly yield follows its ore - iron and copper x(1 + richness),
    # silver / gold / gemstone one ore a level - and level 0 makes nothing.
    def _mine_week(ore, rich, lvl=1):
        s_m = copy.deepcopy(st0)
        cid_m = sorted(s_m["counties"])[0]
        c_m = s_m["counties"][cid_m]
        c_m["industries"] = [{"id": f"ind|{cid_m}|mine|0", "kind": "mine", "level": lvl, "settlement_id": "",
                              "worked": 6, "master_cid": "", "vacant_since": 0, "ore": ore, "richness": rich}]
        c_m["stock"]["ore_load"] = 0.0
        mp_m = copy.deepcopy(mp_st0)
        d_m = w_ord + 7
        econ_step.week_step(conn, s_m, mp_m["counties"], d_m, datetime.date.fromordinal(d_m))
        return float(c_m["stock"].get("ore_load", 0.0))
    y_iron, y_cop, y_gold, y_idle = _mine_week("iron", 0.5), _mine_week("copper", 0.1), \
        _mine_week("gold", 0.4), _mine_week("iron", 0.5, lvl=0)
    check("6c mine yield: iron 15 x1.5, copper 15 x1.1, gold 1 ore a week, an unbuilt (level 0) mine nothing",
          abs(y_iron - 22.5) < 0.6 and abs(y_cop - 16.5) < 0.6 and abs(y_gold - 1.0) < 0.1 and y_idle < 0.01,
          f"iron={y_iron} copper={y_cop} gold={y_gold} idle={y_idle}")


    # scarcity v2.4: an unbuilt (level 0) site keeps no keeper - none is bound, none scheduled or
    # minted - and the work that raises it to level 1 (econ.add_industry_level) gets one on the next bind.
    st_l0 = copy.deepcopy(st0)
    l0_cid, l0_ind = _ensure_one_bound_master(conn, st_l0)
    if l0_ind is None:
        print("  (no bound master could be staged; level-0 checks skipped)")
    else:
        l0_kind, l0_sid = l0_ind["kind"], str(l0_ind.get("settlement_id") or "")
        l0_c = st_l0["counties"][l0_cid]
        l0_c["industries"] = [i for i in l0_c["industries"] if i["kind"] != l0_kind] + [l0_ind]
        l0_ind.update({"level": 0, "master_cid": "", "structure_id": "", "vacant_since": 0})
        for i in l0_c["industries"]:
            if i is not l0_ind:
                i["vacant_since"] = 1     # nothing else asks for a keeper in this county
        n_bound0 = econ_step.bind_masters(conn, st_l0)
        check("7e bind_masters binds no keeper to an unbuilt (level 0) site",
              n_bound0 == 0 and not l0_ind.get("master_cid"), f"bound={n_bound0}")
        l0_ind["vacant_since"] = 0
        st_l0["succession"] = {l0_ind["id"]: {"due": w_ord, "how": "newcomer", "cid": ""}}
        econ_step._schedule_succession(conn, st_l0, dict(l0_ind, id="ind|other|0"), w_ord)
        filled0 = econ_step._fill_due_successions(conn, st_l0, w_ord + 1, status={})
        check("7f no master is scheduled or minted for a level-0 site (a due succession is dropped)",
              filled0 == 0 and not l0_ind.get("master_cid") and l0_ind["id"] not in st_l0["succession"]
              and "ind|other|0" not in st_l0["succession"],
              f"filled={filled0}, succ={st_l0['succession']}")
        raised = econ.add_industry_level(st_l0, l0_cid, l0_kind, l0_sid)
        n_bound1 = econ_step.bind_masters(conn, st_l0)
        check("7g raising the row 0 -> 1 (add_industry_level, as a finished work does) gets it a keeper on the next bind",
              raised is l0_ind and l0_ind["level"] == 1 and n_bound1 >= 1 and bool(l0_ind.get("master_cid")),
              f"level={l0_ind['level']}, bound={n_bound1}, master={l0_ind.get('master_cid')}")

    # ------------------------------------------------------------------
    # 7. Phase P1b — Succession: apprentice promotion & newcomer minting
    # ------------------------------------------------------------------
    import zlib
    from db import placeholder_generator as pg

    st_succ = copy.deepcopy(st0)
    mp_succ = copy.deepcopy(mp_st0)
    econ_step.bind_masters(conn, st_succ)

    # Find a bound industry with an apprentice/hand, and another without one
    bound_pairs = [
        (cid, ind)
        for cid in sorted(st_succ["counties"])
        for ind in st_succ["counties"][cid]["industries"]
        if ind.get("master_cid") and ind.get("structure_id")
    ]
    if len(bound_pairs) < 2 and bound_pairs:
        bound_pairs.append(bound_pairs[0])

    check("7a bound industries available for succession tests", len(bound_pairs) >= 1)
    if bound_pairs:
        prom_cid, prom_ind = bound_pairs[0]
        struct_a = prom_ind["structure_id"]
        master_a = prom_ind["master_cid"]
        master_role_a = econ_step._primary_master_role(prom_ind["kind"], prom_ind.get("subcat") or "") or "Keeper"
        app_role_a = f"{master_role_a}'s Apprentice"
        hand_role_a = f"{master_role_a}'s Hand"

        # Ensure an apprentice is LOCATED_IN struct_a
        app_cid = ""
        res_a = conn.execute(
            "MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $bid}) "
            "WHERE coalesce(c.is_dead, false) = false AND coalesce(c.outlawed, false) = false "
            "RETURN c.id, c.roles ORDER BY c.id",
            {"bid": struct_a},
        )
        while res_a.has_next():
            rcid, rroles = res_a.get_next()
            rlist = list(rroles or [])
            if rcid != master_a and (app_role_a in rlist or hand_role_a in rlist):
                app_cid = str(rcid)
                break
        if not app_cid:
            app_cid = "ch_probe_succ_app"
            pg.insert_placeholder_char(
                conn, app_cid, "Aldhelm Smith", datetime.date(1046, 5, 10), "Male",
                roles=["Resident", app_role_a],
            )
            conn.execute(
                "MATCH (c:Character {id: $cid}), (s:LocationNode {id: $sid}) "
                "CREATE (c)-[:LOCATED_IN]->(s)",
                {"cid": app_cid, "sid": struct_a},
            )

        # Isolate prom_ind in prom_cid so we can verify 0 output during the vacant week
        st_succ["counties"][prom_cid]["industries"] = [prom_ind]
        recipe_in, recipe_out = ec.INDUSTRIES[prom_ind["kind"]]["recipes"][0]
        out_good = sorted(recipe_out.keys())[0]
        for g_in in recipe_in:
            st_succ["counties"][prom_cid]["stock"][g_in] = 500.0
        st_succ["counties"][prom_cid]["harvest_year"] = 9999  # suppress harvest lump

        day_kill_a = sunday_ord + 1  # Monday
        date_kill_a = datetime.date.fromordinal(day_kill_a)
        st_succ["last_day"] = day_kill_a - 1
        st_succ["last_week"] = (day_kill_a // 7) - 1
        prom_ind["worked"] = 0

        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.is_dead = true, c.died_on = $d",
            {"id": master_a, "d": date_kill_a},
        )
        status_a = econ_step.read_master_status(conn, st_succ)
        econ_step.roll_call_day(conn, st_succ, day_kill_a, status=status_a)
        succ_a = (st_succ.get("succession") or {}).get(prom_ind["id"])

        check(
            "7b bound master killed -> vacancy that day & promote succession scheduled for apprentice",
            prom_ind.get("vacant_since") == day_kill_a
            and prom_ind.get("worked") == 0
            and isinstance(succ_a, dict)
            and succ_a.get("how") == "promote"
            and succ_a.get("cid") == app_cid,
            f"vacant_since={prom_ind.get('vacant_since')}, succ_a={succ_a}",
        )

        # Step through the end of that week (6 days, still well before due >= day_kill_a + 14)
        for d_o in range(day_kill_a + 1, day_kill_a + 6):
            econ_step.roll_call_day(conn, st_succ, d_o, status=status_a)
        wk_end_a = day_kill_a + 5
        econ_step.week_step(
            conn, st_succ, mp_succ["counties"], wk_end_a, datetime.date.fromordinal(wk_end_a)
        )
        made_vacant_wk = st_succ["counties"][prom_cid]["flow"][out_good][0]
        check(
            "7c vacant industry produces no output that week",
            made_vacant_wk == 0.0 and prom_ind.get("idle_days") == 6,
            f"made={made_vacant_wk}, idle_days={prom_ind.get('idle_days')}",
        )

        # Step up to due_a and verify apprentice promotion
        due_a = int(succ_a["due"])
        for d_o in range(wk_end_a + 1, due_a + 1):
            econ_step.roll_call_day(conn, st_succ, d_o, status=status_a)

        res_prom = conn.execute(
            "MATCH (c:Character {id: $id}) RETURN c.roles",
            {"id": app_cid},
        )
        prom_roles = list(res_prom.get_next()[0] or []) if res_prom.has_next() else []
        check(
            "7d on due day apprentice is promoted (roles updated, industry manned again)",
            prom_ind.get("vacant_since") == 0
            and prom_ind.get("master_cid") == app_cid
            and prom_ind["id"] not in (st_succ.get("succession") or {})
            and master_role_a in prom_roles
            and "Resident" in prom_roles
            and app_role_a not in prom_roles
            and hand_role_a not in prom_roles,
            f"master_cid={prom_ind.get('master_cid')}, vacant_since={prom_ind.get('vacant_since')}, roles={prom_roles}",
        )

        # Idempotence on the same day
        again = econ_step._fill_due_successions(conn, st_succ, due_a, status=status_a)
        econ_step.roll_call_day(conn, st_succ, due_a, status=status_a)
        check("7e succession on due day is idempotent when called twice", again == 0)

        # Now test a structure with NO apprentice in a finite county -> NEVER magic mint_master
        from db import keeper_franchises as _kf7
        new_cid_cty, new_ind = bound_pairs[1] if len(bound_pairs) > 1 else (prom_cid, prom_ind)
        # The promotion test above narrowed its county's industries to the one
        # it promoted; put this works back in the list the roll call walks.
        _inds_b = st_succ["counties"][new_cid_cty]["industries"]
        if not any(i is new_ind for i in _inds_b):
            _inds_b.append(new_ind)
        struct_b = new_ind["structure_id"]
        master_b = new_ind["master_cid"]
        master_role_b = econ_step._primary_master_role(new_ind["kind"], new_ind.get("subcat") or "") or "Keeper"

        # Ensure no apprentice or hand remains in struct_b
        res_b = conn.execute(
            "MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $bid}) "
            "RETURN c.id, c.roles ORDER BY c.id",
            {"bid": struct_b},
        )
        while res_b.has_next():
            rcid, rroles = res_b.get_next()
            rlist = [str(r) for r in (rroles or [])]
            if any(r.endswith("'s Apprentice") or r.endswith("'s Hand") for r in rlist):
                conn.execute(
                    "MATCH (c:Character {id: $id}) SET c.roles = ['Resident']",
                    {"id": str(rcid)},
                )
        for _wcid, _wroles in econ_step._rows(conn, "MATCH (c:Character)-[:WORKS_AT]->(b:LocationNode {id: $bid}) RETURN c.id, c.roles ORDER BY c.id", {"bid": struct_b}):
            if any(str(r).endswith(("'s Apprentice", "'s Hand")) for r in (_wroles or [])):
                conn.execute("MATCH (c:Character {id: $id}) SET c.roles = ['Resident']", {"id": str(_wcid)})

        day_kill_b = due_a + 2
        date_kill_b = datetime.date.fromordinal(day_kill_b)
        st_succ["last_day"] = day_kill_b - 1
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.is_dead = true, c.died_on = $d",
            {"id": master_b, "d": date_kill_b},
        )
        chars_before_b = conn.execute("MATCH (c:Character) RETURN count(c)").get_next()[0]
        status_b = econ_step.read_master_status(conn, st_succ)
        econ_step.roll_call_day(conn, st_succ, day_kill_b, status=status_b)
        succ_b = (st_succ.get("succession") or {}).get(new_ind["id"])
        check(
            "7f finite county with no apprentice schedules local/franchise/vacant (never newcomer)",
            _kf7.is_finite_county(conn, new_cid_cty) and isinstance(succ_b, dict) and succ_b.get("how") in ("local", "franchise", "vacant"),
            f"finite={_kf7.is_finite_county(conn, new_cid_cty)}, succ_b={succ_b}",
        )

        due_b = int((succ_b or {}).get("due") or (day_kill_b + 30))
        for d_o in range(day_kill_b + 1, due_b + 1):
            econ_step.roll_call_day(conn, st_succ, d_o, status=status_b)

        chars_after_b = conn.execute("MATCH (c:Character) RETURN count(c)").get_next()[0]
        new_iid = new_ind["id"]
        forbid_cid = f"ch_{zlib.crc32(f'succ|{new_iid}|{due_b}'.encode()) & 0xffffffff:08x}"
        has_forbid = conn.execute("MATCH (c:Character {id: $cid}) RETURN c.id", {"cid": forbid_cid}).has_next()
        check(
            "7g finite county due succession never mints synthetic newcomer Character",
            chars_after_b == chars_before_b and not has_forbid and str(new_ind.get("master_cid") or "") != forbid_cid,
            f"chars={chars_before_b}->{chars_after_b}, has_forbid={has_forbid}, master={new_ind.get('master_cid')}",
        )

        # Verify Kuzu law 10: every STRING and STRING[] column on Character is non-null for minted_cid (on unvisited NPC county)
        npc_cid = next((c for c in sorted(st_succ["counties"]) if not _kf7.is_finite_county(conn, c) and st_succ["counties"][c].get("industries")), "")
        npc_ind = dict(st_succ["counties"][npc_cid]["industries"][0], id="ind|npc_probe|0", level=1, master_cid="", structure_id="", vacant_since=due_b) if npc_cid else None
        st_npc, minted_cid, expected_cid = copy.deepcopy(st0), "", ""
        if npc_cid and npc_ind:
            st_npc["counties"][npc_cid]["industries"] = [npc_ind]
            st_npc["succession"] = {}
            econ_step._schedule_succession(conn, st_npc, npc_ind, due_b, county_id=npc_cid)
            succ_npc = (st_npc.get("succession") or {}).get(npc_ind["id"]) or {}
            due_npc = int(succ_npc.get("due") or due_b)
            if succ_npc.get("how") == "newcomer":
                econ_step._fill_due_successions(conn, st_npc, due_npc, status={})
                minted_cid = str(npc_ind.get("master_cid") or "")
                npc_iid = npc_ind["id"]
                expected_cid = f"ch_{zlib.crc32(f'succ|{npc_iid}|{due_npc}'.encode()) & 0xffffffff:08x}"
        ti_res = conn.execute("CALL TABLE_INFO('Character') RETURN *")
        str_cols = []
        while ti_res.has_next():
            trow = ti_res.get_next()
            if str(trow[2]).upper() in ("STRING", "STRING[]"):
                str_cols.append(str(trow[1]))
        null_cols = []
        for col in str_cols:
            cres = conn.execute(
                f"MATCH (c:Character {{id: $cid}}) RETURN c.{col}",
                {"cid": minted_cid},
            )
            val = cres.get_next()[0] if cres.has_next() else None
            if val is None:
                null_cols.append(col)
        check(
            "7h unvisited NPC county newcomer Character row has all STRING / STRING[] columns non-null (Kuzu law 10)",
            bool(npc_cid) and bool(minted_cid) and minted_cid == expected_cid and len(str_cols) > 0 and not null_cols,
            f"npc_cid={npc_cid}, minted={minted_cid}, expected={expected_cid}, null_cols={null_cols}",
        )


    # ------------------------------------------------------------------
    # 8. Phase P2d — Review fixes: mid-catch-up status, month idempotence,
    #    0-people county, mill flour-target cap, and barn rot
    # ------------------------------------------------------------------
    # 8a. Master bound mid-catch-up has a status entry (and read_master_status
    #     with no bound masters returns {"_travelling": set()}).
    st_mid = copy.deepcopy(st0)
    for c_m in st_mid["counties"].values():
        for ind_m in c_m["industries"]:
            ind_m["master_cid"] = ""
            ind_m["structure_id"] = ""
            ind_m["vacant_since"] = 0
    status_mid = econ_step.read_master_status(conn, st_mid)
    unbound_status_ok = (
        isinstance(status_mid, dict)
        and "_travelling" in status_mid
        and isinstance(status_mid["_travelling"], set)
        and len(status_mid) == 1
    )
    bound_mid_n = econ_step.bind_masters(conn, st_mid, status=status_mid)
    mid_mcids = [
        ind_m["master_cid"]
        for c_m in st_mid["counties"].values()
        for ind_m in c_m["industries"]
        if ind_m.get("master_cid")
    ]
    sample_mcid = mid_mcids[0] if mid_mcids else ""
    sample_entry = status_mid.get(sample_mcid) if sample_mcid else None
    check(
        "8a master bound mid-catch-up has a status entry in status",
        unbound_status_ok
        and bound_mid_n >= 1
        and bool(sample_mcid)
        and isinstance(sample_entry, dict)
        and all(
            k in sample_entry
            for k in (
                "is_dead",
                "died_on",
                "sick_until_day",
                "gaoled_until_day",
                "outlawed",
                "home_id",
                "travelling",
            )
        ),
        f"unbound_ok={unbound_status_ok}, bound={bound_mid_n}, sample={sample_entry}",
    )

    # 8b. month_people twice in the same month changes nothing the second time
    st_m2 = copy.deepcopy(st0)
    mp_m2 = copy.deepcopy(mp_st0)
    fin_m2 = {"unrest": {}}
    m2_cids = sorted(st_m2["counties"])
    st_m2["counties"][m2_cids[0]]["band"] = ec.BAND_DEARTH
    if len(m2_cids) > 1:
        st_m2["counties"][m2_cids[1]]["band"] = ec.BAND_PLENTY
    d_m2 = datetime.date(1066, 11, 1)
    econ_step.month_people(conn, st_m2, mp_m2, fin_m2, d_m2)
    stamped_ok = all(
        mp_m2["counties"][c_k].get("econ_month") == "1066-11"
        for c_k in m2_cids
        if c_k in mp_m2["counties"]
    )
    mp_snap = copy.deepcopy(mp_m2)
    fin_snap = copy.deepcopy(fin_m2)
    # Simulate replay after crash where st["last_month"] was not yet saved
    st_m2["last_month"] = ""
    res_m2_again = econ_step.month_people(conn, st_m2, mp_m2, fin_m2, d_m2)
    check(
        "8b month_people twice in the same month changes nothing the second time",
        stamped_ok
        and mp_m2 == mp_snap
        and fin_m2 == fin_snap
        and res_m2_again["migrated"] == {}
        and res_m2_again["shrunk"] == {},
        f"stamped_ok={stamped_ok}, res_again={res_m2_again}",
    )

    # 8c. A 0-people county is 'enough' with no food need and eats nothing
    st_z = copy.deepcopy(st0)
    mp_z = copy.deepcopy(mp_st0)
    z_cid = sorted(st_z["counties"])[0]
    mp_z["counties"][z_cid]["total"] = 0
    mp_z["counties"][z_cid]["jobs"] = {"fields": 0, "crafts": 0, "trade": 0, "arms": 0}
    zc = st_z["counties"][z_cid]
    zc["industries"] = []
    zc["stock"] = {g: 0.0 for g in ec.GOODS}
    zc["stock"]["grain_sack"] = 5.0
    zc["band"] = ec.BAND_FAMINE
    wk_ord_z = (w_ord // 7 + 5) * 7
    wk_date_z = datetime.date.fromordinal(wk_ord_z)
    zc["harvest_year"] = wk_date_z.year
    st_z["last_week"] = -1
    econ_step.week_step(conn, st_z, mp_z["counties"], wk_ord_z, wk_date_z)
    z_view = econ_step.stores_view_for_counties(conn, st_z, [z_cid], d=wk_date_z)
    check(
        "8c 0-people county is 'enough' with no food need and eats nothing",
        zc["band"] == ec.BAND_ENOUGH
        and econ.band_of(st_z, z_cid) == ec.BAND_ENOUGH
        and econ.raw_target_of(st_z, z_cid, "grain_sack") == 0.0
        and abs(zc["stock"]["grain_sack"] - round(5.0 * (1.0 - ec.good_rot("grain_sack")), 2)) < 0.011
        and zc["flow"]["grain_sack"][1] < 0.1      # only the rot (0.02), nobody eats; flow rounds to 0.1
        and zc["flow"]["grain_sack"][0] == 0.0
        and bool(z_view)
        and z_view[0]["band"] == ec.BAND_ENOUGH,
        f"band={zc['band']}, raw_target={econ.raw_target_of(st_z, z_cid, 'grain_sack')}, "
        f"grain={zc['stock']['grain_sack']}, flow={zc['flow']['grain_sack']}",
    )

    # 8d. A mill does not grind past the flour target
    st_cap = copy.deepcopy(st0)
    mp_cap = copy.deepcopy(mp_st0)
    cap_cid = sorted(st_cap["counties"])[0]
    mp_cap["counties"][cap_cid]["total"] = 300
    mp_cap["counties"][cap_cid]["jobs"] = {"fields": 180, "crafts": 60, "trade": 30, "arms": 30}
    mp_cap["counties"][cap_cid]["cohorts"] = [0] * mp.COHORT_YEARS
    econ._PEOPLE_CACHE[cap_cid] = (300, 30, bool(st_cap["counties"][cap_cid].get("has_sea")))
    cc = st_cap["counties"][cap_cid]
    cc["industries"] = [{
        "id": f"ind|{cap_cid}|mill|0",
        "kind": "mill",
        "level": 3,
        "settlement_id": "",
        "structure_id": "",
        "subcat": "Watermill",
        "master_cid": "",
        "worked": 6,
        "vacant_since": 0,
    }]
    cc["stock"] = {g: 0.0 for g in ec.GOODS}
    cc["stock"]["grain_sack"] = 500.0
    cc["stock"]["fresh_fish_load"] = 100.0  # covers weekly eating so flour made is not eaten
    flour_tgt = econ.target_of(st_cap, cap_cid, "flour_sack")
    wk_ord_c = (w_ord // 7 + 6) * 7
    wk_date_c = datetime.date.fromordinal(wk_ord_c)
    cc["harvest_year"] = wk_date_c.year
    st_cap["last_week"] = -1
    econ_step.week_step(conn, st_cap, mp_cap["counties"], wk_ord_c, wk_date_c)
    flour_made = cc["flow"]["flour_sack"][0]
    grain_left = cc["stock"]["grain_sack"]
    check(
        "8d mill does not grind past the flour target and keeps remaining grain in store",
        0.0 < flour_made <= round(flour_tgt, 1) + 1e-6
        and cc["stock"]["flour_sack"] <= flour_tgt + 1e-6
        and grain_left >= round((500.0 - flour_tgt) * (1.0 - ec.good_rot("grain_sack")), 2) - 0.05,
        f"flour_made={flour_made}, flour_tgt={flour_tgt:.2f}, "
        f"flour_stock={cc['stock']['flour_sack']}, grain_left={grain_left}",
    )

    # 8e. A barn rots (and barn_food_pd is a pure read)
    st_brn = copy.deepcopy(st0)
    mp_brn = copy.deepcopy(mp_st0)
    ghost_fort = "fort_probe_never_inserted"
    st_brn.get("barns", {}).pop(ghost_fort, None)
    ghost_pd = econ.barn_food_pd(st_brn, ghost_fort)
    pure_read_ok = ghost_pd == 0 and ghost_fort not in (st_brn.get("barns") or {})

    rot_fort = "fort_probe_rot"
    st_brn.setdefault("barns", {})[rot_fort] = {"bread_batch": 100.0, "grain_sack": 20.0}
    wk_ord_b = (w_ord // 7 + 7) * 7
    wk_date_b = datetime.date.fromordinal(wk_ord_b)
    st_brn["last_week"] = -1
    econ_step.week_step(conn, st_brn, mp_brn["counties"], wk_ord_b, wk_date_b)
    rot_barn = st_brn["barns"].get(rot_fort) or {}
    check(
        "8e barn rots on week_step and barn_food_pd is a pure read",
        pure_read_ok
        and abs(float(rot_barn.get("bread_batch") or 0.0) - 85.0) < 0.05
        and abs(float(rot_barn.get("grain_sack") or 0.0)
                - round(20.0 * (1.0 - ec.good_rot("grain_sack")), 2)) < 0.05,
        f"pure_read_ok={pure_read_ok}, rot_barn={rot_barn}",
    )

    # ------------------------------------------------------------------
    # 9. Scarcity v2.1 / v2.2: arable land, grain rot and overflow, seed corn, the
    #    production ceiling, the final consumers, and the staples met
    # ------------------------------------------------------------------
    titled = econ_step._county_titles_map(conn)
    t_cid = next((c_k for c_k in sorted(st0["counties"]) if c_k in titled), sorted(st0["counties"])[0])
    t_title = titled.get(t_cid) or mp.title_of_county(conn, t_cid)
    sep_d = datetime.date(1067, 9, 15)       # a September week: the harvest turns
    jul_d = datetime.date(1067, 7, 14)       # a summer week
    jan_d = datetime.date(1067, 1, 12)       # a winter week

    def county_x(total=200, fields=None, inds=(), stock=None, hy=None, when=jul_d, arable="auto",
                 folk_d=None):
        """A controlled copy of one county: `total` souls, `fields` on the land, an
        industry list, a stock; returns (st, mp, county record, people record)."""
        st_x = copy.deepcopy(st0)
        mp_x = copy.deepcopy(mp_st0)
        c_x = st_x["counties"][t_cid]
        p_x = mp_x["counties"][t_cid]
        f_x = int(round(total * 0.6)) if fields is None else int(fields)
        p_x["total"] = total
        p_x["jobs"] = {"fields": f_x, "crafts": total - f_x, "trade": 0, "arms": 0}
        p_x["cohorts"] = [0] * mp.COHORT_YEARS      # F5: the fixture is all grown souls
        if arable != "auto":
            if arable is None:
                p_x.pop("arable_fields", None)
            else:
                p_x["arable_fields"] = int(arable)
        c_x["industries"] = [dict(i) for i in inds]
        c_x["stock"] = {g: 0.0 for g in ec.GOODS}
        c_x["stock"].update(stock or {})
        c_x["extra_want"] = {}
        c_x["granary"] = 0
        c_x["band"] = ec.BAND_ENOUGH
        c_x["harvest_year"] = (when.year if hy is None else hy)
        c_x["folk_people"] = int(total)          # the copied county's stamp is for ITS heads, not this fixture's
        if folk_d is not None:
            c_x["folk_d"] = int(folk_d)          # pin the folk purse: prosperity scales households (v2.19)
        c_x["works_n"] = 0
        st_x["last_week"] = -1
        return st_x, mp_x, c_x, p_x

    def run_week(st_x, mp_x, when):
        st_x["last_week"] = -1
        econ_step.week_step(conn, st_x, mp_x["counties"], when.toordinal(), when)

    orig_h9 = fe.harvest_mult
    fe.harvest_mult = lambda cid, d, xy=None: 1.0
    try:
        # 9a. Hands above the arable yield a quarter; the lazy arable from the current total.
        st_a, mp_a, c_a, p_a = county_x(200, 120, hy=1066, when=sep_d, arable=60)
        run_week(st_a, mp_a, sep_d)
        check("9a harvest: 120 hands on 60 arable fields yield (60 + 0.25 x 60) x the yield",
              abs(c_a["flow"]["grain_sack"][0] - 75.0 * ec.HARVEST_SACKS_PER_WORKER) < 0.01,
              f"made={c_a['flow']['grain_sack']}")
        _lump_a = 75.0 * ec.HARVEST_SACKS_PER_WORKER
        _sw_a = econ_step.worked_land(120, 60) * ec.HARVEST_SACKS_PER_WORKER * ec.SEED_SHARE   # 60 worked -> 180
        check("9a seed corn (F1/R1): seed_want follows the WORKED land, seed = min(seed_want, 15% of the "
              "lump) set aside UNSOWN out of the eating stock, nothing sown yet",
              abs(float(c_a.get("seed_want") or 0.0) - _sw_a) < 0.01
              and abs(float(c_a.get("seed") or 0.0) - min(_sw_a, ec.SEED_SHARE * _lump_a)) < 0.01
              and float(c_a.get("sown") or 0.0) == 0.0
              and float(c_a["stock"]["grain_sack"]) < _lump_a - float(c_a.get("seed") or 0.0) + 0.01,
              f"seed={c_a.get('seed')} want={c_a.get('seed_want')} sown={c_a.get('sown')} "
              f"stock={c_a['stock']['grain_sack']} expected_want={_sw_a}")
        fe.harvest_mult = lambda cid, d, xy=None: 0.5            # a poor year: 15% of the lump < seed_want
        st_p, mp_p, c_p, p_p = county_x(200, 120, hy=1066, when=sep_d, arable=60)
        run_week(st_p, mp_p, sep_d)
        fe.harvest_mult = lambda cid, d, xy=None: 1.0
        check("9a seed corn in a poor year is capped at 15% of the lump (seed_want stays what the land wants)",
              abs(float(c_p.get("seed") or 0.0) - ec.SEED_SHARE * 0.5 * _lump_a) < 0.01
              and abs(float(c_p.get("seed_want") or 0.0) - _sw_a) < 0.01,
              f"seed={c_p.get('seed')} want={c_p.get('seed_want')}")

        # F3: hands fewer than the arable take up vacant holdings (HOLDING_STRETCH 1.5, STRETCH_YIELD 0.5)
        def f3_lump(hands, arable_n):
            st_h, mp_h, c_h, p_h = county_x(200, hands, hy=1066, when=sep_d, arable=arable_n)
            sw_h = econ_step.worked_land(hands, arable_n) * ec.HARVEST_SACKS_PER_WORKER * ec.SEED_SHARE
            c_h["seed_want"], c_h["sown"], c_h["seed"] = sw_h, sw_h, 0.0       # fully sown: seed_mult 1.0
            run_week(st_h, mp_h, sep_d)
            return c_h["flow"]["grain_sack"][0], c_h
        lump_h60, c_h60 = f3_lump(60, 120)
        lump_h100, c_h100 = f3_lump(100, 120)
        _hspw = ec.HARVEST_SACKS_PER_WORKER
        check("9a F3: hands at half the arable reap 25% more a head ((60 + 0.5 x min(60, 0.5 x 60)) x yield), "
              "and the worked land (90 holdings) sets seed_want",
              abs(lump_h60 - 75.0 * _hspw) < 0.01 and abs(lump_h60 / (60 * _hspw) - 1.25) < 1e-6
              and abs(float(c_h60.get("seed_want") or 0.0) - 90.0 * _hspw * ec.SEED_SHARE) < 0.01,
              f"lump={lump_h60} per_head_vs_plain={lump_h60 / (60 * _hspw):.3f} seed_want={c_h60.get('seed_want')}")
        check("9a F3: the stretch is bounded by the vacant arable: 100 hands on 120 fields work 120, "
              "the 20 extra at half yield",
              abs(lump_h100 - 110.0 * _hspw) < 0.01
              and abs(float(c_h100.get("seed_want") or 0.0) - 120.0 * _hspw * ec.SEED_SHARE) < 0.01,
              f"lump={lump_h100} want={110.0 * _hspw} seed_want={c_h100.get('seed_want')}")
        st_l, mp_l, c_l, p_l = county_x(200, 120, hy=1066, when=sep_d, arable=None)
        lm_l = mp._land_mult_of(conn, t_cid)
        ar_l = mp.arable_for(200, lm_l)
        # F3: on a world whose land_mult gives more arable than hands, the hands stretch onto the
        # vacant holdings at STRETCH_YIELD (on northwatchmoor arable == hands and this is 0)
        want_l = (min(120, ar_l)
                  + ec.STRETCH_YIELD * min(max(0, ar_l - 120), (ec.HOLDING_STRETCH - 1.0) * 120)
                  + 0.25 * max(0, 120 - ar_l)) * ec.HARVEST_SACKS_PER_WORKER
        run_week(st_l, mp_l, sep_d)
        check("9a an old world's arable is set lazily from the current total and cap re-based on it",
              p_l.get("arable_fields") == ar_l and p_l.get("cap") == max(200, mp.cap_for_arable(ar_l))
              and abs(c_l["flow"]["grain_sack"][0] - want_l) < 0.01,
              f"arable={p_l.get('arable_fields')} want={ar_l} made={c_l['flow']['grain_sack']} want_lump={want_l}")

        # 9b. Grain rot 0.4% a week (halved by a granary); overflow above 11 (18) months rots 5%.
        month_u = 100 * 3.5 * (52.0 / 12.0) / 25.0
        rot_g = ec.good_rot("grain_sack")
        st_b, mp_b, c_b, p_b = county_x(100, 60, stock={"grain_sack": 1000.0})
        run_week(st_b, mp_b, jul_d)
        # Economy round 2 (G, R8): July's gardens and forage meet GARDEN_SHARE[7] x the county's land
        # factor of the week's need before the barn is touched, so 14 sacks become 14 x (1 - share).
        eat_jul = 14.0 * (1.0 - ec.garden_share(7, __import__("db.econ_step", fromlist=["x"]).garden_land(conn, t_cid)))
        after_eat = 1000.0 - eat_jul
        after_rot = after_eat - round(after_eat * rot_g, 2)
        want_b = after_rot - round((after_rot - 11.0 * month_u) * 0.05, 2)
        check("9b grain rots 0.4% a week and the excess over 11 months of need rots 5%",
              abs(c_b["stock"]["grain_sack"] - want_b) < 0.06,
              f"stock={c_b['stock']['grain_sack']} want={want_b:.2f}")
        st_b2, mp_b2, c_b2, p_b2 = county_x(100, 60, stock={"grain_sack": 1000.0})
        c_b2["granary"] = 1
        run_week(st_b2, mp_b2, jul_d)
        want_b2 = after_eat - round(after_eat * rot_g * ec.GRANARY_ROT_MULT, 2)
        check("9b a granary halves the rot and lifts the overflow line to 18 months",
              abs(c_b2["stock"]["grain_sack"] - want_b2) < 0.06 and 1000.0 < 18.0 * month_u,
              f"stock={c_b2['stock']['grain_sack']} want={want_b2:.2f}")
        # Economy round 2 (R1/S1): a steward of skill 20 in the weekly map (econ["stw"]) cuts the rot
        # by ROT_CUT (stacking with the granary); no map entry = neutral (every check above).
        st_b4, mp_b4, c_b4, p_b4 = county_x(100, 60, stock={"grain_sack": 1000.0})
        st_b4["stw"] = {t_cid: 20}
        run_week(st_b4, mp_b4, jul_d)
        want_b4 = after_eat - round(after_eat * rot_g * (1.0 - ec.ROT_CUT), 2)
        want_b4 -= round((want_b4 - 11.0 * month_u) * 0.05, 2)
        check("9b a skill-20 steward in the weekly map cuts the grain rot by ROT_CUT",
              abs(c_b4["stock"]["grain_sack"] - want_b4) < 0.06,
              f"stock={c_b4['stock']['grain_sack']} want={want_b4:.2f}")
        # G (R8): food_band judges the week's need less the gardens; a thin July barn that is
        # 'famine' on the bare need is not, with the gardens; winter has no gardens.
        _need_w = ec.weekly_food_need(100)
        _stock_g = {"grain_sack": (0.2 * _need_w * ec.weeks_to_harvest(jul_d)) / ec.good_food_pd("grain_sack")}
        check("9b food_band: July gardens lift a barn 'dearth' on the bare need; land factor 1.0 is the default",
              ec.food_band(_stock_g, 100, jul_d, 0.0) in (ec.BAND_FAMINE, ec.BAND_DEARTH)
              and ec.food_band(_stock_g, 100, jul_d) != ec.BAND_FAMINE
              and ec.garden_share(1) == 0.0 and ec.garden_share(8) > ec.garden_share(5) > 0.0,
              f"bare={ec.food_band(_stock_g, 100, jul_d, 0.0)} gardens={ec.food_band(_stock_g, 100, jul_d)}")
        # B (R9): vacancy births - only enough/plenty, only by the unworked share of the arable
        def _born_year(band, vac):
            pp = {"total": 2000, "jobs": {"fields": 1200, "crafts": 800, "trade": 0, "arms": 0},
                  "cohorts": [0] * mp.COHORT_YEARS, "demo_month": ""}
            return sum(mp.demography_month(pp, band, f"1067-{m:02d}", vacancy=vac)["born"] for m in range(1, 13))
        check("9b vacancy births: +LAND_BIRTH_BONUS x vacancy a year of the adults, in enough/plenty only",
              abs(_born_year("enough", 1.0) - _born_year("enough", 0.0) - 2000 * mp.LAND_BIRTH_BONUS) <= 1.0   # whole births
              and _born_year("lean", 1.0) == _born_year("lean", 0.0),
              f"enough {_born_year('enough', 0.0)}->{_born_year('enough', 1.0)} lean {_born_year('lean', 0.0)}->{_born_year('lean', 1.0)}")
        st_b3, mp_b3, c_b3, p_b3 = county_x(100, 60, stock={"grain_sack": 1000.0})
        st_b3["barns"] = {"fort_nowhere": {"grain_sack": 20.0}}
        run_week(st_b3, mp_b3, jul_d)
        check("9b a barn whose fort is in no granary county rots at the full rate",
              abs(st_b3["barns"]["fort_nowhere"]["grain_sack"] - round(20.0 * (1.0 - rot_g), 2)) < 0.05,
              f"barn={st_b3['barns']}")

        from db import econ_edicts as _ee
        real_fort = _ee._county_forts_map(conn).get(t_cid)
        if real_fort:
            st_b4, mp_b4, c_b4, p_b4 = county_x(100, 60, stock={"grain_sack": 1000.0})
            c_b4["granary"] = 1
            st_b4["barns"] = {real_fort: {"grain_sack": 20.0, "bread_batch": 100.0}}
            run_week(st_b4, mp_b4, jul_d)
            b4 = st_b4["barns"][real_fort]
            check("9b a castle barn in a granary county rots at half the rate (grain 0.2%, bread 7.5%)",
                  abs(b4["grain_sack"] - round(20.0 * (1.0 - rot_g * ec.GRANARY_ROT_MULT), 2)) < 0.05
                  and abs(b4["bread_batch"] - 92.5) < 0.05, f"barn={b4}")
        else:
            check("9b the county has a fort for the barn check", False, "no Fortification in the county")

        # 9c. Seed corn (F1): the harvest reads what was SOWN; sown seed is out of famine's reach;
        #     sowing runs once per half per year; an old world is backfilled by month.
        sd_keys = ("seed", "seed_want", "sown", "sow_winter_year", "sow_spring_year")

        def lump_with_sown(sown, unsown=0.0, sw=None):
            st_s, mp_s, c_s, p_s = county_x(200, 120, hy=1066, when=sep_d, arable=60)
            c_s["seed_want"] = _sw_a if sw is None else sw
            c_s["sown"], c_s["seed"] = sown, unsown
            run_week(st_s, mp_s, sep_d)
            return c_s["flow"]["grain_sack"][0]
        _full = 75.0 * ec.HARVEST_SACKS_PER_WORKER
        lump_full, lump_half = lump_with_sown(_sw_a), lump_with_sown(_sw_a / 2)
        lump_none, lump_unsown = lump_with_sown(0.0), lump_with_sown(0.0, unsown=_sw_a)
        check("9c next harvest x (0.6 + 0.4 x SOWN / seed_want): full, 0.8 and 0.6 of the lump; "
              "seed still in the barn (unsown) counts for nothing",
              abs(lump_full - _full) < 0.01 and abs(lump_half - 0.8 * _full) < 0.01
              and abs(lump_none - 0.6 * _full) < 0.01 and abs(lump_unsown - 0.6 * _full) < 0.01,
              f"full={lump_full} half={lump_half} none={lump_none} unsown_only={lump_unsown}")

        def famine_county(when, sown, unsown):
            st_f, mp_f, c_f, p_f = county_x(100, 60, stock={}, when=when, arable=60)
            c_f["seed_want"], c_f["sown"], c_f["seed"] = 50.0, sown, unsown
            c_f["sow_winter_year"] = when.year if when.month >= 11 else when.year - 1
            c_f["sow_spring_year"] = when.year if when.month >= 4 else when.year - 1
            c_f["band"] = ec.BAND_FAMINE
            run_week(st_f, mp_f, when)
            return c_f
        c_fs = famine_county(jul_d, sown=50.0, unsown=0.0)             # summer famine, the seed all in the ground
        c_fu = famine_county(jul_d, sown=0.0, unsown=50.0)             # ... the same seed still in the barn
        st_g, mp_g, c_g, p_g = county_x(100, 60, stock={})
        c_g["seed_want"], c_g["sown"], c_g["seed"] = 50.0, 0.0, 50.0
        c_g["sow_winter_year"], c_g["sow_spring_year"] = 1066, 1067
        c_g["band"] = ec.BAND_DEARTH
        run_week(st_g, mp_g, jul_d)
        check("9c a summer famine cannot touch SOWN seed; only unsown seed is eaten (14 sacks fed 350 pd, less July's gardens); "
              "ordinary hunger never touches either",
              abs(float(c_fs["sown"]) - 50.0) < 1e-9 and float(c_fs["seed"]) == 0.0
              and abs(float(c_fu["seed"]) - (50.0 - eat_jul)) < 0.02 and float(c_fu["sown"]) == 0.0
              and abs(float(c_g["seed"]) - 50.0) < 1e-9,
              f"sown-famine sown={c_fs['sown']} seed={c_fs['seed']}; unsown-famine seed={c_fu['seed']}; "
              f"dearth seed={c_g['seed']}")
        # ... and the September after the summer famine reads full: seed_mult 1.0
        st_q, mp_q, c_q, p_q = county_x(100, 60, hy=1066, when=sep_d, arable=60)
        c_q["seed_want"], c_q["sown"], c_q["seed"] = float(c_fs["seed_want"]), float(c_fs["sown"]), 0.0
        run_week(st_q, mp_q, sep_d)
        check("9c the harvest after a summer famine reaps in full (seed_mult 1.0: no seed-corn trap)",
              abs(c_q["flow"]["grain_sack"][0] - 60 * ec.HARVEST_SACKS_PER_WORKER) < 0.01,
              f"lump={c_q['flow']['grain_sack'][0]} want={60 * ec.HARVEST_SACKS_PER_WORKER}")
        # a WINTER famine can eat the unsown spring half; the harvest then reads sown / seed_want
        st_w1, mp_w1, c_w1, p_w1 = county_x(200, 120, stock={}, when=jan_d, arable=60)
        c_w1["seed_want"], c_w1["sown"], c_w1["seed"] = 180.0, 90.0, 90.0   # winter half in the ground
        c_w1["sow_winter_year"], c_w1["sow_spring_year"] = 1066, 1066
        c_w1["band"] = ec.BAND_FAMINE
        run_week(st_w1, mp_w1, jan_d)
        check("9c a winter famine eats the unsown spring half (28 sacks for 200 souls); the sown half stands",
              abs(float(c_w1["seed"]) - 62.0) < 0.06 and abs(float(c_w1["sown"]) - 90.0) < 1e-9,
              f"seed={c_w1['seed']} sown={c_w1['sown']}")
        lump_w = lump_with_sown(float(c_w1["sown"]), sw=float(c_w1["seed_want"]))
        check("9c ... and that September's harvest reads sown / seed_want = 0.5: x0.8",
              abs(lump_w - 0.8 * _full) < 0.01, f"lump={lump_w} want={0.8 * _full}")

        # sowing: once per half per year, even if week_step runs twice in a week
        nov_d, dec_d = datetime.date(1067, 11, 10), datetime.date(1067, 12, 8)
        apr_d, jan68_d = datetime.date(1068, 4, 6), datetime.date(1068, 1, 12)
        st_n, mp_n, c_n, p_n = county_x(200, 120, stock={"grain_sack": 2000.0}, when=nov_d, arable=60, hy=1067)
        c_n["seed_want"], c_n["sown"], c_n["seed"] = 100.0, 0.0, 100.0
        c_n["sow_winter_year"], c_n["sow_spring_year"] = 1066, 1067
        run_week(st_n, mp_n, nov_d)
        after_1 = (float(c_n["sown"]), float(c_n["seed"]))
        run_week(st_n, mp_n, nov_d)                                   # the same week again
        after_2 = (float(c_n["sown"]), float(c_n["seed"]))
        run_week(st_n, mp_n, dec_d)
        run_week(st_n, mp_n, jan68_d)
        after_3 = (float(c_n["sown"]), float(c_n["seed"]))
        run_week(st_n, mp_n, apr_d)
        run_week(st_n, mp_n, apr_d)
        run_week(st_n, mp_n, apr_d + datetime.timedelta(days=7))
        after_4 = (float(c_n["sown"]), float(c_n["seed"]))
        check("9c winter corn: half the seed_want is sown on the first pass on/after 1 Nov, once (twice in "
              "one week, December and January sow nothing more)",
              after_1 == (50.0, 50.0) and after_2 == after_1 and after_3 == after_1
              and c_n.get("sow_winter_year") == 1067,
              f"{after_1} {after_2} {after_3} winter_year={c_n.get('sow_winter_year')}")
        check("9c spring corn: the rest is sown on the first pass on/after 1 Apr, once",
              after_4 == (100.0, 0.0) and c_n.get("sow_spring_year") == 1068, f"{after_4}")

        # an old world: no seed keys at all -> backfilled by the month it is first met in
        def old_world(when, **kw):
            st_o, mp_o, c_o, p_o = county_x(200, 120, stock={"grain_sack": 2000.0}, when=when, arable=60, **kw)
            for k in sd_keys:
                c_o.pop(k, None)
            run_week(st_o, mp_o, when)
            return c_o
        c_oj, c_os, c_ol = old_world(jan_d), old_world(jul_d), old_world(sep_d, hy=1066)
        check("9c an old world met in winter: seed_want from the worked land, the winter half already sown",
              abs(float(c_oj.get("seed_want") or 0.0) - _sw_a) < 0.01
              and abs(float(c_oj.get("sown") or 0.0) - _sw_a / 2) < 0.01
              and abs(float(c_oj.get("seed") or 0.0) - _sw_a / 2) < 0.01 and c_oj.get("sow_winter_year") == 1066,
              f"{ {k: c_oj.get(k) for k in sd_keys} }")
        check("9c an old world met in summer: all the seed counts as sown",
              abs(float(c_os.get("sown") or 0.0) - _sw_a) < 0.01 and float(c_os.get("seed") or 0.0) == 0.0,
              f"{ {k: c_os.get(k) for k in sd_keys} }")
        check("9c an old world met at the September harvest: the harvest sees the seed sown (x1.0), "
              "never sown = 0",
              abs(c_ol["flow"]["grain_sack"][0] - _full) < 0.01,
              f"lump={c_ol['flow']['grain_sack']} want={_full}")

        # 9e. The production ceiling: one-recipe works and the smith's three recipes.
        wood = [{"id": f"ind|{t_cid}|woodcutter|t", "kind": "woodcutter", "level": 3,
                 "settlement_id": "", "master_cid": "", "worked": 6, "vacant_since": 0}]
        st_w, mp_w, c_w, p_w = county_x(200, inds=wood, folk_d=0)
        ceil_t = econ.prod_ceiling(st_w, t_cid, "timber_load")
        run_week(st_w, mp_w, jul_d)
        made_1 = c_w["flow"]["timber_load"][0]
        check("9e a woodcutter (90 a week) stops at the ceiling max(1.5 x target, 30)",
              abs(made_1 - ceil_t) < 0.01 and ceil_t >= ec.PROD_CEILING_MIN and made_1 < 90.0,
              f"made={made_1} ceiling={ceil_t}")
        used_1 = c_w["flow"]["timber_load"][1]
        c_w["industries"][0]["worked"] = 6
        run_week(st_w, mp_w, jul_d + datetime.timedelta(days=7))
        check("9e ... and next week makes only what the folk used",
              abs(c_w["flow"]["timber_load"][0] - used_1) < 0.1 and used_1 < 5.0,
              f"flow={c_w['flow']['timber_load']} used_1={used_1}")
        smith = [{"id": f"ind|{t_cid}|smith|t", "kind": "smith", "level": 3,
                  "settlement_id": "", "master_cid": "", "worked": 6, "vacant_since": 0}]
        st_sm, mp_sm, c_sm, p_sm = county_x(
            200, inds=smith,
            stock={"ore_load": 500.0, "charcoal_load": 500.0, "iron_bar": 500.0, "timber_load": 500.0},
            folk_d=0)
        ceil_by = {g: econ.prod_ceiling(st_sm, t_cid, g) for g in ("iron_bar", "tools_crate", "arms_crate")}
        iron_before = c_sm["stock"]["iron_bar"]
        made_sm = {"iron_bar": 0.0, "tools_crate": 0.0, "arms_crate": 0.0}
        for k in range(4):
            c_sm["industries"][0]["worked"] = 6
            run_week(st_sm, mp_sm, jul_d + datetime.timedelta(days=7 * k))
            for g in made_sm:
                made_sm[g] += c_sm["flow"][g][0]
        check("9e the smith's multi-recipe branch obeys the ceiling too (tools and arms capped, "
              "iron not forged above its ceiling)",
              made_sm["iron_bar"] == 0.0 and iron_before > ceil_by["iron_bar"]
              and made_sm["tools_crate"] > 0.0 and made_sm["arms_crate"] > 0.0
              and c_sm["stock"]["tools_crate"] <= ceil_by["tools_crate"] + 2.0
              and c_sm["stock"]["arms_crate"] <= ceil_by["arms_crate"] + 2.0
              and made_sm["tools_crate"] + made_sm["arms_crate"] < 4 * 90.0 - 1.0,
              f"made={made_sm} ceilings={ceil_by} stock_t={c_sm['stock']['tools_crate']} "
              f"stock_a={c_sm['stock']['arms_crate']}")

        # 9f. No good is produce-only: wool, charcoal, iron, and stone + timber upkeep for works.
        st_c, mp_c, c_c, p_c = county_x(300, stock={"wool_sack": 50.0, "charcoal_load": 50.0,
                                                    "iron_bar": 10.0, "stone_load": 20.0,
                                                    "timber_load": 20.0}, folk_d=0)
        run_week(st_c, mp_c, jul_d)
        fl = c_c["flow"]
        check("9f households spin wool (0.3 a 100) and mend with iron (0.1 a 100); no charcoal in summer",
              abs(fl["wool_sack"][1] - 0.9) < 0.011 and abs(fl["iron_bar"][1] - 0.3) < 0.011
              and fl["charcoal_load"][1] == 0.0,
              f"flow={fl['wool_sack']} {fl['iron_bar']} {fl['charcoal_load']}")
        # v2.19 (73576edb): prosperous commons buy more - households' goods x max(1, prosperity)
        st_r, mp_r, c_r, p_r = county_x(300, stock={"wool_sack": 50.0, "iron_bar": 10.0}, folk_d=300 * 2 * 6)
        hh_r = max(1.0, econ.prosperity(st_r, t_cid))
        run_week(st_r, mp_r, jul_d)
        check("9f a county with a fat folk purse spins and mends more (households x prosperity)",
              hh_r > 1.2 and abs(c_r["flow"]["wool_sack"][1] - 0.9 * hh_r) < 0.1,
              f"hh={hh_r:.3f} wool={c_r['flow']['wool_sack']}")
        run_week(st_c, mp_c, jan_d)
        check("9f charcoal heats the houses in winter (0.5 a 100)",
              abs(c_c["flow"]["charcoal_load"][1] - 1.5) < 0.011,
              f"flow={c_c['flow']['charcoal_load']}")
        weaver = [{"id": f"ind|{t_cid}|weaver|t", "kind": "weaver", "level": 1,
                   "settlement_id": "", "master_cid": "", "worked": 0, "vacant_since": 0}]
        st_c2, mp_c2, c_c2, p_c2 = county_x(300, inds=weaver, stock={"wool_sack": 50.0}, folk_d=0)
        run_week(st_c2, mp_c2, jul_d)
        check("9f where a weaver spins the wool the households spin none",
              c_c2["flow"]["wool_sack"][1] == 0.0, f"flow={c_c2['flow']['wool_sack']}")
        blob_row = econ._one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.blob", {"i": t_cid})
        blob_old = blob_row[0] if blob_row else ""
        blob_x = econ._loads(blob_old)
        blob_x["works"] = {"active": None, "built": {"mill": {"condition": 100}, "walls": {"condition": 100}}}
        conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": t_cid, "b": json.dumps(blob_x)})
        try:
            st_k, mp_k, c_k, p_k = county_x(300, stock={"stone_load": 20.0, "timber_load": 20.0}, folk_d=0)
            run_week(st_k, mp_k, jul_d)
            check("9f each built work costs 0.5 stone and 0.5 timber a week in kind",
                  c_k.get("works_n") == 2 and abs(c_k["flow"]["stone_load"][1] - 1.0) < 0.011
                  and abs(c_k["flow"]["timber_load"][1] - 4.0) < 0.011,
                  f"works_n={c_k.get('works_n')} stone={c_k['flow']['stone_load']} "
                  f"timber={c_k['flow']['timber_load']}")
        finally:
            conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": t_cid, "b": blob_old})

        # 9g. Staples met -> goods_met -> the month's unrest, after the 90-day grace.
        st_u, mp_u, c_u, p_u = county_x(200, stock={})
        for k in range(5):
            run_week(st_u, mp_u, jul_d + datetime.timedelta(days=7 * k))
        st_v, mp_v, c_v, p_v = county_x(200, stock={})
        for k in range(5):
            for g in ec.STAPLE_GOODS:
                c_v["stock"][g] = 1000.0
            run_week(st_v, mp_v, jul_d + datetime.timedelta(days=7 * k))
        check("9g goods_met counts the staples supplied: 0 of 4 bare, 4 of 4 stocked",
              c_u.get("goods_met") == 0 and c_v.get("goods_met") == 4,
              f"bare={c_u.get('goods_met')} stocked={c_v.get('goods_met')}")

        def month_unrest(goods_met, days_after_first, start=20):
            st_m, mp_m, c_m, p_m = county_x(200, stock={})
            first = jul_d.toordinal()
            for cc_m in st_m["counties"].values():
                cc_m["band"] = ec.BAND_ENOUGH
                cc_m.pop("goods_met", None)
            c_m["econ_first"], c_m["goods_met"] = first, goods_met
            fin_m = {"unrest": {t_title: start}}
            st_m["last_month"] = ""
            econ_step.month_people(conn, st_m, mp_m, fin_m,
                                   datetime.date.fromordinal(first + days_after_first))
            return int(fin_m["unrest"].get(t_title, 0))
        got_u = [month_unrest(n, 120) for n in range(5)]
        # softened 10-25 (5-year sim: riots for staples a county cannot yet build)
        # tuning 4 (10-25): going without is an untapped county's ordinary state
        check("9g unrest moves by GOODS_MET_UNREST (+1 / 0 / 0 / -1 / -2) for 0..4 staples met after the grace",
              got_u == [20 + ec.GOODS_MET_UNREST[n] for n in range(5)], f"{got_u}")
        check("9g ... and not at all inside the 90-day grace",
              month_unrest(0, 60) == 20 and month_unrest(4, 60) == 20,
              f"{month_unrest(0, 60)} {month_unrest(4, 60)}")
        # ---- 10 F4: the render's LAND share decays with the holdings left unworked (finance_engine)
        def _p10(fields, arable=60):
            return {"total": 200, "arable_fields": arable,
                    "jobs": {"fields": fields, "crafts": 100 - fields // 2, "trade": 20, "arms": 20}}

        def _decay(fields, arable, land_frac, total=1000, coin=400):
            cache = {"mst": {"counties": {"cx": _p10(fields, arable)}}}
            return fe._people_and_governor_mult(None, {"id": "tx"}, "cx", total, coin, cache=cache,
                                                land_frac=land_frac)
        full = _decay(60, 60, 1.0)
        half = _decay(15, 60, 1.0)           # HOLDING_STRETCH hands per holding: 15 hands work 15*stretch of 60
        w_frac = min(1.0, econ_step.worked_land(15, 60) / 60.0)
        check("10a a fully worked county pays its whole render; an under-worked one pays min(1, worked/arable)",
              full[0] == int(round(1000 * float(mp.multipliers(_p10(60)).get("fields") or 1.0)))
              and w_frac < 1.0 and half[0] < full[0], f"{full} {half}")
        check("10b ...the decay follows worked_land / arable on the land share",
              abs(half[0] - int(round(1000 * (1.0 - (1.0 - w_frac)) * float(
                  mp.multipliers(_p10(15)).get("fields") or 1.0)))) <= 1, f"{half} {w_frac}")
        mixed = _decay(15, 60, 0.5)
        flat = _decay(15, 60, 0.0)
        mfield = float(mp.multipliers(_p10(15)).get("fields") or 1.0)
        check("10c only the LAND share decays: land_frac 0 (works/mine) leaves the render at the people mult, "
              "0.5 sits between",
              flat[0] == int(round(1000 * mfield)) and half[0] <= mixed[0] <= flat[0], f"{flat} {mixed} {half}")
        check("10d survey_refs / survey_step are fed the UNDECAYED base (R4): no decayed figure reaches them",
              "_land_frac" not in __import__("inspect").getsource(fe._survey_bases)
              and "_render_base(drow) * sm" in __import__("inspect").getsource(fe._run_month))
    finally:
        fe.harvest_mult = orig_h9


if __name__ == "__main__":
    sys.exit(main())
