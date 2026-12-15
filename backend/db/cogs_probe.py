"""Commodities Wave 2 — Phase B2 probe (db/cogs_probe.py).

Verifies on a coastal world copy (`northwatchmoor-81ea56`):
  1. Merchant cogs spawn between ports in the same sea component, move real units
     from origin store to destination store, and sail home on a `cog_return` row. TRADE PAYS ITS
     WAY (user, 10-25): the shipmaster BUYS the cargo from the origin county's folk out of his own
     purse, the destination's folk BUY it from him (v2.19 B: the market is theirs), each county's
     title taking the customs (`cargo_value // 12`, logged in `cog_log`, never queued in
     `train_dues`); no coin is made.
  2. `by_sea` rows get no road interruptions in `travel_events`, show as
     `"A cog under sail"` (public) in `rider_fog`, and are positioned by straight
     lines in `tick_engine._positioned_journeys`.
  3. A greedy shipmaster (`greed >= 20`) may evade customs by an `h01` roll,
     logging `customs_d = 0, exempt = False` in `cog_log` with no `train_dues`.
  4. Outland cogs do not sail in Dec-Feb; in summer they sail from `edge_sea` to
     the component's dearest-luxury port bringing wine, furs, and spices (`econ.give`),
     buy up to 30 lots of surplus wool/salt/grain (`econ.take`), pay customs on both
     cargoes, and on `outland_return` arrival at `edge_sea` delete the row while
     leaving the outland master `LOCATED_IN` the port settlement (never a `Sea` node).
  5. `cogs.on_commissioned` creates a lord's cog at the county's best port; `cogs.weekly`
     routes it and pays upkeep; arriving in the lord's own port county logs
     `customs_d: 0, exempt: True`; `cogs.view` matches the `carts.view` shape.
  6. Risk at sea: pirates on a cove sea take a third of the cargo; a storm founders
     the cog, creating an `"open"` wreck on `coast_counties` and drowning the master
     via `death_engine.kill(..., "road")`.
  7. Blockade: no cog sails to or from a port whose county is in `econ["blockade"]`.
  8-9. (see the sections below) mask and the map-wide lifeline.
  10. The steward asks first (scarcity v2.12): a lifeline cargo bound for a PLAYER's county is
     held as an offer (nothing charged), accepted (pays what the chest bears, lands), refused
     or lapsed (sails on to the next needy port that is not the lord's), replay-safe; NPC
     counties keep the automatic purchase.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe cogs_probe --world northwatchmoor-81ea56
"""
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

import tick_engine  # noqa: E402
from db import cogs, econ, econ_catalog as ec, finance_engine as fe, probe_harness as ph, purse, rider_fog as rf, sea_lanes as sl, tolls, travel_events as te  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def _loc_type(conn, cid):
    rows = ph.rows(
        conn,
        "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id, l.type ORDER BY l.id LIMIT 1",
        {"id": cid},
    )
    return (rows[0][0], rows[0][1]) if rows else ("", "")


def run(conn):
    _live_locs = {}
    tick_engine.configure(conn, None, lambda: _live_locs)
    p_map = sl.ports(conn)
    by_comp = {}
    for sid, info in sorted(p_map.items()):
        by_comp.setdefault(info["component"], []).append((sid, info))

    comp_with_pair = None
    for comp, plist in sorted(by_comp.items()):
        cids = {info["county"] for _, info in plist}
        if len(cids) >= 2:
            comp_with_pair = (comp, plist)
            break

    if comp_with_pair is None:
        print(f"SKIP: world has < 2 port counties in one component (ports={len(p_map)})")
        return

    comp, plist = comp_with_pair
    # Pick two ports in distinct counties of `comp`
    src_sid, src_info = plist[0]
    src_cid = src_info["county"]
    dst_sid, dst_info = next((s, inf) for s, inf in plist if inf["county"] != src_cid)
    dst_cid = dst_info["county"]

    econ_st = econ.load(conn)
    econ.ensure_seeded(conn, econ_st)
    fin_state = cogs._load_fin_state(conn)
    d = datetime.date(1066, 6, 15)
    d_ord = d.toordinal()
    week = d_ord // 7

    orig_odds = (
        cogs.STORM_PROB_WINTER,
        cogs.STORM_PROB_SHOULDER,
        cogs.STORM_PROB_CALM,
        cogs.PIRATE_PROB,
    )
    cogs.STORM_PROB_WINTER = 0.0
    cogs.STORM_PROB_SHOULDER = 0.0
    cogs.STORM_PROB_CALM = 0.0
    cogs.PIRATE_PROB = 0.0
    try:
        _run_delivery_checks(
            conn, econ_st, fin_state, p_map, comp,
            src_sid, src_info, src_cid, dst_sid, dst_info, dst_cid,
            d, d_ord, week, orig_odds,
        )
    finally:
        (
            cogs.STORM_PROB_WINTER,
            cogs.STORM_PROB_SHOULDER,
            cogs.STORM_PROB_CALM,
            cogs.PIRATE_PROB,
        ) = orig_odds


