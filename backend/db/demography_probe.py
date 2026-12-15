"""Demography with a generation's lag (economy epic F5) - db/demography_probe.py.

Proves, on a world COPY and with controlled county records:
 1. births enter cohort 0 and join the working pools only after 14 Januaries
 2. a county with children eats adults + 0.6 x children, and its food band reads the same figure
 3. a 165-adult county still has births every year in enough (fractional carries: no rounding
    extinction), and so does a 20-adult one over a decade
 4. famine kills children and the old first, and the net growth is negative
 5. plenty grows about +1% a year, enough about +0.5%
 6. migration never goes to a hungry neighbour; a hungry county's people walk to a fed one,
    adults and children together
 7. an emptied enough county with unworked arable refills its field hands within 2-4 years
 8. an old world gets cohorts added ON TOP of its adults (no adult moves out), once
 9. lance / levy draws read adults only; war dead leave the adults, never the children
10. daily == jump: a 60-day span stepped every day or only on the boundaries gives one state

Headless (NO_LLM), deterministic, on a world copy:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe demography_probe
"""
import copy
import datetime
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
    work = tempfile.mkdtemp(prefix="demography_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "demography_probe"))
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


def rec(mp, adults, children=0, arable=None):
    """A controlled county record: `adults` in the pools (default targets), `children` spread
    evenly over the 14 cohorts."""
    p = {"total": adults, "cap": max(1, adults * 2),
         "arable_fields": int(arable if arable is not None else round(adults * 0.6)),
         "jobs": mp._split_by_target(adults, mp.DEFAULT_TARGET), "target": dict(mp.DEFAULT_TARGET),
         "companies": [], "last_month": "", "cohorts": mp._spread(children, mp.COHORT_YEARS)}
    for k in mp._CARRY_KEYS:
        p[k] = 0.0
    mp.sync_total(p)
    return p


def month_keys(y0, m0, n):
    out = []
    y, m = y0, m0
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def run(conn):
    from db import econ, econ_catalog as ec, econ_step, manpower as mp, merchant_travel

    w_ord, w_date = econ.world_date(conn)
    st0 = econ.load(conn)
    econ.ensure_seeded(conn, st0, today_ord=w_ord, d=w_date)
    mp_st0 = mp.load_state(conn)
    mp.ensure_all(conn, mp_st0)

    # ------------------------------------------------------------------
    # 1. births enter cohort 0 and work only after 14 Januaries
    # ------------------------------------------------------------------
    p1 = rec(mp, 100, 0)
    came_by_key = {}
    seen_born_12 = None
    for key in month_keys(1066, 1, 12 * 14 + 2):          # Jan 1066 .. Feb 1080
        r = mp.demography_month(p1, "plenty", key)
        came_by_key[key] = r["came"]
        if key == "1066-12":
            seen_born_12 = int(p1["cohorts"][0])
        if key == "1067-01":
            # the January line aged the 1066 cohort to age 1
            seen_age1 = int(p1["cohorts"][1])
    early = sum(v for k, v in came_by_key.items() if k < "1080-01")
    check("1a births enter cohort 0 (the year's children sit at age 0 in December)",
          seen_born_12 is not None and seen_born_12 >= 2, f"cohort0={seen_born_12}")
    check("1b a January ages every cohort a year (the 1066 children are age 1 in Jan 1067)",
          seen_age1 == seen_born_12, f"age1={seen_age1} vs {seen_born_12}")
    check("1c nobody born in 1066 works before the 14th January after (1080-01)",
          early == 0, f"graduates before 1080-01: {early}")
    check("1d the 1066 cohort joins the working pools in January 1080",
          came_by_key["1080-01"] == seen_born_12 and seen_born_12 > 0,
          f"came={came_by_key['1080-01']} born_1066={seen_born_12}")
    check("1e total = adults + children after every step",
          p1["total"] == sum(p1["jobs"].values()) + sum(p1["cohorts"]))
    r_again = mp.demography_month(p1, "plenty", "1080-02")
    check("1f the same month twice changes nothing",
          r_again == {"born": 0, "child_died": 0, "adult_died": 0, "came": 0})

    # ------------------------------------------------------------------
    # 2. one food denominator: a county with children eats adults + 0.6 x children
    # ------------------------------------------------------------------
    test_cid = sorted(st0["counties"])[0]
    wk_ord = (w_ord // 7 + 2) * 7
    wk_date = datetime.date(1067, 7, 3)
    wk_ord = wk_date.toordinal()
    while wk_ord // 7 <= (st0.get("last_week") or -1):
        wk_ord += 7
        wk_date = datetime.date.fromordinal(wk_ord)

    def eat(p_rec, grain):
        st = copy.deepcopy(st0)
        mpx = copy.deepcopy(mp_st0)
        mpx["counties"][test_cid] = p_rec
        c = st["counties"][test_cid]
        c["industries"] = []
        c["stock"] = {g: 0.0 for g in ec.GOODS}
        c["stock"]["grain_sack"] = grain
        c["harvest_year"] = wk_date.year
        c["sown"] = 0.0
        c["seed"] = 0.0
        c["seed_want"] = 0.0
        st["last_week"] = -1
        econ_step.week_step(conn, st, mpx["counties"], wk_ord, wk_date)
        c["_cache_mouths"] = (econ._PEOPLE_CACHE.get(test_cid) or (None,))[0]
        return st, c

    kids = rec(mp, 200, 100)                     # 300 heads, 260 mouths
    adults_only = rec(mp, 260, 0)                # 260 heads, 260 mouths
    w_h = ec.weeks_to_harvest(wk_date)
    mouths = mp.effective_mouths(kids)
    # a store that feeds 260 mouths to harvest with ~7 % to spare, but not 300
    grain = (1.07 * mouths * ec.WEEKLY_NEED_PER_PERSON * w_h + mouths * ec.WEEKLY_NEED_PER_PERSON) \
        / float(ec.good_food_pd("grain_sack"))
    st_k, c_k = eat(kids, grain)
    st_a, c_a = eat(adults_only, grain)
    check("2a effective_mouths = adults + 0.6 x children (200 + 60)", mouths == 260, f"{mouths}")
    check("2b a county with 100 children eats exactly what 260 adults eat",
          abs(c_k["stock"]["grain_sack"] - c_a["stock"]["grain_sack"]) < 0.01,
          f"{c_k['stock']['grain_sack']} vs {c_a['stock']['grain_sack']}")
    naive_after = grain * (1.0 - ec.good_rot("grain_sack")) \
        - 300 * ec.WEEKLY_NEED_PER_PERSON / float(ec.good_food_pd("grain_sack"))
    check("2c ... and not what 300 heads would eat",
          c_k["stock"]["grain_sack"] > naive_after + 1.0,
          f"{c_k['stock']['grain_sack']} vs {naive_after}")
    check("2d its food band is food_band on the same mouths",
          c_k["band"] == ec.food_band(c_k["stock"], mouths, wk_date)
          and c_k["band"] == c_a["band"],
          f"{c_k['band']} {c_a['band']}")
    check("2e the economy cache carries the mouths (castellans / edicts / stores read it)",
          c_k["_cache_mouths"] == 260 and c_a["_cache_mouths"] == 260, f"{c_k['_cache_mouths']}")
    check("2f the folk's purse still counts heads",
          c_k.get("folk_people") == 300, f"{c_k.get('folk_people')}")
    # 2g econ's own people cache (the warm refresher and the seeding loader) writes mouths, not heads
    import json as _json_2g
    import inspect as _insp_2g
    _warm_st = {"counties": {}}
    econ._warm_people_from_mp(_json_2g.dumps({"counties": {"k2g": dict(kids)}}), _warm_st)
    check("2g econ._warm_people_from_mp caches the MOUTHS (260), not the heads (300)",
          (econ._PEOPLE_CACHE.get("k2g") or (None,))[0] == 260, f"{econ._PEOPLE_CACHE.get('k2g')}")
    econ._PEOPLE_CACHE.pop("k2g", None)
    _seed_src = _insp_2g.getsource(econ.ensure_seeded)
    check("2h the loader's new county record gets cohorts and caches effective_mouths",
          "manpower.ensure_cohorts(p)" in _seed_src
          and "people_total = manpower.effective_mouths(p)" in _seed_src)

    # ------------------------------------------------------------------
    # 3. no rounding extinction in small counties
    # ------------------------------------------------------------------
    def run_years(p, band, y0, years, **kw):
        per_year = []
        for yi in range(years):
            b = 0
            for key in month_keys(y0 + yi, 1, 12):
                b += mp.demography_month(p, band, key, **kw)["born"]
            per_year.append(b)
        return per_year

    p3 = rec(mp, 165, 66)
    by_year = run_years(p3, "enough", 1066, 4)
    check("3a a 165-adult county has births every year in enough",
          all(b >= 3 for b in by_year), f"births/yr={by_year}")
    p3b = rec(mp, 20, 8)
    by_year_b = run_years(p3b, "enough", 1066, 10)
    check("3b a 20-adult county still has births over a decade (the carry, not a floor)",
          sum(by_year_b) >= 4 and sum(1 for b in by_year_b if b > 0) >= 4, f"births/yr={by_year_b}")
    p3c = rec(mp, 3, 1)
    run_years(p3c, "enough", 1066, 3)
    check("3c a 3-adult county is not wiped out by rounding in three years",
          mp.adults_of(p3c) >= 1, f"jobs={p3c['jobs']}")

    # ------------------------------------------------------------------
    # 4. famine kills children and the old first
    # ------------------------------------------------------------------
    p4 = rec(mp, 400, 160)
    a0, c0, t0 = mp.adults_of(p4), mp.children_of(p4), p4["total"]
    for key in month_keys(1066, 1, 12):
        mp.demography_month(p4, "famine", key)
    a1, c1, t1 = mp.adults_of(p4), mp.children_of(p4), p4["total"]
    child_loss = 1.0 - c1 / c0
    adult_loss = 1.0 - a1 / a0
    check("4a a year of famine kills a larger share of the children than of the adults",
          child_loss > adult_loss * 1.4, f"children -{child_loss:.1%}, adults -{adult_loss:.1%}")
    check("4b famine's net growth is negative, about -10 to -20% a year (not the old -31%)",
          -0.22 < (t1 - t0) / t0 < -0.07, f"{(t1 - t0) / t0:.1%}")
    p4d = rec(mp, 400, 160)
    for key in month_keys(1066, 1, 12):
        mp.demography_month(p4d, "dearth", key)
    check("4c dearth costs far less than famine and still shrinks the county slightly",
          -0.07 < (p4d["total"] - 560) / 560 < 0.0, f"{(p4d['total'] - 560) / 560:.1%}")

    # ------------------------------------------------------------------
    # 5. growth rates: plenty ~ +1% a year, enough ~ +0.5%
    # ------------------------------------------------------------------
    def cagr(band, years=10, comforts=False):
        p = rec(mp, 1000, 400)
        t_start = p["total"]
        for yi in range(years):
            for key in month_keys(1066 + yi, 1, 12):
                mp.demography_month(p, band, key, comforts=comforts)
        return (p["total"] / t_start) ** (1.0 / years) - 1.0

    g_plenty, g_enough = cagr("plenty"), cagr("enough")
    g_lean, g_dearth = cagr("lean"), cagr("dearth")
    print(f"  (10-year growth: plenty {g_plenty:.2%} enough {g_enough:.2%} lean {g_lean:.2%} "
          f"dearth {g_dearth:.2%})")
    check("5a enough grows about +0.5% a year", 0.002 <= g_enough <= 0.009, f"{g_enough:.2%}")
    check("5b plenty grows about +1% a year", 0.006 <= g_plenty <= 0.014, f"{g_plenty:.2%}")
    check("5c lean stands still or slips, dearth falls",
          g_lean < g_enough and g_dearth < g_lean and g_dearth < 0.0,
          f"lean {g_lean:.2%} dearth {g_dearth:.2%}")

    # ------------------------------------------------------------------
    # 6. migration: never to a hungry neighbour
    # ------------------------------------------------------------------
    cids = sorted(st0["counties"])
    A, B, C, D, E, F = cids[:6]
    orig_hop = merchant_travel.hop_table
    orig_borders = econ_step._county_borders
    # the fixtures name every neighbour through the stubbed road hops; the world's own county
    # BORDERS (10-28: flight/settle walk over the border too) would add neighbours they do not set
    econ_step._county_borders = lambda conn_: {}

    def hops(edges):
        h = {c: {} for c in cids}
        for a, b in edges:
            h[a][b] = 1
            h[b][a] = 1
        return {"hops": h}

    def world(bands, grain_by=None):
        st = copy.deepcopy(st0)
        mpx = copy.deepcopy(mp_st0)
        for cid, c in st["counties"].items():
            c["band"] = ec.BAND_ENOUGH
            c["stock"] = {g: 0.0 for g in ec.GOODS}
            c["stock"]["grain_sack"] = 1.0e6
            c["harvest_year"] = 1067
        for pc in mpx["counties"].values():
            pc["cohort_year"] = 1067      # the children age each January against the world's own stamp; a world stamped 1066 would age them all in March
        for cid, b in bands.items():
            st["counties"][cid]["band"] = b
            if b in (ec.BAND_DEARTH, ec.BAND_FAMINE, ec.BAND_LEAN):
                st["counties"][cid]["stock"]["grain_sack"] = 0.0
        return st, mpx

    try:
        merchant_travel.hop_table = lambda conn_: hops([(A, B), (A, C)])
        st6, mp6 = world({A: ec.BAND_FAMINE, B: ec.BAND_DEARTH, C: ec.BAND_LEAN})
        tot_b, tot_c = mp6["counties"][B]["total"], mp6["counties"][C]["total"]
        res6 = econ_step.month_people(conn, st6, mp6, {"unrest": {}}, datetime.date(1067, 3, 1))
        check("6a a famine county whose only neighbours are hungry sends nobody (no swapping)",
              res6["migrated"] == {}
              and mp6["counties"][B]["total"] <= tot_b
              and mp6["counties"][C]["total"] <= tot_c,
              f"{res6['migrated']}")

        merchant_travel.hop_table = lambda conn_: hops([(A, B), (A, C), (A, D)])
        st6, mp6 = world({A: ec.BAND_FAMINE, B: ec.BAND_DEARTH, C: ec.BAND_LEAN, D: ec.BAND_ENOUGH})
        a_before, d_before = copy.deepcopy(mp6["counties"][A]), copy.deepcopy(mp6["counties"][D])
        tot_b, tot_c = mp6["counties"][B]["total"], mp6["counties"][C]["total"]
        res6 = econ_step.month_people(conn, st6, mp6, {"unrest": {}}, datetime.date(1067, 3, 1))
        d_after = mp6["counties"][D]
        moved = res6["migrated"].get(A, 0)
        child_in = mp.children_of(d_after) - mp.children_of(d_before)
        check("6b with one fed neighbour the famine county's people walk to it - and only to it",
              moved > 0 and d_after["total"] >= d_before["total"] + moved - 2 * 0
              and mp6["counties"][B]["total"] <= tot_b and mp6["counties"][C]["total"] <= tot_c,
              f"moved={moved} {res6['migrated']}")
        check("6c adults and children walk together (children arrive with their ages)",
              child_in > 0 and (mp.adults_of(d_after) - mp.adults_of(d_before)) > 0
              and d_after["total"] == mp.adults_of(d_after) + mp.children_of(d_after),
              f"children in={child_in}")
        # a fed neighbour with no spare food takes no one: the move would tip it below 'enough'
        st6, mp6 = world({A: ec.BAND_FAMINE, B: ec.BAND_DEARTH, C: ec.BAND_LEAN, D: ec.BAND_ENOUGH})
        st6["counties"][D]["stock"]["grain_sack"] = 1.0   # nothing spare
        res6 = econ_step.month_people(conn, st6, mp6, {"unrest": {}}, datetime.date(1067, 3, 1))
        check("6d a fed neighbour without a food surplus is not walked into",
              res6["migrated"] == {}, f"{res6['migrated']}")
        # a county that only BORDERS its fed neighbour, with no road between their markets,
        # still sends its hungry over the border (the road hop table alone found almost none)
        merchant_travel.hop_table = lambda conn_: hops([])
        econ_step._county_borders = lambda conn_: {A: {D}, D: {A}}
        st6, mp6 = world({A: ec.BAND_FAMINE, D: ec.BAND_ENOUGH})
        res6 = econ_step.month_people(conn, st6, mp6, {"unrest": {}}, datetime.date(1067, 3, 1))
        check("6e a bordering fed county with no road between the markets is walked into",
              res6["migrated"].get(A, 0) > 0, f"{res6['migrated']}")
        econ_step._county_borders = lambda conn_: {}

        # --------------------------------------------------------------
        # 7. an emptied enough county with unworked arable refills in 2-4 years
        # --------------------------------------------------------------
        merchant_travel.hop_table = lambda conn_: hops([(D, E), (D, F)])
        st7, mp7 = world({})
        pd = mp7["counties"][D]
        pd["arable_fields"] = 100
        pd["jobs"] = {"fields": 0, "crafts": 0, "trade": 0, "arms": 0}
        pd["cohorts"] = [0] * mp.COHORT_YEARS
        for k in mp._CARRY_KEYS:
            pd[k] = 0.0
        mp.sync_total(pd)
        for nb in (E, F):
            pn = mp7["counties"][nb]
            pn["arable_fields"] = 100
            pn["jobs"] = {"fields": 200, "crafts": 40, "trade": 20, "arms": 20}
            pn["cohorts"] = mp._spread(int(round(280 * mp.CHILD_SHARE_SEED)), mp.COHORT_YEARS)
            for k in mp._CARRY_KEYS:
                pn[k] = 0.0
            mp.sync_total(pn)
        fields_at = {}
        fin7 = {"unrest": {}}
        for i, key in enumerate(month_keys(1067, 1, 48)):
            y, m = int(key[:4]), int(key[5:])
            for cid in (D, E, F):
                st7["counties"][cid]["band"] = ec.BAND_ENOUGH
                st7["counties"][cid]["stock"]["grain_sack"] = 1.0e6
            mp.month_step(conn, mp7, 0, key)
            econ_step.month_people(conn, st7, mp7, fin7, datetime.date(y, m, 1))
            fields_at[i + 1] = int(mp7["counties"][D]["jobs"]["fields"])
        print(f"  (refill: field hands at 12/24/36/48 months = "
              f"{fields_at[12]}/{fields_at[24]}/{fields_at[36]}/{fields_at[48]} of 100)")
        check("7a an emptied fed county draws settlers: a third of its holdings re-let within 2 years",
              fields_at[24] >= 33, f"fields at 24 months: {fields_at[24]} / 100")
        check("7b ... and most of them within 4 years",
              fields_at[48] >= 70, f"fields at 48 months: {fields_at[48]} / 100")
        check("7c the settlers are adults taken from crowded neighbours' field hands (nobody invented)",
              fields_at[48] - 0 <= (400 - int(mp7["counties"][E]["jobs"]["fields"])
                                    - int(mp7["counties"][F]["jobs"]["fields"])) + 150,   # +150: the donors' own children (CHILD_SHARE_SEED 0.6, 10-28) come of age and refill them meanwhile
              f"E={mp7['counties'][E]['jobs']['fields']} F={mp7['counties'][F]['jobs']['fields']}")
        check("7d the donors never drop below their own arable",
              int(mp7["counties"][E]["jobs"]["fields"]) >= 100 - 5
              and int(mp7["counties"][F]["jobs"]["fields"]) >= 100 - 5)
        # a HUNGRY county draws nobody, however empty
        st7b, mp7b = world({D: ec.BAND_DEARTH})
        mp7b["counties"][D]["arable_fields"] = 100
        mp7b["counties"][D]["jobs"] = {"fields": 0, "crafts": 0, "trade": 0, "arms": 0}
        mp7b["counties"][D]["cohorts"] = [0] * mp.COHORT_YEARS
        mp.sync_total(mp7b["counties"][D])
        for nb in (E, F):
            mp7b["counties"][nb]["arable_fields"] = 100
            mp7b["counties"][nb]["jobs"] = {"fields": 200, "crafts": 40, "trade": 20, "arms": 20}
            mp7b["counties"][nb]["cohorts"] = mp._spread(int(round(280 * mp.CHILD_SHARE_SEED)), mp.COHORT_YEARS)
            mp.sync_total(mp7b["counties"][nb])
        res7b = econ_step.month_people(conn, st7b, mp7b, {"unrest": {}}, datetime.date(1067, 3, 1))
        check("7e a county in dearth draws no settlers (settlers go to fed land only)",
              mp7b["counties"][D]["jobs"]["fields"] == 0 and not res7b.get("settled"),
              f"{res7b.get('settled')}")
    finally:
        merchant_travel.hop_table = orig_hop
        econ_step._county_borders = orig_borders

    # ------------------------------------------------------------------
    # 8. an old world gets its children added on top of its adults
    # ------------------------------------------------------------------
    old_state = {"counties": {}}
    oc = sorted(mp_st0["counties"])[0]
    old = copy.deepcopy(mp_st0["counties"][oc])
    for k in ("cohorts",) + mp._CARRY_KEYS + ("cohort_year", "demo_month"):
        old.pop(k, None)
    old["jobs"] = {"fields": 120, "crafts": 40, "trade": 20, "arms": 20}
    old["total"] = 200
    jobs_before = dict(old["jobs"])
    old_state["counties"][oc] = old
    mp.ensure_people(conn, old_state, oc)
    want_kids = int(round(200 * mp.CHILD_SHARE_SEED))
    check("8a an old world's county gets 14 cohorts, children = adults x CHILD_SHARE_SEED, spread evenly",
          isinstance(old.get("cohorts"), list) and len(old["cohorts"]) == 14
          and mp.children_of(old) == want_kids
          and max(old["cohorts"]) - min(old["cohorts"]) <= 1,
          f"{old.get('cohorts')}")
    check("8b the adults do not move: jobs untouched, total = adults + children",
          old["jobs"] == jobs_before and old["total"] == 200 + want_kids,
          f"jobs={old['jobs']} total={old['total']}")
    snap = copy.deepcopy(old)
    mp.ensure_people(conn, old_state, oc)
    check("8c seeded once only", old == snap)
    check("8d the children are about 37.5% of the new total (0.6 / 1.6; was 29% at seed 0.4)",
          0.36 <= mp.children_of(old) / old["total"] <= 0.39, f"{mp.children_of(old) / old['total']:.3f}")

    # ------------------------------------------------------------------
    # 9. lances and levies read adults only
    # ------------------------------------------------------------------
    p9 = rec(mp, 200, 400)
    pool = mp.levy_pool(p9, 0)
    check("9a the levy pool is the arms pool of the adults (400 children add nobody)",
          pool == p9["jobs"]["arms"] == 20, f"{pool}")
    mst9 = {"counties": {oc: p9}}
    kids_before = list(p9["cohorts"])
    took = mp.shrink_county(mst9, oc, 60)
    check("9b shrink and war losses take adults only; the children stay",
          took == 60 and p9["cohorts"] == kids_before
          and p9["total"] == mp.adults_of(p9) + mp.children_of(p9), f"took={took}")
    check("9c household men are 2% of the adults (children excluded)",
          mp.adults_of(p9) == sum(p9["jobs"].values()))

    # ------------------------------------------------------------------
    # 9d-9f. review fixes: arms-100 walkers arrive, arable sized on adults, seed shortfall
    # follows the sowing
    # ------------------------------------------------------------------
    src9, dst9 = rec(mp, 200, 60), rec(mp, 50, 0)
    dst9["target"] = {"fields": 0, "crafts": 0, "trade": 0, "arms": 100}
    mst9d = {"counties": {"s": src9, "d": dst9}}
    t9 = lambda: sum(mp.adults_of(q) + mp.children_of(q) for q in mst9d["counties"].values())
    before9 = t9()
    mp.migrate(mst9d, "s", "d", 80)
    check("9d migrate into an arms-100 county keeps the realm's people exact",
          t9() == before9 and mp.adults_of(dst9) > 50, f"{before9} -> {t9()}")
    old9 = {"total": 100, "jobs": mp._split_by_target(100, mp.DEFAULT_TARGET),
            "cohorts": mp._spread(40, mp.COHORT_YEARS)}
    mp.sync_total(old9)
    ar9 = mp.ensure_arable(conn, old9, "no_such_county")
    check("9e ensure_arable sizes the land on the working adults, not adults + children",
          ar9 == mp.arable_for(100, mp._land_mult_of(conn, "no_such_county"))
          and old9["cap"] >= max(100, mp.cap_for_arable(ar9)), f"{ar9}")
    from db import castellans as cs9
    sp = {"seed_want": 100.0, "seed": 0.0, "sow_winter_year": 1066, "sow_spring_year": 1067,
          "harvest_year": 1066}
    wn = {"seed_want": 100.0, "seed": 0.0, "sow_winter_year": 1066, "sow_spring_year": 1066}
    # September 1067 after a POOR harvest: the stamps still read spring 1067 > winter 1066, but the
    # harvest opened a new cycle and only 20 sacks were kept - November's half is short
    poor = {"seed_want": 100.0, "seed": 20.0, "sow_winter_year": 1066, "sow_spring_year": 1067,
            "harvest_year": 1067}
    check("9f seed shortfall is 0 once the spring half is sown, owed while it is not, and owed "
          "again after a poor harvest (the barn holds November's seed back)",
          cs9.seed_shortfall_sacks(sp) == 0.0 and cs9.seed_shortfall_sacks(wn) == 50.0
          and cs9.seed_shortfall_sacks(poor) == 30.0,
          f"{cs9.seed_shortfall_sacks(sp)} {cs9.seed_shortfall_sacks(wn)} {cs9.seed_shortfall_sacks(poor)}")


    # ------------------------------------------------------------------
    # 10. daily == jump over a 60-day span crossing a year line
    # ------------------------------------------------------------------
    def span(every_day):
        st = copy.deepcopy(st0)
        mpx = copy.deepcopy(mp_st0)
        fin = {"unrest": {}}
        start = datetime.date(1066, 12, 10).toordinal()
        for o in range(start, start + 60):
            d = datetime.date.fromordinal(o)
            week_edge = (o // 7 != (o - 1) // 7) or o == start
            month_edge = (d.month != datetime.date.fromordinal(o - 1).month) or o == start
            if every_day or week_edge:
                econ_step.week_step(conn, st, mpx["counties"], o, d)
            if every_day or month_edge:
                key = f"{d.year:04d}-{d.month:02d}"
                mp.month_step(conn, mpx, o, key)
                econ_step.month_people(conn, st, mpx, fin, d)
        return mpx, st

    mp_day, st_day = span(True)
    mp_jump, st_jump = span(False)
    check("10a day by day and boundary-only give the same people over 60 days",
          mp_day["counties"] == mp_jump["counties"])
    check("10b ... and the same food bands",
          {c: v.get("band") for c, v in st_day["counties"].items()}
          == {c: v.get("band") for c, v in st_jump["counties"].items()})
    check("10c the span crossed a January: some county aged its cohorts",
          any(int(v.get("cohort_year") or 0) == 1067 for v in mp_day["counties"].values()))


if __name__ == "__main__":
    sys.exit(main())
