"""Commodities Wave 2 A5 probe — riding with a lot (db/lot_ride_probe.py).

Covers:
  A. trade_catalog.GOODS reads the price of every econ_catalog.GOODS key from
     econ_catalog.GOODS (CLS_BULK, single price source); non-econ retail goods
     keep their trade_catalog prices.
  B. Market counter buys carried lots: counter_view lists each carried lot in
     sellables at LOT_UNITS * n * econ.price_d(county) * haggle_sell (without
     draining the store); sell_lot pays that and gives n * LOT_UNITS to the
     county store; buying in a cheap county and selling in a dearer one profits.
  C. CARRY_LOTS_MAX = 4: buying 4 lots succeeds; a 5th lot is refused with
     "Your wains are full.".
  D. Travel mode with a lot: a party whose leader carries any lot plans its
     route in "carriage" mode; walking/riding without lots is unchanged.
  E. Player bandits while carrying lots: "ride" (spur through) is not offered;
     "pay" costs no coin and takes ceil(len(lots) / 3) lots sorted by item id;
     "stand" and win keeps all lots; "stand" and lose takes all lots; taken
     lots are deleted and county robbery count increments (+1 banditry).

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe lot_ride_probe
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

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="lot_ride_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "lot_ride_probe"))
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
    import player_api
    import tick_engine
    import travel_api as ta
    from db import econ
    from db import econ_catalog as ec
    from db import finance_engine as fe
    from db import manpower as mp
    from db import trade_catalog as tc
    from db import trade_engine as te
    from db import travel_events as tev
    from db.travel_routing import RouteEngine

    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    def one(q, p=None):
        r = rows(q, p)
        return r[0] if r else None

    def gold_of(cid):
        r = one("MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})
        return int(r[0]) if r else 0

    def set_gold(cid, val):
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": cid, "g": int(val)})

    def clear_lots(cid):
        lots = te.carried_lots(conn, cid)
        te.delete_lot_items(conn, cid, [x["item_id"] for x in lots])

    def make_structure(sid, settlement, subcat):
        conn.execute(
            "CREATE (n:LocationNode {id: $id, name: $nm, type: 'Structure', "
            "polygon: '', footprint: '', blob: $b, visual_buildings: '', visual_roads: ''})",
            {
                "id": sid,
                "nm": f"Probe {subcat} {sid}",
                "b": json.dumps({
                    "charter_subcategory": subcat,
                    "parent_settlement_id": settlement,
                }),
            },
        )
        conn.execute(
            "MATCH (s:LocationNode {id: $s}), (n:LocationNode {id: $n}) "
            "CREATE (s)-[:CONTAINS]->(n)",
            {"s": settlement, "n": sid},
        )

    # ---- A: trade_catalog.GOODS reads econ_catalog.GOODS prices --------------
    check(
        "A every econ_catalog.GOODS key is in trade_catalog.GOODS as CLS_BULK with matching price",
        all(
            g in tc.GOODS
            and tc.good_class(g) == tc.CLS_BULK
            and tc.good_price(g) == ec.good_base_d(g)
            and tc.GOODS[g][1] == ec.GOODS[g][1]
            for g in ec.GOODS
        ),
    )
    check(
        "A retail goods not in econ_catalog.GOODS keep their trade_catalog prices",
        tc.good_price("loaf") == 1
        and tc.good_price("sword") == 84
        and tc.good_price("silver_ring") == 60
        and tc.CARRY_LOTS_MAX == 4
        and te.CARRY_LOTS_MAX == 4,
    )

    # ---- B: Buy a lot in county A, sell at Market in county B for B's price --
    fe.ensure_schema(conn)
    econ.ensure_schema(conn)
    mp.ensure_schema(conn)
    mp_st = mp.load_state(conn)
    mp.ensure_all(conn, mp_st)
    mp.save_state(conn, mp_st)

    st = econ.load(conn)
    d_jan = datetime.date(1066, 1, 1)
    econ.ensure_seeded(conn, st, d_jan.toordinal(), d_jan)
    econ.save(conn, st)

    pid = one(
        "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1"
    )[0]
    clear_lots(pid)
    set_gold(pid, 50000)

    sett_rows = rows(
        "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode {type: 'Settlement'}) "
        "RETURN c.id, s.id ORDER BY c.id, s.id"
    )
    # one settlement per county: the first two rows may sit in the SAME county on a world whose
    # first county holds several settlements (the probe needs two counties with two prices)
    _seen_c, _one_per = set(), []
    for _r in sett_rows:
        if _r[0] not in _seen_c:
            _seen_c.add(_r[0])
            _one_per.append(_r)
    sett_rows = _one_per[:2]
    check("B found two counties with settlements", len(sett_rows) >= 2)
    cid_a, sid_a = sett_rows[0][0], sett_rows[0][1]
    cid_b, sid_b = sett_rows[1][0], sett_rows[1][1]

    make_structure("probe_lot_mkt_a", sid_a, "Market")
    make_structure("probe_lot_mkt_b", sid_b, "Market")

    # County A has a huge surplus of grain_sack (cheap); county B has 0 (dear)
    st = econ.load(conn)
    # v2.19 B: a market's buyer is its county's FOLK (the store is theirs) - give both a purse to buy with
    for c_ in (cid_a, cid_b):
        econ.county(st, c_)["folk_d"] = econ.folk_reserve(st, c_) + 10 ** 6
    econ.county(st, cid_a)["stock"]["grain_sack"] = 5000.0
    econ.reprice_county(st, cid_a)
    econ.county(st, cid_b)["stock"]["grain_sack"] = 0.0
    econ.reprice_county(st, cid_b)
    price_a = econ.price_d(st, cid_a, "grain_sack")
    price_b = econ.price_d(st, cid_b, "grain_sack")
    econ.save(conn, st)

    check("B county B grain price is dearer than county A", price_b > price_a, f"A={price_a}, B={price_b}")

    # Set Market B's retail till to a tiny amount (5d) to prove sell_lot pays the
    # full lot price from wholesale buyers (from=None), not capped by the retail till.
    ctxt_b = te.shop_of(conn, "probe_lot_mkt_b")
    ctxt_b["shop"]["till"] = 5
    ctxt_b["blob"]["shop"] = ctxt_b["shop"]
    te._save_blob(conn, "probe_lot_mkt_b", ctxt_b["blob"])

    gold_before_buy = gold_of(pid)
    buy_res = te.buy_lot(conn, pid, "probe_lot_mkt_a", "grain_sack", n=1)
    gold_after_buy = gold_of(pid)
    stock_a_after = float(econ.load(conn)["counties"][cid_a]["stock"]["grain_sack"])
    check(
        "B buy_lot in county A draws 10 units and charges 10 * price_d(A)",
        buy_res.get("ok")
        and buy_res["paid_d"] == tc.LOT_UNITS * price_a
        and gold_before_buy - gold_after_buy == buy_res["paid_d"]
        and abs(stock_a_after - 4990.0) < 1e-6,
        f"res={buy_res}, stock_a={stock_a_after}",
    )

    lot_item_id = buy_res["item_id"]
    view_b = te.counter_view(conn, pid, "probe_lot_mkt_b")
    sell_entry = next((s for s in view_b.get("sellables", []) if s["item_id"] == lot_item_id), None)
    # v2.19 B: B's folk pay LOT_UNITS * n * price_d(B); the seller takes it less B's Count's market dues
    from db import finance_engine as _fe_b, merchant_travel as _mt_b, tolls as _tl_b
    title_b = _tl_b.county_title(conn, cid_b)

    def _net(gross):
        return gross - (_mt_b.market_dues(gross, _mt_b.dues_mult(conn, _fe_b._load_state(conn), title_b, cid_b))
                        if title_b else 0)

    expected_b_offer = _net(tc.LOT_UNITS * 1 * price_b)
    stock_b_before_sell = float(econ.load(conn)["counties"][cid_b]["stock"].get("grain_sack", 0.0))
    check(
        "B Market B counter_view lists the carried lot in sellables at LOT_UNITS * n * price_d(B), less the "
        "market dues, without touching store",
        sell_entry is not None
        and sell_entry["offer_d"] == expected_b_offer
        and sell_entry.get("refused") is None
        and abs(stock_b_before_sell - 0.0) < 1e-6,
        f"entry={sell_entry}, expected={expected_b_offer}",
    )

    sell_res = te.sell_lot(conn, pid, "probe_lot_mkt_b", lot_item_id)
    gold_after_sell = gold_of(pid)
    stock_b_after_sell = float(econ.load(conn)["counties"][cid_b]["stock"].get("grain_sack", 0.0))
    check(
        "B sell_lot at Market B pays B's price, credits B's store by 10 units, and yields a profit",
        sell_res.get("ok")
        and sell_res["paid_d"] == expected_b_offer
        and gold_after_sell - gold_after_buy == expected_b_offer
        and gold_after_sell > gold_before_buy
        and abs(stock_b_after_sell - 10.0) < 1e-6
        and te.carried_lots(conn, pid) == [],
        f"sell_res={sell_res}, stock_b={stock_b_after_sell}, gold_net={gold_after_sell - gold_before_buy}",
    )

    # Check haggle_sell scaling on Market B
    buy_res_h = te.buy_lot(conn, pid, "probe_lot_mkt_a", "grain_sack", n=1)
    ctxt_b = te.shop_of(conn, "probe_lot_mkt_b")
    ctxt_b["shop"]["haggle"] = {"day": ctxt_b["day_ord"], "buy": 0.85, "sell": 1.10}
    ctxt_b["blob"]["shop"] = ctxt_b["shop"]
    te._save_blob(conn, "probe_lot_mkt_b", ctxt_b["blob"])
    cur_price_b = econ.price_d(econ.load(conn), cid_b, "grain_sack")
    expected_haggled = _net(max(1, int(round(tc.LOT_UNITS * 1 * cur_price_b * 1.10))))
    view_b_h = te.counter_view(conn, pid, "probe_lot_mkt_b")
    entry_h = next((s for s in view_b_h.get("sellables", []) if s["item_id"] == buy_res_h["item_id"]), None)
    sell_res_h = te.sell_lot(conn, pid, "probe_lot_mkt_b", buy_res_h["item_id"])
    check(
        "B haggle_sell scales both counter_view offer and sell_lot payout",
        entry_h is not None
        and entry_h["offer_d"] == expected_haggled
        and sell_res_h.get("ok")
        and sell_res_h["paid_d"] == expected_haggled,
        f"entry={entry_h}, sell={sell_res_h}, expected={expected_haggled}",
    )

    # ---- C: CARRY_LOTS_MAX = 4; a fifth lot is refused -----------------------
    clear_lots(pid)
    bought_ids = []
    for idx in range(4):
        r = te.buy_lot(conn, pid, "probe_lot_mkt_a", "grain_sack", n=1)
        if r.get("ok"):
            bought_ids.append(r["item_id"])
    check("C buying 4 lots succeeds", len(bought_ids) == 4 and te.carried_lots_count(conn, pid) == 4)

    stock_before_5th = float(econ.load(conn)["counties"][cid_a]["stock"]["grain_sack"])
    gold_before_5th = gold_of(pid)
    r5 = te.buy_lot(conn, pid, "probe_lot_mkt_a", "grain_sack", n=1)
    stock_after_5th = float(econ.load(conn)["counties"][cid_a]["stock"]["grain_sack"])
    check(
        "C a fifth lot is refused with 'Your wains are full.' and moves no stock or coin",
        not r5.get("ok")
        and r5.get("reason") == "Your wains are full."
        and abs(stock_after_5th - stock_before_5th) < 1e-6
        and gold_of(pid) == gold_before_5th
        and te.carried_lots_count(conn, pid) == 4,
        f"r5={r5}",
    )

    # ---- D: Travel mode with a lot is carriage -------------------------------
    locations = ph.wire(conn)
    engine = RouteEngine(conn)
    player_api.configure(conn, engine, get_room=locations.get, set_room=locations.__setitem__)
    ta.configure(conn, engine, set_room=locations.__setitem__, enrich=lambda cid: None)
    tick_engine._save_journeys([])
    ta._save_pending(None)
    ph.set_clock(conn, 480)

    candidates = sorted(
        nid for nid, loc in engine.locations.items()
        if loc.get("type") in ("Settlement", "Village") and nid in engine.G
    )
    target_id = None
    for cand in candidates:
        try:
            plan = ta._build_plan(ta.PlanBody(target_id=cand, mode="horse", provision_days=3))
            if not plan.get("trivial") and not plan.get("errors"):
                target_id = cand
                break
        except Exception:
            continue
    check("D found a non-trivial travel target", target_id is not None)

    if target_id:
        plan_with_lot = ta._build_plan(ta.PlanBody(target_id=target_id, mode="horse", provision_days=3))
        plan_foot_with_lot = ta._build_plan(ta.PlanBody(target_id=target_id, mode="foot", provision_days=3))
        check(
            "D carrying lots forces travel plan mode to 'carriage'",
            plan_with_lot.get("mode") == "carriage"
            and plan_foot_with_lot.get("mode") == "carriage"
            and not plan_with_lot.get("errors"),
            f"horse->{plan_with_lot.get('mode')}, foot->{plan_foot_with_lot.get('mode')}, errors={plan_with_lot.get('errors')}",
        )

        clear_lots(pid)
        plan_no_lot_horse = ta._build_plan(ta.PlanBody(target_id=target_id, mode="horse", provision_days=3))
        plan_no_lot_foot = ta._build_plan(ta.PlanBody(target_id=target_id, mode="foot", provision_days=3))
        check(
            "D without lots, horse and foot modes are unchanged",
            plan_no_lot_horse.get("mode") == "horse"
            and plan_no_lot_foot.get("mode") == "foot",
            f"horse->{plan_no_lot_horse.get('mode')}, foot->{plan_no_lot_foot.get('mode')}",
        )

    # ---- E: Player bandits while carrying lots -------------------------------
    clear_lots(pid)
    for _ in range(4):
        te.buy_lot(conn, pid, "probe_lot_mkt_a", "grain_sack", n=1)
    lots_before = te.carried_lots(conn, pid)
    sorted_ids = [x["item_id"] for x in lots_before]
    check("E 4 lots minted and sorted by id", len(sorted_ids) == 4 and sorted_ids == sorted(sorted_ids))

    j_bandit = {
        "trip_id": "probe_lot_bandit",
        "char_id": pid,
        "is_player": True,
        "kind": "party",
        "mode": "carriage",
        "tier": 2,
        "from": sid_a,
        "to": sid_b,
        "party": {"leader": pid, "companions": [], "guards": [], "wounded": []},
        "provisions": 20,
        "provision_cap": 40,
        "itinerary": [{"leg": 1, "m0": 0, "m1": 480, "road": "local", "county": cid_a, "edges": [[sid_a, sid_b]]}],
        "leg_index": 0,
        "state": "event",
        "resolved": [],
    }
    ev_desc = {"etype": "bandits", "key": "probe_lot_bandit_1_bandits", "leg": 1, "minute": 120.0}
    desc = tev.describe(conn, j_bandit, ev_desc)
    choice_ids = [c["id"] for c in desc.get("choices", [])]
    check(
        "E bandit describe while carrying lots offers stand and pay, never ride (spur through)",
        "stand" in choice_ids and "pay" in choice_ids and "ride" not in choice_ids,
        f"choices={choice_ids}",
    )

    # Forced pay with 4 lots and 0 coin: costs no coin, takes ceil(4/3) = 2 lots sorted by id, increments robbery
    set_gold(pid, 0)
    robbed_before = int((fe._load_state(conn).get("robbed") or {}).get(cid_a, 0))
    res_pay = tev.resolve(conn, dict(j_bandit, resolved=[]), dict(ev_desc, key="probe_lot_pay_4"), "pay")
    lots_after_pay = [x["item_id"] for x in te.carried_lots(conn, pid)]
    robbed_after_pay = int((fe._load_state(conn).get("robbed") or {}).get(cid_a, 0))
    check(
        "E forced pay with 4 lots costs 0 coin, takes ceil(4/3)=2 first lots by id, and records banditry +1",
        res_pay.get("resolved")
        and gold_of(pid) == 0
        and lots_after_pay == sorted_ids[2:]
        and robbed_after_pay == robbed_before + 1,
        f"after={lots_after_pay}, expected={sorted_ids[2:]}, robbed={robbed_before}->{robbed_after_pay}",
    )

    # Forced stand and win with remaining 2 lots: keeps all lots
    res_win = tev.resolve(
        conn,
        dict(j_bandit, resolved=[]),
        {"etype": "bandits", "key": "probe_lot_stand_win", "leg": 1, "minute": 140.0, "force": "win"},
        "stand",
    )
    lots_after_win = [x["item_id"] for x in te.carried_lots(conn, pid)]
    check(
        "E stand and win keeps all carried lots",
        res_win.get("resolved") and lots_after_win == sorted_ids[2:],
        f"after_win={lots_after_win}",
    )

    # Forced lost stand: takes every remaining lot and records banditry +1
    # Find a key that naturally loses the clash roll (s=2, band>=3 -> threshold <= 35)
    lose_key = "probe_lot_stand_lose"
    for k_idx in range(200):
        cand_key = f"probe_lot_stand_lose_{k_idx}"
        band_sz = tev._band_size({"key": cand_key})
        thresh = max(10, min(90, 35 + 6 * 2 - 4 * band_sz))
        if (tev._crc(f"{cand_key}|clash") % 100) >= thresh:
            lose_key = cand_key
            break
    robbed_before_lose = int((fe._load_state(conn).get("robbed") or {}).get(cid_a, 0))
    res_lose = tev.resolve(
        conn,
        dict(j_bandit, resolved=[]),
        {"etype": "bandits", "key": lose_key, "leg": 1, "minute": 180.0, "force": "lose"},
        "stand",
    )
    lots_after_lose = te.carried_lots(conn, pid)
    robbed_after_lose = int((fe._load_state(conn).get("robbed") or {}).get(cid_a, 0))
    check(
        "E forced lost stand takes all carried lots and records banditry +1",
        res_lose.get("resolved")
        and lots_after_lose == []
        and robbed_after_lose == robbed_before_lose + 1,
        f"after_lose={lots_after_lose}, robbed={robbed_before_lose}->{robbed_after_lose}",
    )

    # ---- FX1 (F01, F05, F07, F08) --------------------------------------------
    # F01: buy_lot charges post-take price, records prov.county, and same-county
    # counter_view/sell_lot refuse ("bought at this market") while an older lot
    # with no prov.county may be sold.
    clear_lots(pid)
    set_gold(pid, 50000)
    st = econ.load(conn)
    econ.county(st, cid_a)["stock"]["grain_sack"] = 10.0
    econ.reprice_county(st, cid_a)
    pre_take_unit_d = econ.price_d(st, cid_a, "grain_sack")
    econ.save(conn, st)

    r_f01 = te.buy_lot(conn, pid, "probe_lot_mkt_a", "grain_sack", n=1)
    post_take_unit_d = econ.price_d(econ.load(conn), cid_a, "grain_sack")
    f01_blob = te._item_blob(conn, r_f01["item_id"])
    view_a_f01 = te.counter_view(conn, pid, "probe_lot_mkt_a")
    entry_a_f01 = next(
        (s for s in view_a_f01.get("sellables", []) if s["item_id"] == r_f01["item_id"]),
        None,
    )
    refuse_same = te.sell_lot(conn, pid, "probe_lot_mkt_a", r_f01["item_id"])
    # Strip prov.county to verify an older lot without county provenance can sell
    f01_blob.get("prov", {}).pop("county", None)
    conn.execute(
        "MATCH (i:ItemNode {id: $id}) SET i.blob = $b",
        {"id": r_f01["item_id"], "b": json.dumps(f01_blob)},
    )
    allow_old = te.sell_lot(conn, pid, "probe_lot_mkt_a", r_f01["item_id"])
    check(
        "FX1 F01 buy_lot prices on post-take stock, records prov.county, refuses same-county resale, allows legacy lot",
        r_f01.get("ok")
        # >=: with 10 sacks in store both prices already sit at the x3 ceiling
        and post_take_unit_d >= pre_take_unit_d
        and r_f01["paid_d"] == tc.LOT_UNITS * post_take_unit_d
        and entry_a_f01 is not None
        and entry_a_f01.get("refused") == "bought at this market"
        and not refuse_same.get("ok")
        and refuse_same.get("reason") == "bought at this market"
        and allow_old.get("ok"),
        f"r_f01={r_f01}, pre={pre_take_unit_d}, post={post_take_unit_d}, entry={entry_a_f01}, refuse={refuse_same}, allow={allow_old}",
    )

    # F05: assize caps _econ_price_mult / _retail_list_price for loaf at 1.0 even
    # when bread_batch is 0 and RETAIL_CHAIN falls back to scarce flour/grain.
    st = econ.load(conn)
    c_b = econ.county(st, cid_b)
    c_b["stock"]["bread_batch"] = 0.0
    c_b["stock"]["flour_sack"] = 0.0
    c_b["stock"]["grain_sack"] = 0.0
    econ.reprice_county(st, cid_b)
    mult_unassized = te._econ_price_mult(st, cid_b, "loaf", day_ord=d_jan.toordinal())
    econ.set_edict(st, cid_b, "assize", d_jan.toordinal() + 56)
    econ.save(conn, st)
    mult_assized = te._econ_price_mult(st, cid_b, "loaf", day_ord=d_jan.toordinal())
    ctxt_b_assize = te.shop_of(conn, "probe_lot_mkt_b")
    base_loaf = tc.list_price(
        "loaf", ctxt_b_assize["county"], ctxt_b_assize["quarter_key"], ctxt_b_assize["wealth_mult"]
    )
    loaf_list = te._retail_list_price(ctxt_b_assize, "loaf")
    check(
        "FX1 F05 assize caps loaf multiplier at 1.0 when bread_batch is empty and chain falls back",
        mult_unassized > 1.0
        and mult_assized <= 1.0
        and loaf_list <= base_loaf,
        f"unassized={mult_unassized}, assized={mult_assized}, loaf_list={loaf_list}, base={base_loaf}",
    )

    # Scarcity v2.2e (F11): a shop counter never charges more than 2.5x the catalog price,
    # however dear the empty store has made the commodity.
    st_cap = econ.load(conn)
    (st_cap.get("edicts") or {}).pop(cid_b, None)    # F05's assize lifted: the loaf is priced by the store
    raw_mult = econ.price_d(st_cap, cid_b, "bread_batch") / float(ec.good_base_d("bread_batch"))
    cap_mult = te._econ_price_mult(st_cap, cid_b, "loaf", day_ord=d_jan.toordinal())
    check(
        "FX1 F11 the shop counter's economy multiplier is capped at 2.5x though the store says more",
        raw_mult > ec.SHOP_PRICE_MULT_CAP and cap_mult == ec.SHOP_PRICE_MULT_CAP,
        f"raw={raw_mult}, capped={cap_mult}",
    )

    # F07: a single ItemNode holding n=4 lots loses ceil(4/3)=2 lots to bandit pay
    # by lowering blob.lot.n, name, and value instead of deleting the whole node.
    clear_lots(pid)
    set_gold(pid, 50000)
    st = econ.load(conn)
    econ.county(st, cid_a)["stock"]["grain_sack"] = 5000.0
    econ.reprice_county(st, cid_a)
    econ.save(conn, st)
    r_multi = te.buy_lot(conn, pid, "probe_lot_mkt_a", "grain_sack", n=4)
    desc_multi = tev.describe(conn, j_bandit, ev_desc)
    pay_label = next(
        (c["label"] for c in desc_multi.get("choices", []) if c["id"] == "pay"), ""
    )
    res_pay_multi = tev.resolve(
        conn,
        dict(j_bandit, resolved=[]),
        {"etype": "bandits", "key": "probe_lot_pay_multi4", "leg": 1, "minute": 120.0},
        "pay",
    )
    lots_after_multi = te.carried_lots(conn, pid)
    check(
        "FX1 F07 bandit pay on a single n=4 lot ItemNode takes 2 lots and lowers node n/name/value to 2",
        r_multi.get("ok")
        and "2 of 4 lots" in pay_label
        and res_pay_multi.get("resolved")
        and len(lots_after_multi) == 1
        and lots_after_multi[0]["item_id"] == r_multi["item_id"]
        and lots_after_multi[0]["n"] == 2
        and te.carried_lots_count(conn, pid) == 2
        and lots_after_multi[0]["name"].endswith(", 2 lots")
        and lots_after_multi[0]["value_d"] == 2 * tc.LOT_UNITS * tc.good_price("grain_sack"),
        f"label={pay_label}, after={lots_after_multi}",
    )

    # F08: off-road travel plan when carriage mode is forced by carried lots
    # explains that wains cannot leave the roads until lots are sold.
    conn.execute(
        "CREATE (n:LocationNode {id: 'probe_offroad_wild', name: 'Probe Wilds', "
        "type: 'Settlement', x: -5000.0, y: -5000.0, polygon: '', footprint: '', "
        "blob: '{}', visual_buildings: '', visual_roads: ''})"
    )
    engine.locations["probe_offroad_wild"] = {
        "id": "probe_offroad_wild",
        "name": "Probe Wilds",
        "type": "Settlement",
        "x": -5000.0,
        "y": -5000.0,
        "local_x": 0.0,
        "local_y": 0.0,
        "blob": {},
    }
    plan_offroad = ta._build_plan(
        ta.PlanBody(target_id="probe_offroad_wild", mode="horse", provision_days=3)
    )
    offroad_errs = plan_offroad.get("errors") or []
    check(
        "FX1 F08 off-road plan with carried lots reports wains/lots message instead of 'take horses instead'",
        plan_offroad.get("mode") == "carriage"
        and any(
            "Your wains cannot leave the roads" in e
            and "sell the lots you carry before riding off the road." in e
            for e in offroad_errs
        ),
        f"errors={offroad_errs}",
    )


if __name__ == "__main__":
    sys.exit(main())