def _run_delivery_checks(
    conn, econ_st, fin_state, p_map, comp,
    src_sid, src_info, src_cid, dst_sid, dst_info, dst_cid,
    d, d_ord, week, orig_odds,
):

    # ------------------------------------------------------------------
    # 1. Merchant cog spawns, moves units, pays customs, returns home
    # ------------------------------------------------------------------
    cogs._save_journeys(conn, [])
    good = "iron_bar"
    # Trade pays its way: every Count's chest is full enough to buy a cargo, and the port's shipmaster
    # holds the purse to pay for 30+ lots (a fresh one starts with a 2,400d stake - covered below)
    conn.execute("MATCH (t:TitleNode {tier: 'Count'}) SET t.gold = 1000000")
    # v2.19 B: the market is its folk's - they buy the cargo, their title takes the customs - so every
    # county's folk hold a purse well above their reserve
    for cid in econ_st["counties"]:
        econ.county(econ_st, cid)["folk_d"] = econ.folk_reserve(econ_st, cid) + 1000000
    m0_cid, _m0n = cogs.ensure_merchant_master(conn, econ_st, src_sid)
    purse.transfer(conn, None, (purse.CHAR, m0_cid), 200000, "probe seed shipmaster")
    src_title0 = tolls.county_title(conn, src_cid)
    dst_title0 = tolls.county_title(conn, dst_cid)

    def _folk(c_):
        return int(econ.county(econ_st, c_).get("folk_d") or 0)

    src_folk0 = _folk(src_cid)
    sum_before = (purse.balance(conn, (purse.TITLE, src_title0)) + purse.balance(conn, (purse.TITLE, dst_title0))
                  + purse.balance(conn, (purse.CHAR, m0_cid)) + _folk(src_cid) + _folk(dst_cid))
    # Clear other stocks' artificial margins and make src_cid rich in iron_bar, dst_cid empty
    for cid in econ_st["counties"]:
        c_rec = econ.county(econ_st, cid)
        for g in list((c_rec.get("stock") or {}).keys()):
            c_rec["stock"][g] = econ.target_of(econ_st, cid, g)
        econ.reprice_county(econ_st, cid)

    econ.give(econ_st, src_cid, good, 600.0)
    econ.county(econ_st, dst_cid)["stock"][good] = 0.0
    econ.reprice_county(econ_st, dst_cid)

    src_before = float(econ.county(econ_st, src_cid)["stock"].get(good, 0.0))
    dst_before = float(econ.county(econ_st, dst_cid)["stock"].get(good, 0.0))

    journeys = []
    existing_ids = set()
    away = set()
    m_spawned = cogs._spawn_merchant_cogs(
        conn, econ_st, {src_sid: src_info, dst_sid: dst_info}, set(),
        week, d_ord, journeys, existing_ids, away,
    )
    cogs._save_journeys(conn, journeys)

    check("1a merchant cog spawned", len(m_spawned) >= 1 and len(journeys) >= 1, f"spawned={m_spawned}")
    j_m = journeys[0]
    # 1e tests honest customs: a greedy master's h01 evasion (tested apart, the
    # smuggling path) must not decide it on whichever world the probe runs
    j_m["force_evade_customs"] = False
    cogs._save_journeys(conn, journeys)
    src_after_spawn = float(econ.county(econ_st, src_cid)["stock"].get(good, 0.0))
    taken_u = round(src_before - src_after_spawn, 2)
    check(
        "1b merchant cog took 30-50 lots of real units from origin store",
        300.0 <= taken_u <= 500.0 and abs(taken_u - float(j_m["cargo"]["units"])) < 1e-3,
        f"taken_u={taken_u}, cargo={j_m['cargo']}",
    )
    master_cid = j_m["char_id"]
    m_loc, m_ltype = _loc_type(conn, master_cid)
    paid0 = int(j_m["cargo"]["paid_d"])
    from db import merchant_travel as mt_
    src_dues0 = mt_.market_dues(paid0, mt_.dues_mult(conn, fin_state, src_title0, src_cid), cogs.DUES_DIVISOR)
    check(
        "1b' ...the shipmaster PAID the origin county's folk for it, its title taking the customs (v2.19 B; "
        "nothing made, nothing burned)",
        paid0 == int(round(taken_u * int(j_m["cargo"]["origin_price_d"]))) and paid0 > 0
        and j_m["char_id"] == m0_cid
        and purse.balance(conn, (purse.CHAR, m0_cid)) == 200000 + cogs.SHIPMASTER_STAKE_D - paid0
        and purse.balance(conn, (purse.TITLE, src_title0)) == 1000000 + src_dues0 and src_dues0 > 0
        and _folk(src_cid) - src_folk0 == paid0 - src_dues0,
        f"paid {paid0}, master {purse.balance(conn, (purse.CHAR, m0_cid))}, "
        f"origin title {purse.balance(conn, (purse.TITLE, src_title0)) - 1000000}, folk {_folk(src_cid) - src_folk0}",
    )
    dst_folk0 = _folk(dst_cid)
    check(
        "1c merchant cog has real Shipmaster soul at port settlement",
        bool(master_cid) and m_loc == src_sid and m_ltype == "Settlement",
        f"master={master_cid}, loc={m_loc} ({m_ltype})",
    )

    # 2. travel_events by_sea guard, rider_fog descriptor & PUBLIC_KINDS, tick_engine positioning
    leg0 = j_m["itinerary"][0]
    check(
        "2a travel_events gives by_sea row no road interruptions",
        te.rolled_event(j_m, leg0) is None
        and te.leg_interruptions(j_m, leg0) == []
        and te.next_interruption(j_m, leg0) is None
        and te.flavor_crossings(j_m, 0, 480) == [],
    )
    check(
        "2b rider_fog descriptor and public flag for cog_run",
        "cog_run" in rf.PUBLIC_KINDS
        and "cog_return" in rf.PUBLIC_KINDS
        and rf._descriptor(j_m, None, None) == "A cog under sail"
        and rf.is_public(j_m) is True,
    )
    pos_rows = tick_engine._positioned_journeys()
    cog_pos = next((r for r in pos_rows if r["character_id"] == master_cid), None)
    check(
        "2c tick_engine._positioned_journeys positions by_sea row by straight lines",
        cog_pos is not None
        and cog_pos["position"]["kind"] == "road"
        and len(cog_pos["position"]["path"]) >= 2,
        f"cog_pos={cog_pos}",
    )

    # Step days until the merchant cog arrives
    dues_before = len(fin_state.get("train_dues") or [])
    log_before = len(econ_st.get("cog_log") or [])
    cur_day = d_ord
    arrived_ids = []
    for step in range(1, 20):
        cur_day = d_ord + step
        res = cogs.daily_step(conn, fin_state, cur_day, econ=econ_st)
        if res["arrived"]:
            arrived_ids.extend(res["arrived"])
            break

    dst_after = float(econ.county(econ_st, dst_cid)["stock"].get(good, 0.0))
    check(
        "1d merchant cog arrived and delivered units to destination store",
        bool(arrived_ids) and abs((dst_after - dst_before) - taken_u) < 1e-3,
        f"arrived={arrived_ids}, dst_before={dst_before}, dst_after={dst_after}",
    )
    val_arr = int(round(taken_u * econ.price_d(econ_st, dst_cid, good)))   # price after the cargo landed is
    # different; the log carries what was really paid, so check it against the coin that moved
    cl = econ_st["cog_log"][-1]
    check(
        "1e merchant cog's cargo is PAID by the port's folk and its customs go to the port's title (cog_log), "
        "never queued as a credit",
        len(fin_state["train_dues"]) == dues_before
        and len(econ_st["cog_log"]) > log_before
        and cl["customs_d"] > 0 and cl["exempt"] is False
        and cl["paid_d"] > 0 and purse.balance(conn, (purse.TITLE, dst_title0)) == 1000000 + cl["customs_d"]
        and dst_folk0 - _folk(dst_cid) == cl["paid_d"] + cl["customs_d"],
        f"cog_log={econ_st['cog_log'][-1:]}, dst title {purse.balance(conn, (purse.TITLE, dst_title0)) - 1000000}, "
        f"dst folk {dst_folk0 - _folk(dst_cid)}",
    )
    sum_after = (purse.balance(conn, (purse.TITLE, src_title0)) + purse.balance(conn, (purse.TITLE, dst_title0))
                 + purse.balance(conn, (purse.CHAR, m0_cid)) + _folk(src_cid) + _folk(dst_cid))
    check(
        "1e' the whole voyage moved coin between the titles, the shipmaster and the two counties' folk and made "
        "none: the sum is what it was",
        sum_after == sum_before,
        f"{sum_after} vs {sum_before}",
    )
    js_now = cogs._journeys(conn)
    check(
        "1f merchant cog spawned cog_return row",
        any(j.get("kind") == "cog_return" for j in js_now),
        f"journeys={[j.get('kind') for j in js_now]}",
    )

    # ------------------------------------------------------------------
    # 3. Greedy shipmaster customs evasion
    # ------------------------------------------------------------------
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.visible_traits = ['Greedy', 'Ambitious'], "
        "c.hidden_traits = ['Embezzler']",
        {"id": master_cid},
    )
    check("3a master has high greed", cogs._master_greed(conn, master_cid) >= 40)
    evade_trip_id = None
    for cand_i in range(1, 200):
        cand_tid = f"evade_test_{cand_i}"
        fake_j = {"trip_id": cand_tid, "cog_id": cand_tid}
        if cogs._evades_customs(conn, fake_j, master_cid, cur_day):
            evade_trip_id = cand_tid
            break
    check("3b deterministic h01 roll triggers evasion for greedy master", evade_trip_id is not None)
    itin_ev = sl.itinerary(conn, src_sid, dst_sid)
    ev_row = cogs._build_cog_row(
        evade_trip_id, "cog_run", itin_ev, master_cid, "Greedy Master", cur_day,
        cargo={
            "cog_type": "merchant",
            "cog_id": evade_trip_id,
            "good": good,
            "lots": 30,
            "units": 300.0,
            "goods": {good: 300.0},
            "value_d": 3600,
            "origin_price_d": 8,
            "origin_county": src_cid,
            "dest_county": dst_cid,
            "origin_port": src_sid,
            "dest_port": dst_sid,
        },
        cog_id=evade_trip_id,
    )
    dues_pre_ev = len(fin_state["train_dues"])
    dst_t_ev = purse.balance(conn, (purse.TITLE, dst_title0))
    dst_f_ev = _folk(dst_cid)
    p_dst_ev = econ.price_d(econ_st, dst_cid, good)
    cogs.on_arrival(conn, ev_row, state=fin_state, day_ord=cur_day, econ=econ_st)
    last_log = econ_st["cog_log"][-1]
    check(
        "3c greedy master evasion logs customs_d=0, exempt=False, and queues no dues",
        last_log["cog_id"] == evade_trip_id
        and last_log["customs_d"] == 0
        and last_log["exempt"] is False
        and len(fin_state["train_dues"]) == dues_pre_ev,
        f"last_log={last_log}",
    )
    check(
        "3d ...and the smuggler is paid in FULL (the port's title takes no customs): price x units, from the "
        "port's folk (v2.19 B)",
        dst_f_ev - _folk(dst_cid) == last_log["paid_d"] == int(round(300.0 * p_dst_ev))
        and purse.balance(conn, (purse.TITLE, dst_title0)) == dst_t_ev,
        f"paid {last_log.get('paid_d')} vs {int(round(300.0 * p_dst_ev))}",
    )

    # ------------------------------------------------------------------
    # 4. Outland cog: winter block, luxury import, wool/salt/grain export, return never strands master in Sea
    # ------------------------------------------------------------------
    cogs._save_journeys(conn, [])
    winter_d = datetime.date(1066, 1, 15)
    winter_js = []
    w_spawn = cogs._spawn_outland_cogs(
        conn, econ_st, p_map, set(), winter_d, winter_d.toordinal() // 7,
        winter_d.toordinal(), winter_js, set(), set(), force=False,
    )
    check("4a no outland cog spawns in December-February", w_spawn == [] and winter_js == [])

    # Make dst_cid the dearest-luxury port in `comp` and give it a wool_sack surplus
    for g in ec.LUXURY_GOODS:
        econ.county(econ_st, dst_cid)["stock"][g] = 0.0
        econ.county(econ_st, dst_cid)["price"][g] = 1.65
    econ.give(econ_st, dst_cid, "wool_sack", 900.0)
    wool_before = float(econ.county(econ_st, dst_cid)["stock"].get("wool_sack", 0.0))
    wine_before = float(econ.county(econ_st, dst_cid)["stock"].get("wine_cask", 0.0))
    furs_before = float(econ.county(econ_st, dst_cid)["stock"].get("furs_bale", 0.0))
    spice_before = float(econ.county(econ_st, dst_cid)["stock"].get("spice_box", 0.0))

    out_js = []
    out_t0 = purse.balance(conn, (purse.TITLE, dst_title0)) + _folk(dst_cid)
    o_spawn = cogs._spawn_outland_cogs(
        conn, econ_st, {dst_sid: dst_info}, set(), d, week, d_ord,
        out_js, set(), set(), force=True,
    )
    cogs._save_journeys(conn, out_js)
    check("4b outland cog spawned from edge_sea", len(o_spawn) == 1 and len(out_js) == 1)
    out_j = out_js[0]
    out_master = out_j["char_id"]
    # Ensure outland master does not evade customs during this test
    out_j["force_evade_customs"] = False
    cogs._save_journeys(conn, [out_j])

    cur_day = d_ord
    for step in range(1, 25):
        cur_day = d_ord + step
        res = cogs.daily_step(conn, fin_state, cur_day, econ=econ_st)
        if res["arrived"]:
            break

    wine_after = float(econ.county(econ_st, dst_cid)["stock"].get("wine_cask", 0.0))
    furs_after = float(econ.county(econ_st, dst_cid)["stock"].get("furs_bale", 0.0))
    spice_after = float(econ.county(econ_st, dst_cid)["stock"].get("spice_box", 0.0))
    wool_after = float(econ.county(econ_st, dst_cid)["stock"].get("wool_sack", 0.0))
    check(
        "4c outland cog landed 8-15 lots wine and 2-6 lots furs & spices",
        80.0 <= round(wine_after - wine_before, 2) <= 150.0
        and 20.0 <= round(furs_after - furs_before, 2) <= 60.0
        and 20.0 <= round(spice_after - spice_before, 2) <= 60.0,
        f"wine={wine_after - wine_before}, furs={furs_after - furs_before}, spice={spice_after - spice_before}",
    )
    check(
        "4d outland cog bought up to 30 lots of surplus wool",
        0.0 < round(wool_before - wool_after, 2) <= 300.0,
        f"wool_taken={wool_before - wool_after}",
    )
    olog = econ_st["cog_log"][-1]
    out_t1 = purse.balance(conn, (purse.TITLE, dst_title0)) + _folk(dst_cid)
    check(
        "4d' the county's folk PAID for the foreign wares (the customs to its title) and the coin left the map; "
        "the foreigner's purchases of its surplus came back as coin to the folk and the title - never more than "
        "it was paid",
        olog["port_county"] == dst_cid and olog["paid_d"] > 0 and 0 < olog["foreign_in_d"] <= olog["paid_d"]
        and out_t1 - out_t0 == olog["foreign_in_d"] - olog["paid_d"] - olog.get("lifeline_d", 0),
        f"{olog} title {out_t1 - out_t0}",
    )
    js_ret = cogs._journeys(conn)
    check(
        "4e outland cog spawned outland_return row to edge_sea",
        len(js_ret) == 1 and js_ret[0].get("kind") == "cog_return" and js_ret[0].get("outland") is True,
    )

    # Advance outland_return until it reaches edge_sea
    base_day = cur_day
    for step in range(1, 25):
        cur_day = base_day + step
        res = cogs.daily_step(conn, fin_state, cur_day, econ=econ_st)
        if res["arrived"]:
            break
    js_done = cogs._journeys(conn)
    om_loc, om_ltype = _loc_type(conn, out_master)
    check(
        "4f outland_return deleted on arrival at edge_sea and master stays LOCATED_IN port settlement (never Sea)",
        len(js_done) == 0 and om_loc == dst_sid and om_ltype == "Settlement",
        f"js_done={js_done}, master_loc={om_loc} ({om_ltype})",
    )

    # ------------------------------------------------------------------
    # 5. Commissioned lord's cog, weekly routing, own-port exemption, and view
    # ------------------------------------------------------------------
    cogs._save_journeys(conn, [])
    econ_st["cogs"] = {}
    lord_title = tolls.county_title(conn, src_cid)
    purse.transfer(conn, None, (purse.TITLE, lord_title), 5000, "probe seed treasury")
    cog_rec = cogs.on_commissioned(conn, econ_st, lord_title, src_cid, cur_day)
    check(
        "5a on_commissioned creates cog record at county's port with Shipmaster",
        isinstance(cog_rec, dict)
        and cog_rec["id"] in econ_st["cogs"]
        and bool(cog_rec["master"]),
        f"cog_rec={cog_rec}",
    )
    v0 = cogs.view(conn, econ_st, lord_title)
    check(
        "5b cogs.view returns carts.view shape in home state",
        v0["cost_d"] == __import__("db.finance_works", fromlist=["WORKS"]).WORKS["cog"]["cost_d"]
        and v0["upkeep_d"] == 40
        and len(v0["cogs"]) == 1
        and v0["cogs"][0]["state"] == "home",
        f"view={v0}",
    )

    # Make src_cid Lean and dst_cid Plenty with grain_sack so Duty 1 fetches food into src_cid (the lord's own port!)
    econ.county(econ_st, src_cid)["band"] = ec.BAND_LEAN
    econ.county(econ_st, dst_cid)["band"] = ec.BAND_PLENTY
    econ.give(econ_st, dst_cid, "grain_sack", 800.0)
    folk_pre_w = sum(int((c or {}).get("folk_d") or 0) for c in (econ_st.get("counties") or {}).values())
    w_res = cogs.weekly(conn, fe, fin_state, datetime.date.fromordinal(cur_day), cur_day, econ_st)
    folk_post_w = sum(int((c or {}).get("folk_d") or 0) for c in (econ_st.get("counties") or {}).values())
    # v2.19 B: the grain it loaded out of the other county's store paid that county's folk (less its title's
    # customs), on top of the upkeep
    _lj = next((j for j in cogs._journeys(conn) if (j.get("cargo") or {}).get("cog_id") == cog_rec["id"]), None)
    _lp = int(((_lj or {}).get("cargo") or {}).get("paid_d") or 0)
    _lo = str(((_lj or {}).get("cargo") or {}).get("origin_county") or "")
    _ld = (mt_.market_dues(_lp, mt_.dues_mult(conn, fin_state, tolls.county_title(conn, _lo), _lo), cogs.DUES_DIVISOR)
           if _lp and tolls.county_title(conn, _lo) else 0)
    check(
        "5c2 the cog's weekly upkeep reached its port county's folk (coin-conservation, 10-25: was burned), and "
        "the load it bought reached the selling county's folk, less the customs (the week's merchant cogs may "
        "add more: they buy of the folk too)",
        _lp > 0 and folk_post_w - folk_pre_w >= cogs.COG_UPKEEP_D + _lp - _ld,
        f"folk {folk_pre_w} -> {folk_post_w}, load {_lp} customs {_ld}",
    )
    lord_trip = str(cog_rec.get("trip") or "")
    v_out = cogs.view(conn, econ_st, lord_title)
    check(
        "5c cogs.weekly routes idle commissioned cog and pays upkeep",
        bool(lord_trip)
        and v_out["cogs"][0]["state"] == "out"
        and w_res["gold_delta"] < 0,
        f"cog_rec={cog_rec}, view={v_out}",
    )

    # Step until lord's cog arrives at src_cid (his own port county!)
    start_d = cur_day
    for step in range(1, 25):
        cur_day = start_d + step
        res = cogs.daily_step(conn, fin_state, cur_day, econ=econ_st)
        if lord_trip in res["arrived"]:
            break
    lord_log = next(
        (e for e in reversed(econ_st["cog_log"]) if e.get("cog_id") == cog_rec["id"]),
        econ_st["cog_log"][-1] if econ_st.get("cog_log") else {},
    )
    check(
        "5d lord's cog arriving in his own port county logs customs_d=0, exempt=True",
        lord_log.get("cog_id") == cog_rec["id"]
        and lord_log.get("customs_d") == 0
        and lord_log.get("exempt") is True
        and cog_rec["runs"] == 1,
        f"lord_log={lord_log}, cog_rec={cog_rec}",
    )

    # Step return trip home
    ret_trip = str(cog_rec.get("trip") or "")
    start_d = cur_day
    for step in range(1, 25):
        cur_day = start_d + step
        res = cogs.daily_step(conn, fin_state, cur_day, econ=econ_st)
        if not ret_trip or ret_trip in res["arrived"] or not cog_rec.get("trip"):
            break
    v_home = cogs.view(conn, econ_st, lord_title)
    check(
        "5e lord's cog return frees trip and returns state to home",
        cog_rec["trip"] == "" and v_home["cogs"][0]["state"] == "home",
        f"view={v_home}",
    )

    # 5f-5k. Selling a cog (comb f12, 10-25): half the price, paid by the port county's merchants out
    # of their own purses, the folk making up a shortfall; only at the quay; no coin made or lost.
    import copy

    def _world_coin():
        g = int(ph.rows(conn, "MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0][0] or 0)
        t = int(ph.rows(conn, "MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))")[0][0] or 0)
        f = sum(int((c or {}).get("folk_d") or 0) + int((c or {}).get("church_d") or 0)
                for c in (econ_st.get("counties") or {}).values())
        return g + t + f

    holder5 = cogs._holder_of_title(conn, lord_title)
    gave_holder5 = False
    if not holder5:
        holder5 = ph.rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                                "RETURN c.id ORDER BY c.id")[0][0]
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)",
                     {"c": holder5, "t": lord_title})
        gave_holder5 = True
    cog2 = cogs.on_commissioned(conn, econ_st, lord_title, src_cid, cur_day)
    v2 = cogs.view(conn, econ_st, lord_title)
    row2 = next(c for c in v2["cogs"] if c["id"] == cog2["id"])
    check("5f a cog at its quay is sellable and the view says what it fetches",
          row2["sellable"] is True and row2["sale_d"] == cogs.COG_COST_D // 2, f"row={row2}")
    merchant5 = ph.rows(conn, "MATCH (c:Character) WHERE c.id <> $h AND coalesce(c.is_dead, false) = false "
                              "RETURN c.id ORDER BY c.id", {"h": holder5})[0][0]
    saved_roster = copy.deepcopy(econ_st.get("merchants"))
    econ_st["merchants"] = {cog2["port"]: [merchant5]}
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 5000", {"c": merchant5})
    refused = cogs.sell(conn, "not_the_lord", lord_title, cog2["id"], econ_st=econ_st)
    check("5g another man's cog is not sold", not refused["ok"] and refused["reason"] == "not_yours"
          and cog2["id"] in econ_st["cogs"], f"{refused.get('reason')}")
    cog2["trip"] = "probe_trip"
    refused = cogs.sell(conn, holder5, lord_title, cog2["id"], econ_st=econ_st)
    cog2["trip"] = ""
    check("5h a cog at sea is not sold", not refused["ok"] and refused["reason"] == "cog_out"
          and cog2["id"] in econ_st["cogs"], f"{refused.get('reason')}")
    coin0, tg0 = _world_coin(), purse.balance(conn, (purse.TITLE, lord_title))
    res5 = cogs.sell(conn, holder5, lord_title, cog2["id"], econ_st=econ_st)
    check("5i a merchant of the port county buys it for half the price out of his own purse",
          res5["ok"] and res5["refund_d"] == cogs.COG_COST_D // 2
          and res5["from_merchants_d"] == cogs.COG_COST_D // 2 and res5["from_folk_d"] == 0
          and purse.balance(conn, (purse.CHAR, merchant5)) == 5000 - cogs.COG_COST_D // 2,
          f"res={ {k: v for k, v in res5.items() if k != 'cogs'} }")
    check("5j the cog is gone, the owner's chest is paid, and no coin was made or lost",
          cog2["id"] not in econ_st["cogs"]
          and purse.balance(conn, (purse.TITLE, lord_title)) == tg0 + res5["refund_d"]
          and _world_coin() == coin0, f"{coin0} -> {_world_coin()}")
    # no merchant can buy: the folk make up what they can, partially, and the world's coin is unchanged
    econ_st["merchants"] = {}
    cog3 = cogs.on_commissioned(conn, econ_st, lord_title, src_cid, cur_day)
    econ.county(econ_st, src_cid)["folk_d"] = 1000
    coin0 = _world_coin()
    res6 = cogs.sell(conn, holder5, lord_title, cog3["id"], econ_st=econ_st)
    check("5k with no merchant to buy it, the folk pay what they hold (partially) and no more",
          res6["ok"] and res6["from_merchants_d"] == 0 and res6["from_folk_d"] == 1000
          and int(econ.county(econ_st, src_cid)["folk_d"]) == 0 and _world_coin() == coin0,
          f"res={ {k: v for k, v in res6.items() if k != 'cogs'} }")
    # 5l (fix2 E3) the sold cog's "cog" work goes with it, as a foundered cog's does - or the lord is billed its
    # repairs for ever and can never commission another; but while ANOTHER cog of the county still sails, the
    # work (one per county) stands
    from db import finance_works as fw5
    saved_cogs = dict(econ_st.get("cogs") or {})
    econ_st["cogs"] = {}
    cog4 = cogs.on_commissioned(conn, econ_st, lord_title, src_cid, cur_day)
    cog5 = cogs.on_commissioned(conn, econ_st, lord_title, src_cid, cur_day + 1)
    w5 = fw5.works_of(fw5._county_blob(conn, src_cid))
    fw5.mark_built(w5, "cog", cur_day)
    fw5._save_works(conn, src_cid, w5)
    cogs.sell(conn, holder5, lord_title, cog4["id"], econ_st=econ_st)
    check("5l selling one of two cogs of a county leaves the county's cog work standing",
          cog4["id"] not in econ_st["cogs"] and cog5["id"] in econ_st["cogs"]
          and "cog" in fw5.works_of(fw5._county_blob(conn, src_cid)).get("built", {}))
    cogs.sell(conn, holder5, lord_title, cog5["id"], econ_st=econ_st)
    check("5m selling the county's last cog clears works['built']['cog'] (no upkeep on a sold cog, "
          "a replacement can be commissioned)",
          not econ_st["cogs"] and "cog" not in fw5.works_of(fw5._county_blob(conn, src_cid)).get("built", {}))
    econ_st["cogs"] = saved_cogs
    econ_st["merchants"] = saved_roster if saved_roster is not None else {}
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 0", {"c": merchant5})
    if gave_holder5:
        conn.execute("MATCH (c:Character {id: $c})-[e:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE e",
                     {"c": holder5, "t": lord_title})

    # ------------------------------------------------------------------
    # 6. Pirates (1/3 cargo loss) and forced Storm (wreck on coast + drowned master)
    # ------------------------------------------------------------------
    (
        cogs.STORM_PROB_WINTER,
        cogs.STORM_PROB_SHOULDER,
        cogs.STORM_PROB_CALM,
        cogs.PIRATE_PROB,
    ) = orig_odds
    itin_s = sl.itinerary(conn, src_sid, dst_sid)
    st_master, st_name = cogs.ensure_merchant_master(conn, econ_st, src_sid)
    storm_row = cogs._build_cog_row(
        "storm_test_1", "cog_run", itin_s, st_master, st_name, cur_day,
        cargo={
            "cog_type": "merchant",
            "cog_id": "storm_test_1",
            "good": "wool_sack",
            "lots": 30,
            "units": 300.0,
            "goods": {"wool_sack": 300.0},
            "value_d": 3000,
            "origin_price_d": 6,
            "origin_county": src_cid,
            "dest_county": dst_cid,
            "origin_port": src_sid,
            "dest_port": dst_sid,
        },
        cog_id="storm_test_1",
    )
    storm_row["force_pirates"] = True
    cogs._save_journeys(conn, [storm_row])
    p_res = cogs.daily_step(conn, fin_state, cur_day, econ=econ_st)
    js_after_pirate = cogs._journeys(conn)
    check(
        "6a pirates take a third of the cog's cargo",
        "storm_test_1" in p_res["pirated"]
        and len(js_after_pirate) == 1
        and abs(float(js_after_pirate[0]["cargo"]["units"]) - 200.0) < 1e-2,
        f"p_res={p_res}, units={js_after_pirate[0]['cargo']['units'] if js_after_pirate else None}",
    )

    js_after_pirate[0]["force_pirates"] = False
    js_after_pirate[0]["force_storm"] = True
    cogs._save_journeys(conn, js_after_pirate)
    wrecks_before = set((econ_st.get("wrecks") or {}).keys())
    s_res = cogs.daily_step(conn, fin_state, cur_day + 1, econ=econ_st)
    new_wrecks = set((econ_st.get("wrecks") or {}).keys()) - wrecks_before
    dead_row = ph.rows(
        conn,
        "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false), c.death_cause",
        {"id": st_master},
    )
    dead_loc, dead_ltype = _loc_type(conn, st_master)
    w_rec = econ_st["wrecks"][ sorted(new_wrecks)[0] ] if new_wrecks else {}
    check(
        "6b forced storm leaves an open wreck on a coast county and drowns the master",
        "storm_test_1" in s_res["wrecked"]
        and len(new_wrecks) == 1
        and w_rec.get("status") == "open"
        and abs(float((w_rec.get("goods") or {}).get("wool_sack", 0.0)) - 200.0) < 1e-2
        and bool(dead_row and dead_row[0][0] is True and dead_row[0][1] == "road")
        and dead_ltype != "Sea",
        f"s_res={s_res}, wreck={w_rec}, dead={dead_row}, loc={dead_loc} ({dead_ltype})",
    )

    # ------------------------------------------------------------------
    # 7. Blockade prevents sailing to or from a blockaded county's port
    # ------------------------------------------------------------------
    cogs._save_journeys(conn, [])
    econ_st["cogs"] = {}
    econ_st["blockade"] = [src_cid]
    blk_js = []
    blk_spawn = cogs._spawn_merchant_cogs(
        conn, econ_st, {src_sid: src_info, dst_sid: dst_info}, set(econ_st["blockade"]),
        week + 5, cur_day + 5, blk_js, set(), set(),
    )
    blk_out = cogs._spawn_outland_cogs(
        conn, econ_st, {src_sid: src_info}, set(econ_st["blockade"]),
        d, week + 5, cur_day + 5, blk_js, set(), set(), force=True,
    )
    check(
        "7a blockaded port county gets no merchant or outland sailing",
        blk_spawn == [] and blk_out == [] and blk_js == [],
        f"blk_spawn={blk_spawn}, blk_out={blk_out}",
    )
    econ_st["blockade"] = []

    # ------------------------------------------------------------------
    # 8. FY1 review fixes (one check per fix: 8a..8g)
    # ------------------------------------------------------------------
    from db import finance_works as fw

    # 8a (Fix 1 - F01): Live clock tick rolls sea risk once per day, stamps sea_risk_day,
    # drops a foundered cog, and daily_step skips a row already stamped for that day.
    clock_date, _ = tick_engine._game_clock()
    live_day = clock_date.toordinal() if clock_date else cur_day
    itin_live = sl.itinerary(conn, src_sid, dst_sid)
    m_live, n_live = cogs.ensure_merchant_master(conn, econ_st, src_sid)
    pir_row = cogs._build_cog_row(
        "fy1_live_pirate", "cog_run", itin_live, m_live, n_live, live_day - 1,
        cargo={
            "cog_type": "merchant",
            "cog_id": "fy1_live_pirate",
            "good": "wool_sack",
            "lots": 30,
            "units": 300.0,
            "goods": {"wool_sack": 300.0},
            "value_d": 3000,
            "origin_price_d": 6,
            "origin_county": src_cid,
            "dest_county": dst_cid,
            "origin_port": src_sid,
            "dest_port": dst_sid,
        },
        cog_id="fy1_live_pirate",
    )
    pir_row["force_pirates"] = True
    m_fnd, n_fnd = cogs.ensure_merchant_master(conn, econ_st, dst_sid)
    fnd_row = cogs._build_cog_row(
        "fy1_live_storm", "cog_run", itin_live, m_fnd, n_fnd, live_day - 1,
        cargo={
            "cog_type": "merchant",
            "cog_id": "fy1_live_storm",
            "good": "wool_sack",
            "lots": 30,
            "units": 300.0,
            "goods": {"wool_sack": 300.0},
            "value_d": 3000,
            "origin_price_d": 6,
            "origin_county": src_cid,
            "dest_county": dst_cid,
            "origin_port": src_sid,
            "dest_port": dst_sid,
        },
        cog_id="fy1_live_storm",
    )
    fnd_row["force_storm"] = True
    econ.save(conn, econ_st)
    cogs._save_journeys(conn, [pir_row, fnd_row])
    kept_live = tick_engine._advance_journeys(60, [])
    econ_st = econ.load(conn)
    pir_after = next((j for j in kept_live if j.get("trip_id") == "fy1_live_pirate"), None)
    fnd_after = next((j for j in kept_live if j.get("trip_id") == "fy1_live_storm"), None)
    if pir_after is not None:
        pir_after["force_pirates"] = False
        cogs._save_journeys(conn, [pir_after])
    # daily_step for live_day + 1 (P = live_day) must NOT re-roll sea risk on pir_after
    cogs.PIRATE_PROB = 1.0
    cogs.STORM_PROB_CALM = 1.0
    cogs.STORM_PROB_SHOULDER = 1.0
    cogs.STORM_PROB_WINTER = 1.0
    ds_skip = cogs.daily_step(conn, fin_state, live_day + 1, econ=econ_st)
    cogs.STORM_PROB_WINTER = 0.0
    cogs.STORM_PROB_SHOULDER = 0.0
    cogs.STORM_PROB_CALM = 0.0
    cogs.PIRATE_PROB = 0.0
    check(
        "8a live tick rolls sea risk once per day, drops foundered row, and daily_step skips already-stamped day",
        pir_after is not None
        and pir_after.get("sea_risk_day") == live_day
        and abs(float(pir_after["cargo"]["units"]) - 200.0) < 1e-2
        and fnd_after is None
        and ds_skip["wrecked"] == []
        and ds_skip["pirated"] == [],
        f"pir_after={pir_after}, fnd_after={fnd_after}, ds_skip={ds_skip}",
    )

    # 8b (Fix 2 - F01): Outland cog_return reaching edge_sea in a live tick skips arrive_party and keeps master at port.
    om_cid, om_name = cogs.ensure_outland_master(conn, econ_st, dst_sid)
    out_ret_itin = sl.outland_return(conn, dst_sid)
    out_ret_row = cogs._build_cog_row(
        "fy1_outland_ret", "cog_return", out_ret_itin, om_cid, om_name, live_day - 1,
        cargo={"cog_type": "outland", "outland": True, "port_sid": dst_sid},
        cog_id="fy1_outland_ret", outland=True, port_sid=dst_sid,
    )
    out_ret_row["leg_index"] = max(0, len(out_ret_row["itinerary"]) - 1)
    out_ret_row["minutes_done"] = max(0, int(out_ret_row["minutes_total"]) - 5)
    cogs._save_journeys(conn, [out_ret_row])
    kept_out = tick_engine._advance_journeys(60, [])
    om_loc2, om_ltype2 = _loc_type(conn, om_cid)
    check(
        "8b outland cog_return arrival in live tick skips arrive_party, deletes row, and keeps master at port",
        kept_out == [] and om_loc2 == dst_sid and om_ltype2 == "Settlement",
        f"kept_out={kept_out}, loc={om_loc2} ({om_ltype2})",
    )

    # 8c (Fix 3 - F02): _build_cog_row sets clock_day=-1, clock_min=0; same-day _build_return_row sets clock_day=day_ord, clock_min=1440.
    fresh_row = cogs._build_cog_row(
        "fy1_fresh_clock", "cog_run", itin_live, m_live, n_live, live_day,
        cargo={"cog_type": "merchant", "origin_port": src_sid, "dest_port": dst_sid},
    )
    arrived_same_day = dict(fresh_row, clock_day=live_day, clock_min=300)
    ret_same_day = cogs._build_return_row(conn, arrived_same_day, live_day)
    cogs._save_journeys(conn, [ret_same_day])
    kept_ret = tick_engine._advance_journeys(600, [])
    check(
        "8c new cog row has clock_day=-1 and same-day return row has clock_day=day_ord, clock_min=1440 (not moved same day)",
        fresh_row["clock_day"] == -1
        and fresh_row["clock_min"] == 0
        and ret_same_day is not None
        and ret_same_day["clock_day"] == live_day
        and ret_same_day["clock_min"] == 1440
        and len(kept_ret) == 1
        and kept_ret[0]["minutes_done"] == 0,
        f"fresh={fresh_row['clock_day']}, ret={(ret_same_day or {}).get('clock_day')}/{(ret_same_day or {}).get('clock_min')}",
    )

    # 8d (Fix 4 - F03): Lord's cog checks purse.balance first, refuses empty treasury, and caps units to affordable lots.
    cogs._save_journeys(conn, [])
    econ_st["cogs"] = {}
    cur_bal = purse.balance(conn, (purse.TITLE, lord_title))
    if cur_bal > 0:
        purse.transfer(conn, (purse.TITLE, lord_title), None, cur_bal, "drain for fy1 8d")
    cog_d = cogs.on_commissioned(conn, econ_st, lord_title, src_cid, live_day)
    # his own county has nothing in store (his own surplus would travel free - below): only another
    # lord's county could supply this run, and it sells for coin
    for g_ in list(econ.county(econ_st, src_cid)["stock"].keys()):
        econ.county(econ_st, src_cid)["stock"][g_] = 0.0
    econ.county(econ_st, src_cid)["band"] = ec.BAND_LEAN
    econ.county(econ_st, dst_cid)["band"] = ec.BAND_PLENTY
    econ.county(econ_st, dst_cid)["stock"]["grain_sack"] = 500.0
    econ.reprice_county(econ_st, dst_cid)
    # isolate the sale: the lord's cog buys from the CHEAPEST plenty/enough port county (Duty 1), so
    # on a world with another such county holding grain (northwatchmoor) it sailed for that one and
    # never took dst_cid's - the check is of the purse cap, not of which county sells
    for cid_ in econ_st["counties"]:
        if cid_ not in (src_cid, dst_cid):
            for g_ in ec.FOOD_GOODS:
                if g_ in econ.county(econ_st, cid_).get("stock", {}):
                    econ.county(econ_st, cid_)["stock"][g_] = 0.0
    # ...and the lord's own BARN too (Duty 4 ships a barn's surplus free of charge: on this world the
    # seat fort's barn held grain, so the empty-treasury week sailed from the barn, not the store)
    econ_st["barns"] = {}
    # v2.19 B: his own county's folk BUY the grain he brings them (5k left them with nothing): give them a purse
    econ.county(econ_st, src_cid)["folk_d"] = econ.folk_reserve(econ_st, src_cid) + 100000
    dst_grain_before = float(econ.county(econ_st, dst_cid)["stock"]["grain_sack"])
    dst_t_8d = purse.balance(conn, (purse.TITLE, tolls.county_title(conn, dst_cid))) + _folk(dst_cid)
    # Empty treasury -> no run and no grain taken from dst_cid
    cogs.weekly(conn, fe, fin_state, datetime.date.fromordinal(live_day), live_day, econ_st)
    dst_grain_empty = float(econ.county(econ_st, dst_cid)["stock"]["grain_sack"])
    no_free_take = (cog_d["trip"] == "" and abs(dst_grain_empty - dst_grain_before) < 1e-3)
    # that week also spawned MERCHANT cogs bound for his county (on northwatchmoor three): their
    # inbound pay is promised out of the county folk's buying power (`inflight_pay`), which left the
    # lord's own load no room to sell into - clear them so the second week tests the purse cap alone
    cogs._save_journeys(conn, [])
    # Give enough for COG_UPKEEP_D + exactly 20 units (2 lots) of grain_sack
    p_grain = max(1, int(econ.price_d(econ_st, dst_cid, "grain_sack")))
    afford_units = 20.0
    purse.transfer(
        conn, None, (purse.TITLE, lord_title),
        cogs.COG_UPKEEP_D + int(afford_units * p_grain),
        "seed partial treasury for fy1 8d",
    )
    cogs.weekly(conn, fe, fin_state, datetime.date.fromordinal(live_day + 7), live_day + 7, econ_st)
    dst_grain_capped = float(econ.county(econ_st, dst_cid)["stock"]["grain_sack"])
    taken_capped = round(dst_grain_before - dst_grain_capped, 2)
    check(
        "8d lord's cog refuses empty-treasury store buy and caps units to what treasury can pay for",
        no_free_take
        and bool(cog_d["trip"])
        and abs(taken_capped - afford_units) < 1e-2
        and purse.balance(conn, (purse.TITLE, lord_title)) == 0
        and purse.balance(conn, (purse.TITLE, tolls.county_title(conn, dst_cid))) + _folk(dst_cid)
        >= dst_t_8d + int(round(taken_capped * p_grain)),
        f"no_free_take={no_free_take}, trip={cog_d['trip']}, taken_capped={taken_capped}, p_grain={p_grain}"
        f" lordbal={purse.balance(conn, (purse.TITLE, lord_title))} dstt={purse.balance(conn, (purse.TITLE, tolls.county_title(conn, dst_cid)))} folk={_folk(dst_cid)} need={dst_t_8d + int(round(taken_capped * p_grain))}",
    )

    # 8e (Fix 5 - F04): Top-title policy resolution, no barn food export under focus='stores',
    # household reserve kept in Duty 4, and LocationNode.larder synced on barn_take.
    cogs._save_journeys(conn, [])
    cog_d["trip"] = ""
    econ.county(econ_st, src_cid)["band"] = ec.BAND_ENOUGH
    econ.county(econ_st, dst_cid)["band"] = ec.BAND_ENOUGH
    for cid in (src_cid, dst_cid):
        for g in list(econ.county(econ_st, cid)["stock"].keys()):
            econ.county(econ_st, cid)["stock"][g] = 0.0
    owner_cid = cogs._holder_of_title(conn, lord_title)
    top_tid = cogs._top_title_of(conn, owner_cid, fallback_tid=lord_title)
    seat_fort = str(fe._seat_fort(conn, lord_title) or (fe._seat_fort(conn, top_tid) if top_tid else "") or src_cid)
    min_pd = cogs._barn_min_food_pd(conn, lord_title, top_tid)
    pd_per_grain = max(1, int(ec.good_food_pd("grain_sack")))
    reserve_u = float(min_pd // pd_per_grain)
    spare_u = 30.0
    econ_st.setdefault("barns", {})[seat_fort] = {"grain_sack": reserve_u + spare_u}
    fin_state.setdefault("policy", {})[lord_title] = {"focus": "accounts", "trade_good": ""}
    fin_state["policy"][top_tid] = {"focus": "stores", "trade_good": ""}
    pick_stores = cogs._pick_lord_cog_run(
        conn, fe, fin_state, econ_st, cog_d["id"], cog_d,
        {src_sid: src_info, dst_sid: dst_info}, set(), live_day + 14,
    )
    fin_state["policy"][top_tid] = {"focus": "accounts", "trade_good": ""}
    econ.county(econ_st, dst_cid)["price"]["grain_sack"] = 1.65
    cogs.weekly(conn, fe, fin_state, datetime.date.fromordinal(live_day + 14), live_day + 14, econ_st)
    barn_rem_pd = int(econ.barn_food_pd(econ_st, seat_fort))
    larder_rows = ph.rows(
        conn, "MATCH (l:LocationNode {id: $f}) RETURN coalesce(l.larder, -1)", {"f": seat_fort}
    )
    larder_db = int(larder_rows[0][0]) if larder_rows else -1
    check(
        "8e top-title policy respected, no barn food export under stores, reserve kept in duty 4, and larder synced",
        pick_stores is None
        and bool(cog_d["trip"])
        and barn_rem_pd >= min_pd
        and larder_db == barn_rem_pd,
        f"pick_stores={pick_stores}, trip={cog_d['trip']}, barn_rem_pd={barn_rem_pd}, min_pd={min_pd}, larder_db={larder_db}",
    )

    # 8f (Fix 6 - F06): When lord's cog founders, "cog" is removed from works["built"] on the home port county blob.
    w_built = fw.works_of(fw._county_blob(conn, src_cid))
    fw.mark_built(w_built, "cog", live_day)
    fw._save_works(conn, src_cid, w_built)
    purse.transfer(conn, None, (purse.TITLE, lord_title), 5000, "seed for can_start cog")
    title_dict = {"id": lord_title, "tier": "Count", "holder_cid": owner_cid, "county_ids": [src_cid]}
    can_before, reason_before = fw.can_start(conn, fin_state, title_dict, src_cid, "cog")
    lord_j = next((j for j in cogs._journeys(conn) if j.get("trip_id") == cog_d["trip"]), None)
    if lord_j is not None:
        cogs._founder_cog(conn, lord_j, (lord_j.get("sea_nodes") or [None])[0], live_day + 15, fin_state, econ_st)
    can_after, reason_after = fw.can_start(conn, fin_state, title_dict, src_cid, "cog")
    check(
        "8f foundering lord's cog clears works['built']['cog'] on home county so can_start allows another",
        can_before is False
        and reason_before == "already_built"
        and "cog" not in fw.works_of(fw._county_blob(conn, src_cid)).get("built", {})
        and can_after is True,
        f"before=({can_before}, {reason_before}), after=({can_after}, {reason_after})",
    )

    # 8g (Fix 7 - F07): rider_fog.mask shows viewer's owned cog/cart/train even outside visible counties.
    here_cid = rf.viewer_county(conn, owner_cid, [])
    vis_cids = ({here_cid} | rf.neighbours(conn, here_cid)) if here_cid else set()
    far_x, far_y = None, None
    for cand_cid, c_rec in sorted(econ_st.get("counties", {}).items()):
        if cand_cid not in vis_cids and isinstance(c_rec.get("xy"), (list, tuple)) and len(c_rec["xy"]) >= 2:
            far_x, far_y = float(c_rec["xy"][0]), float(c_rec["xy"][1])
            break
    far_row = {
        "character_id": m_live,
        "x": far_x,
        "y": far_y,
        "eta_minutes": 120,
        "is_player": False,
        "kind": "cog_run",
        "position": {"kind": "road", "t": 0.5, "path": [[0.0, 0.0], [10.0, 10.0]]},
        "_j": {
            "v": 2,
            "kind": "cog_run",
            "public": True,
            "trip_id": "fy1_fog_owned",
            "char_id": m_live,
            "char_name": n_live,
            "is_player": False,
            "to": dst_sid,
            "cargo": {
                "cog_type": "lord",
                "owner_title": lord_title,
                "good": "grain_sack",
                "lots": 10,
                "value_d": 500,
            },
        },
    }
    stranger_row = {
        "character_id": om_cid,
        "x": far_x,
        "y": far_y,
        "eta_minutes": 120,
        "is_player": False,
        "kind": "cog_run",
        "position": {"kind": "road", "t": 0.5, "path": [[0.0, 0.0], [10.0, 10.0]]},
        "_j": {
            "v": 2,
            "kind": "cog_run",
            "public": True,
            "trip_id": "fy1_fog_stranger",
            "char_id": om_cid,
            "char_name": om_name,
            "is_player": False,
            "to": dst_sid,
            "cargo": {
                "cog_type": "merchant",
                "good": "grain_sack",
                "lots": 10,
                "value_d": 500,
            },
        },
    }
    masked = rf.mask(conn, owner_cid, [far_row, stranger_row], debug=False)
    check(
        "8g rider_fog.mask always shows viewer's owned cog/cart/train outside visible counties",
        len(masked) == 1
        and masked[0]["character_id"] == m_live
        and masked[0]["known"] is True
        and masked[0]["route"] is True
        and "cargo" in masked[0],
        f"masked={masked}",
    )

    # ------------------------------------------------------------------
    # 9. Scarcity v2.10 point 3: a foreign ship fills a MAP-WIDE shortage; the buyer's coin
    #    leaves the map (a sink); capped a month; the buyer must be able to pay
    # ------------------------------------------------------------------
    import copy
    cogs._save_journeys(conn, [])
    LG = "tools_crate"
    for cid in econ_st["counties"]:
        pr = econ.county(econ_st, cid)["price"]
        for g in ec.GOODS:
            pr[g] = 1.0
    short0 = cogs.map_shortages(econ_st)
    for cid in list(econ_st["counties"])[:len(econ_st["counties"]) // 2 - 1]:
        econ.county(econ_st, cid)["price"][LG] = 3.0        # under half of the counties: a local dearth
    check("9a a good dear in under half the counties is a local dearth, not a map-wide shortage",
          short0 == [] and cogs.map_shortages(econ_st) == [])
    for cid in econ_st["counties"]:
        econ.county(econ_st, cid)["price"][LG] = 3.0
    short = cogs.map_shortages(econ_st)
    check("9b the median county at 2.5x or more makes it a map-wide shortage (luxuries and perishables never)",
          [g for _m, g in short] == [LG], str(short))
    dst_title = tolls.county_title(conn, dst_cid)
    bal0 = purse.balance(conn, (purse.TITLE, dst_title))
    if bal0:
        purse.transfer(conn, (purse.TITLE, dst_title), None, bal0, "probe 9 reset")
    purse.transfer(conn, None, (purse.TITLE, dst_title), 100000, "probe 9 seed the buyer")
    econ_st.pop("lifeline", None)
    econ.county(econ_st, dst_cid)["stock"][LG] = 0.0
    for g in ec.LUXURY_GOODS:
        econ.county(econ_st, dst_cid)["stock"][g] = 0.0
    life_js = []
    life_spawn = cogs._spawn_outland_cogs(
        conn, econ_st, {dst_sid: dst_info}, set(), d, week, d_ord, life_js, set(), set(), force=True)
    lrow = life_js[0] if life_js else {}
    lcg = lrow.get("cargo") or {}
    check("9c the outland cog carries the scarce good (4 lots) beside the luxuries, to the harbour",
          len(life_spawn) == 1 and lcg.get("lifeline") == {LG: float(cogs.LIFELINE_LOTS * ec.LOT_UNITS)}
          and (lcg.get("goods") or {}).get(LG) == lcg["lifeline"][LG]
          and lcg.get("dest_county") == dst_cid and "wine_cask" in (lcg.get("goods") or {}),
          str(lcg))
    check("9d ...and counts against the month's cap",
          (econ_st.get("lifeline") or {}).get("n") == 1)
    # the lifeline tests below follow the SCARCE good alone (the luxuries the same ship carries are
    # bought too - checked in 9j)
    lux_row = copy.deepcopy(lrow)
    lrow["cargo"]["goods"] = {LG: lcg["lifeline"][LG]}
    unit_d = max(1, int(round(ec.good_base_d(LG) * cogs.LIFELINE_PRICE_MULT)))
    cost_d = int(lcg["lifeline"][LG] * unit_d)
    stock0 = float(econ.county(econ_st, dst_cid)["stock"].get(LG, 0.0))
    t0 = purse.balance(conn, (purse.TITLE, dst_title))
    fin9 = {"train_dues": [], "train_log": [], "tidings": []}
    ret9 = cogs.on_arrival(conn, copy.deepcopy(lrow), state=fin9, day_ord=d_ord + 6, econ=econ_st)
    t1 = purse.balance(conn, (purse.TITLE, dst_title))
    stock1 = float(econ.county(econ_st, dst_cid)["stock"].get(LG, 0.0))
    last9 = econ_st["cog_log"][-1]
    check("9e on arrival the county's title pays 2.5x base for it, the coin goes to NO ONE, and the goods land",
          t0 - t1 == cost_d and abs(stock1 - stock0 - lcg["lifeline"][LG]) < 1e-6
          and last9.get("lifeline_d") == cost_d and unit_d == int(round(ec.good_base_d(LG) * 2.5)),
          f"title {t0}->{t1} (cost {cost_d}), stock {stock0}->{stock1}, log {last9}")
    # a buyer who cannot pay the whole bill gets what he can pay for; one with no purse, nothing
    part = copy.deepcopy(lrow)
    part["trip_id"] = part["trip_id"] + "_part"
    purse.transfer(conn, (purse.TITLE, dst_title), None, purse.balance(conn, (purse.TITLE, dst_title)), "probe 9 drain")
    purse.transfer(conn, None, (purse.TITLE, dst_title), unit_d * 7 + 3, "probe 9 poor buyer")
    s_a = float(econ.county(econ_st, dst_cid)["stock"].get(LG, 0.0))
    cogs.on_arrival(conn, part, state=fin9, day_ord=d_ord + 7, econ=econ_st)
    s_b = float(econ.county(econ_st, dst_cid)["stock"].get(LG, 0.0))
    check("9g a buyer who can pay for 7 units of the 40 takes 7 and the title keeps the change",
          abs((s_b - s_a) - 7.0) < 1e-6 and purse.balance(conn, (purse.TITLE, dst_title)) == 3,
          f"landed {s_b - s_a}, left {purse.balance(conn, (purse.TITLE, dst_title))}")
    none_row = copy.deepcopy(lrow)
    none_row["trip_id"] = none_row["trip_id"] + "_none"
    purse.transfer(conn, (purse.TITLE, dst_title), None, purse.balance(conn, (purse.TITLE, dst_title)), "probe 9 drain")
    s_c = float(econ.county(econ_st, dst_cid)["stock"].get(LG, 0.0))
    cogs.on_arrival(conn, none_row, state=fin9, day_ord=d_ord + 8, econ=econ_st)
    check("9h a buyer with an empty purse is sold nothing (a lifeline for those who can pay)",
          float(econ.county(econ_st, dst_cid)["stock"].get(LG, 0.0)) == s_c)
    econ_st["lifeline"] = {"month": f"{d.year:04d}-{int(d.month):02d}", "n": cogs.LIFELINE_PER_MONTH}
    purse.transfer(conn, None, (purse.TITLE, dst_title), 100000, "probe 9 seed again")
    # 9j: the luxuries on the same ship are PAID for by the port's title (customs kept) and the coin LEAVES the map
    fund_t = purse.balance(conn, (purse.TITLE, dst_title))
    purse.transfer(conn, None, (purse.TITLE, dst_title), 200000, "probe 9j seed")
    lux_t0 = purse.balance(conn, (purse.TITLE, dst_title)) + int(econ.county(econ_st, dst_cid).get("folk_d") or 0)
    lux_f0 = int(econ.county(econ_st, dst_cid).get("folk_d") or 0)
    lux_stock0 = {g_: float(econ.county(econ_st, dst_cid)["stock"].get(g_, 0.0)) for g_ in ec.LUXURY_GOODS}
    lux_row["trip_id"] = lux_row["trip_id"] + "_lux"
    lux_row["cargo"]["goods"] = {g_: u_ for g_, u_ in lux_row["cargo"]["goods"].items() if g_ in ec.LUXURY_GOODS}
    lux_row["cargo"].pop("lifeline", None)
    lux_row["force_evade_customs"] = False
    cogs.on_arrival(conn, lux_row, state=fin9, day_ord=d_ord + 9, econ=econ_st)
    llog = econ_st["cog_log"][-1]
    landed = sum(float(econ.county(econ_st, dst_cid)["stock"].get(g_, 0.0)) - lux_stock0[g_] for g_ in ec.LUXURY_GOODS)
    lux_t1 = purse.balance(conn, (purse.TITLE, dst_title)) + int(econ.county(econ_st, dst_cid).get("folk_d") or 0)
    check("9j the luxuries are BOUGHT by the port's folk (v2.19 B; the customs to its title), the coin leaves the "
          "map; the foreigner spends back no more than that on the county's surplus",
          landed > 0 and llog["paid_d"] > 0 and llog["customs_d"] > 0 and 0 <= llog["foreign_in_d"] <= llog["paid_d"]
          and lux_f0 > int(econ.county(econ_st, dst_cid).get("folk_d") or 0)
          and lux_t0 - lux_t1 == llog["paid_d"] - llog["foreign_in_d"],
          str(llog))
    check("9i the month's cap holds: no fourth cargo in a month",
          cogs._lifeline_plan(conn, econ_st, [(dst_sid, dst_info)], f"{d.year:04d}-{int(d.month):02d}") is None
          and cogs._lifeline_plan(conn, econ_st, [(dst_sid, dst_info)], "1066-07") is not None)
    econ_st.pop("lifeline", None)

    # ------------------------------------------------------------------
    # 9k-9n. M7 balance of trade (user D5, b62243ae): a foreign cog pays, at the catalog BASE price,
    #        for the port's TRUE surplus (above target, food above its need, only from enough/plenty);
    #        luxury imports still take coin off the map. Measured on the realm's whole coin.
    # ------------------------------------------------------------------
    def _m7_row(tag, goods=None):
        econ_st.pop("lifeline", None)
        js_ = []
        cogs._spawn_outland_cogs(conn, econ_st, {dst_sid: dst_info}, set(), d, week, d_ord, js_,
                                 set(), set(), force=True)
        econ_st.pop("lifeline", None)
        row_ = copy.deepcopy(js_[0])
        row_["trip_id"] = f"{row_['trip_id']}_m7{tag}"
        row_["cargo"]["goods"] = dict(goods or {})
        row_["cargo"].pop("lifeline", None)
        row_["cargo"].pop("good", None)
        row_["force_evade_customs"] = False
        return row_

    def _m7_clear():
        c_ = econ.county(econ_st, dst_cid)
        for g_ in list(c_["stock"].keys()):
            if g_ in ("wool_sack", "salt_sack", "grain_sack") or g_ in ec.LUXURY_GOODS:
                c_["stock"][g_] = 0.0
        c_["band"] = ec.BAND_ENOUGH
        return c_

    m7_fin = {"train_dues": [], "train_log": [], "tidings": []}

    # 9k a pure wool surplus sells at BASE price (the local price is made absurd to prove it): the realm's
    # coin rises by exactly stock-taken x base (the Count's customs stay on the map)
    c_m7 = _m7_clear()
    c_m7["stock"]["wool_sack"] = float(econ.target_of(econ_st, dst_cid, "wool_sack")) * 4.0 + 50.0
    c_m7["price"]["wool_sack"] = 9.0
    wool_m7 = float(c_m7["stock"]["wool_sack"])
    coin_a = _world_coin()
    cogs.on_arrival(conn, _m7_row("a"), state=m7_fin, day_ord=d_ord + 20, econ=econ_st)
    coin_b = _world_coin()
    wool_taken = round(wool_m7 - float(econ.county(econ_st, dst_cid)["stock"]["wool_sack"]), 2)
    log_a = econ_st["cog_log"][-1]
    exp_a = int(round(wool_taken * max(1, ec.good_base_d("wool_sack"))))
    check("9k a foreign cog buying the port's true wool surplus raises the realm's coin by exactly the price "
          "at BASE (not the local dearth price); dues stay on the map",
          wool_taken > 0 and exp_a > 0 and log_a["foreign_in_d"] == exp_a and log_a["paid_d"] == 0
          and coin_b - coin_a == exp_a,
          f"taken {wool_taken} expected {exp_a} log {log_a} coin {coin_a}->{coin_b}")

    # 9l a port with nothing above target sells nothing (stock at target is no surplus)
    c_m7 = _m7_clear()
    for g_ in ("wool_sack", "salt_sack", "grain_sack"):
        c_m7["stock"][g_] = float(econ.target_of(econ_st, dst_cid, g_))
    stock_l = {g_: float(c_m7["stock"][g_]) for g_ in ("wool_sack", "salt_sack", "grain_sack")}
    coin_a = _world_coin()
    cogs.on_arrival(conn, _m7_row("l"), state=m7_fin, day_ord=d_ord + 21, econ=econ_st)
    check("9l a port with nothing above its target sells nothing: no goods leave, no coin comes in",
          all(float(econ.county(econ_st, dst_cid)["stock"][g_]) == stock_l[g_] for g_ in stock_l)
          and econ_st["cog_log"][-1]["foreign_in_d"] == 0 and _world_coin() == coin_a,
          str(econ_st["cog_log"][-1]))

    # 9m a famine port's grain never leaves, however much it holds
    c_m7 = _m7_clear()
    c_m7["band"] = ec.BAND_FAMINE
    c_m7["stock"]["grain_sack"] = float(econ.target_of(econ_st, dst_cid, "grain_sack")) * 4.0 + 50.0
    grain_m = float(c_m7["stock"]["grain_sack"])
    coin_a = _world_coin()
    cogs.on_arrival(conn, _m7_row("m"), state=m7_fin, day_ord=d_ord + 22, econ=econ_st)
    famine_pop = econ._county_meta(econ_st, dst_cid)[0]
    check("9m a famine port's grain never leaves: stock untouched, nothing paid",
          famine_pop > 0 and float(econ.county(econ_st, dst_cid)["stock"]["grain_sack"]) == grain_m
          and econ_st["cog_log"][-1]["foreign_in_d"] == 0 and _world_coin() == coin_a,
          f"pop {famine_pop} grain {grain_m}->{econ.county(econ_st, dst_cid)['stock']['grain_sack']} "
          f"log {econ_st['cog_log'][-1]}")

    # 9n luxury imports with nothing to export still take coin OFF the map: the realm loses exactly what
    # the port's folk paid (the customs only move to the Count)
    c_m7 = _m7_clear()
    for g_ in ec.LUXURY_GOODS:
        c_m7["price"][g_] = 1.65
    c_m7["folk_d"] = int(econ.folk_reserve(econ_st, dst_cid)) + 200000
    coin_a = _world_coin()
    cogs.on_arrival(conn, _m7_row("n", {"wine_cask": 100.0}), state=m7_fin, day_ord=d_ord + 23, econ=econ_st)
    log_n = econ_st["cog_log"][-1]
    check("9n luxury imports still take coin off the map: the realm's coin falls by exactly what the port paid",
          log_n["paid_d"] > 0 and log_n["foreign_in_d"] == 0 and _world_coin() - coin_a == -log_n["paid_d"],
          f"log {log_n} coin {coin_a}->{_world_coin()}")

    # ------------------------------------------------------------------
    # 10. Scarcity v2.12: the steward asks first, for a PLAYER's county only
    # ------------------------------------------------------------------
    from db import council_intel  # noqa: F401  (the same package as the economy view's)
    pid_rows = ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")
    pid = pid_rows[0][0] if pid_rows else ""
    holder_rows = ph.rows(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN h.id ORDER BY h.id",
                          {"t": dst_title})
    old_holders = [r[0] for r in holder_rows]
    for h_ in old_holders:
        conn.execute("MATCH (h:Character {id: $h})-[e:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE e",
                     {"h": h_, "t": dst_title})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)",
                 {"c": pid, "t": dst_title})
    src_title = tolls.county_title(conn, src_cid)

    def fund(title, n):
        bal = purse.balance(conn, (purse.TITLE, title))
        if bal:
            purse.transfer(conn, (purse.TITLE, title), None, bal, "probe 10 reset")
        if n:
            purse.transfer(conn, None, (purse.TITLE, title), n, "probe 10 seed")

    fund(dst_title, 100000)
    fund(src_title, 100000)
    econ.county(econ_st, dst_cid)["stock"][LG] = 0.0
    econ.county(econ_st, src_cid)["stock"][LG] = 0.0
    units = float(lcg["lifeline"][LG])
    cost_all = int(units * unit_d)
    fin10 = {"train_dues": [], "train_log": [], "tidings": []}
    row10 = copy.deepcopy(lrow)
    row10["trip_id"] = row10["trip_id"] + "_ask"
    t0 = purse.balance(conn, (purse.TITLE, dst_title))
    cogs.on_arrival(conn, copy.deepcopy(row10), state=fin10, day_ord=d_ord + 20, econ=econ_st)
    offers = fin10.get("lifeline_offers") or {}
    oid = f"lifeline|{row10['trip_id']}|{LG}"
    o10 = offers.get(oid) or {}
    check("10a a cargo bound for the lord's county is HELD as an offer: nothing charged, nothing landed",
          purse.balance(conn, (purse.TITLE, dst_title)) == t0
          and float(econ.county(econ_st, dst_cid)["stock"].get(LG, 0.0)) == 0.0
          and o10.get("state") == "open" and o10.get("units") == units and o10.get("unit_d") == unit_d
          and o10.get("expires_day") == d_ord + 20 + cogs.LIFELINE_OFFER_DAYS and o10.get("title_id") == dst_title,
          str(o10))
    check("10b ...and the steward's word is in the tidings",
          any("foreign cog" in t_ and "awaits your answer" in t_ for t_ in fin10["tidings"]), str(fin10["tidings"]))
    cogs.on_arrival(conn, copy.deepcopy(row10), state=fin10, day_ord=d_ord + 20, econ=econ_st)
    check("10c a replayed arrival raises nothing twice", len(fin10["lifeline_offers"]) == 1)
    view10 = cogs.offers_view(conn, fin10, dst_title)
    check("10d the book lists it: good, units, price, cost, what the chest can bear, days left",
          len(view10) == 1 and view10[0]["id"] == oid and view10[0]["good"] == LG
          and view10[0]["total_d"] == cost_all and view10[0]["afford_units"] == int(units)
          and view10[0]["unit_d"] == unit_d and view10[0]["pay_d"] == cost_all
          and cogs.offers_view(conn, fin10, "title_nobody") == [], str(view10))
    # the routes work on the SAVED states: persist both, then answer
    econ.save(conn, econ_st)
    cogs._save_fin_state(conn, fin10)
    bad = cogs.accept_lifeline(conn, "nobody", oid)
    check("10e only the title's holder may answer", bad.get("ok") is False and bad.get("reason") == "not_yours", str(bad))
    check("10f an unknown offer is refused", cogs.accept_lifeline(conn, pid, "lifeline|nope")["reason"] == "no_such_offer")
    res = cogs.accept_lifeline(conn, pid, oid)
    e2 = econ.load(conn)
    f2 = cogs._load_fin_state(conn)
    check("10g ACCEPT: the county's title pays for the lot (the coin leaves the map) and it lands",
          res.get("ok") and res["bought"] == units and res["paid_d"] == cost_all
          and purse.balance(conn, (purse.TITLE, dst_title)) == t0 - cost_all
          and abs(float(econ.county(e2, dst_cid)["stock"].get(LG, 0.0)) - units) < 1e-6
          and f2["lifeline_offers"][oid]["state"] == "accepted" and e2["cog_log"][-1].get("lifeline_d") == cost_all,
          str(res))
    check("10h answering twice is refused (settled)", cogs.accept_lifeline(conn, pid, oid).get("reason") == "settled")
    check("10i ...and a settled offer leaves the book", cogs.offers_view(conn, f2, dst_title) == [])

    # REFUSE: nothing charged; the cog sails on to the next needy port that is not the lord's
    econ_st = e2
    row_r = copy.deepcopy(lrow)
    row_r["trip_id"] = lrow["trip_id"] + "_refuse"
    fin_r = cogs._load_fin_state(conn)
    cogs.on_arrival(conn, copy.deepcopy(row_r), state=fin_r, day_ord=d_ord + 30, econ=econ_st)
    oid_r = f"lifeline|{row_r['trip_id']}|{LG}"
    econ.save(conn, econ_st)
    cogs._save_fin_state(conn, fin_r)
    t_r0 = purse.balance(conn, (purse.TITLE, dst_title))
    s_src0 = float(econ.county(econ_st, src_cid)["stock"].get(LG, 0.0))
    res_r = cogs.refuse_lifeline(conn, pid, oid_r)
    e3 = econ.load(conn)
    f3 = cogs._load_fin_state(conn)
    check("10j REFUSE: the lord is not charged and the cargo sails on to another county's port",
          res_r.get("ok") and purse.balance(conn, (purse.TITLE, dst_title)) == t_r0
          and f3["lifeline_offers"][oid_r]["state"] == "refused"
          and res_r["sailed_to"] and res_r["sailed_to"] != dst_cid
          and float(econ.county(e3, res_r["sailed_to"])["stock"].get(LG, 0.0)) > 0.0
          and any("sails on" in t_ for t_ in f3["tidings"]), str(res_r))
    check("10k ...and it never sails on to a port the lord holds (nobody is asked twice)",
          res_r["sailed_to"] != dst_cid and not cogs._is_player_concerned(
              conn, {}, tolls.county_title(conn, res_r["sailed_to"])))

    # LAPSE: the days run out (the lord was away) - the daily step sails it on, once
    econ_st = e3
    row_l = copy.deepcopy(lrow)
    row_l["trip_id"] = lrow["trip_id"] + "_lapse"
    fin_l = {"train_dues": [], "train_log": [], "tidings": []}
    cogs.on_arrival(conn, copy.deepcopy(row_l), state=fin_l, day_ord=d_ord + 40, econ=econ_st)
    oid_l = f"lifeline|{row_l['trip_id']}|{LG}"
    t_l0 = purse.balance(conn, (purse.TITLE, dst_title))
    cogs.daily_step(conn, fin_l, d_ord + 40 + cogs.LIFELINE_OFFER_DAYS, econ=econ_st)
    check("10l on its last day the offer still stands", fin_l["lifeline_offers"][oid_l]["state"] == "open")
    cogs.daily_step(conn, fin_l, d_ord + 41 + cogs.LIFELINE_OFFER_DAYS, econ=econ_st)
    sl_ = fin_l["lifeline_offers"][oid_l]
    check("10m the day after, it LAPSES: nothing charged, the cargo sails on, a tiding says so",
          sl_["state"] == "expired" and sl_.get("sailed_to") and sl_["sailed_to"] != dst_cid
          and purse.balance(conn, (purse.TITLE, dst_title)) == t_l0
          and any("sails on" in t_ for t_ in fin_l["tidings"]), str(sl_))
    n_t = len(fin_l["tidings"])
    cogs.daily_step(conn, fin_l, d_ord + 50 + cogs.LIFELINE_OFFER_DAYS, econ=econ_st)
    check("10n a lapsed offer is settled once (a replayed day sails nothing twice)",
          len(fin_l["tidings"]) == n_t and fin_l["lifeline_offers"][oid_l]["state"] == "expired")
    cogs.daily_step(conn, fin_l, d_ord + 41 + cogs.LIFELINE_OFFER_DAYS + cogs.LIFELINE_OFFER_KEEP_DAYS + 1, econ=econ_st)
    check("10o a settled offer is forgotten after a month", oid_l not in fin_l["lifeline_offers"])

    # an answer too late: the offer is past its days and the clock has not yet swept it
    row_e = copy.deepcopy(lrow)
    row_e["trip_id"] = lrow["trip_id"] + "_late"
    fin_e = cogs._load_fin_state(conn)
    cogs.on_arrival(conn, copy.deepcopy(row_e), state=fin_e, day_ord=d_ord + 60, econ=econ_st)
    oid_e = f"lifeline|{row_e['trip_id']}|{LG}"
    fin_e["lifeline_offers"][oid_e]["expires_day"] = cogs._clock(conn)[0] - 1
    econ.save(conn, econ_st)
    cogs._save_fin_state(conn, fin_e)
    t_e0 = purse.balance(conn, (purse.TITLE, dst_title))
    late = cogs.accept_lifeline(conn, pid, oid_e)
    check("10p yes, too late: the cog has sailed - 'lapsed', nothing charged",
          late.get("ok") is False and late.get("reason") == "lapsed"
          and purse.balance(conn, (purse.TITLE, dst_title)) == t_e0
          and cogs._load_fin_state(conn)["lifeline_offers"][oid_e]["state"] == "expired", str(late))

    # a poor chest: buys what it can pay for, the rest sails on; an empty one cannot say yes
    row_p = copy.deepcopy(lrow)
    row_p["trip_id"] = lrow["trip_id"] + "_poor"
    fin_p = cogs._load_fin_state(conn)
    cogs.on_arrival(conn, copy.deepcopy(row_p), state=fin_p, day_ord=d_ord + 70, econ=econ_st)
    oid_p = f"lifeline|{row_p['trip_id']}|{LG}"
    fund(dst_title, 0)
    econ.save(conn, econ_st)
    cogs._save_fin_state(conn, fin_p)
    short = cogs.accept_lifeline(conn, pid, oid_p)
    check("10q an empty chest cannot say yes: the offer stays open for the lord to find coin or refuse",
          short.get("ok") is False and short.get("reason") == "short_coin"
          and cogs._load_fin_state(conn)["lifeline_offers"][oid_p]["state"] == "open", str(short))
    fund(dst_title, unit_d * 7 + 3)
    part = cogs.accept_lifeline(conn, pid, oid_p)
    check("10r a chest that can pay for 7 units of the 40 buys 7 (keeps the change); the rest sails on",
          part.get("ok") and part["bought"] == 7.0 and purse.balance(conn, (purse.TITLE, dst_title)) == 3
          and part["sailed"] is True, str(part))
    check("10s the answer is a door of its own (the finance routes call it)",
          hasattr(__import__("finance_api"), "post_lifeline_accept")
          and hasattr(__import__("finance_api"), "post_lifeline_refuse"))

    # an NPC county keeps the automatic purchase (nothing is asked of anyone)
    conn.execute("MATCH (c:Character {id: $c})-[e:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE e",
                 {"c": pid, "t": dst_title})
    for h_ in old_holders:
        conn.execute("MATCH (h:Character {id: $h}), (t:TitleNode {id: $t}) CREATE (h)-[:HOLDS_TITLE]->(t)",
                     {"h": h_, "t": dst_title})
    fund(dst_title, 100000)
    econ_st = econ.load(conn)
    econ.county(econ_st, dst_cid)["stock"][LG] = 0.0
    row_n = copy.deepcopy(lrow)
    row_n["trip_id"] = lrow["trip_id"] + "_npc"
    fin_n = {"train_dues": [], "train_log": [], "tidings": []}
    tn0 = purse.balance(conn, (purse.TITLE, dst_title))
    cogs.on_arrival(conn, row_n, state=fin_n, day_ord=d_ord + 80, econ=econ_st)
    check("10t an NPC county still buys the lifeline at once: paid, landed, no offer raised",
          not fin_n.get("lifeline_offers") and tn0 - purse.balance(conn, (purse.TITLE, dst_title)) == cost_all
          and abs(float(econ.county(econ_st, dst_cid)["stock"].get(LG, 0.0)) - units) < 1e-6)


def main():
    work = tempfile.mkdtemp(
        prefix="cogs_probe_",
        dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None,
    )
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "cogs_probe"))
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


if __name__ == "__main__":
    sys.exit(main())
