"""P2 Scribe & Academy probe (db/book_commission_probe.py; Living Towns P2).

BC1  Scribe commission menu: carries `book: True` beside `arms: False`, lists the 1066 manuscript
     catalog with prices, half-deposits, and copying days scaled monotonically by price.
BC2  Quote & order: a quote moves nothing; an order moves half into the till at the day's haggle
     (coin conserved), writes ONE EventNode with every column non-NULL (Kuzu law 10), `kind='book'`,
     shows on the bench (`orders_view` + `master_facts`) and in `calendar_view.month_view`.
BC3  Refusals move nothing: unknown book, garment/arms/key_copy at a Scribe, book key at a Tailor,
     no master, short purse, fifth open order at one bench.
BC4  Collecting a book: refused early and when broke; on its due day pays the balance into the till
     and mints a GOODS `ItemNode` (`item_<hex>`, `not_garment`, in satchel, giftable, sellable),
     never a `gar_buy_` garment; second collect refused.
BC5  HTTP routes (`trade_api` commission & collect pass spec/order_id through) and Scribe death
     before vs after due day (deposit refunded & lapsed vs finished book stays ready).
AS1  Academy Scholar (`Scholar` / `Master Scholar`, male or female) gets no attendant service roles
     (`Squire`, `Lady-in-waiting`, `Keeper of the linen`); `Scholar's Apprentice` is unaffected.
AS2  `eligible_posts_for` and `offer_eligibility.one(..., 'household_service')` offer an Academy
     Scholar ONLY learned posts (`staff:physician`, `staff:tutor`, `staff:advisor`).
AS3  `take_into_service` and `appoint_post` refuse non-learned posts (`Jester`, `Lady-in-waiting`,
     `Squire`, `council:marshal`), leaving `Scholar` intact at the Academy.
AS4  Entering service in a vacant learned post seats the Scholar at the keep (`serves_cid=''`) and
     strips `Scholar` / `Master Scholar` from `Character.roles`.
AS5  Offering an occupied learned post stages a handoff (`Scholar` kept while pending); settling
     the handoff seats the new Scholar and strips `Scholar` from `Character.roles`.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe book_commission_probe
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
    work = tempfile.mkdtemp(prefix="book_commission_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "book_commission_probe"))
            ph.assert_single_identity()
            rc = run(conn)
            if rc == "SKIP":
                return 0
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
    from db import recognition as _recognition
    _recognition.sees_lord = lambda *a, **k: False

    import dialogue_actions as dax
    import inventory_api
    import trade_api
    from db import calendar_view as cv
    from db import commissions as cm
    from db import death_engine, econ, econ_catalog as ec
    from db import household_roles as hr
    from db import knights, name_knowledge, offer_eligibility, outfit_store, purse, religion
    from db import trade_engine as te
    from db.placeholder_generator import insert_placeholder_char

    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    def one(q, p=None):
        r = rows(q, p)
        return r[0] if r else None

    prow = one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
    sett = rows("MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode) "
                "WHERE s.type IN ['Settlement', 'Village'] RETURN c.id, s.id ORDER BY c.id, s.id")
    if not prow or not sett:
        print("SKIP: world lacks a Player or County Settlement")
        return "SKIP"
    pid = prow[0]
    p_fort = hr.fort_of(conn, pid) or knights.seat_fort_of(conn, pid)
    if not p_fort:
        print("SKIP: player lacks a seat fortification")
        return "SKIP"

    death_engine.ensure_schema(conn)
    religion.ensure_religions(conn)
    religion.ensure_state_religions(conn)
    religion.ensure_character_faiths(conn)
    name_knowledge.ensure_schema(conn)
    econ.ensure_schema(conn)
    st = econ.load(conn)
    d0 = datetime.date(1066, 4, 10)
    day0 = d0.toordinal()
    econ.ensure_seeded(conn, st, day0, d0)
    econ.save(conn, st)

    def _raw_set_clock(d, minute=600):
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                     {"d": d, "t": int(minute)})

    _raw_set_clock(d0)
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 50000", {"p": pid})
    host = sett[0][1]

    def make_shop(sid, subcat, title, role, master_cid, master_name, with_master=True):
        pf.create_full(conn, "LocationNode", {
            "id": sid, "name": title, "type": "Structure",
            "blob": json.dumps({"charter_subcategory": subcat, "parent_settlement_id": host})})
        conn.execute("MATCH (s:LocationNode {id: $s}), (n:LocationNode {id: $n}) "
                     "CREATE (s)-[:CONTAINS]->(n)", {"s": host, "n": sid})
        if with_master:
            make_master(master_cid, master_name, role, sid)

    def make_master(cid, name, role, sid):
        insert_placeholder_char(conn, cid, name, datetime.date(1030, 5, 1), "Male",
                                is_noble=False, roles=["Resident", role], dynasty="")
        conn.execute("MATCH (c:Character {id: $c}), (n:LocationNode {id: $n}) "
                     "CREATE (c)-[:LOCATED_IN]->(n)", {"c": cid, "n": sid})

    scribe = "loc_probe_bc_scribe"
    scribe_dead = "loc_probe_bc_scribe_dead"
    scribe_empty = "loc_probe_bc_scribe_empty"
    tailor = "loc_probe_bc_tailor"
    market = "loc_probe_bc_market"

    make_shop(scribe, "Scribe", "The Inkhorn Scriptorium", "Scribe",
              "probe_bc_m_scribe", "Brother Oswald")
    make_shop(scribe_dead, "Scribe", "Westgate Scriveners", "Scribe",
              "probe_bc_m_scribe2", "Cuthbert Reed")
    make_shop(scribe_empty, "Scribe", "Shut Scriptorium", "Scribe",
              "probe_bc_m_none", "Nobody", with_master=False)
    make_shop(tailor, "Tailor", "Probe Tailor", "Tailor",
              "probe_bc_m_tailor", "Wat Stitcher")
    make_shop(market, "Market", "Probe Market", "Merchant",
              "probe_bc_m_market", "Giles Mercer")

    shops = (scribe, scribe_dead, scribe_empty, tailor, market)

    def prime(sid):
        ctxt = te.shop_of(conn, sid)
        county = ctxt.get("county")
        if county:
            est = econ.load(conn)
            crec = econ.county(est, county)
            for gk in ec.GOODS:
                crec["stock"][gk] = max(float(crec["stock"].get(gk, 0.0) or 0.0), 50.0)
            econ.reprice_county(est, county)
            econ.save(conn, est)
        ctxt = te.shop_of(conn, sid)
        ctxt["shop"]["till"] = max(int(ctxt["shop"].get("till", 0)), 8000)
        ctxt["blob"]["shop"] = ctxt["shop"]
        te._save_blob(conn, sid, ctxt["blob"])

    for sid_ in shops:
        prime(sid_)

    def set_clock(d, minute=600):
        _raw_set_clock(d, minute)
        for sid_ in shops:
            te.shop_of(conn, sid_)

    def set_haggle(sid, buy):
        c = te.shop_of(conn, sid)
        c["shop"]["haggle"] = {"day": c["day_ord"], "buy": buy, "sell": 1.0} if buy != 1.0 else {}
        c["blob"]["shop"] = c["shop"]
        te._save_blob(conn, sid, c["blob"])

    def gold(cid):
        return int(one("MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})[0])

    def till(sid):
        return purse.balance(conn, ("till", sid))

    def orders_of(cid):
        return rows("MATCH (e:EventNode) WHERE e.type = 'commission' AND e.subject_id = $p "
                    "RETURN e.id, e.state, e.target_id, e.detail ORDER BY e.id", {"p": cid})

    def snap():
        return (gold(pid), till(scribe), till(tailor), len(orders_of(pid)))

    # ---- BC1 Scribe commission menu & days-by-price ---------------------------------------------
    vs = te.counter_view(conn, pid, scribe)
    mn = vs.get("commission") or {}
    kinds = {k["g"]: k for k in (mn.get("kinds") or [])}
    vt = te.counter_view(conn, pid, tailor)
    check("BC1 Scribe menu carries `book: True` (`arms: False`, not `jewel`), Tailor has `book: False`",
          mn.get("book") is True and mn.get("arms") is False and not mn.get("jewel")
          and mn.get("mult") == 1.0 and (vt.get("commission") or {}).get("book") is False,
          str(mn)[:300])
    check("BC1 every book kind in the menu has `book: True`, price, half deposit, and empty cloth axes",
          set(kinds) == set(cm.BOOK_KINDS) and len(kinds) >= 6
          and all(k.get("book") is True and k["price"] == cm.book_price(g)
                  and k["deposit"] == k["price"] // 2 and k["days"] == cm.days_for(g)
                  and k["fabrics"] == [] and k["trims"] == [] and k["dyeable"] is False
                  for g, k in kinds.items()),
          str(kinds)[:300])
    by_price = sorted(cm.BOOK_KINDS, key=cm.book_price)
    days_seq = [cm.days_for(g) for g in by_price]
    check("BC1 copying takes days by price: monotonic with price, dearest takes longer than cheapest",
          days_seq == sorted(days_seq) and days_seq[-1] > days_seq[0]
          and all(cm.days_for(g) == cm.book_days(cm.book_price(g)) for g in by_price),
          str(list(zip(by_price, days_seq))))

    # Check a real world Scribe too if this world already generated one
    real_scribes = rows(
        "MATCH (n:LocationNode {type: 'Structure'}) "
        "WHERE n.id <> $a AND n.id <> $b AND n.id <> $c AND n.blob CONTAINS '\"Scribe\"' "
        "RETURN n.id ORDER BY n.id LIMIT 1",
        {"a": scribe, "b": scribe_dead, "c": scribe_empty})
    if real_scribes:
        rv = te.counter_view(conn, pid, real_scribes[0][0])
        if rv.get("ok"):
            check("BC1b a pre-existing world Scribe counter also serves the book menu",
                  (rv.get("commission") or {}).get("book") is True)

    # ---- BC2 Quote, order, haggle, EventNode Law-10 & coin conservation -------------------------
    s0 = snap()
    q = cm.commission(conn, pid, scribe, {"g": "book_boethius"}, quote=True)
    check("BC2 a book quote prices the work and moves nothing, writes nothing",
          q.get("ok") and q.get("quote") is True and q.get("price") == cm.book_price("book_boethius")
          and "order_id" not in q and snap() == s0, str(q))

    set_haggle(scribe, 0.85)
    g0, t0 = gold(pid), till(scribe)
    want_total = max(2, int(round(cm.book_price("book_boethius") * 0.85)))
    r = cm.commission(conn, pid, scribe, {"g": "book_boethius"})
    check("BC2 book order applies the day's haggle once; deposit is half; due_day = day + days_for",
          r.get("ok") and r["price"] == want_total and r["paid"] == want_total // 2
          and r["balance"] == want_total - want_total // 2
          and r["due_day"] == day0 + cm.days_for("book_boethius"), str(r))
    check("BC2 deposit moved from lord's purse into the Scribe's till (coin conserved)",
          gold(pid) == g0 - r["paid"] and till(scribe) == t0 + r["paid"]
          and (gold(pid) + till(scribe)) == (g0 + t0),
          f"{g0}->{gold(pid)} {t0}->{till(scribe)}")
    set_haggle(scribe, 1.0)

    ev = [e for e in orders_of(pid) if e[0] == r["order_id"]]
    det = json.loads(ev[0][3]) if ev else {}
    check("BC2 EventNode carries `kind='book'`, `book_key`, and NO garment `inst`",
          len(ev) == 1 and ev[0][1] == "ordered" and ev[0][2] == "probe_bc_m_scribe"
          and det.get("kind") == "book" and det.get("book_key") == "book_boethius"
          and "inst" not in det, str(det))
    erow = one("MATCH (e:EventNode {id: $i}) RETURN e.id, e.description, e.type, e.fort_id, "
               "e.room_id, e.room_name, e.subject_id, e.target_id, e.thread_id, e.template_key, "
               "e.state, e.detail, e.abs_minute, e.created_date, e.is_public, e.rumor_t0",
               {"i": r["order_id"]})
    check("BC2 every column of the book commission EventNode is non-NULL (Kuzu law 10)",
          erow is not None and all(x is not None for x in erow), str(erow))

    ov = te.counter_view(conn, pid, scribe)["orders"]
    mf = te.master_facts(conn, "probe_bc_m_scribe", scribe)
    mcal = cv.month_view(conn, pid, d0.isoformat(), 30)
    due_iso = datetime.date.fromordinal(r["due_day"]).isoformat()
    due_titles = [e["title"] for day in mcal["days"] if day["iso"] == due_iso
                  for e in day["entries"] if e["kind"] == "deadline"]
    check("BC2 open book order appears on the Scribe's bench (`orders_view` + `master_facts`) and calendar",
          len(ov) == 1 and ov[0].get("kind") == "book" and ov[0]["owed"] == r["balance"]
          and any("Consolation of Philosophy" in l and "THE LORD'S ORDER AT YOUR BENCH:" in l for l in mf)
          and any("Consolation of Philosophy" in t and "The Inkhorn Scriptorium" in t for t in due_titles),
          f"ov={ov} mf={mf} cal={due_titles}")

    # ---- BC3 Refusals ---------------------------------------------------------------------------
    s0 = snap()

    def refused(res, word=""):
        return (not res.get("ok")) and (not word or word in (res.get("reason") or "")) and snap() == s0

    check("BC3 unknown book, cloth garment, arms, and key_copy are all refused at a Scribe",
          refused(cm.commission(conn, pid, scribe, {"g": "no_such"}), "scribe")
          and refused(cm.commission(conn, pid, scribe, {"g": "cotehardie"}), "scribe")
          and refused(cm.commission(conn, pid, scribe, {"g": "longsword"}), "scribe")
          and refused(cm.commission(conn, pid, scribe, {"kind": "key_copy", "key_id": "k1"}), "smith"))
    check("BC3 a book key at a Tailor and a Scribe without a master are refused",
          refused(cm.commission(conn, pid, tailor, {"g": "book_grammar"}))
          and refused(cm.commission(conn, pid, scribe_empty, {"g": "book_grammar"}), "no master"))
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 1", {"p": pid})
    s_short = snap()
    short_res = cm.commission(conn, pid, scribe, {"g": "book_grammar"})
    check("BC3 a purse too short for the deposit is refused and moves nothing",
          not short_res.get("ok") and "deposit" in (short_res.get("reason") or "") and snap() == s_short)
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 50000", {"p": pid})

    extra_orders = [cm.commission(conn, pid, scribe, {"g": "book_grammar"})
                    for _ in range(cm.MAX_OPEN_PER_SHOP - 1)]
    s_full = snap()
    fifth = cm.commission(conn, pid, scribe, {"g": "book_grammar"})
    check("BC3 a fifth open book order at one Scribe's bench is refused",
          all(x.get("ok") for x in extra_orders)
          and not fifth.get("ok") and "bench is full" in (fifth.get("reason") or "")
          and snap() == s_full)
    for x in extra_orders:
        conn.execute("MATCH (e:EventNode {id: $i}) SET e.state = 'collected'", {"i": x["order_id"]})

    # ---- BC4 Collecting a book: minted as GOODS item, never garment -----------------------------
    s0 = snap()
    early = cm.collect(conn, pid, scribe, r["order_id"])
    check("BC4 collecting before the copying days have elapsed is refused",
          not early.get("ok") and "not be ready" in (early.get("reason") or "") and snap() == s0,
          str(early))

    set_clock(datetime.date.fromordinal(r["due_day"]))
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 0", {"p": pid})
    t_before = till(scribe)
    broke = cm.collect(conn, pid, scribe, r["order_id"])
    check("BC4 collecting with an empty purse is refused and keeps the book waiting",
          not broke.get("ok") and "purse" in (broke.get("reason") or "") and till(scribe) == t_before)

    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 50000", {"p": pid})
    g1, t1 = gold(pid), till(scribe)
    got = cm.collect(conn, pid, scribe, r["order_id"])
    iid = got.get("item_id") or ""
    check("BC4 collecting on due_day pays exact balance into till (deposit + balance == price)",
          got.get("ok") and got.get("kind") == "book" and got["paid"] == r["balance"]
          and r["paid"] + got["paid"] == r["price"]
          and gold(pid) == g1 - got["paid"] and till(scribe) == t1 + got["paid"],
          str(got))

    irow = one("MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
               "RETURN i.id, i.name, i.value, i.bonus, i.blob",
               {"p": pid, "i": iid})
    iblob = json.loads(irow[4]) if irow and irow[4] else {}
    check("BC4 book is minted as a non-garment GOODS ItemNode (all columns non-NULL, Law 10)",
          irow is not None and all(x is not None for x in irow)
          and iid.startswith("item_") and not iid.startswith("gar_buy_")
          and irow[1] == "Consolation of Philosophy"
          and int(irow[2]) == cm.book_price("book_boethius")
          and not outfit_store.is_garment(iblob)
          and iblob.get("kind") == "book" and iblob.get("book_key") == "book_boethius",
          str(irow))

    not_gar = one("MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
                  "WHERE " + outfit_store.not_garment("i") + " RETURN i.id",
                  {"p": pid, "i": iid})
    inventory_api.configure(conn)
    satchel_ids = {it["id"] for it in inventory_api._items_of(pid)}
    gift_ok = dax.giftable_item(conn, pid, iid)
    check("BC4 minted book passes `not_garment`, appears in satchel, and is giftable by hand",
          not_gar is not None and iid in satchel_ids and gift_ok == ("Consolation of Philosophy", ""),
          f"not_gar={not_gar} in_satchel={iid in satchel_ids} gift={gift_ok}")

    gm0, tm0 = gold(pid), till(market)
    sold = te.sell(conn, pid, market, iid)
    check("BC4 book sells as a ware at Market: the lord is paid what the sale says",
          sold.get("ok") and gold(pid) == gm0 + sold["paid_d"], str(sold))
    check("BC4 the sold book has left the lord's hands",
          one("MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.id",
              {"p": pid, "i": iid}) is None)

    # ---- BC6 (towns-m2m6 F5) the Scribe buys a book back - and only a book -----------------------
    def mint_item(name, value, blob):
        iid6 = f"item_probe_bc6_{len(name)}_{abs(hash(name)) % 100000}"
        conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', blob: $b})",
                     {"id": iid6, "n": name, "v": int(value), "b": json.dumps(blob)})
        conn.execute("MATCH (c:Character {id: $p}), (i:ItemNode {id: $i}) "
                     "CREATE (c)-[:OWNS_ITEM]->(i)", {"p": pid, "i": iid6})
        return iid6

    book6 = mint_item("Consolation of Philosophy", cm.book_price("book_boethius"),
                      {"kind": "book", "book_key": "book_boethius"})
    odd6 = mint_item("a carved stick", 40, {})
    conn.execute("MATCH (s:LocationNode {id: $s}) RETURN s.id", {"s": scribe})
    shop_s = te.shop_of(conn, scribe)
    shop_s["shop"]["till"] = 100000
    shop_s["blob"]["shop"] = shop_s["shop"]
    te._save_blob(conn, scribe, shop_s["blob"])
    off_t, _w = te._offer_for(conn, te.shop_of(conn, tailor), book6, "b", cm.book_price("book_boethius"),
                              json.dumps({"kind": "book"}))
    off_s, _w2 = te._offer_for(conn, te.shop_of(conn, scribe), book6, "b", cm.book_price("book_boethius"),
                               json.dumps({"kind": "book"}))
    off_odd, _w3 = te._offer_for(conn, te.shop_of(conn, scribe), odd6, "stick", 40, "{}")
    check("BC6 the offer: a Scribe bids for a book, a Tailor does not, a Scribe bids for no odd ware",
          off_s and off_s > 0 and off_t is None and off_odd is None,
          f"scribe={off_s} tailor={off_t} odd={off_odd}")
    sell_t = te.sell(conn, pid, tailor, book6)
    sell_odd = te.sell(conn, pid, scribe, odd6)
    g6, t6 = gold(pid), till(scribe)
    sell_s = te.sell(conn, pid, scribe, book6)
    check("BC6 sell(): the Tailor and the odd ware are refused; the Scribe pays from his till and coin is conserved",
          not sell_t.get("ok") and not sell_odd.get("ok") and sell_s.get("ok")
          and gold(pid) == g6 + sell_s["paid_d"] and till(scribe) == t6 - sell_s["paid_d"],
          f"{sell_t} / {sell_odd} / {sell_s}")
    conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": odd6})

    twice = cm.collect(conn, pid, scribe, r["order_id"])
    check("BC4 collecting the same book order twice is refused",
          not twice.get("ok") and "already" in (twice.get("reason") or ""))

    # ---- BC5 HTTP commission/collect routes & Scribe death before vs after due_day --------------
    trade_api.configure(conn)
    set_clock(d0)
    orig_loc = rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
                    "RETURN l.id ORDER BY l.id", {"p": pid})

    def stand_in(loc_id):
        conn.execute("MATCH (c:Character {id: $p})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"p": pid})
        conn.execute("MATCH (c:Character {id: $p}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"p": pid, "l": loc_id})
        live = trade_api._live_locations()
        if isinstance(live, dict):
            live[pid] = loc_id

    stand_in(scribe)
    http_shop = trade_api.get_shop(scribe)
    http_ord = trade_api.post_commission(
        trade_api.CommissionBody(sid=scribe, spec={"g": "book_grammar"}))
    set_clock(d0 + datetime.timedelta(days=cm.days_for("book_grammar")))
    http_col = trade_api.post_collect(
        trade_api.CollectBody(sid=scribe, order_id=http_ord.get("order_id") or ""))
    check("BC5 trade_api GET/commission/collect pass book spec and order_id through cleanly",
          http_shop.get("ok") and (http_shop.get("commission") or {}).get("book") is True
          and http_ord.get("ok") and http_col.get("ok")
          and str(http_col.get("item_id") or "").startswith("item_"),
          f"ord={http_ord} col={http_col}")
    if orig_loc:
        stand_in(orig_loc[0][0])

    # Maker dies BEFORE due_day with no replacement -> order stalls visibly until cancel_stalled refunds deposit
    set_clock(d0)
    r_lapsed = cm.commission(conn, pid, scribe_dead, {"g": "book_psalter"})
    conn.execute("MATCH (c:Character {id: 'probe_bc_m_scribe2'}) SET c.is_dead = true")
    gl0, tl0 = gold(pid), till(scribe_dead)
    v_dead = te.counter_view(conn, pid, scribe_dead)
    ord_dead = next((o for o in v_dead.get("orders") or () if o["id"] == r_lapsed["order_id"]), None)
    st_stall = one("MATCH (e:EventNode {id: $i}) RETURN e.state", {"i": r_lapsed["order_id"]})
    can_bc = cm.cancel_stalled(conn, r_lapsed["order_id"], pid)
    st_lapsed = one("MATCH (e:EventNode {id: $i}) RETURN e.state", {"i": r_lapsed["order_id"]})
    check("BC5 Scribe dies before due_day with no successor: stalls visibly, cancel_stalled refunds deposit & lapses",
          st_stall and st_stall[0] == "ordered" and ord_dead and ord_dead.get("stalled") is True
          and can_bc.get("ok") and can_bc.get("refunded") == r_lapsed["paid"]
          and st_lapsed and st_lapsed[0] == "lapsed"
          and gold(pid) == gl0 + r_lapsed["paid"] and till(scribe_dead) == tl0 - r_lapsed["paid"],
          f"stall={st_stall} ord={ord_dead} cancel={can_bc} state={st_lapsed}")

    # Maker dies AFTER due_day -> finished book stays ready and collects
    make_master("probe_bc_m_scribe3", "Dunstan Reed", "Scribe", scribe_dead)
    set_clock(d0)
    r_done = cm.commission(conn, pid, scribe_dead, {"g": "book_grammar"})
    set_clock(d0 + datetime.timedelta(days=cm.days_for("book_grammar") + 2))
    te.counter_view(conn, pid, scribe_dead)     # living scribe finishes copying before dying
    conn.execute("MATCH (c:Character {id: 'probe_bc_m_scribe3'}) SET c.is_dead = true")
    col_done = cm.collect(conn, pid, scribe_dead, r_done["order_id"])
    check("BC5 Scribe dies after copying is finished: book stays ready and is collected",
          col_done.get("ok") and str(col_done.get("item_id") or "").startswith("item_"),
          str(col_done))

    # ---- AS1-AS5 Academy Scholar gating & town-role stripping -----------------------------------
    set_clock(d0)
    academy = "loc_probe_bc_academy"
    pf.create_full(conn, "LocationNode", {
        "id": academy, "name": "Probe Academy", "type": "Structure",
        "blob": json.dumps({"charter_subcategory": "Academy", "parent_settlement_id": host})})
    conn.execute("MATCH (s:LocationNode {id: $s}), (n:LocationNode {id: $n}) "
                 "CREATE (s)-[:CONTAINS]->(n)", {"s": host, "n": academy})

    sch_m = "probe_bc_scholar_m"
    sch_f = "probe_bc_scholar_f"
    sch_master = "probe_bc_scholar_ms"
    sch_app = "probe_bc_scholar_app"

    insert_placeholder_char(conn, sch_m, "Aldhelm Ashcroft", datetime.date(1030, 3, 12), "Male",
                            is_noble=False, roles=["Resident", "Scholar"], dynasty="")
    insert_placeholder_char(conn, sch_f, "Hilda Ashcroft", datetime.date(1046, 6, 4), "Female",
                            is_noble=False, roles=["Resident", "Scholar"], dynasty="")
    insert_placeholder_char(conn, sch_master, "Bede Ashcroft", datetime.date(1024, 9, 1), "Male",
                            is_noble=False, roles=["Resident", "Master Scholar"], dynasty="")
    insert_placeholder_char(conn, sch_app, "Oswin Ashcroft", datetime.date(1047, 8, 9), "Male",
                            is_noble=False, roles=["Resident", "Scholar's Apprentice"], dynasty="")
    for cid_ in (sch_m, sch_f, sch_master, sch_app):
        conn.execute("MATCH (c:Character {id: $c}), (n:LocationNode {id: $n}) "
                     "CREATE (c)-[:LOCATED_IN]->(n)", {"c": cid_, "n": academy})
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $n", {"c": cid_, "n": academy})
        name_knowledge.ensure_knows_name(conn, pid, cid_, "talk", 0)

    svc_m, why_m = hr.eligible_service_roles(conn, p_fort, sch_m, current_date=d0)
    svc_f, why_f = hr.eligible_service_roles(conn, p_fort, sch_f, current_date=d0)
    check("AS1 Academy Scholars (male & female) get no attendant service roles; Apprentice is distinct",
          svc_m == [] and "scholar" in why_m and svc_f == [] and "scholar" in why_f
          and hr._is_scholar(["Resident", "Scholar"])
          and hr._is_scholar(["Resident", "Master Scholar"])
          and not hr._is_scholar(["Resident", "Scholar's Apprentice"]),
          f"m={(svc_m, why_m)} f={(svc_f, why_f)}")

    want_learned = {f"staff:{k}" for k in hr.LEARNED_STAFF_KEYS}
    posts_m = hr.eligible_posts_for(conn, pid, sch_m, d0)
    posts_f = hr.eligible_posts_for(conn, pid, sch_f, d0, roles_list=["Lady-in-waiting"])
    oe_m = offer_eligibility.one(conn, pid, sch_m, "household_service", today=d0)
    oe_f = offer_eligibility.one(conn, pid, sch_f, "household_service", today=d0)
    check("AS2 Scholars are offered ONLY learned posts (`staff:tutor`, `staff:advisor`, `staff:physician`)",
          {p["post_key"] for p in posts_m} == want_learned
          and {p["post_key"] for p in posts_f} == want_learned
          and oe_m.get("ok") and {p["post_key"] for p in oe_m["detail"]["posts"]} == want_learned
          and oe_f.get("ok") and {p["post_key"] for p in oe_f["detail"]["posts"]} == want_learned,
          f"posts_m={posts_m} oe_f={oe_f}")

    # Check a real pre-existing Academy Scholar in the world if one exists
    real_sch = rows("MATCH (c:Character) WHERE 'Scholar' IN c.roles "
                    "AND NOT (c.id IN [$a, $b, $c]) AND coalesce(c.is_dead, false) = false "
                    "RETURN c.id ORDER BY c.id LIMIT 1",
                    {"a": sch_m, "b": sch_f, "c": sch_master})
    if real_sch:
        rp = hr.eligible_posts_for(conn, pid, real_sch[0][0], d0, ignore_pending=True)
        check("AS2b a pre-existing world Scholar is also gated to learned posts only",
              set(p["post_key"] for p in rp) <= want_learned and len(rp) >= 1, str(rp))

    # AS3 Non-learned posts refused through both take_into_service and appoint_post
    bad_tis_j = hr.take_into_service(conn, pid, sch_m, "Jester", day0)
    bad_tis_l = hr.take_into_service(conn, pid, sch_f, "Lady-in-waiting", day0)
    bad_tis_s = hr.take_into_service(conn, pid, sch_m, "Squire", day0)
    bad_ap_j = hr.appoint_post(conn, pid, sch_m,
                               {"post_key": "staff:jester", "family": "staff", "role": "Jester"}, day0)
    bad_ap_c = hr.appoint_post(conn, pid, sch_m,
                               {"post_key": "council:marshal", "family": "council", "seat": "marshal"}, day0)
    roles_m_now = list(one("MATCH (c:Character {id: $c}) RETURN c.roles", {"c": sch_m})[0] or [])
    check("AS3 non-learned posts (`Jester`, `Lady-in-waiting`, `Squire`, `council:marshal`) are refused",
          not any(r_.get("ok") for r_ in (bad_tis_j, bad_tis_l, bad_tis_s, bad_ap_j, bad_ap_c))
          and "Scholar" in roles_m_now and hr.fort_of(conn, sch_m) != p_fort,
          str((bad_tis_j, bad_tis_l, bad_ap_j, bad_ap_c, roles_m_now)))

    # AS4 Entering service in a vacant learned post strips `Scholar` / `Master Scholar`
    existing_adv, _ = hr._staff_holder(conn, p_fort, "advisor")
    if existing_adv:
        hr._strip_staff_titles(conn, existing_adv)
    existing_phy, _ = hr._staff_holder(conn, p_fort, "physician")
    if existing_phy:
        hr._strip_staff_titles(conn, existing_phy)

    ap_vac = hr.appoint_post(conn, pid, sch_m, "staff:advisor", day0)
    row_m = one("MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.serves_cid, '')", {"c": sch_m})
    roles_m_after = list((row_m or [[]])[0] or [])
    check("AS4 appointing Scholar to vacant `staff:advisor` seats him at keep and strips `Scholar`",
          ap_vac.get("ok") and not ap_vac.get("deferred_to_council")
          and "Advisor" in roles_m_after and "Household" in roles_m_after
          and "Scholar" not in roles_m_after and (row_m[1] == "")
          and hr.fort_of(conn, sch_m) == p_fort,
          f"ap={ap_vac} roles={roles_m_after}")

    ap_ms = hr.appoint_post(conn, pid, sch_master, "staff:physician", day0)
    roles_ms_after = list((one("MATCH (c:Character {id: $c}) RETURN c.roles", {"c": sch_master}) or [[]])[0] or [])
    check("AS4b appointing `Master Scholar` to `staff:physician` strips `Master Scholar` too",
          ap_ms.get("ok") and "Physician" in roles_ms_after and "Master Scholar" not in roles_ms_after,
          str(roles_ms_after))

    # AS5 Occupied learned post -> stages council handoff (`Scholar` kept until settled, then stripped)
    ap_occ = hr.appoint_post(conn, pid, sch_f, "staff:advisor", day0)
    roles_f_mid = list((one("MATCH (c:Character {id: $c}) RETURN c.roles", {"c": sch_f}) or [[]])[0] or [])
    check("AS5 offering filled `staff:advisor` stages handoff and keeps `Scholar` until settled",
          ap_occ.get("ok") and ap_occ.get("deferred_to_council") is True
          and ap_occ.get("handoff_id") and "Scholar" in roles_f_mid,
          f"ap={ap_occ} roles_mid={roles_f_mid}")
    settled = hr.settle_handoff(conn, ap_occ["handoff_id"], day0)
    roles_f_after = list((one("MATCH (c:Character {id: $c}) RETURN c.roles", {"c": sch_f}) or [[]])[0] or [])
    check("AS5 settling the handoff seats the incoming Scholar and strips `Scholar` from her roles",
          settled.get("ok") and "Advisor" in roles_f_after and "Scholar" not in roles_f_after
          and hr.fort_of(conn, sch_f) == p_fort,
          f"settled={settled} roles_after={roles_f_after}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
