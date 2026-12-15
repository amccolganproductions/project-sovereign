"""Trade pays its way - the conservation probe (user decision 2026-10-25: "no coin is created by trade").

Run via run_probes.py --probe trade_conservation_probe (a pristine world copy).

  A. Six weeks of merchant trains on a world copy: the SUM of every title, character purse, folk and church
     purse in the realm is unchanged by trade (only the one-time working stakes of the merchants it minted
     are added); v2.19 B, the market belongs to its folk: exporters' FOLK are paid and importers' FOLK pay,
     each county's title takes its market dues on both, no county's commons are emptied, merchants profit.
  B. An importer that cannot pay buys less: a county whose folk hold no more than their reserve is no
     destination at all, a middling one is sent only what its folk can afford, a train that reaches folk
     who ran dry on the road sells what they bear - the folk pay the price, the merchant takes it less the
     dues, the title the dues, to the penny - and the rest rides home and is bought back by the origin's
     folk; a merchant with no coin buys nothing.
  C. The lord's wain: a county's folk buy its load - another lord's paying the owner the price less the
     dues (the dues to their lord), his own paying him the whole price (the dues are his) - and folk with
     nothing buy nothing.
  D. A merchant cog: the shipmaster buys of the origin's folk (customs to its title), the port's folk buy
     from him (customs to theirs), what they cannot pay for sails home and is bought back; the sum is
     whole. A foreign ship's luxuries leave the map as coin and the foreigner spends back no more than
     that, paid to the port's folk.
  E. The player's monthly account carries the book notes ("Goods bought at market", "Goods sold abroad",
     "Market dues on your county's trade") and the month is struck once.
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
    work = tempfile.mkdtemp(prefix="trade_conservation_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "trade_conservation_probe"))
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


def gold(conn, cid):
    r = ph.rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})
    return int(r[0][0]) if r else 0


def tgold(conn, t):
    r = ph.rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": t})
    return int(r[0][0]) if r else 0


def set_tgold(conn, t, n):
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $n", {"t": t, "n": int(n)})


def total_coin(conn, est):
    """Every title chest, every character purse, and every county's folk and church purse in the econ
    state `est` the trade runs on: the realm's coin (tills are not touched by trade)."""
    t = ph.rows(conn, "MATCH (t:TitleNode) RETURN coalesce(sum(t.gold), 0)")[0][0]
    c = ph.rows(conn, "MATCH (c:Character) RETURN coalesce(sum(c.gold), 0)")[0][0]
    f = sum(int(r.get("folk_d") or 0) + int(r.get("church_d") or 0)
            for r in (est.get("counties") or {}).values() if isinstance(r, dict))
    return int(t) + int(c) + int(f)


def folk(est, cid):
    return int((est["counties"].get(cid) or {}).get("folk_d") or 0)


def set_folk(est, cid, n):
    est["counties"][cid]["folk_d"] = int(n)


def n_merchants(conn):
    return int(ph.rows(conn, "MATCH (c:Character) WHERE 'Merchant' IN c.roles RETURN count(c)")[0][0])


