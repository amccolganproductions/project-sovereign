"""Plain-clothes price probe (inn-arrival W9a): a shop prices the lord by recognition, like the inn.

PC1  shop_of(lord_cid=...) computes ctxt["gentry_mult"] ONCE: trade_catalog.GENTRY_MULT (the inn's own
     constant) when the shop's master SEES the lord, else 1.0. No lord named, or a shop nobody keeps
     (its master dead), is the common price.
PC2  A shop counter: the lord who is seen pays the gentry price for the same ware, the lord who is
     not pays the common price; the coin that moves is exactly the price listed (te.buy).
PC3  A clothes shelf garment (clothes_shop.price_of through counter_view and buy) follows it.
PC4  A commission quote (commissions.quote_cloth / quote_arms, and commission(quote=True)) follows it.
PC5  A market stall IS a Market counter buy (market_stall_probe S4): its bulk lots and its shelf price
     follow it.
PC6  Selling TO a shop is unchanged (the inn does not pay a lord more in reverse).
PC7  The real recognition path: a keeper who has MET the lord sees him (HAS_MET).

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe plain_clothes_price_probe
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
from db import probe_fixtures as pf  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="plain_clothes_price_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "plain_clothes_price_probe"))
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
    from db import clothes_shop as cs
    from db import commissions as cm
    from db import econ
    from db import econ_catalog as ec
    from db import purse
    from db import recognition
    from db import trade_catalog as tc
    from db import trade_engine as te
    from db import death_engine, religion
    from db.placeholder_generator import OCCUPATIONS, insert_placeholder_char

    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    def one(q, p=None):
        r = rows(q, p)
        return r[0] if r else None

    death_engine.ensure_schema(conn)
    religion.ensure_religions(conn)
    religion.ensure_state_religions(conn)
    religion.ensure_character_faiths(conn)
    econ.ensure_schema(conn)
    st = econ.load(conn)
    d0 = datetime.date(1066, 3, 5)
    econ.ensure_seeded(conn, st, d0.toordinal(), d0)
    econ.save(conn, st)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": d0, "t": 600})
    pid = one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0]
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 90000", {"p": pid})
    sett = rows("MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode) "
                "WHERE s.type IN ['Settlement', 'Village'] RETURN c.id, s.id ORDER BY c.id, s.id")
    host = sett[0][1]

    def make_shop(sid, subcat, master):
        role = OCCUPATIONS[subcat][0]
        pf.create_full(conn, "LocationNode", {
            "id": sid, "name": f"Probe {subcat}", "type": "Structure",
            "blob": json.dumps({"charter_subcategory": subcat, "parent_settlement_id": host})})
        conn.execute("MATCH (s:LocationNode {id: $s}), (n:LocationNode {id: $n}) "
                     "CREATE (s)-[:CONTAINS]->(n)", {"s": host, "n": sid})
        insert_placeholder_char(conn, master, f"Master {subcat}", datetime.date(1030, 5, 1), "Male",
                                is_noble=False, roles=["Resident", role], dynasty="")
        conn.execute("MATCH (c:Character {id: $c}), (n:LocationNode {id: $n}) "
                     "CREATE (c)-[:LOCATED_IN]->(n)", {"c": master, "n": sid})

    def prime(sid):
        ctxt = te.shop_of(conn, sid)
        county = ctxt.get("county")
        if county:
            est = econ.load(conn)
            crec = econ.county(est, county)
            for gk in ec.GOODS:
                crec["stock"][gk] = max(float(crec["stock"].get(gk, 0.0) or 0.0), 80.0)
            econ.reprice_county(est, county)
            econ.save(conn, est)
        ctxt = te.shop_of(conn, sid)
        for g, _n in tc.SHOP_STOCK[ctxt["subcat"]]:
            ctxt["shop"].setdefault("stock", {})[g] = max(int(ctxt["shop"]["stock"].get(g, 0)), 6)
        ctxt["shop"]["till"] = max(int(ctxt["shop"].get("till", 0)), 9000)
        ctxt["blob"]["shop"] = ctxt["shop"]
        te._save_blob(conn, sid, ctxt["blob"])

    smith, tailor, market = "loc_probe_pc_smith", "loc_probe_pc_tailor", "loc_probe_pc_market"
    make_shop(smith, "Smithy", "probe_pc_m_smith")
    make_shop(tailor, "Tailor", "probe_pc_m_tailor")
    make_shop(market, "Market", "probe_pc_m_market")
    for s in (smith, tailor, market):
        prime(s)

    # the recognition verdict is steered for the unit checks (the real path is PC7 below)
    real_sees = recognition.sees_lord
    flag = {"seen": False}
    recognition.sees_lord = lambda conn_, viewer, lord, *a, **k: bool(flag["seen"])
    try:
        # ---- PC1 the multiplier --------------------------------------------------------------
        flag["seen"] = False
        c_un = te.shop_of(conn, smith, lord_cid=pid)
        flag["seen"] = True
        c_se = te.shop_of(conn, smith, lord_cid=pid)
        c_nolord = te.shop_of(conn, smith)
        check("PC1 the inn's own constant is the shop's gentry multiplier",
              tc.GENTRY_MULT == 1.5 and c_se["gentry_mult"] == tc.GENTRY_MULT, str(c_se["gentry_mult"]))
        check("PC1 unseen is 1.0", c_un["gentry_mult"] == 1.0, str(c_un["gentry_mult"]))
        check("PC1 no lord named is the common price even when the keeper would see him",
              c_nolord["gentry_mult"] == 1.0)
        ctxt_dead = None
        conn.execute("MATCH (c:Character {id: 'probe_pc_m_smith'}) SET c.is_dead = true")
        ctxt_dead = te.shop_of(conn, smith, lord_cid=pid)
        check("PC1 a shop nobody keeps is the common price", ctxt_dead["master"] is None
              and ctxt_dead["gentry_mult"] == 1.0, str(ctxt_dead["master"]))
        conn.execute("MATCH (c:Character {id: 'probe_pc_m_smith'}) SET c.is_dead = false")

        # ---- PC2 a counter ---------------------------------------------------------------------
        good = tc.SHOP_STOCK["Smithy"][0][0]
        flag["seen"] = False
        v_un = te.counter_view(conn, pid, smith)
        flag["seen"] = True
        v_se = te.counter_view(conn, pid, smith)
        p_un = {g["key"]: g["price_d"] for g in v_un["goods"]}
        p_se = {g["key"]: g["price_d"] for g in v_se["goods"]}
        check("PC2 every listed ware costs the seen lord more than the plain one",
              all(p_se[k] > p_un[k] for k in p_un) and p_un, f"{p_un} vs {p_se}")
        check("PC2 about x1.5 (rounding within a penny)",
              all(abs(p_se[k] - p_un[k] * tc.GENTRY_MULT) <= 1.01 for k in p_un), f"{p_un} vs {p_se}")
        flag["seen"] = False
        g0 = int(one("MATCH (c:Character {id: $p}) RETURN c.gold", {"p": pid})[0])
        r_un = te.buy(conn, pid, smith, good)
        g1 = int(one("MATCH (c:Character {id: $p}) RETURN c.gold", {"p": pid})[0])
        flag["seen"] = True
        r_se = te.buy(conn, pid, smith, good)
        g2 = int(one("MATCH (c:Character {id: $p}) RETURN c.gold", {"p": pid})[0])
        check("PC2 te.buy charges what the list showed, seen and unseen",
              r_un.get("ok") and r_se.get("ok") and g0 - g1 == p_un[good] and g1 - g2 == p_se[good],
              f"{r_un} {r_se} {g0 - g1}/{g1 - g2}")

        # ---- PC3 a clothes shelf ----------------------------------------------------------------
        flag["seen"] = False
        vt_un = te.counter_view(conn, pid, tailor)
        flag["seen"] = True
        vt_se = te.counter_view(conn, pid, tailor)
        sh_un = {r["id"]: r["price"] for r in vt_un.get("clothes") or []}
        sh_se = {r["id"]: r["price"] for r in vt_se.get("clothes") or []}
        check("PC3 every shelf garment costs the seen lord more",
              sh_un and set(sh_un) == set(sh_se) and all(sh_se[k] > sh_un[k] for k in sh_un),
              f"{sh_un} vs {sh_se}")
        pick = next((r["id"] for r in vt_se["clothes"] if not r.get("refused")), None)
        if pick:
            g0 = int(one("MATCH (c:Character {id: $p}) RETURN c.gold", {"p": pid})[0])
            rb = te.buy(conn, pid, tailor, pick)
            g1 = int(one("MATCH (c:Character {id: $p}) RETURN c.gold", {"p": pid})[0])
            check("PC3 buying the garment moves the seen price",
                  rb.get("ok") and g0 - g1 == sh_se[pick], f"{rb} {g0 - g1} vs {sh_se[pick]}")
        else:
            check("PC3 a buyable garment on the shelf", False, str(vt_se.get("clothes")))

        # ---- PC4 commission quotes --------------------------------------------------------------
        spec = {"g": "cotehardie", "fabric": "fine wool", "pattern": "plain", "trim": "dagged edges"}
        flag["seen"] = False
        q_un = cm.commission(conn, pid, tailor, spec, quote=True)
        flag["seen"] = True
        q_se = cm.commission(conn, pid, tailor, spec, quote=True)
        check("PC4 a cloth commission quote costs the seen lord more",
              q_un.get("ok") and q_se.get("ok") and q_se["price"] > q_un["price"], f"{q_un} / {q_se}")
        flag["seen"] = False
        qs_un = cm.quote_arms(te.shop_of(conn, smith, lord_cid=pid), "longsword")
        flag["seen"] = True
        qs_se = cm.quote_arms(te.shop_of(conn, smith, lord_cid=pid), "longsword")
        check("PC4 an arms quote costs the seen lord more", qs_se > qs_un, f"{qs_un} / {qs_se}")

        # ---- PC5 a market stall ------------------------------------------------------------------
        flag["seen"] = False
        vm_un = te.counter_view(conn, pid, market)
        flag["seen"] = True
        vm_se = te.counter_view(conn, pid, market)
        m_un = {g["key"]: g["price_d"] for g in vm_un["goods"]}
        m_se = {g["key"]: g["price_d"] for g in vm_se["goods"]}
        check("PC5 the market counter (the stall's price path) follows recognition",
              m_un and all(m_se[k] > m_un[k] for k in m_un), f"{m_un} vs {m_se}")
        lots_un = {g["key"]: g["price_d"] for g in vm_un["goods"] if g.get("lots")}
        lots_se = {g["key"]: g["price_d"] for g in vm_se["goods"] if g.get("lots")}
        check("PC5 bulk lots follow it too", lots_un and set(lots_un) == set(lots_se)
              and all(lots_se[k] > lots_un[k] for k in lots_un), f"{lots_un} vs {lots_se}")

        # ---- PC6 selling is unchanged -------------------------------------------------------------
        flag["seen"] = False
        o_un = te.shop_of(conn, smith, lord_cid=pid)
        flag["seen"] = True
        o_se = te.shop_of(conn, smith, lord_cid=pid)
        check("PC6 the sell side (haggle_sell, buy-back offers) does not read gentry_mult",
              o_un["haggle_sell"] == o_se["haggle_sell"]
              and te._lot_offer_d(o_un, sorted(ec.GOODS)[0], 1) == te._lot_offer_d(o_se, sorted(ec.GOODS)[0], 1))

        # ---- PC8 the keeper's talk quotes the counter's price (review 2026-11-12) --------------
        # master_facts passes the lord to shop_of: what the smith SAYS the goods cost is what
        # the TradePanel (counter_view) charges the lord he sees; and a key copy (an hour's
        # work at the bench) is worded by the minute, never "0 days".
        flag["seen"] = True
        c_sm = te.shop_of(conn, smith, lord_cid=pid)
        top_key = tc.SHOP_STOCK[c_sm["subcat"]][0][0]
        want_se = te.fm.fmt_lsd(te._retail_list_price(c_sm, top_key))
        flag["seen"] = False
        want_un = te.fm.fmt_lsd(te._retail_list_price(te.shop_of(conn, smith, lord_cid=pid), top_key))
        smith_room = smith
        flag["seen"] = True
        mf_se = " ".join(te.master_facts(conn, "probe_pc_m_smith", smith_room))
        flag["seen"] = False
        mf_un = " ".join(te.master_facts(conn, "probe_pc_m_smith", smith_room))
        check("PC8 the seen lord is quoted the gentry price in the smith's talk, the counter's",
              want_se != want_un and f"{tc.good_name(top_key)} {want_se}" in mf_se
              and f"{tc.good_name(top_key)} {want_un}" in mf_un, f"{want_se}/{want_un}: {mf_se}")
        real_orders = cm.orders_view
        cm.orders_view = lambda *a, **k: [{"id": "o1", "phrase": "a copy of the keep's key",
                                           "ready": False, "days_left": 0, "minutes_left": 40,
                                           "owed_s": "nothing", "kind": "key_copy"}]
        try:
            mf_key = " ".join(te.master_facts(conn, "probe_pc_m_smith", smith_room))
        finally:
            cm.orders_view = real_orders
        check("PC8 a key copy is worded by the minute (40 minutes), not '0 days'",
              "40 minutes" in mf_key and "0 days" not in mf_key, mf_key)
    finally:
        recognition.sees_lord = real_sees

    # ---- PC7 the real recognition path ---------------------------------------------------------
    conn.execute("MATCH (a:Character {id: 'probe_pc_m_tailor'}), (b:Character {id: $p}) "
                 "CREATE (a)-[:HAS_MET]->(b)", {"p": pid})
    c_met = te.shop_of(conn, tailor, lord_cid=pid)
    check("PC7 a keeper who has met the lord charges him the gentry price (real sees_lord)",
          c_met["gentry_mult"] == tc.GENTRY_MULT, str(c_met["gentry_mult"]))
    c_strange = te.shop_of(conn, market, lord_cid=pid)
    check("PC7 the real verdict for a stranger is one of the two prices (the clothes decide)",
          c_strange["gentry_mult"] in (1.0, tc.GENTRY_MULT))


if __name__ == "__main__":
    sys.exit(main())
