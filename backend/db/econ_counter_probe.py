"""Commodities P3 probe — counters as windows on the store (db/econ_counter_probe.py).

A   RETAIL_OF, RETAIL_UNITS, and CLS_BULK catalog sanity: every retail good in
    RETAIL_OF is in trade_catalog.GOODS, its mapped commodity is in
    econ_catalog.GOODS, all 16 commodities are in trade_catalog.GOODS as
    CLS_BULK, and RETAIL_UNITS covers every mapped commodity (bread_batch=40,
    flour_sack=30, etc.).
B   Unseen shop seeding & famine bakery shelf: a visit to an unseen shop seeds
    its shelf capped to min(SHOP_STOCK size, county store units * RETAIL_UNITS);
    a famine county's bakery shelf is thin (or empty) and its weekly restock
    stays capped; non-commodity wares (pottery, candles) seed uncapped.
C   Read & dialogue non-drain: shop_of, counter_view, and master_facts never
    drain the county store.
D   Buying & selling against the store & econ prices: buy() takes from the
    county store, sell() gives to it; retail list prices follow the commodity's
    econ.price_d / base multiplier (dear in scarcity, cheap in surplus) with
    haggling preserved; the Structure blob keeps only till/stock/week/haggle.
E   Market counter bulk lots: lists bulk commodity lots (10 units a lot) from
    the county store; buying a lot mints a lot ItemNode (Kuzu law 10) and draws
    10 units from the county store; sell_lot credits the county store without
    writing CLS_BULK keys to blob.shop.stock; weekly restock carries no
    CLS_BULK keys.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe econ_counter_probe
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
    work = tempfile.mkdtemp(prefix="econ_counter_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "econ_counter_probe"))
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
    from db import probe_fixtures as _pf_ec
    _pf_ec.step_to_ordinary_day(conn, "econ_counter")   # counters shut on a holy day (New Year)
    from db import econ
    from db import econ_catalog as ec
    from db import manpower as mp
    from db import merchant_travel as mt
    from db.placeholder_generator import insert_placeholder_char
    from db import trade_catalog as tc
    from db import trade_engine as te

    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    def one(q, p=None):
        r = rows(q, p)
        return r[0] if r else None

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

    def make_master(cid, name, role, structure_id):
        insert_placeholder_char(
            conn,
            cid,
            name,
            datetime.date(1030, 5, 1),
            "Male",
            is_noble=False,
            roles=["Resident", role],
            dynasty="",
        )
        conn.execute(
            "MATCH (c:Character {id: $c}), (n:LocationNode {id: $n}) "
            "CREATE (c)-[:LOCATED_IN]->(n)",
            {"c": cid, "n": structure_id},
        )

    # ---- A: Catalog sanity --------------------------------------------------
    check(
        "A RETAIL_OF maps retail goods in trade_catalog.GOODS to econ_catalog.GOODS",
        bool(tc.RETAIL_OF)
        and all(rk in tc.GOODS and ck in ec.GOODS for rk, ck in tc.RETAIL_OF.items()),
        str(tc.RETAIL_OF),
    )
    check(
        "A RETAIL_UNITS covers every mapped commodity (bread_batch=40, flour_sack=30)",
        tc.RETAIL_UNITS.get("bread_batch") == 40
        and tc.RETAIL_UNITS.get("flour_sack") == 30
        and all(int(tc.RETAIL_UNITS.get(ck, 0)) > 0 for ck in set(tc.RETAIL_OF.values())),
        str(tc.RETAIL_UNITS),
    )
    check(
        "A all 16 econ_catalog.GOODS are in trade_catalog.GOODS as CLS_BULK with matching base price",
        all(
            g in tc.GOODS
            and tc.good_class(g) == tc.CLS_BULK
            and tc.good_price(g) == ec.good_base_d(g)
            for g in ec.GOODS
        ),
    )

    # ---- Ensure econ_state is seeded ----------------------------------------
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
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 50000", {"p": pid})

    sett_rows = rows(
        "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode {type: 'Settlement'}) "
        "RETURN c.id, s.id ORDER BY c.id, s.id"
    )
    # one settlement per county: the first two rows may share a county on this world, and the
    # famine/fed contrast needs two counties
    _seen_c, _one_per = set(), []
    for _r in sett_rows:
        if _r[0] not in _seen_c:
            _seen_c.add(_r[0])
            _one_per.append(_r)
    sett_rows = _one_per[:2]
    check("B found two county settlements for testing", len(sett_rows) >= 2)
    fed_cid, fed_sid = sett_rows[0][0], sett_rows[0][1]
    fam_cid, fam_sid = sett_rows[1][0], sett_rows[1][1]

    # ---- B: Unseen shop seeds capped; famine county bakery shelf is thin ----
    make_structure("probe_bakery_fed", fed_sid, "Bakery")
    fed_ctxt = te.shop_of(conn, "probe_bakery_fed")
    check(
        "B fed county unseen bakery seeds full shelf (20 loaves, 10 provisions)",
        bool(fed_ctxt)
        and fed_ctxt["shop"]["stock"].get("loaf") == 20
        and fed_ctxt["shop"]["stock"].get("provisions_day") == 10,
        str(fed_ctxt and fed_ctxt["shop"]["stock"]),
    )

    # Set fam_cid into famine with thin bread (0.10 batch = 4 loaves) & flour (0.10 sack = 3 provisions)
    st = econ.load(conn)
    fam_rec = econ.county(st, fam_cid)
    fam_rec["band"] = ec.BAND_FAMINE
    fam_rec["stock"]["grain_sack"] = 0.0
    fam_rec["stock"]["bread_batch"] = 0.10   # 0.10 * 40 = 4 loaves (< 20)
    fam_rec["stock"]["flour_sack"] = 0.10    # 0.10 * 30 = 3 provisions_day (< 10)
    fam_rec["stock"]["tools_crate"] = 0.10   # 0.10 * 20 = 2 tools (< 4)
    econ.reprice_county(st, fam_cid)
    econ.save(conn, st)

    make_structure("probe_bakery_fam", fam_sid, "Bakery")
    make_master("probe_baker_fam", "Master Oswin", "Baker", "probe_bakery_fam")
    fam_ctxt = te.shop_of(conn, "probe_bakery_fam")
    check(
        "B famine county unseen bakery seeds thin shelf capped by store (4 loaves, 3 provisions)",
        bool(fam_ctxt)
        and fam_ctxt["shop"]["stock"].get("loaf") == 4
        and fam_ctxt["shop"]["stock"].get("provisions_day") == 3,
        str(fam_ctxt and fam_ctxt["shop"]["stock"]),
    )

    make_structure("probe_smithy_fam", fam_sid, "Smithy")
    sm_ctxt = te.shop_of(conn, "probe_smithy_fam")
    check(
        "B unseen Smithy seeds capped by county tools_crate store (2 tools instead of 4)",
        bool(sm_ctxt) and sm_ctxt["shop"]["stock"].get("tools") == 2,
        str(sm_ctxt and sm_ctxt["shop"]["stock"]),
    )

    make_structure("probe_potter_fam", fam_sid, "Potter")
    pot_ctxt = te.shop_of(conn, "probe_potter_fam")
    check(
        "B non-commodity shop (Potter) seeds full SHOP_STOCK (8 pottery) even in famine",
        bool(pot_ctxt) and pot_ctxt["shop"]["stock"].get("pottery") == 8,
        str(pot_ctxt and pot_ctxt["shop"]["stock"]),
    )

    # Weekly restock also caps by the county store
    fam_ctxt["shop"]["stock"]["loaf"] = 0
    fam_ctxt["shop"]["week"] = int(fam_ctxt["shop"]["week"]) - 1
    fam_ctxt["blob"]["shop"] = fam_ctxt["shop"]
    te._save_blob(conn, "probe_bakery_fam", fam_ctxt["blob"])
    restocked_ctxt = te.shop_of(conn, "probe_bakery_fam")
    check(
        "B weekly restock in famine county refills capped to store (4 loaves, not 20)",
        restocked_ctxt["shop"]["stock"].get("loaf") == 4
        and restocked_ctxt["shop"]["stock"].get("provisions_day") == 3,
        str(restocked_ctxt["shop"]["stock"]),
    )

    # ---- C: Reading and master_facts never drain the county store -----------
    st_before = json.dumps(econ.load(conn)["counties"][fam_cid]["stock"], sort_keys=True)
    for _ in range(3):
        te.shop_of(conn, "probe_bakery_fam")
        te.counter_view(conn, pid, "probe_bakery_fam")
        facts = te.master_facts(conn, "probe_baker_fam", "probe_bakery_fam")
    st_after = json.dumps(econ.load(conn)["counties"][fam_cid]["stock"], sort_keys=True)
    check(
        "C shop_of, counter_view, and master_facts never drain the county store",
        st_before == st_after and bool(facts) and any("YOUR SHOP:" in ln for ln in facts),
        f"before={st_before} after={st_after}",
    )

    # ---- D: Prices follow econ.price_d / base; buy draws store; sell credits -
    fed_view = te.counter_view(conn, pid, "probe_bakery_fed")
    fam_view = te.counter_view(conn, pid, "probe_bakery_fam")
    fed_prov_d = next(g["price_d"] for g in fed_view["goods"] if g["key"] == "provisions_day")
    fam_prov_d = next(g["price_d"] for g in fam_view["goods"] if g["key"] == "provisions_day")
    fam_loaf_d = next(g["price_d"] for g in fam_view["goods"] if g["key"] == "loaf")
    check(
        "D famine county retail prices follow econ.price_d multiplier (dearer than fed county)",
        fam_prov_d > fed_prov_d and fam_loaf_d >= 2,
        f"fam_prov={fam_prov_d} vs fed_prov={fed_prov_d}, fam_loaf={fam_loaf_d}",
    )

    # Haggling moves the counter price on top of the econ multiplier
    hag_note = te.note_haggle(conn, "probe_bakery_fam", "probe_baker_fam", "success")
    fam_view_hag = te.counter_view(conn, pid, "probe_bakery_fam")
    hag_prov_d = next(g["price_d"] for g in fam_view_hag["goods"] if g["key"] == "provisions_day")
    check(
        "D haggling still moves the retail price at the counter",
        bool(hag_note) and hag_prov_d <= fam_prov_d and fam_view_hag["shop"]["haggled"] is True,
        f"hag_note={hag_note}, before={fam_prov_d}, after={hag_prov_d}",
    )

    # Buy a loaf at probe_bakery_fam -> draws bread_batch in fam_cid store
    bread_before = float(econ.load(conn)["counties"][fam_cid]["stock"]["bread_batch"])
    buy_res = te.buy(conn, pid, "probe_bakery_fam", "loaf")
    bread_after_buy = float(econ.load(conn)["counties"][fam_cid]["stock"]["bread_batch"])
    check(
        "D buying a loaf draws bread_batch from the county store and decrements shelf",
        buy_res.get("ok")
        and bread_after_buy < bread_before
        and te.shop_of(conn, "probe_bakery_fam")["shop"]["stock"]["loaf"] == 3,
        f"bread {bread_before} -> {bread_after_buy}, res={buy_res}",
    )

    # Sell the loaf back -> credits bread_batch in fam_cid store
    sell_res = te.sell(conn, pid, "probe_bakery_fam", buy_res["item_id"])
    bread_after_sell = float(econ.load(conn)["counties"][fam_cid]["stock"]["bread_batch"])
    check(
        "D selling the loaf back credits bread_batch in the county store",
        sell_res.get("ok") and bread_after_sell > bread_after_buy,
        f"bread {bread_after_buy} -> {bread_after_sell}, res={sell_res}",
    )

    # Structure blob keeps only till/stock/week/haggle on blob["shop"]
    raw_shop_blob = te._load_blob(conn, "probe_bakery_fam").get("shop") or {}
    check(
        "D Structure blob.shop keeps only till/stock/week/haggle",
        set(raw_shop_blob.keys()) == {"till", "stock", "week", "haggle"},
        str(set(raw_shop_blob.keys())),
    )

    # ---- E: Market counter bulk commodity lots ------------------------------
    st = econ.load(conn)
    fed_rec = econ.county(st, fed_cid)
    fed_rec["stock"]["wool_sack"] = 35.0   # 3 full lots of 10 units
    econ.reprice_county(st, fed_cid)
    econ.save(conn, st)

    make_structure("probe_market_fed", fed_sid, "Market")
    mkt_view = te.counter_view(conn, pid, "probe_market_fed")
    wool_lot_entry = next((g for g in mkt_view.get("lots", []) if g["key"] == "wool_sack"), None)
    check(
        "E Market counter lists bulk commodity lots from the county store (35 units = 3 lots)",
        wool_lot_entry is not None
        and wool_lot_entry["qty"] == 3
        and wool_lot_entry["lots"] == 3
        and any(g["key"] == "wool_sack" and g.get("bulk") for g in mkt_view["goods"]),
        str(wool_lot_entry),
    )

    # Buy 1 lot of wool_sack at the Market counter
    purse_b = int(one("MATCH (c:Character {id: $p}) RETURN c.gold", {"p": pid})[0])
    till_b = int(te.shop_of(conn, "probe_market_fed")["shop"]["till"])
    from db import purse as _purse, tolls as _tolls
    fed_title = _tolls.county_title(conn, fed_cid)
    title_b = _purse.balance(conn, (_purse.TITLE, fed_title)) if fed_title else 0
    folk_b = int(econ.load(conn)["counties"][fed_cid].get("folk_d") or 0)
    buy_lot_res = te.buy(conn, pid, "probe_market_fed", "wool_sack")
    wool_after_buy = float(econ.load(conn)["counties"][fed_cid]["stock"]["wool_sack"])
    folk_a = int(econ.load(conn)["counties"][fed_cid].get("folk_d") or 0)
    purse_a = int(one("MATCH (c:Character {id: $p}) RETURN c.gold", {"p": pid})[0])
    till_a = int(te.shop_of(conn, "probe_market_fed")["shop"]["till"])
    title_a = _purse.balance(conn, (_purse.TITLE, fed_title)) if fed_title else 0
    irow = one(
        "MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
        "RETURN i.name, i.value, i.bonus, i.blob",
        {"p": pid, "i": buy_lot_res.get("item_id", "")},
    )
    iblob = json.loads(irow[3]) if irow and irow[3] else {}
    check(
        "E buying a bulk lot at Market mints lot ItemNode (law 10) and draws 10 units from county store",
        buy_lot_res.get("ok")
        and abs(wool_after_buy - 25.0) < 1e-6
        and purse_b - purse_a == buy_lot_res["paid_d"]
        # coin-conservation 2026-10-25, v2.19 B: the store is the county's FOLK's, so they are paid, the
        # Count title taking the market dues out of it (the till is the shop's float and does not move)
        and (title_a - title_b) + (folk_a - folk_b) == buy_lot_res["paid_d"]
        and (title_a - title_b > 0 if fed_title else title_a == title_b)
        and till_a == till_b
        and irow is not None
        and irow[2] == ""
        and iblob.get("lot") == {"good": "wool_sack", "n": 1},
        f"wool={wool_after_buy}, res={buy_lot_res}, iblob={iblob}",
    )

    # Ensure Market till has coin, then sell_lot credits the county store
    m_ctxt = te.shop_of(conn, "probe_market_fed")
    m_ctxt["shop"]["till"] = 50000
    m_ctxt["blob"]["shop"] = m_ctxt["shop"]
    te._save_blob(conn, "probe_market_fed", m_ctxt["blob"])

    # v2.19 B: the county's folk buy the lot, so they hold a purse above their reserve
    _e = econ.load(conn)
    _e["counties"][fed_cid]["folk_d"] = econ.folk_reserve(_e, fed_cid) + 100000
    econ.save(conn, _e)
    minted = mt.mint_lot(conn, pid, "wool_sack", 2, "probe_market_fed")
    sell_lot_res = te.sell_lot(conn, pid, "probe_market_fed", minted["item_id"])
    wool_after_sell = float(econ.load(conn)["counties"][fed_cid]["stock"]["wool_sack"])
    mkt_shop_stock = te._load_blob(conn, "probe_market_fed")["shop"]["stock"]
    check(
        "E sell_lot credits 20 units to the county store and writes no CLS_BULK key to shop.stock",
        sell_lot_res.get("ok")
        and abs(wool_after_sell - 45.0) < 1e-6
        and "wool_sack" not in mkt_shop_stock,
        f"wool={wool_after_sell}, shop_stock_keys={list(mkt_shop_stock.keys())}",
    )

    # Weekly restock on Market carries no CLS_BULK keys
    m_ctxt = te.shop_of(conn, "probe_market_fed")
    m_ctxt["shop"]["stock"]["wool_sack"] = 30
    m_ctxt["shop"]["week"] = int(m_ctxt["shop"]["week"]) - 1
    m_ctxt["blob"]["shop"] = m_ctxt["shop"]
    te._save_blob(conn, "probe_market_fed", m_ctxt["blob"])
    m_ctxt_after = te.shop_of(conn, "probe_market_fed")
    check(
        "E Market weekly restock strips legacy CLS_BULK keys from shop.stock",
        all(tc.good_class(k) != tc.CLS_BULK for k in m_ctxt_after["shop"]["stock"] if k in tc.GOODS),
        str(list(m_ctxt_after["shop"]["stock"].keys())),
    )


if __name__ == "__main__":
    sys.exit(main())
