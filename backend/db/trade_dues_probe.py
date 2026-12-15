"""M5 probe (db/trade_dues_probe.py): trade pays its way.

Verifies:
1. econ_step.week_step accrues NO production dues (coin-conservation 2026-10-25: a workshop's output
   goes into the county store and the title sells it, so a coin toll on top counted it twice):
   st["prod_dues"] stays empty however much the workshops make, and a replayed week is a no-op.
2. TRADE PAYS ITS WAY (user, 10-25): merchant_travel.spawn_weekly charges NO export dues - the merchant
   pays the ORIGIN county the whole price for the cargo; on_arrival has the DESTINATION's FOLK pay him the
   price less the market dues (v2.19 B: the market is theirs; the dues go to their title as the sale is
   struck, never queued), uncapped (nothing is minted), and folk who cannot pay buy nothing - the goods
   ride home unsold.
3. cogs._spawn_merchant_cogs: the same - no export dues, the shipmaster paid the origin in full, no cap;
   an outland cog carries no export dues rider (port worlds only; skipped otherwise).

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe trade_dues_probe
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
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import tick_engine  # noqa: E402
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="trade_dues_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "trade_dues_probe"))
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


def _gold(conn, cid):
    rows = ph.rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})
    return int(rows[0][0]) if rows else 0


def run(conn):
    from db import econ, econ_catalog as ec, econ_step, merchant_travel as mt, tolls

    _live_locs = {}
    tick_engine.configure(conn, None, lambda: _live_locs)
    w_ord, _w_date = econ.world_date(conn)
    est0 = econ.load(conn)
    econ.ensure_seeded(conn, est0, today_ord=w_ord, d=_w_date)
    econ.save(conn, est0)

    _production_dues(econ, ec, econ_step, est0)
    _export_dues_carts(conn, econ, mt, tolls)
    _export_dues_cogs(conn, econ, ec, tolls)


def _production_dues(econ, ec, econ_step, est0):
    st = copy.deepcopy(est0)
    cids = sorted(st["counties"])
    a, b = cids[0], cids[1]
    june = datetime.date(1066, 6, 14)       # before the September harvest turn

    def ind(kind, i, level):
        return {"id": f"td_{kind}_{i}", "kind": kind, "level": level, "worked": 6}
    # County A: a woodcutter (taxed), a mine and a mill (exempt). County B: mine + mill only.
    st["counties"][a]["industries"] = [ind("woodcutter", 1, 2), ind("mine", 2, 3), ind("mill", 3, 1)]
    st["counties"][b]["industries"] = [ind("mine", 4, 3), ind("mill", 5, 1)]
    for cid in cids:
        if cid not in (a, b):
            st["counties"][cid]["industries"] = []
        st["counties"][cid]["harvest_year"] = june.year
    st["last_week"] = -1
    st.pop("prod_dues", None)
    real_price = econ.price_d
    econ.price_d = lambda _st, _cid, _g: 10          # a flat price so the expectation is exact
    try:
        has_sea = bool(st["counties"][a].get("has_sea"))
        cap = ec.industry_cap("woodcutter", has_sea=has_sea)
        # scarcity P1: an industry stops at its production ceiling, so start the woodcutter's
        # county with no timber and expect the lesser of two levels' output and the ceiling
        st["counties"][a].setdefault("stock", {})["timber_load"] = 0.0
        made = min(2 * cap, econ.prod_ceiling(st, a, "timber_load"))
        stock_before = float(st["counties"][a]["stock"].get("timber_load") or 0.0)
        econ_step.week_step(None, st, {}, june.toordinal(), june)
        pd = st.get("prod_dues") or {}
        made_u = float(st["counties"][a]["stock"].get("timber_load") or 0.0) - stock_before
        check("1a the workshop made goods (into the county store) and owes no coin dues",
              made_u > 0 and not any(pd.values()), f"made={made_u} dues={pd}")
        check("1b the output was capped as before, not by dues",
              made_u <= made + 1e-6, f"made {made_u} ceiling {made}")
        check("1c no other county owes anything", all(not v for v in pd.values()), f"pd={pd}")
        snap = copy.deepcopy(pd)
        econ_step.week_step(None, st, {}, june.toordinal(), june)
        check("1d replaying the same week is a no-op", (st.get("prod_dues") or {}) == snap,
              f"{snap} -> {st.get('prod_dues')}")
        for c in st["counties"].values():
            for i in c["industries"]:
                i["worked"] = 6                       # week_step spends the week's worked days
        econ_step.week_step(None, st, {}, june.toordinal() + 7, june + datetime.timedelta(days=7))
        check("1e the next week accrues none either", not any((st.get("prod_dues") or {}).values()),
              f"{st.get('prod_dues')}")
    finally:
        econ.price_d = real_price


def _export_dues_carts(conn, econ, mt, tolls):
    """Trade pays its way (user, 10-25): there are no export dues and no margin cap - the merchant PAYS
    the origin county's title for the cargo, the destination's title pays him the price less its dues
    (kept), and what a train earns is the real gap, uncapped, because nothing is minted."""
    D = tick_engine._game_clock()[0].toordinal()
    W = D // 7
    w = mt.hop_table(conn)
    markets = mt.wanting_markets(conn)
    cids = sorted(w["market"])
    est = econ.load(conn)
    conn.execute("MATCH (t:TitleNode {tier: 'Count'}) SET t.gold = 200000")
    for c in est["counties"]:                    # v2.19 B: the folk are the market's buyers
        est["counties"][c]["folk_d"] = econ.folk_reserve(est, c) + 200000
    pair = None
    for o_cid in cids:
        if not tolls.county_title(conn, o_cid):
            continue
        for m in markets:
            d_cid = m["county_id"]
            if d_cid != o_cid and w["hops"].get(o_cid, {}).get(d_cid) is not None:
                pair = (o_cid, m)
                break
        if pair:
            break
    check("2.0 found a titled origin county with a reachable market", pair is not None)
    if pair is None:
        return
    o_cid, dest = pair
    d_cid = dest["county_id"]
    good = "wool_sack"
    for c in cids:
        est["counties"][c]["stock"][good] = 0.0
        econ.reprice_county(est, c)
    econ.give(est, o_cid, good, 400.0)
    econ.reprice_county(est, o_cid)
    econ.reprice_county(est, d_cid)
    econ.save(conn, est)
    tick_engine._save_journeys([j for j in tick_engine._load_journeys()
                                if j.get("kind") not in mt.MERCHANT_KINDS])
    st = {}
    row = mt.spawn_weekly(conn, st, W + 1, D, econ=est)
    check("2a spawn_weekly spawned a merchant run", row is not None)
    if row is None:
        return
    cg = row["cargo"]
    src_cid = cg["origin_county"]
    p_src = int(cg["origin_price_d"])
    units = float(cg["units"])
    check("2b no export dues: nothing queued for the origin title, none on the cargo (the county was PAID the "
          "whole price instead)",
          not [d for d in st.get("train_dues", []) if d.get("trip_id") == row["trip_id"]]
          and "export_dues_d" not in cg and cg["paid_d"] == int(round(units * p_src)),
          f"queued={st.get('train_dues')} cargo={cg.get('export_dues_d')} paid={cg.get('paid_d')}")
    check("2c the margin cap is gone (there is nothing minted to cap)", not hasattr(mt, "MARGIN_CAP_PCT"))
    # arrival: the destination's title pays the merchant the price less its dues
    m_cid = row["char_id"]
    d_title = tolls.county_title(conn, cg["dest_county"])
    p_dst = econ.price_d(est, cg["dest_county"], cg["good"])
    val = int(round(units * p_dst))
    arr_dues = mt.market_dues(val, mt.dues_mult(conn, st, d_title, cg["dest_county"]))

    def _folk(c_):
        return int(est["counties"][c_].get("folk_d") or 0)

    row["tolls"] = []
    before, d_before, f_before = _gold(conn, m_cid), _tgold(conn, d_title), _folk(cg["dest_county"])
    mt.on_arrival(conn, row, state=st, day_ord=D + 3, econ=est)
    got = _gold(conn, m_cid) - before
    check("2d arrival pays the merchant the price less the market dues, out of the county's FOLK's purse",
          got == val - arr_dues and f_before - _folk(cg["dest_county"]) == val,
          f"got {got} want {val - arr_dues}; folk {f_before - _folk(cg['dest_county'])}")
    check("2e the dues reach the destination title as the sale is struck (no queue, no later credit)",
          not [d for d in st["train_dues"] if d.get("trip_id") == row["trip_id"]]
          and _tgold(conn, d_title) - d_before == arr_dues and arr_dues > 0, f"{st['train_dues']}")
    # a wide-spread cargo (bought at 1d a unit) earns its whole gap - nothing caps it, because nothing is
    # minted: the coin comes out of the destination's chest, not from nowhere
    row2 = copy.deepcopy(row)
    row2["cargo"]["origin_price_d"] = 1
    row2["trip_id"] = str(row["trip_id"]) + "_wide"
    before, d_before, f_before = _gold(conn, m_cid), _tgold(conn, d_title), _folk(cg["dest_county"])
    mt.on_arrival(conn, row2, state=st, day_ord=D + 4, econ=est)
    got2 = _gold(conn, m_cid) - before
    check("2f a wide-spread cargo's profit is the real gap, uncapped - and it is the county's folk's coin",
          got2 > 0 and got2 + (_tgold(conn, d_title) - d_before) == f_before - _folk(cg["dest_county"])
          and got2 > int(0.25 * units * 1),
          f"got {got2} (units {units})")
    # folk at their reserve buy nothing: the goods are NOT given free; they ride home unsold
    est["counties"][cg["dest_county"]]["folk_d"] = econ.folk_reserve(est, cg["dest_county"]) + 3
    row3 = copy.deepcopy(row)
    row3["trip_id"] = str(row["trip_id"]) + "_poor"
    before = _gold(conn, m_cid)
    stock_pre = float(econ.load(conn)["counties"][cg["dest_county"]]["stock"].get(cg["good"], 0.0))
    ret3 = mt.on_arrival(conn, row3, state=st, day_ord=D + 5, econ=est)
    stock_post = float(econ.load(conn)["counties"][cg["dest_county"]]["stock"].get(cg["good"], 0.0))
    check("2g a county whose folk hold no more than their reserve buys nothing: the goods are not given free, "
          "they ride home",
          _gold(conn, m_cid) == before and abs(stock_post - stock_pre) < 1e-6
          and ret3 is not None and (ret3["cargo"].get("unsold") or {}).get("units") == units,
          f"merchant +{_gold(conn, m_cid) - before}, stock {stock_post - stock_pre}, ret={ret3 and ret3['cargo']}")


def _tgold(conn, t):
    rows = ph.rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": t})
    return int(rows[0][0]) if rows else 0


def _export_dues_cogs(conn, econ, ec, tolls):
    from db import cogs, sea_lanes as sl
    p_map = sl.ports(conn)
    by_comp = {}
    for sid, info in sorted(p_map.items()):
        by_comp.setdefault(info["component"], []).append((sid, info))
    pair = None
    for comp, plist in sorted(by_comp.items()):
        seen = {}
        for sid, info in plist:
            seen.setdefault(info["county"], (sid, info))
        if len(seen) >= 2 and any(tolls.county_title(conn, c) for c in seen):
            pair = sorted(seen.items())
            break
    if pair is None:
        print("SKIP 3.x: world has no two port counties in one component")
        return
    (src_cid, (src_sid, src_info)), (dst_cid, (dst_sid, dst_info)) = pair[0], pair[1]
    if not tolls.county_title(conn, src_cid):
        (src_cid, (src_sid, src_info)), (dst_cid, (dst_sid, dst_info)) = pair[1], pair[0]
    est = econ.load(conn)
    econ.ensure_seeded(conn, est)
    fin = {"train_dues": []}
    d_ord = datetime.date(1066, 6, 15).toordinal()
    week = d_ord // 7
    good = "iron_bar"
    for cid in est["counties"]:
        c_rec = econ.county(est, cid)
        for g in list((c_rec.get("stock") or {}).keys()):
            c_rec["stock"][g] = econ.target_of(est, cid, g)
        econ.reprice_county(est, cid)
    econ.give(est, src_cid, good, 600.0)
    est["counties"][dst_cid]["stock"][good] = 0.0
    econ.reprice_county(est, src_cid)
    econ.reprice_county(est, dst_cid)
    conn.execute("MATCH (t:TitleNode {tier: 'Count'}) SET t.gold = 500000")
    for cid in est["counties"]:                  # v2.19 B: the port's folk are the buyers
        est["counties"][cid]["folk_d"] = econ.folk_reserve(est, cid) + 500000
    ports = {src_sid: src_info, dst_sid: dst_info}
    journeys, ids, away = [], set(), set()
    spawned = cogs._spawn_merchant_cogs(conn, est, ports, set(), week, d_ord, journeys, ids, away,
                                        fin_st=fin)
    check("3a merchant cog spawned", len(spawned) >= 1 and bool(journeys), f"spawned={spawned}")
    if not journeys:
        return
    cg = journeys[0]["cargo"]
    mine = [d for d in fin["train_dues"] if d.get("trip_id") == cg["cog_id"]]
    check("3b no export dues for a cog either: nothing queued, none on the cargo, the origin was paid in full",
          not mine and "export_dues_d" not in cg
          and cg["paid_d"] == int(round(float(cg["units"]) * int(cg["origin_price_d"]))),
          f"queued={mine} cargo={cg.get('export_dues_d')} paid={cg.get('paid_d')}")
    check("3c the cog margin cap is gone", not hasattr(cogs, "MARGIN_CAP_PCT"))
    # outland cogs carry no export dues rider either
    o_j = []
    cogs._spawn_outland_cogs(conn, est, ports, set(), datetime.date.fromordinal(d_ord), week, d_ord,
                             o_j, set(), set(), force=True)
    check("3d outland cogs carry no export dues", all("export_dues_d" not in x["cargo"] for x in o_j),
          f"n={len(o_j)}")


if __name__ == "__main__":
    sys.exit(main())
