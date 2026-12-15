"""Commodities Waves 2-5 — Phase A1 probe (db/econ_w2_probe.py).

Verifies:
1. Catalog additions: CLS_LUXURY, wine_cask, furs_bale, spice_box,
   ASSIZE_BAKERY_MULT, GRANARY_ROT_MULT, CART_LOTS, COG_LOTS, LOT_UNITS.
2. Luxury goods are demanded and consumed only in big counties (people >= 600)
   and priced like any good.
3. Assize halves a bakery's weekly run and caps price_d(bread_batch) at the
   catalog base while in force.
4. Granary halves weekly food rot in the county store.
5. extra_want raises a good's target and makes it wanted; clear_extra_want
   restores it.
6. Edicts keep the later until_day and expire when day_ord >= until_day.
7. Every county has xy after ensure_seeded and after load (backfill), and all
   Wave 2 shared-state defaults are present on an old econ_state.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe econ_w2_probe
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
    work = tempfile.mkdtemp(prefix="econ_w2_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "econ_w2_probe"))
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
    from db import econ, econ_catalog as ec, econ_step, manpower as mp

    w_ord, w_date = econ.world_date(conn)
    mp_st0 = mp.load_state(conn)
    mp.ensure_all(conn, mp_st0)
    mp.save_state(conn, mp_st0)

    conn.execute("MATCH (g:GameState) SET g.econ_state = ''")
    st0 = econ.load(conn)
    econ.ensure_seeded(conn, st0, today_ord=w_ord, d=w_date)
    econ.save(conn, st0)

    # ------------------------------------------------------------------
    # 1. Catalog additions & luxury demand only in big counties (>= 600)
    # ------------------------------------------------------------------
    check(
        "1a luxury goods exist in catalog with expected prices, 0 food, 0 rot",
        ec.CLS_LUXURY == "luxury"
        and ec.GOODS.get("wine_cask") == ("wine", 60, 0, 0.0, "luxury")
        and ec.GOODS.get("furs_bale") == ("furs", 120, 0, 0.0, "luxury")
        and ec.GOODS.get("spice_box") == ("spices", 200, 0, 0.0, "luxury")
        and ec.ASSIZE_BAKERY_MULT == 0.5
        and ec.GRANARY_ROT_MULT == 0.5
        and ec.CART_LOTS == 2
        and ec.COG_LOTS == 30
        and ec.LOT_UNITS == 10,
    )

    st_lux = copy.deepcopy(st0)
    mp_lux = copy.deepcopy(mp_st0)
    cids = sorted(st_lux["counties"])
    small_cid, big_cid = cids[0], cids[1]

    mp_lux["counties"][small_cid]["total"] = 500
    mp_lux["counties"][small_cid]["jobs"] = {"fields": 300, "crafts": 100, "trade": 50, "arms": 50}
    econ._PEOPLE_CACHE[small_cid] = (500, 50, bool(st_lux["counties"][small_cid].get("has_sea")))
    # F5 (b93f20bb): the week step reckons demand by MOUTHS (adults + 0.6 per child), so a fixture
    # that means "500 / 1000 people" must carry no children, else it is a smaller county than it says.
    for _k in (small_cid, big_cid):
        mp_lux["counties"][_k]["cohorts"] = [0] * mp.COHORT_YEARS

    mp_lux["counties"][big_cid]["total"] = 1000
    mp_lux["counties"][big_cid]["jobs"] = {"fields": 600, "crafts": 200, "trade": 100, "arms": 100}
    econ._PEOPLE_CACHE[big_cid] = (1000, 100, bool(st_lux["counties"][big_cid].get("has_sea")))

    for cid_x in (small_cid, big_cid):
        # scarcity v2.5: a seeded town carries named luxury wants (x3 demand, even under the
        # floor); these checks are the BASE floor rule, so the two counties crave nothing here
        st_lux["counties"][cid_x]["lux_wants"] = []
        # v2.19 (73576edb): luxury demand scales with the folk's means (econ.prosperity). These checks
        # are the BASE floor rule at neutral means (1.0), so the county has no folk purse here.
        st_lux["counties"][cid_x].pop("folk_d", None)
        for g in ("wine_cask", "furs_bale", "spice_box"):
            st_lux["counties"][cid_x]["stock"][g] = 0.0
        econ.reprice_county(st_lux, cid_x)

    small_wanted = econ.wanted_goods(st_lux, small_cid)
    big_wanted = econ.wanted_goods(st_lux, big_cid)
    check(
        "1b luxuries are NOT demanded in small counties (< 600 people)",
        all(econ.raw_target_of(st_lux, small_cid, g) == 0.0 for g in ("wine_cask", "furs_bale", "spice_box"))
        and all(g not in small_wanted for g in ("wine_cask", "furs_bale", "spice_box"))
        and econ.price_d(st_lux, small_cid, "wine_cask") == 60,
        f"small_wanted={small_wanted}",
    )
    check(
        "1c luxuries ARE demanded and priced in big counties (>= 600 people)",
        abs(econ.raw_target_of(st_lux, big_cid, "wine_cask") - 8.0 * 2.0) < 1e-6
        and abs(econ.raw_target_of(st_lux, big_cid, "furs_bale") - 8.0 * 0.5) < 1e-6
        and abs(econ.raw_target_of(st_lux, big_cid, "spice_box") - 8.0 * 0.3) < 1e-6
        and all(g in big_wanted for g in ("wine_cask", "furs_bale", "spice_box"))
        and econ.price_d(st_lux, big_cid, "wine_cask") > 60,
        f"big_wanted={big_wanted}, wine_price={econ.price_d(st_lux, big_cid, 'wine_cask')}",
    )

    # Stock 10 units of each luxury in both counties and run week_step
    for cid_x in (small_cid, big_cid):
        for g in ("wine_cask", "furs_bale", "spice_box"):
            econ.give(st_lux, cid_x, g, 10.0)
        st_lux["counties"][cid_x]["harvest_year"] = 9999
    wk_ord_lux = (w_ord // 7 + 2) * 7
    st_lux["last_week"] = -1
    econ_step.week_step(conn, st_lux, mp_lux["counties"], wk_ord_lux, datetime.date.fromordinal(wk_ord_lux))
    check(
        "1d weekly consumption consumes luxuries in big county and 0 in small county",
        st_lux["counties"][small_cid]["stock"]["wine_cask"] == 10.0
        and st_lux["counties"][small_cid]["stock"]["furs_bale"] == 10.0
        and st_lux["counties"][small_cid]["stock"]["spice_box"] == 10.0
        and abs(st_lux["counties"][big_cid]["stock"]["wine_cask"] - 8.0) < 0.05
        and abs(st_lux["counties"][big_cid]["stock"]["furs_bale"] - 9.5) < 0.05
        and abs(st_lux["counties"][big_cid]["stock"]["spice_box"] - 9.7) < 0.05,
        f"small_wine={st_lux['counties'][small_cid]['stock']['wine_cask']}, "
        f"big_wine={st_lux['counties'][big_cid]['stock']['wine_cask']}",
    )

    # ------------------------------------------------------------------
    # 2. Assize halves bakery run and caps bread_batch price at base
    # ------------------------------------------------------------------
    st_asz = copy.deepcopy(st0)
    mp_asz = copy.deepcopy(mp_st0)
    cid_free, cid_asz = cids[0], cids[1]
    wk_ord_asz = (w_ord // 7 + 3) * 7
    st_asz["last_day"] = wk_ord_asz
    st_asz["last_week"] = -1

    for cid_x in (cid_free, cid_asz):
        mp_asz["counties"][cid_x]["total"] = 800
        mp_asz["counties"][cid_x]["jobs"] = {"fields": 480, "crafts": 160, "trade": 80, "arms": 80}
        econ._PEOPLE_CACHE[cid_x] = (800, 80, False)
        cx = st_asz["counties"][cid_x]
        cx["has_sea"] = False
        cx["harvest_year"] = 9999
        cx["stock"] = {g: 0.0 for g in ec.GOODS}
        cx["stock"]["flour_sack"] = 100.0
        cx["stock"]["fresh_fish_load"] = 500.0  # covers all weekly food need so bread is not eaten
        cx["industries"] = [{
            "id": f"ind|{cid_x}|bakery|0",
            "kind": "bakery",
            "level": 1,
            "settlement_id": "",
            "structure_id": "",
            "subcat": "Bakery",
            "master_cid": "",
            "worked": 6,
            "vacant_since": 0,
        }]
        econ.reprice_county(st_asz, cid_x)

    econ.set_edict(st_asz, cid_asz, "assize", wk_ord_asz + 14)

    # Before baking (bread stock == 0), free county bread price > base (12d), assize county == 12d
    free_bread_p0 = econ.price_d(st_asz, cid_free, "bread_batch")
    asz_bread_p0 = econ.price_d(st_asz, cid_asz, "bread_batch")
    check(
        "2a assize caps bread_batch price_d at catalog base (12d) when scarce",
        free_bread_p0 > ec.good_base_d("bread_batch")
        and asz_bread_p0 == ec.good_base_d("bread_batch"),
        f"free_p={free_bread_p0}, asz_p={asz_bread_p0}",
    )

    econ_step.week_step(conn, st_asz, mp_asz["counties"], wk_ord_asz, datetime.date.fromordinal(wk_ord_asz))
    made_free = st_asz["counties"][cid_free]["flow"]["bread_batch"][0]
    made_asz = st_asz["counties"][cid_asz]["flow"]["bread_batch"][0]
    check(
        "2b assize halves a bakery's weekly run",
        made_free > 0.0
        and abs(made_asz - round(made_free * ec.ASSIZE_BAKERY_MULT, 1)) < 0.15,
        f"made_free={made_free}, made_asz={made_asz}",
    )

    # ------------------------------------------------------------------
    # 3. Granary halves food rot
    # ------------------------------------------------------------------
    st_grn = copy.deepcopy(st0)
    mp_grn = copy.deepcopy(mp_st0)
    cid_no_grn, cid_grn = cids[0], cids[1]
    wk_ord_grn = (w_ord // 7 + 4) * 7
    st_grn["last_week"] = -1

    for cid_x, grn_flag in ((cid_no_grn, 0), (cid_grn, 1)):
        mp_grn["counties"][cid_x]["total"] = 0
        mp_grn["counties"][cid_x]["jobs"] = {"fields": 0, "crafts": 0, "trade": 0, "arms": 0}
        econ._PEOPLE_CACHE[cid_x] = (0, 0, False)
        cx = st_grn["counties"][cid_x]
        cx["granary"] = grn_flag
        cx["harvest_year"] = 9999
        cx["industries"] = []
        cx["stock"] = {g: 0.0 for g in ec.GOODS}
        cx["stock"]["bread_batch"] = 100.0      # 15% rot -> 15.0 vs 7.5
        cx["stock"]["fresh_fish_load"] = 100.0  # 50% rot -> 50.0 vs 25.0

    econ_step.week_step(conn, st_grn, mp_grn["counties"], wk_ord_grn, datetime.date.fromordinal(wk_ord_grn))
    bread_no_grn = st_grn["counties"][cid_no_grn]["stock"]["bread_batch"]
    bread_with_grn = st_grn["counties"][cid_grn]["stock"]["bread_batch"]
    fish_no_grn = st_grn["counties"][cid_no_grn]["stock"]["fresh_fish_load"]
    fish_with_grn = st_grn["counties"][cid_grn]["stock"]["fresh_fish_load"]
    check(
        "3 granary halves food rot on perishable food stocks",
        abs(bread_no_grn - 85.0) < 0.05
        and abs(bread_with_grn - 92.5) < 0.05
        and abs(fish_no_grn - 50.0) < 0.05
        and abs(fish_with_grn - 75.0) < 0.05,
        f"bread: {bread_no_grn} vs {bread_with_grn}; fish: {fish_no_grn} vs {fish_with_grn}",
    )

    # ------------------------------------------------------------------
    # 4. extra_want raises target, makes good wanted, and moves price
    # ------------------------------------------------------------------
    st_ew = copy.deepcopy(st0)
    ew_cid = cids[0]
    st_ew["counties"][ew_cid]["stock"]["stone_load"] = 0.0
    st_ew["counties"][ew_cid]["industries"] = []
    econ.reprice_county(st_ew, ew_cid)

    stone_base = ec.good_base_d("stone_load")
    tgt_before = econ.target_of(st_ew, ew_cid, "stone_load")
    wanted_before = "stone_load" in econ.wanted_goods(st_ew, ew_cid)
    price_before = econ.price_d(st_ew, ew_cid, "stone_load")
    mult_before = st_ew["counties"][ew_cid]["price"].get("stone_load")

    econ.set_extra_want(st_ew, ew_cid, "work:mill", {"stone_load": 20.0, "timber_load": 30.0})
    tgt_after = econ.target_of(st_ew, ew_cid, "stone_load")
    wanted_after = "stone_load" in econ.wanted_goods(st_ew, ew_cid)
    price_after = econ.price_d(st_ew, ew_cid, "stone_load")
    mult_after = st_ew["counties"][ew_cid]["price"].get("stone_load")

    econ.clear_extra_want(st_ew, ew_cid, "work:mill")
    tgt_cleared = econ.target_of(st_ew, ew_cid, "stone_load")
    wanted_cleared = "stone_load" in econ.wanted_goods(st_ew, ew_cid)
    price_cleared = econ.price_d(st_ew, ew_cid, "stone_load")
    mult_cleared = st_ew["counties"][ew_cid]["price"].get("stone_load")
    check(
        "4a extra_want raises a good's target and makes it wanted, clear_extra_want restores it",
        tgt_before == 1.0
        and (not wanted_before)
        and abs(tgt_after - 20.0) < 1e-6
        and wanted_after
        and tgt_cleared == 1.0
        and (not wanted_cleared),
        f"before=({tgt_before}, {wanted_before}), after=({tgt_after}, {wanted_after}), "
        f"cleared=({tgt_cleared}, {wanted_cleared})",
    )
    # Scarcity v2.2e: the county's OWN work order (`work:*`) raises the target but not the
    # price he pays himself; any other asker (the court, a company's arms) still does.
    check(
        "4b a county's own work:* want leaves the price where it was (target and wanted_goods "
        "still see it); clear_extra_want leaves it there",
        price_before == stone_base
        and mult_before == 1.0
        and price_after == stone_base
        and float(mult_after or 0.0) == 1.0
        and price_cleared == stone_base
        and mult_cleared == 1.0,
        f"price: {price_before} -> {price_after} -> {price_cleared}; "
        f"mult: {mult_before} -> {mult_after} -> {mult_cleared}",
    )
    econ.set_extra_want(st_ew, ew_cid, "court", {"stone_load": 20.0})
    price_court = econ.price_d(st_ew, ew_cid, "stone_load")
    mult_court = st_ew["counties"][ew_cid]["price"].get("stone_load")
    econ.clear_extra_want(st_ew, ew_cid, "court")
    price_court_off = econ.price_d(st_ew, ew_cid, "stone_load")
    check(
        "4b any other extra_want (not work:*) moves the price above x1 and clear reprices back",
        price_court > stone_base and float(mult_court or 0.0) > 1.0
        and price_court_off == stone_base,
        f"price: {stone_base} -> {price_court} -> {price_court_off}; mult {mult_court}",
    )

    # ------------------------------------------------------------------
    # 5. Edicts keep the later until_day and expire on day_ord >= until_day
    # ------------------------------------------------------------------
    st_ed = copy.deepcopy(st0)
    ed_cid = cids[0]
    econ.set_edict(st_ed, ed_cid, "forbid_export", 100)
    econ.set_edict(st_ed, ed_cid, "forbid_export", 80)  # earlier than 100 -> keeps 100
    check(
        "5 edicts keep later until_day and expire when day_ord >= until_day",
        econ.edict_active(st_ed, ed_cid, "forbid_export", 99)
        and (not econ.edict_active(st_ed, ed_cid, "forbid_export", 100))
        and (not econ.edict_active(st_ed, ed_cid, "forbid_export", 105))
        and (not econ.edict_active(st_ed, ed_cid, "remit", 50)),
    )

    # ------------------------------------------------------------------
    # 6. County xy and Wave 2 defaults on an old econ_state after load
    # ------------------------------------------------------------------
    check(
        "6a every county has xy [x, y] after ensure_seeded",
        all(
            isinstance(c.get("xy"), list) and len(c["xy"]) == 2
            for c in st0["counties"].values()
        ),
    )

    # Simulate an old Wave 1 econ_state missing Wave 2 top-level keys and county keys
    old_st = {
        "v": 1,
        "seeded_day": w_ord,
        "last_day": w_ord,
        "last_week": -1,
        "last_month": "",
        "counties": {
            cid_k: {
                "stock": dict(c_v["stock"]),
                "industries": list(c_v["industries"]),
                "harvest_year": c_v["harvest_year"],
                "band": c_v["band"],
                "band_since": c_v["band_since"],
                "has_sea": c_v["has_sea"],
                "price": dict(c_v["price"]),
                "flow": dict(c_v["flow"]),
            }
            for cid_k, c_v in st0["counties"].items()
        },
        "barns": {},
        "merchants": {},
        "succession": {},
    }
    conn.execute(
        "MATCH (g:GameState) SET g.econ_state = $s",
        {"s": json.dumps(old_st)},
    )
    conn.__dict__.pop("_sov_econ_raw", None)
    loaded_old = econ.load(conn)

    expected_top_keys = (
        "carts", "cogs", "ship_masters", "edicts", "wrecks",
        "hosts", "blockade", "cog_log", "deed_marks",
    )
    check(
        "6b defaults present on an old econ_state after load",
        all(k in loaded_old for k in expected_top_keys)
        and isinstance(loaded_old["blockade"], list)
        and isinstance(loaded_old["cog_log"], list)
        and all(
            c.get("granary") == 0
            and c.get("extra_want") == {}
            and c.get("ravaged_week") == 0
            for c in loaded_old["counties"].values()
        ),
    )
    check(
        "6c every county has xy [x, y] backfilled after load on an old econ_state",
        all(
            isinstance(c.get("xy"), list)
            and len(c["xy"]) == 2
            and isinstance(c["xy"][0], float)
            and isinstance(c["xy"][1], float)
            for c in loaded_old["counties"].values()
        ),
    )

    # ------------------------------------------------------------------
    # 7. FX3 — Food industry input targets & initial bread/ale/flour seed
    # ------------------------------------------------------------------
    flour_food_only = ec.raw_target("flour_sack", 800, industries=[])
    flour_with_bakery = ec.raw_target(
        "flour_sack", 800, industries=[{"kind": "bakery", "level": 1}]
    )
    grain_food_only = ec.raw_target("grain_sack", 800, industries=[])
    grain_with_mill_brew = ec.raw_target(
        "grain_sack", 800,
        industries=[{"kind": "mill", "level": 1}, {"kind": "brewery", "level": 1}],
    )
    fish_food_only = ec.raw_target("fresh_fish_load", 800, industries=[])
    fish_with_salter = ec.raw_target(
        "fresh_fish_load", 800, industries=[{"kind": "salter", "level": 1}]
    )
    check(
        "7a raw_target adds 4 weeks of industry input demand to food goods (flour, grain, fresh fish)",
        abs((flour_with_bakery - flour_food_only) - 4.0 * ec.industry_cap("bakery")) < 1e-6
        and abs(
            (grain_with_mill_brew - grain_food_only)
            - 4.0 * (ec.industry_cap("mill") + ec.industry_cap("brewery"))
        ) < 1e-6
        and abs((fish_with_salter - fish_food_only) - 4.0 * 2.0 * ec.industry_cap("salter")) < 1e-6,
        f"flour_diff={flour_with_bakery - flour_food_only}, "
        f"grain_diff={grain_with_mill_brew - grain_food_only}, "
        f"fish_diff={fish_with_salter - fish_food_only}",
    )

    bakery_cids = [
        cid_k for cid_k, c_v in st0["counties"].items()
        if any(i.get("kind") == "bakery" and int(i.get("level") or 0) > 0 and int(i.get("vacant_since") or 0) <= 0 for i in c_v["industries"])
    ]
    brewery_cids = [
        cid_k for cid_k, c_v in st0["counties"].items()
        if any(i.get("kind") == "brewery" and int(i.get("level") or 0) > 0 and int(i.get("vacant_since") or 0) <= 0 for i in c_v["industries"])
    ]
    mill_cids = [
        cid_k for cid_k, c_v in st0["counties"].items()
        if any(i.get("kind") == "mill" and int(i.get("level") or 0) > 0 and int(i.get("vacant_since") or 0) <= 0 for i in c_v["industries"])
    ]
    # Living Towns (74a83d0b): a settlement is graded by its own blob.kind, so a rich county's
    # further towns are no longer CITIES with a bakery built on day 1 but Towns with a level-0
    # bakery to invest in. A county with one built bakery for its mouths opens dearer: measured
    # 11-10 on the testbed, 13 of 28 bakery counties at 36-37d (3x base), the rest 14-23d. "Sane"
    # is therefore what ale's is below: never pegged at the ceiling anywhere, most under 3x base.
    bread_cap_d = ec.GOODS["bread_batch"][1] * ec.PRICE_MULT_MAX
    bread_ok = all(
        st0["counties"][cid_k]["stock"].get("bread_batch", 0.0) >= ec.industry_cap("bakery")
        and econ.price_d(st0, cid_k, "bread_batch") < bread_cap_d
        for cid_k in bakery_cids
    ) and sum(1 for cid_k in bakery_cids if econ.price_d(st0, cid_k, "bread_batch") < 36) >= (len(bakery_cids) + 1) // 2
    ale_stocked = all(
        st0["counties"][cid_k]["stock"].get("ale_cask", 0.0) >= ec.industry_cap("brewery")
        for cid_k in brewery_cids
    )
    # A week of ale against a target of ~8 weeks of the whole town's comfort demand prices at
    # ~(8 x mouths-scale)^0.6; F5 seeds children on top of the adults (b93f20bb), so the head count
    # and the target are bigger and a week's stock sits lower. "Sane" is therefore: not pegged at the
    # catalog's price ceiling (PRICE_MULT_MAX x base), rather than the old fixed 24d.
    ale_cap_d = ec.GOODS["ale_cask"][1] * ec.PRICE_MULT_MAX
    ale_sane_n = sum(1 for cid_k in brewery_cids if econ.price_d(st0, cid_k, "ale_cask") < ale_cap_d)
    flour_stocked = all(
        st0["counties"][cid_k]["stock"].get("flour_sack", 0.0) >= ec.industry_cap("mill")
        for cid_k in mill_cids
    )
    flour_sane_n = sum(1 for cid_k in mill_cids if econ.price_d(st0, cid_k, "flour_sack") < 30)
    check(
        "7b ensure_seeded gives manned bakery / brewery / mill counties 1 week of bread / ale / flour and sane initial prices",
        int(st0.get("baked_seeded") or 0) == 1
        and len(bakery_cids) > 0
        and len(mill_cids) > 0
        and bread_ok
        and ale_stocked
        and ale_sane_n >= len(brewery_cids) // 2
        and flour_stocked
        and flour_sane_n >= len(mill_cids) // 2,
        f"bread_ok={bread_ok}, ale_stocked={ale_stocked} ({ale_sane_n}/{len(brewery_cids)} <{ale_cap_d:g}d), "
        f"flour_stocked={flour_stocked} ({flour_sane_n}/{len(mill_cids)} <30d), "
        f"sample_bread_p={[econ.price_d(st0, c_k, 'bread_batch') for c_k in bakery_cids[:3]]}"
        ,
    )
    # Scarcity v2.4: breweries start unbuilt (a Town's is a level-0 potential), so a world may have
    # none on day 1; the seeding rule for a BUILT one is checked on the pure helper instead.
    check("7b2 a built brewery is seeded a week of ale, an unbuilt (level 0) one nothing",
          abs(econ._baked_weekly_output([{"kind": "brewery", "level": 1}]).get("ale_cask", 0.0)
              - ec.industry_cap("brewery")) < 1e-6
          and econ._baked_weekly_output([{"kind": "brewery", "level": 0}]) == {})

    # Simulate an already-seeded world from before FX3 (baked_seeded absent, bread/ale/flour at 0)
    pre_fx3 = copy.deepcopy(old_st)
    for c_v in pre_fx3["counties"].values():
        c_v["stock"]["bread_batch"] = 0.0
        c_v["stock"]["ale_cask"] = 0.0
        c_v["stock"]["flour_sack"] = 0.0
        c_v["price"]["bread_batch"] = 3.0
    conn.execute(
        "MATCH (g:GameState) SET g.econ_state = $s",
        {"s": json.dumps(pre_fx3)},
    )
    conn.__dict__.pop("_sov_econ_raw", None)
    topped = econ.load(conn)
    econ.save(conn, topped)

    sample_bk_cid = bakery_cids[0]
    bread_after_topup = topped["counties"][sample_bk_cid]["stock"].get("bread_batch", 0.0)
    bread_price_after_topup = econ.price_d(topped, sample_bk_cid, "bread_batch")

    # Drain bread in sample_bk_cid, save, and verify reload / ensure_seeded does NOT top up again
    econ.take(topped, sample_bk_cid, "bread_batch", bread_after_topup + 100.0)
    econ.save(conn, topped)
    conn.__dict__.pop("_sov_econ_raw", None)
    reloaded_after_drain = econ.load(conn)
    econ.ensure_seeded(conn, reloaded_after_drain, today_ord=w_ord, d=w_date)
    check(
        "7c already-seeded world gets one-time bread/ale/flour top-up and baked_seeded guard prevents repeat",
        int(topped.get("baked_seeded") or 0) == 1
        and bread_after_topup >= ec.industry_cap("bakery")
        and bread_price_after_topup < 36
        and reloaded_after_drain["counties"][sample_bk_cid]["stock"].get("bread_batch", 0.0) == 0.0,
        f"after_topup={bread_after_topup} ({bread_price_after_topup}d), "
        f"after_drain={reloaded_after_drain['counties'][sample_bk_cid]['stock'].get('bread_batch')}",
    )


if __name__ == "__main__":
    sys.exit(main())