def run(conn):
    from db import carts, cogs, econ, econ_catalog as ec, finance_engine as fe  # noqa: F401
    from db import merchant_travel as mt, purse, sea_lanes as sl, tolls

    _live_locs = {}
    tick_engine.configure(conn, None, lambda: _live_locs)
    D = tick_engine._game_clock()[0].toordinal()
    W = D // 7
    w = mt.hop_table(conn)
    cids = sorted(w["market"])
    est = econ.load(conn)
    econ.ensure_seeded(conn, est)
    titles_of = mt.county_titles(conn)
    real_p = mt._robbery_p
    mt._robbery_p = lambda *a, **k: 0.0
    # tally every transfer that makes or burns coin, by its label
    flows = {}
    _orig_transfer = purse.transfer

    def _tally(conn_, src, dst, pence, why, **kw):
        moved = _orig_transfer(conn_, src, dst, pence, why, **kw)
        if moved and (src is None) != (dst is None):
            flows.setdefault(str(why), [0, 0])[0 if src is None else 1] += int(moved)
        return moved
    purse.transfer = _tally

    # every Count's chest is stocked and every county's folk hold a purse well above their reserve (the
    # market is theirs, v2.19 B); six counties hold a glut of six different goods the markets lack
    for t in titles_of.values():
        set_tgold(conn, t, 50000)
    for c in cids:
        set_folk(est, c, econ.folk_reserve(est, c) + 50000)
    glut = ["wool_sack", "timber_load", "salt_sack", "iron_bar", "cloth_bolt", "ale_cask"]
    for g in glut:
        for c in cids:
            est["counties"][c]["stock"][g] = 0.0
    for i, g in enumerate(glut):
        econ.give(est, cids[i], g, 400.0)
    for c in cids:
        econ.reprice_county(est, c)
    econ.save(conn, est)
    tick_engine._save_journeys([j for j in tick_engine._load_journeys()
                                if j.get("kind") not in mt.MERCHANT_KINDS])

    # ------------------------------------------------------------------
    # A. Six weeks of trains: the realm's coin is whole
    # ------------------------------------------------------------------
    start_gold = {t: tgold(conn, t) for t in titles_of.values()}
    start_folk = {c: folk(est, c) for c in cids}
    S0 = total_coin(conn, est)
    m0 = n_merchants(conn)
    st = {}
    seen = {}
    for wk in range(6):
        day0 = D + 7 * wk
        mt.spawn_weekly(conn, st, W + wk, day0, econ=est)
        for r in tick_engine._load_journeys():
            if r.get("kind") == mt.KIND:
                seen.setdefault(r["trip_id"], copy.deepcopy(r))
        for dd in range(1, 8):
            mt.daily_step(conn, st, day0 + dd, econ=est)
    end_day = D + 42
    for extra in range(80):
        end_day += 1
        mt.daily_step(conn, st, end_day, econ=est)
        if not [j for j in tick_engine._load_journeys() if j.get("kind") in mt.MERCHANT_KINDS]:
            break
    check("A0 trains set out and came in over the six weeks", len(seen) >= 3 and len(
        [e for e in st["train_log"] if e["kind"] == "arrived"]) >= 3, f"seen={len(seen)} log={len(st['train_log'])}")
    new_souls = n_merchants(conn) - m0
    S1 = total_coin(conn, est)
    burned = {k: v[1] for k, v in flows.items() if v[1]}
    check("A1 trade made no coin: the realm's total is what it was, plus only the working stakes of the "
          "merchants minted on the way (less what bandits took off an empty wagon where no outlaw could keep it)",
          S1 - S0 == new_souls * mt.MERCHANT_STAKE_D - sum(burned.values()) and new_souls >= 1,
          f"delta {S1 - S0}, new souls {new_souls} x {mt.MERCHANT_STAKE_D}; flows {flows}")
    check("A1b the only coin that entered the map is the stakes; the only coin that left is bandits' share",
          set(k for k, v in flows.items() if v[0]) == {"merchant_stake"}
          and flows["merchant_stake"][0] == new_souls * mt.MERCHANT_STAKE_D
          and set(burned) <= {"paid off bandits on the road"}, str(flows))
    book = st.get("trade_book") or {}
    origins = {c["cargo"]["origin_county"] for c in seen.values()}
    dests = {e["dest_county"] for e in st["train_log"] if e["kind"] == "arrived"}
    exp_ok = all(((book.get(titles_of.get(o)) or {}).get("now") or {}).get("mkt_out_d", 0) > 0 for o in origins)
    imp_ok = all(((book.get(titles_of.get(d)) or {}).get("now") or {}).get("mkt_in_d", 0) > 0 for d in dests)
    dues_ok = all(((book.get(titles_of.get(c)) or {}).get("now") or {}).get("dues_d", 0) > 0 for c in origins | dests)
    check("A2 exporters' markets (their folk) were PAID for what they sold and importers' markets PAID for what "
          "they bought, and each county's title took its market dues on both (v2.19 B)",
          exp_ok and imp_ok and dues_ok, f"exporters {exp_ok} importers {imp_ok} dues {dues_ok}")
    check("A2b no title's own book was moved by its folk's trade (titles sold and bought nothing here)",
          all(int((((book.get(t) or {}).get("now") or {}).get("in_d", 0))) == 0
              and int((((book.get(t) or {}).get("now") or {}).get("out_d", 0))) == 0 for t in titles_of.values()))
    # per title: end = start + the market dues it took + the tolls it took (tolls only ever add to a title)
    drift = {}
    for t in titles_of.values():
        now = (book.get(t) or {}).get("now") or {}
        drift[t] = tgold(conn, t) - (start_gold[t] + int(now.get("dues_d", 0)))
    check("A3 every title's chest is accounted for by the market dues and the tolls it took: no title paid "
          "for its folk's imports or was paid for their exports",
          all(v >= 0 for v in drift.values()), f"{[v for v in drift.values() if v < 0]}")
    check("A4 no train emptied the commons: no county's folk fell below their reserve on trade (a purchase is at "
          "most a share of what they hold above it)",
          all(folk(est, c) >= min(start_folk[c], econ.folk_reserve(est, c)) for c in cids),
          str([c for c in cids if folk(est, c) < min(start_folk[c], econ.folk_reserve(est, c))][:4]))
    merch_gain = sum(
        gold(conn, cid) - mt.MERCHANT_STAKE_D for (cid,) in ph.rows(
            conn, "MATCH (c:Character) WHERE 'Merchant' IN c.roles RETURN c.id ORDER BY c.id"))
    check("A5 the merchants who rode were paid the real gap (a profit overall)", merch_gain > 0, str(merch_gain))
    arrived = [e for e in st["train_log"] if e["kind"] == "arrived"]
    check("A6 the dues a county keeps are a tenth of the price, never tens of thousands",
          all(e["dues_d"] <= (e["paid_d"] + e["dues_d"]) // mt.DUES_DIVISOR + 1 for e in arrived)
          and all(e["dues_d"] < 3000 for e in arrived), str([e["dues_d"] for e in arrived][:8]))
    check("A7 nothing was queued as a dues credit", st["train_dues"] == [])

    # ------------------------------------------------------------------
    # B. The importer who cannot pay buys less; the merchant who cannot pay buys nothing
    # ------------------------------------------------------------------
    markets = mt.wanting_markets(conn)
    noroute = {}
    # a poor chest is no destination: fresh stock, then chest at 0
    est = econ.load(conn)
    for c in cids:
        for g in glut:
            est["counties"][c]["stock"][g] = 0.0
    econ.give(est, cids[0], "wool_sack", 400.0)
    for c in cids:
        econ.reprice_county(est, c)
    dest_m = next(m for m in markets if m["county_id"] != cids[0]
                  and w["hops"].get(cids[0], {}).get(m["county_id"]) is not None)
    D_CID = dest_m["county_id"]
    D_TITLE = titles_of[D_CID]
    O_CID, O_TITLE = cids[0], titles_of[cids[0]]
    set_tgold(conn, D_TITLE, 10 ** 6)                       # a rich lord does not make his market a buyer
    set_folk(est, D_CID, econ.folk_reserve(est, D_CID))     # ...folk who hold only their reserve buy nothing
    room = mt._dest_room(conn, {}, markets, [], titles_of, econ_st=est)
    cand = mt._county_candidates(w, markets, est, O_CID, D, noroute, room=room)
    check("B1 a destination whose folk hold no more than their reserve is not a candidate (however rich its "
          "lord): trains are not sent where the buyer cannot pay",
          not any(m["county_id"] == D_CID for (_mg, _h, _s, _g, m, _p) in cand)
          and any(m["county_id"] == D_CID for (_mg, _h, _s, _g, m, _p) in
                  mt._county_candidates(w, markets, est, O_CID, D, noroute, room=None)),
          f"{[(g, m['county_id'] == D_CID) for (_a, _b, _c, g, m, _p) in cand][:5]}")
    # a middling chest is sent only what it can afford
    good = "wool_sack"
    p_dst = econ.price_d(est, D_CID, good)
    lot_pay = mt.LOT_UNITS * p_dst                                             # the folk pay the whole price
    set_folk(est, D_CID, econ.folk_reserve(est, D_CID)
             + int((2.5 * lot_pay) / mt.TRADE_BUY_SHARE))                      # power for two lots and a half
    room = mt._dest_room(conn, {}, markets, [], titles_of, econ_st=est)
    src_sid = w["market"][O_CID]
    m_cid, _mn = mt.ensure_merchant_for_settlement(conn, est, src_sid, county_id=O_CID)
    purse.transfer(conn, None, (purse.CHAR, m_cid), 500000, "probe merchant purse")
    eng = mt._engine_for(conn)
    itin = mt._carriage_itinerary(eng, src_sid, dest_m["settlement_id"])
    row = mt._build_row(conn, eng, O_CID, dest_m, good, D, set(), econ_st=est, itinerary=itin,
                        lots_override=9, room_d=room[D_CID])
    check("B2 a middling purse of folk is sent a train trimmed to the lots they can pay for",
          row is not None and row["cargo"]["lots"] == 2, f"lots={row and row['cargo']['lots']} room={room[D_CID]}")
    # a merchant with no coin buys nothing
    away_ = set()
    for _ in range(mt._merchant_cap(conn, O_CID) + 2):           # fill the roster: no room for a fresh soul
        c_, _n = mt.ensure_merchant_for_settlement(conn, est, src_sid, county_id=O_CID, away_cids=away_)
        if c_:
            away_.add(c_)
    for cid_ in (est.get("merchants") or {}).get(src_sid, []):
        conn.execute("MATCH (c:Character {id: $id}) SET c.gold = 120", {"id": cid_})     # above ruin, under a lot
    econ.give(est, O_CID, "arms_crate", 100.0)                  # a dear good: a lot of it costs 240d or more
    econ.reprice_county(est, O_CID)
    p_o = econ.price_d(est, O_CID, "arms_crate")
    stock_arms = float(est["counties"][O_CID]["stock"].get("arms_crate", 0.0))
    r_poor = mt._build_row(conn, eng, O_CID, dest_m, "arms_crate", D, set(), econ_st=est, itinerary=itin,
                           lots_override=3, room_d=10 ** 6)
    check("B3 a merchant who cannot pay for even one lot is not picked: no cargo is bought, none taken",
          r_poor is None and p_o * mt.LOT_UNITS > 120
          and float(est["counties"][O_CID]["stock"].get("arms_crate", 0.0)) == stock_arms,
          f"row={r_poor and r_poor['char_id']} lot={p_o * mt.LOT_UNITS}")

    # a train that reaches a chest that has dried up sells what the chest bears; the rest rides home
    for c in cids:
        est["counties"][c]["stock"][good] = 0.0
    econ.give(est, O_CID, good, 400.0)
    for c in cids:
        econ.reprice_county(est, c)
    set_folk(est, D_CID, econ.folk_reserve(est, D_CID) + 100000)
    for cid_ in est["merchants"][src_sid]:
        conn.execute("MATCH (c:Character {id: $id}) SET c.gold = 500000", {"id": cid_})
    st_b = {}
    row = mt._build_row(conn, eng, O_CID, dest_m, good, D + 200, set(), econ_st=est, itinerary=itin,
                        lots_override=8, room_d=room.get(D_CID, 10 ** 6) * 100)
    ok_row = row is not None
    check("B4 a train was built for the dried-up-chest test", ok_row)
    if ok_row:
        row["tolls"] = []
        taken = econ.take(est, O_CID, good, row["cargo"]["lots"] * mt.LOT_UNITS)
        m_buy0, of_buy0, ot_buy0 = gold(conn, row["char_id"]), folk(est, O_CID), tgold(conn, O_TITLE)
        paid = mt.pay_origin(conn, st_b, (purse.CHAR, row["char_id"]), O_TITLE, taken,
                             row["cargo"]["origin_price_d"], key="probe_b|buy", day_ord=D + 200, why="probe",
                             o_cid=O_CID, econ_st=est)
        o_dues = tgold(conn, O_TITLE) - ot_buy0
        check("B4b the merchant paid the ORIGIN's folk for the cargo, its title taking the market dues "
              "(a tenth, the one rate), to the penny",
              paid > 0 and m_buy0 - gold(conn, row["char_id"]) == paid
              and folk(est, O_CID) - of_buy0 == paid - o_dues
              and o_dues == mt.market_dues(paid, mt.dues_mult(conn, st_b, O_TITLE, O_CID)) and o_dues > 0,
              f"paid {paid} folk +{folk(est, O_CID) - of_buy0} dues {o_dues}")
        row["cargo"]["units"] = taken
        row["cargo"]["paid_d"] = paid
        units = float(taken)
        p_now = econ.price_d(est, D_CID, good)
        full = int(round(units * p_now))
        # the folk ran dry while it was on the road: they can bear only about half of the cargo
        set_folk(est, D_CID, econ.folk_reserve(est, D_CID) + int((full * 0.5) / mt.TRADE_BUY_SHARE))
        S_b0 = total_coin(conn, est)
        stock_d0 = float(est["counties"][D_CID]["stock"].get(good, 0.0))
        m_gold0, o_t0, d_t0 = gold(conn, row["char_id"]), tgold(conn, O_TITLE), tgold(conn, D_TITLE)
        df0, of0 = folk(est, D_CID), folk(est, O_CID)
        ret = mt.on_arrival(conn, row, state=st_b, day_ord=D + 205, econ=est)
        bought = float(est["counties"][D_CID]["stock"].get(good, 0.0)) - stock_d0
        unsold = ((ret or {}).get("cargo") or {}).get("unsold") or {}
        folk_paid = df0 - folk(est, D_CID)
        d_dues = tgold(conn, D_TITLE) - d_t0
        check("B5 the county's FOLK bought what they could bear (some, not all) and paid the whole price: the "
              "merchant took it less the market dues, their title the dues - to the penny; the rest rides home",
              0 < bought < units and abs(bought + float(unsold.get("units", 0.0)) - units) < 0.02
              and folk_paid > 0 and d_dues > 0
              and gold(conn, row["char_id"]) - m_gold0 == folk_paid - d_dues
              and d_dues == mt.market_dues(folk_paid, mt.dues_mult(conn, st_b, D_TITLE, D_CID)),
              f"bought {bought} of {units}, unsold {unsold}, folk paid {folk_paid}, dues {d_dues}")
        # the return arrives home: the origin's folk buy the goods back at what the merchant paid, as far as they can
        o_stock0 = float(est["counties"][O_CID]["stock"].get(good, 0.0))
        m_gold1 = gold(conn, row["char_id"])
        of1 = folk(est, O_CID)
        if ret:
            mt.on_arrival(conn, ret, state=st_b, day_ord=D + 215, econ=est)
        o_back = float(est["counties"][O_CID]["stock"].get(good, 0.0)) - o_stock0
        check("B6 ...and is taken back into the origin county's store, its folk buying it back from the merchant",
              abs(o_back - float(unsold.get("units", 0.0))) < 0.02 and gold(conn, row["char_id"]) > m_gold1
              and folk(est, O_CID) < of1, f"back {o_back}, merchant +{gold(conn, row['char_id']) - m_gold1}")
        check("B7 through the sale, the ride home and the take-back no coin appeared or vanished (titles, purses, "
              "folk and church)", total_coin(conn, est) == S_b0, f"{total_coin(conn, est) - S_b0}")
        # an import the folk cannot afford is not made: a train reaching folk at their reserve sells nothing
        set_folk(est, D_CID, econ.folk_reserve(est, D_CID))
        res_none = mt.settle_goods(conn, st_b, D_TITLE, [(good, 20.0, p_now)], (purse.CHAR, row["char_id"]),
                                   key="probe_b|none", day_ord=D + 220, why="probe", d_cid=D_CID, econ_st=est)
        check("B8 an import the folk cannot afford is not made: nothing bought, nothing paid, the folk untouched "
              "(however rich their lord)",
              not res_none["bought"] and res_none["unsold"].get(good) == 20.0
              and folk(est, D_CID) == econ.folk_reserve(est, D_CID), str(res_none))

    # ------------------------------------------------------------------
    # C. The lord's wain
    # ------------------------------------------------------------------
    own = ph.rows(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'}) "
                        "-[:CAPITAL_LOCATION]->(k:LocationNode {type: 'County'}) "
                        "WHERE k.id IN $cs RETURN t.id, h.id, k.id ORDER BY t.id", {"cs": cids})
    if not own:
        print("SKIP C: no held Count title on a market county")
    else:
        T, OWNER, A_CID = own[0]
        B_CID = next(c for c in cids if c != A_CID and titles_of.get(c) and titles_of[c] != T
                     and not mt.owns_county(conn, OWNER, T, c))
        B_TITLE = titles_of[B_CID]
        set_tgold(conn, T, 20000)
        set_tgold(conn, B_TITLE, 100000)
        carter = next(iter((est.get("merchants") or {}).get(src_sid, [])), None) or m_cid
        est.setdefault("carts", {})["probe_cart"] = {"owner_title": T, "owner_cid": OWNER, "carter": carter,
                                                       "trip": "", "runs": 0, "earned_d": 0}

        def cart_row(trip, dest_cid, origin_cid, units=20.0, paid=0):
            return {"kind": mt.KIND, "trip_id": trip, "char_id": carter, "from": w["market"][origin_cid],
                    "to": w["market"][dest_cid], "itinerary": [], "tolls": [],
                    "cargo": {"good": "grain_sack", "lots": 2, "units": units, "origin_county": origin_cid,
                              "dest_county": dest_cid, "cart_id": "probe_cart", "owner_title": T,
                              "sponsor_cid": OWNER, "paid_d": paid,
                              "origin_price_d": econ.price_d(est, origin_cid, "grain_sack")}}
        stc = {}
        for c_ in (A_CID, B_CID):
            set_folk(est, c_, econ.folk_reserve(est, c_) + 100000)
        S_c0, t0 = total_coin(conn, est), tgold(conn, T)
        fa0 = folk(est, A_CID)
        p_a = econ.price_d(est, A_CID, "grain_sack")
        val_a = int(round(20.0 * p_a))
        mt.on_arrival(conn, cart_row("probe_cart_own", A_CID, B_CID, paid=0), state=stc, day_ord=D + 300, econ=est)
        check("C1 a wain unloading in the lord's OWN county sells to its folk (the store is theirs): they pay "
              "him the whole price, the dues being his own; nothing is made",
              tgold(conn, T) - t0 == val_a and fa0 - folk(est, A_CID) == val_a
              and total_coin(conn, est) == S_c0, f"+{tgold(conn, T) - t0} want {val_a}")
        t0 = tgold(conn, T)
        p_b = econ.price_d(est, B_CID, "grain_sack")
        val = int(round(20.0 * p_b))
        dues = mt.market_dues(val, mt.dues_mult(conn, stc, B_TITLE, B_CID))
        b0, fb0 = tgold(conn, B_TITLE), folk(est, B_CID)
        mt.on_arrival(conn, cart_row("probe_cart_for", B_CID, A_CID, paid=0), state=stc, day_ord=D + 301, econ=est)
        check("C2 a wain selling in ANOTHER lord's county is paid by that county's folk: the owner the price less "
              "the dues, their lord the dues",
              tgold(conn, T) - t0 == val - dues and fb0 - folk(est, B_CID) == val
              and tgold(conn, B_TITLE) - b0 == dues and dues > 0
              and total_coin(conn, est) == S_c0, f"+{tgold(conn, T) - t0} want {val - dues}")
        t1, store0 = tgold(conn, T), float(est["counties"][B_CID]["stock"].get("grain_sack", 0.0))
        set_folk(est, B_CID, 0)
        a_store0 = float(est["counties"][A_CID]["stock"].get("grain_sack", 0.0))
        ret_c = mt.on_arrival(conn, cart_row("probe_cart_poor", B_CID, A_CID, paid=0), state=stc, day_ord=D + 302,
                              econ=est)
        carried = ((ret_c or {}).get("cargo") or {}).get("unsold") or {}
        if ret_c:
            mt.on_arrival(conn, ret_c, state=stc, day_ord=D + 310, econ=est)
        check("C3 ...and a county whose folk hold nothing buys nothing: the wain takes its load home to the store it left",
              tgold(conn, T) == t1 and abs(float(est["counties"][B_CID]["stock"].get("grain_sack", 0.0)) - store0) < 1e-6
              and (not ret_c or carried.get("units") == 20.0)
              and abs(float(est["counties"][A_CID]["stock"].get("grain_sack", 0.0)) - a_store0 - 20.0) < 1e-6,
              f"carried {carried} home +{float(est['counties'][A_CID]['stock'].get('grain_sack', 0.0)) - a_store0}")

        # C4 (review F2): a lord's wain loads in his OWN county and comes home unsold - he and his folk end exactly
        # where they began (the dues he kept never left his chest, so the folk do not give them back), and the
        # trade book holds what left his chest and what returned to it, not the dues twice
        set_folk(est, A_CID, econ.folk_reserve(est, A_CID) + 100000)
        taken_c4 = econ.take(est, A_CID, "grain_sack", 20.0)
        p_src_c4 = econ.price_d(est, A_CID, "grain_sack")
        S_c4, t_c4, f_c4 = total_coin(conn, est), tgold(conn, T), folk(est, A_CID)
        st_c4 = {}
        paid_c4 = mt.pay_origin(conn, st_c4, (purse.TITLE, T), T, taken_c4, p_src_c4, key="probe_c4|buy",
                                day_ord=D + 303, why="probe", o_cid=A_CID, econ_st=est)
        dues_c4 = mt.market_dues(paid_c4, mt.dues_mult(conn, st_c4, T, A_CID)) if paid_c4 else 0
        check("C4a his own county is paid the price LESS the dues (they were his own): the chest is down that, the folk up that",
              paid_c4 > 0 and dues_c4 > 0 and t_c4 - tgold(conn, T) == paid_c4 - dues_c4
              and folk(est, A_CID) - f_c4 == paid_c4 - dues_c4, f"paid {paid_c4} dues {dues_c4}")
        mt.return_unsold(conn, st_c4, est, mt._unsold_payload("grain_sack", taken_c4, A_CID, p_src_c4, (purse.TITLE, T)),
                         D + 304, "probe_c4_trip")
        book_c4 = (st_c4.get("trade_book") or {}).get(T, {}).get("now") or {}
        check("C4b ...and the load coming home unsold leaves the lord and his folk exactly as they were (no dues siphoned "
              "out of the folk into his chest), no coin made, the trade book squared",
              tgold(conn, T) == t_c4 and folk(est, A_CID) == f_c4 and total_coin(conn, est) == S_c4
              and book_c4.get("in_d") == book_c4.get("out_d") == paid_c4 - dues_c4 and not book_c4.get("dues_d"),
              f"chest {tgold(conn, T) - t_c4} folk {folk(est, A_CID) - f_c4} book {book_c4}")
        check("C4c a wain's sale in the lord's OWN county books no market dues beside the whole price he took "
              "(the account summed both: the dues counted twice)",
              not ((stc.get("trade_book") or {}).get(T, {}).get("now") or {}).get("dues_d"),
              str(((stc.get("trade_book") or {}).get(T, {}).get("now"))))

    # ------------------------------------------------------------------
    # D. A merchant cog, and a foreign ship
    # ------------------------------------------------------------------
    p_map = sl.ports(conn)
    by_comp = {}
    for sid, info in sorted(p_map.items()):
        by_comp.setdefault(info["component"], []).append((sid, info))
    pair = None
    for comp, plist in sorted(by_comp.items()):
        seen_c = {}
        for sid, info in plist:
            seen_c.setdefault(info["county"], (sid, info))
        if len(seen_c) >= 2 and all(titles_of.get(c) for c in list(seen_c)[:2]):
            pair = sorted(seen_c.items())[:2]
            break
    if pair is None:
        print("SKIP D: the world has no two port counties in one sea")
    else:
        (cs, (ss, si)), (cd, (sd, di)) = pair
        est = econ.load(conn)
        for cid in est["counties"]:
            c_rec = econ.county(est, cid)
            for g in list((c_rec.get("stock") or {}).keys()):
                c_rec["stock"][g] = econ.target_of(est, cid, g)
            econ.reprice_county(est, cid)
        econ.give(est, cs, "iron_bar", 600.0)
        est["counties"][cd]["stock"]["iron_bar"] = 0.0
        econ.reprice_county(est, cs)
        econ.reprice_county(est, cd)
        for t_ in (titles_of[cs], titles_of[cd]):
            set_tgold(conn, t_, 500000)
        for c_ in (cs, cd):
            set_folk(est, c_, econ.folk_reserve(est, c_) + 500000)
        master0, _mn = cogs.ensure_merchant_master(conn, est, ss)          # seats him (and stakes him) first
        fin = {"train_dues": []}
        d_ord = datetime.date(1066, 6, 15).toordinal()
        journeys, ids, away = [], set(), set()
        fs0 = folk(est, cs)
        sp = cogs._spawn_merchant_cogs(conn, est, {ss: si, sd: di}, set(), d_ord // 7, d_ord, journeys, ids, away,
                                       fin_st=fin)
        if journeys:
            pd1 = journeys[0]["cargo"]["paid_d"]
            cs_dues = mt.market_dues(pd1, mt.dues_mult(conn, fin, titles_of[cs], cs), cogs.DUES_DIVISOR)
        check("D1 a merchant cog sailed: its shipmaster paid the origin county's folk for the cargo, its title "
              "taking the customs",
              bool(sp) and journeys[0]["cargo"]["paid_d"] > 0
              and tgold(conn, titles_of[cs]) == 500000 + cs_dues and cs_dues > 0
              and folk(est, cs) - fs0 == pd1 - cs_dues, str(sp))
        if journeys:
            jr = journeys[0]
            jr["force_evade_customs"] = False
            units_d = float(jr["cargo"]["units"])
            p_dd = econ.price_d(est, cd, "iron_bar")
            v_full = int(round(units_d * p_dd))
            set_folk(est, cd, econ.folk_reserve(est, cd) + int((v_full * 0.4) / mt.TRADE_BUY_SHARE))
            dst0 = float(est["counties"][cd]["stock"].get("iron_bar", 0.0))
            S_d0 = total_coin(conn, est)
            fd0, td0 = folk(est, cd), tgold(conn, titles_of[cd])
            ret = cogs.on_arrival(conn, jr, state=fin, day_ord=d_ord + 12, econ=est)
            got_u = float(est["counties"][cd]["stock"].get("iron_bar", 0.0)) - dst0
            uns = ((ret or {}).get("cargo") or {}).get("unsold") or {}
            check("D2 the port's folk bought what they could pay for (the customs to their title) and the rest "
                  "sailed home",
                  0 < got_u < units_d and abs(got_u + float(uns.get("units", 0.0)) - units_d) < 0.02
                  and fd0 - folk(est, cd) > 0 and tgold(conn, titles_of[cd]) - td0 > 0
                  and fin["train_dues"] == [], f"bought {got_u} of {units_d}, unsold {uns}")
            if ret:
                cogs.on_arrival(conn, ret, state=fin, day_ord=d_ord + 24, econ=est)
            check("D3 ...and when she comes home the origin's folk buy it back: the realm's coin is whole",
                  total_coin(conn, est) == S_d0, f"{total_coin(conn, est) - S_d0}")
            # a foreign ship: the port's folk pay for the luxuries (coin leaves), the foreigner spends back no more
            est["counties"][cd]["stock"]["wool_sack"] = 800.0
            for g in ec.LUXURY_GOODS:
                est["counties"][cd]["stock"][g] = 0.0
            set_tgold(conn, titles_of[cd], 800000)
            set_folk(est, cd, econ.folk_reserve(est, cd) + 800000)
            o_js = []
            cogs._spawn_outland_cogs(conn, est, {sd: di}, set(), datetime.date.fromordinal(d_ord), d_ord // 7,
                                     d_ord, o_js, set(), set(), force=True)
            if o_js:
                o_js[0]["force_evade_customs"] = False
                S_e0 = total_coin(conn, est)
                fe0 = folk(est, cd)
                cogs.on_arrival(conn, o_js[0], state=fin, day_ord=d_ord + 30, econ=est)
                lg = est["cog_log"][-1]
                check("D4 a foreign ship's luxuries are paid for by the port's folk and the coin leaves the map; the "
                      "foreigner spends back no more than it was paid - never a net mint",
                      lg["paid_d"] > 0 and 0 <= lg["foreign_in_d"] <= lg["paid_d"]
                      and total_coin(conn, est) - S_e0 == lg["foreign_in_d"] - lg["paid_d"] - lg.get("lifeline_d", 0)
                      and total_coin(conn, est) <= S_e0 and folk(est, cd) < fe0, str(lg))

    # ------------------------------------------------------------------
    # E. The player's account carries the book notes, and the month is struck once
    # ------------------------------------------------------------------
    pid = ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
    ptitle = ph.rows(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'}) "
                           "RETURN t.id ORDER BY t.id", {"p": pid})
    npc_t = next(t for t in titles_of.values() if t not in {r[0] for r in ptitle})
    fstate = fe._load_state(conn)
    fstate["trade_book"] = {
        npc_t: {"now": {"in_lots": 1.0, "in_d": 10, "out_lots": 4.0, "out_d": 1000}},
    }
    if ptitle:
        fstate["trade_book"][ptitle[0][0]] = {"now": {"in_lots": 6.0, "in_d": 1234, "out_lots": 3.0, "out_d": 567,
                                                      "dues_d": 89}}
    cur = tick_engine._game_clock()[0]
    next_m = datetime.date(cur.year + (1 if cur.month == 12 else 0), 1 if cur.month == 12 else cur.month + 1, 1)
    est = econ.load(conn)
    fe._run_month(conn, next_m, next_m.toordinal(), [], fstate, econ=est)
    if ptitle:
        led = ph.rows(conn, "MATCH (l:LedgerNode {title_id: $t, kind: 'month', day: $d}) RETURN l.lines, l.net",
                      {"t": ptitle[0][0], "d": next_m.toordinal()})
        import json as _json
        lines = _json.loads(led[0][0]) if led else []
        labels = [x["label"] for x in lines]
        buy = next((x for x in lines if x["label"].startswith("Goods bought at market")), None)
        sold = next((x for x in lines if x["label"].startswith("Goods sold abroad")), None)
        check("E1 the player's account says what his county paid for goods and was paid for goods sold abroad "
              "(book notes: the coin moved when each train came in)",
              buy is not None and "6 lots" in buy["label"] and buy["amount"] == 0
              and sold is not None and sold["amount"] == 0, str(labels))
        dues_l = next((x for x in lines if x["label"].startswith("Market dues on your county's trade")), None)
        check("E1b ...and the market dues his title took on his county's trade (a book note: each was struck "
              "as the sale was)", dues_l is not None and dues_l["amount"] == 0, str(labels))
        check("E2 the month is struck once: the running figures became 'last', a fresh month began",
              fstate["trade_book"][ptitle[0][0]]["last"]["in_d"] == 1234
              and fstate["trade_book"][ptitle[0][0]]["now"]["in_d"] == 0)
    else:
        print("SKIP E1/E2: the player holds no Count title in this world")
    check("E3 an NPC county's month is struck too (its sales count as income, as its dues did)",
          fstate["trade_book"][npc_t]["last"]["out_d"] == 1000 and fstate["trade_book"][npc_t]["now"]["out_d"] == 0)
    mt._robbery_p = real_p
    purse.transfer = _orig_transfer


if __name__ == "__main__":
    sys.exit(main())
