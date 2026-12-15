"""Buying clothes probe — made to measure (db/commission_probe.py; Living Towns, buying clothes).

CM1  The picker's menu at a clothier and at a smith: kinds, days, the forbidden rungs with plain
     reasons (the buyer's ceiling; the maker's trade), the smith's grade priced above the
     off-the-peg good; no menu where nothing is made to measure.
CM2  A quote moves nothing. An order moves exactly the deposit (half; the odd penny falls to the
     second half) from the purse into the till, writes ONE EventNode with EVERY string column
     (Kuzu law 10) and the right shape, and prices the garment x1.5 at the day's haggle, applied once.
CM3  Refusals move nothing and write nothing: cloth above his station, above the maker's trade,
     an unknown garment, a purse too short for the deposit, a shop that makes nothing to measure,
     a counter with no master, a fifth open order, a shut counter, a frozen town.
CM4  The calendar: the order shows on its due day, and on today once the day has passed (the lord
     rode away; his order waits), and not once collected.
CM5  Collecting: refused before the day; refused with no coin (the order stays); on the day, pays
     exactly the balance (price - deposit) into the till, mints one carried `gar_buy_` garment the
     lord can wear, once (a second collect is refused).
CM6  Ordering twice: two orders, each collected by its own id, neither disturbing the other; another
     counter's id, another soul's id and a made-up id are refused.
CM7  The maker dies: the work passes to the shop's living master; with none the deposit returns out
     of the till (min(paid, till): coin conserved, the rest lost with a plain line) and the order lapses.
CM8  The smith's better grade: priced above the off-the-peg good, made in its days, minted a garment
     of that catalogue key.
CM9  Hygiene: a collected or lapsed commission is settled to memory_hygiene's prune.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe commission_probe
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
    work = tempfile.mkdtemp(prefix="commission_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "commission_probe"))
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
    # The prices below are the COMMON price (inn-arrival W9a: a shop charges a lord its keeper sees
    # the gentry price - plain_clothes_price_probe owns that). Pin recognition to "unseen" here.
    from db import recognition as _recognition
    _recognition.sees_lord = lambda *a, **k: False
    from db import calendar_view as cv
    from db import clothes_shop as cs
    from db import commissions as cm
    from db import death_engine, religion
    from db import dressing
    from db import econ
    from db import econ_catalog as ec
    from db import memory_hygiene as mh
    from db import outfit_catalogue as OC
    from db import outfit_store
    from db import outfit_values as OV
    from db import purse
    from db import trade_catalog as tc
    from db import trade_engine as te
    from db.placeholder_generator import insert_placeholder_char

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

    def set_clock(d, minute=600):
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                     {"d": d, "t": int(minute)})

    set_clock(d0)
    day0 = d0.toordinal()
    pid = one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0]
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 50000", {"p": pid})
    sett = rows("MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode) "
                "WHERE s.type IN ['Settlement', 'Village'] RETURN c.id, s.id ORDER BY c.id, s.id")
    check("CM0 the world has a county settlement", len(sett) >= 1)
    host = sett[0][1]

    def make_shop(sid, subcat, role, master, with_master=True):
        pf.create_full(conn, "LocationNode", {
            "id": sid, "name": f"Probe {subcat}", "type": "Structure",
            "blob": json.dumps({"charter_subcategory": subcat, "parent_settlement_id": host})})
        conn.execute("MATCH (s:LocationNode {id: $s}), (n:LocationNode {id: $n}) "
                     "CREATE (s)-[:CONTAINS]->(n)", {"s": host, "n": sid})
        if with_master:
            make_master(master, f"Master {subcat}", role, sid)

    def make_master(cid, name, role, sid):
        insert_placeholder_char(conn, cid, name, datetime.date(1030, 5, 1), "Male",
                                is_noble=False, roles=["Resident", role], dynasty="")
        conn.execute("MATCH (c:Character {id: $c}), (n:LocationNode {id: $n}) "
                     "CREATE (c)-[:LOCATED_IN]->(n)", {"c": cid, "n": sid})

    tailor, draper, smith, weaver = ("loc_probe_cm_tailor", "loc_probe_cm_draper",
                                     "loc_probe_cm_smith", "loc_probe_cm_weaver")
    make_shop(tailor, "Tailor", "Tailor", "probe_cm_m_tailor")
    make_shop(draper, "Draper", "Draper", "probe_cm_m_draper")
    make_shop(smith, "Blacksmith", "Blacksmith", "probe_cm_m_smith")
    make_shop(weaver, "Weaver", "Weaver", "probe_cm_m_weaver")
    empty = "loc_probe_cm_empty"
    make_shop(empty, "Tailor", "Tailor", "probe_cm_m_none", with_master=False)
    insert_placeholder_char(conn, "probe_cm_buyer", "Hob Carter", datetime.date(1040, 2, 2), "Male",
                            is_noble=False, roles=["Resident", "Carpenter"], dynasty="")
    conn.execute("MATCH (c:Character {id: 'probe_cm_buyer'}) SET c.gold = 5000")

    def gold(cid):
        return int(one("MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})[0])

    def till(sid):
        return purse.balance(conn, ("till", sid))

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
        ctxt["shop"]["till"] = max(int(ctxt["shop"].get("till", 0)), 6000)
        ctxt["blob"]["shop"] = ctxt["shop"]
        te._save_blob(conn, sid, ctxt["blob"])

    for sid in (tailor, draper, smith, weaver, empty):
        prime(sid)

    # a week that turns restocks (and drifts) a till on the first read: settle every shop at each
    # new clock, so a coin check below reads a till the read itself will not move
    _raw_set_clock = set_clock

    def set_clock(d, minute=600):               # noqa: F811
        _raw_set_clock(d, minute)
        for sid_ in (tailor, draper, smith, weaver, empty):
            te.shop_of(conn, sid_)

    def set_haggle(sid, buy):
        c = te.shop_of(conn, sid)
        c["shop"]["haggle"] = {"day": c["day_ord"], "buy": buy, "sell": 1.0} if buy != 1.0 else {}
        c["blob"]["shop"] = c["shop"]
        te._save_blob(conn, sid, c["blob"])

    def orders_of(cid):
        return rows("MATCH (e:EventNode) WHERE e.type = 'commission' AND e.subject_id = $p "
                    "RETURN e.id, e.state, e.target_id, e.detail ORDER BY e.id", {"p": cid})

    def snap():
        return (gold(pid), gold("probe_cm_buyer"), till(tailor), till(draper), till(smith),
                len(orders_of(pid)), len(orders_of("probe_cm_buyer")))

    SPEC = {"g": "cotehardie", "fabric": "fine wool", "pattern": "plain", "trim": "dagged edges"}

    # ---- CM1 the menu ------------------------------------------------------------------------
    v = te.counter_view(conn, pid, tailor)
    mn = v.get("commission") or {}
    kinds = {k["g"]: k for k in mn.get("kinds") or []}
    check("CM1 a clothier's counter carries the picker's menu (maker, kinds, days, forbidden)",
          v.get("ok") and mn.get("maker", {}).get("id") == "probe_cm_m_tailor" and len(kinds) >= 30
          and mn.get("mult") == 1.5 and "forbidden" in mn and v.get("orders") == [], str(v)[:200])
    ck = kinds.get("cotehardie") or {}
    check("CM1 a kind lists its own fabrics, patterns, trims, dyes per fabric, cut and days",
          ck.get("fabrics") and ck.get("patterns") and ck.get("trims") and ck.get("dyes")
          and ck.get("params", {}).get("len") and ck.get("days", 0) >= 2, str(ck)[:300])
    check("CM1 days by the work: hose 2, a gown 4 to 6, a cloak 3",
          kinds["joined_hose"]["days"] == 2 and 4 <= kinds["cotehardie"]["days"] <= 6
          and kinds["travel_cloak"]["days"] == 3, str({k: kinds[k]["days"] for k in ("joined_hose", "cotehardie", "travel_cloak")}))
    lord_caps = cs.buyer_caps(conn, pid)
    vd = te.counter_view(conn, pid, draper)
    forb = (vd["commission"] or {}).get("forbidden") or {}
    check("CM1 the forbidden rungs carry plain reasons: a noble is forbidden cloth-of-gold by the law",
          "sumptuary law" in (forb.get("fabric", {}).get("cloth-of-gold") or "")
          and all("cloth-of-gold" not in k["fabrics"] for k in vd["commission"]["kinds"]),
          str(forb.get("fabric")))
    tmaker = cm.maker_caps(te.shop_of(conn, tailor))["fabric"]
    check("CM1 a tailor's trade bounds the cloth: what he does not work is forbidden with the maker's reason",
          tmaker >= 4 or all("nobody here" in (mn["forbidden"]["fabric"].get(f) or "")
                             for f, v_ in OC.FABRICS.items() if v_["tier"] > tmaker and v_["tier"] <= lord_caps["fabric"]),
          str(mn["forbidden"]["fabric"]))
    check("CM1 a draper's menu also forbids a noble only what the law forbids (tier 4)",
          set(vd["commission"]["forbidden"]["fabric"]) == {k for k in OC.FABRICS if OC.FABRICS[k]["tier"] > lord_caps["fabric"]},
          str(vd["commission"]["forbidden"]["fabric"]))
    vb = te.counter_view(conn, "probe_cm_buyer", draper)
    check("CM1 a commoner at the draper is forbidden every rung above his ceiling, with the law's reason",
          all("sumptuary law" in r for r in vb["commission"]["forbidden"]["fabric"].values())
          and "silk" in vb["commission"]["forbidden"]["fabric"]
          and "silk" not in {f for k in vb["commission"]["kinds"] for f in k["fabrics"]})
    check("CM1 the maker's trade bounds a town tailor at tier 2, a city tailor / draper at 4 (the helper)",
          cm.maker_caps({"subcat": "Tailor", "settlement_type": "Town"})["fabric"] == 2
          and cm.maker_caps({"subcat": "Tailor", "settlement_type": "City"})["fabric"] == 4
          and cm.maker_caps({"subcat": "Draper", "settlement_type": "City"})["fabric"] == 4)
    vw = te.counter_view(conn, pid, weaver)
    check("CM1 a counter that makes nothing to measure has no menu and no orders",
          vw["commission"] is None and vw["orders"] == [])
    vs = te.counter_view(conn, pid, smith)
    sk = {k["g"]: k for k in vs["commission"]["kinds"]}
    check("CM1 the smith's menu is the better grade: longsword, hauberk, coat of plates, breastplate",
          set(sk) == {"longsword", "hauberk", "coat_of_plates", "breastplate"} and vs["commission"]["arms"])
    check("CM1 each is priced above the off-the-peg good it improves (sword / mail shirt)",
          sk["longsword"]["price"] > tc.good_price("sword") and sk["hauberk"]["price"] > tc.good_price("mail_shirt"),
          str({k: v_["price"] for k, v_ in sk.items()}))

    # ---- CM2 quote and order -------------------------------------------------------------------
    s0 = snap()
    q = cm.commission(conn, pid, tailor, SPEC, quote=True)
    check("CM2 a quote prices the order and moves nothing, writes nothing",
          q.get("ok") and q.get("quote") and q.get("price") and snap() == s0 and "order_id" not in q, str(q))
    set_haggle(tailor, 0.85)
    g0, t0 = gold(pid), till(tailor)
    inst_probe, _w = cm.build_cloth(SPEC, lord_caps, cm.maker_caps(te.shop_of(conn, tailor)), "probe-seed")
    r = cm.commission(conn, pid, tailor, SPEC)
    want_total = max(2, int(round(OV.price(inst_probe) * 1.5 * 0.85)))
    check("CM2 the order is priced x1.5 at the day's haggle, applied once; the deposit is half",
          r.get("ok") and r["price"] == want_total and r["paid"] == want_total // 2
          and r["balance"] == want_total - want_total // 2 and r["order_id"], f"{r} want {want_total}")
    check("CM2 exactly the deposit left the purse and entered the till",
          gold(pid) == g0 - r["paid"] and till(tailor) == t0 + r["paid"], f"{g0}->{gold(pid)} {t0}->{till(tailor)}")
    ev = orders_of(pid)
    det = json.loads(ev[0][3]) if ev else {}
    check("CM2 ONE EventNode, type commission: subject the lord, target the maker, state ordered",
          len(ev) == 1 and ev[0][1] == "ordered" and ev[0][2] == "probe_cm_m_tailor"
          and det.get("shop_sid") == tailor and det.get("price") == r["price"] and det.get("paid") == r["paid"]
          and det.get("due_day") == r["due_day"] and det.get("inst", {}).get("g") == "cotehardie")
    row = one("MATCH (e:EventNode {id: $i}) RETURN e.id, e.description, e.type, e.fort_id, e.room_id, "
              "e.room_name, e.subject_id, e.target_id, e.thread_id, e.template_key, e.state, e.detail, "
              "e.abs_minute, e.created_date, e.is_public, e.rumor_t0", {"i": r["order_id"]})
    check("CM2 every column of the EventNode is written (no NULL string: Kuzu law 10)",
          row is not None and all(x is not None for x in row), str(row))
    check("CM2 due in the days the work takes", r["due_day"] == day0 + cm.days_for("cotehardie"))
    # The maker's talk knows the order (trade_engine.master_facts, orchestrator 11-11).
    _rm = conn.execute("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
                       "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1", {"s": tailor})
    _room = (_rm.get_next()[0] if _rm.has_next() else None) or tailor   # a bare fixture shop: the Structure itself
    _mf = te.master_facts(conn, "probe_cm_m_tailor", _room) if _room else []
    check("CM2b the maker's talk carries the lord's order at his bench",
          any(l.startswith("THE LORD'S ORDER AT YOUR BENCH:") and "still owed" in l for l in _mf),
          f"room={_room} {_mf}")
    set_haggle(tailor, 1.0)
    first_order, first_due = r["order_id"], r["due_day"]

    # ---- CM3 refusals ---------------------------------------------------------------------------
    s0 = snap()

    def refused(res, word):
        return (not res.get("ok")) and word in (res.get("reason") or "") and snap() == s0

    check("CM3 cloth above the lord's station: refused with the law's reason, nothing moves",
          refused(cm.commission(conn, pid, draper, {"g": "houppelande", "fabric": "cloth-of-gold"}),
                  "sumptuary law"))
    tv = te.shop_of(conn, tailor)
    if cm.maker_caps(tv)["fabric"] < 3:
        check("CM3 cloth above the maker's trade: refused (a town tailor keeps no silk)",
              refused(cm.commission(conn, pid, tailor, {"g": "cotehardie", "fabric": "silk"}), "nobody here"))
    else:
        check("CM3 (a city's tailor works silk: the maker's bound is checked by the helper above)", True)
    check("CM3 a garment the maker does not make (a vestment): refused",
          refused(cm.commission(conn, pid, tailor, {"g": "chasuble"}), "nobody here makes"))
    check("CM3 a made-up garment key: refused", refused(cm.commission(conn, pid, tailor, {"g": "no_such"}), "nobody"))
    check("CM3 a cloth the garment does not come in: refused",
          refused(cm.commission(conn, pid, tailor, {"g": "shirt", "fabric": "silk"}), "does not suit"))
    check("CM3 a shop that makes nothing to measure: refused",
          refused(cm.commission(conn, pid, weaver, SPEC), "nobody here makes to measure"))
    check("CM3 a counter with no master: refused", refused(cm.commission(conn, pid, empty, SPEC), "no master"))
    conn.execute("MATCH (c:Character {id: 'probe_cm_buyer'}) SET c.gold = 1")
    s0 = snap()
    check("CM3 a purse too short for the deposit: refused, nothing moves",
          refused(cm.commission(conn, "probe_cm_buyer", tailor, {"g": "shirt", "fabric": "linen"}), "deposit"))
    conn.execute("MATCH (c:Character {id: 'probe_cm_buyer'}) SET c.gold = 5000")
    s0 = snap()
    real_shut = te._holy_shut
    te._holy_shut = lambda conn_, ctxt_: "The shutters are up: the house keeps its holy day."
    try:
        res_shut = cm.commission(conn, pid, tailor, SPEC)
        col_shut = cm.collect(conn, pid, tailor, first_order)
        view_shut = te.counter_view(conn, pid, tailor)
    finally:
        te._holy_shut = real_shut
    check("CM3 a shut counter (keeper at mass): order and collect refused, the open order untouched",
          refused(res_shut, "shutters") and not col_shut.get("ok") and "shutters" in col_shut["reason"]
          and not view_shut.get("ok") and orders_of(pid)[0][1] == "ordered")
    real_frozen = tc.trade_frozen
    tc.trade_frozen = lambda conn_, settlement_: "No trade: the town is shut up."
    try:
        res_frozen = cm.commission(conn, pid, tailor, SPEC)
    finally:
        tc.trade_frozen = real_frozen
    check("CM3 a frozen town: refused, nothing moves", refused(res_frozen, "shut up"))

    # ---- CM4 the calendar ------------------------------------------------------------------------
    def cal_titles(from_d, n=62):
        m = cv.month_view(conn, pid, from_d.isoformat(), n)
        return {day["iso"]: [e["title"] for e in day["entries"] if e["kind"] == "deadline"]
                for day in m["days"]}

    due_d = datetime.date.fromordinal(first_due)
    ct = cal_titles(d0)
    on_due = ct.get(due_d.isoformat(), [])
    check("CM4 the order shows in the calendar on its due day, as ready",
          any(t.endswith(" ready") and "Probe Tailor" in t for t in on_due), str(on_due))
    check("CM4 and not on the days before it", not any("Tailor" in t or "ready" in t
                                                      for iso, ts in ct.items() if iso < due_d.isoformat() for t in ts))
    # ---- CM5 collecting ---------------------------------------------------------------------------
    s0 = snap()
    early = cm.collect(conn, pid, tailor, first_order)
    check("CM5 before its day: refused, the order stays", not early.get("ok") and "not be ready" in early["reason"]
          and snap() == s0, str(early))
    set_clock(d0 + datetime.timedelta(days=cm.days_for("cotehardie") + 20))     # he rode away for a month
    today = d0 + datetime.timedelta(days=cm.days_for("cotehardie") + 20)
    late_titles = cal_titles(today, 5).get(today.isoformat(), [])
    check("CM4 the lord back from the road a month on: the order waits on TODAY, worded as waiting",
          any("waits" in t for t in late_titles), str(late_titles))
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 0", {"p": pid})
    s_broke = (till(tailor), len(orders_of(pid)))
    broke = cm.collect(conn, pid, tailor, first_order)
    check("CM5 with no coin: refused, the order waits and nothing moves",
          not broke.get("ok") and "purse" in broke["reason"] and (till(tailor), len(orders_of(pid))) == s_broke
          and orders_of(pid)[0][1] in ("ordered", "ready"), str(broke))
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 50000", {"p": pid})
    owed = det["price"] - det["paid"]
    g0, t0 = gold(pid), till(tailor)
    got = cm.collect(conn, pid, tailor, first_order)
    check("CM5 collecting pays exactly the balance into the till (deposit + balance = the price)",
          got.get("ok") and got["paid"] == owed and gold(pid) == g0 - owed and till(tailor) == t0 + owed
          and det["paid"] + got["paid"] == det["price"], str(got))
    iid = got.get("item_id") or ""
    irow = one("MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.name, i.blob",
               {"p": pid, "i": iid})
    ib = json.loads(irow[1]) if irow else {}
    check("CM5 one carried `gar_buy_` garment of what was ordered (the cloth and trim he chose)",
          irow is not None and iid.startswith("gar_buy_") and outfit_store.is_garment(ib)
          and ib.get("kept") == outfit_store.CARRIED and ib["values"].get("g") == "cotehardie"
          and ib["values"].get("fabric") == "fine wool" and ib["values"].get("trim") == "dagged edges",
          str(irow)[:240])
    d_ = dressing.enact(conn, pid, "dress", {"body": iid}, name="Probe Lord")
    rec = outfit_store.load_outfit(conn, pid)
    check("CM5 the lord can put it on (outfit_store.wear)",
          d_.get("ok") and ((rec.get("worn") or {}).get("body") or {}).get("item_id") == iid, str(d_)[:200])
    again = cm.collect(conn, pid, tailor, first_order)
    check("CM5 a second collect is refused, and the order is collected",
          not again.get("ok") and "already" in again["reason"] and orders_of(pid)[0][1] == "collected")
    check("CM4 and a collected order is gone from the calendar",
          not any("Tailor" in t or "ready" in t or "waits" in t for t in cal_titles(today, 5).get(today.isoformat(), [])))

    # ---- CM6 ordering twice ------------------------------------------------------------------------
    set_clock(d0)
    a = cm.commission(conn, pid, tailor, {"g": "shirt", "fabric": "linen"})
    b = cm.commission(conn, pid, tailor, {"g": "joined_hose", "fabric": "wool"})
    check("CM6 two orders at one counter are two orders", a.get("ok") and b.get("ok") and a["order_id"] != b["order_id"])
    vo = te.counter_view(conn, pid, tailor)
    check("CM6 the counter lists both, soonest first, with what is owed",
          [o["id"] for o in vo["orders"]] == sorted([a["order_id"], b["order_id"]],
                                                    key=lambda i: ((a if i == a["order_id"] else b)["due_day"], i))
          and all(o["owed"] == (a if o["id"] == a["order_id"] else b)["balance"] for o in vo["orders"]), str(vo["orders"]))
    set_clock(d0 + datetime.timedelta(days=10))
    wrong_shop = cm.collect(conn, pid, draper, a["order_id"])
    other_soul = cm.collect(conn, "probe_cm_buyer", tailor, a["order_id"])
    made_up = cm.collect(conn, pid, tailor, "comm_nope")
    check("CM6 another counter's, another soul's and a made-up id are refused",
          not wrong_shop.get("ok") and not other_soul.get("ok") and not made_up.get("ok"),
          f"{wrong_shop} {other_soul} {made_up}")
    ca = cm.collect(conn, pid, tailor, a["order_id"])
    left = [o for o in te.counter_view(conn, pid, tailor)["orders"]]
    check("CM6 collecting one leaves the other waiting", ca.get("ok") and [o["id"] for o in left] == [b["order_id"]])
    cb = cm.collect(conn, pid, tailor, b["order_id"])
    check("CM6 and the other collects on its own", cb.get("ok"))
    # the bench holds four
    set_clock(d0)
    placed = [cm.commission(conn, pid, tailor, {"g": "shirt", "fabric": "linen"}) for _ in range(cm.MAX_OPEN_PER_SHOP)]
    s0 = snap()
    check("CM3 a fifth open order at one bench: refused, nothing moves",
          all(p.get("ok") for p in placed) and refused(cm.commission(conn, pid, tailor, SPEC), "bench is full"))
    for p in placed:
        conn.execute("MATCH (e:EventNode {id: $i}) SET e.state = 'collected'", {"i": p["order_id"]})

    # ---- CM7 the maker dies ------------------------------------------------------------------------------
    rd = cm.commission(conn, pid, draper, {"g": "cotehardie", "fabric": "silk"})
    check("CM7 (an order at the draper's)", rd.get("ok"), str(rd))
    conn.execute("MATCH (c:Character {id: 'probe_cm_m_draper'}) SET c.is_dead = true")
    make_master("probe_cm_m_draper2", "Master Draper the Second", "Draper", draper)
    set_clock(d0 + datetime.timedelta(days=30))
    vd2 = te.counter_view(conn, pid, draper)
    ord2 = [e for e in orders_of(pid) if e[0] == rd["order_id"]][0]
    check("CM7 the maker dead, the work passes to the house's living master (target rebound, order kept)",
          ord2[2] == "probe_cm_m_draper2" and ord2[1] in ("ordered", "ready") and vd2["orders"]
          and vd2["orders"][0]["ready"])
    got2 = cm.collect(conn, pid, draper, rd["order_id"])
    check("CM7 and it is collected from the new master's counter", got2.get("ok"), str(got2))
    # a second order, the master dies too: the house is empty, order stalls until cancelled (deposit refunded)
    set_clock(d0)
    re_ = cm.commission(conn, pid, draper, {"g": "cotehardie", "fabric": "silk"})
    paid = re_["paid"]
    conn.execute("MATCH (c:Character {id: 'probe_cm_m_draper2'}) SET c.is_dead = true")
    g0, t0 = gold(pid), till(draper)
    ve = te.counter_view(conn, pid, draper)
    o_st = [e for e in orders_of(pid) if e[0] == re_["order_id"]][0]
    v_ord = next((o for o in ve["orders"] if o["id"] == re_["order_id"]), None)
    check("CM7 no master left: order visibly stalls (work frozen, coin untouched until cancelled)",
          o_st[1] == "ordered" and v_ord is not None and v_ord.get("stalled") is True
          and v_ord.get("stall_reason") == "no_worker" and not v_ord.get("ready")
          and gold(pid) == g0 and till(draper) == t0,
          f"{o_st[1]} v_ord={v_ord}")
    can_e = cm.cancel_stalled(conn, re_["order_id"], pid)
    ve_after = te.counter_view(conn, pid, draper)
    o_ = [e for e in orders_of(pid) if e[0] == re_["order_id"]][0]
    check("CM7 cancel_stalled lapses the order and returns the deposit out of the till (coin conserved)",
          can_e.get("ok") and can_e.get("refunded") == paid and o_[1] == "lapsed"
          and gold(pid) == g0 + paid and till(draper) == t0 - paid
          and (gold(pid) + till(draper)) == (g0 + t0),
          f"{can_e} {o_[1]} {g0}->{gold(pid)} {t0}->{till(draper)}")
    check("CM7 a plain narration says so, and the order is no longer open",
          "deposit" in (can_e.get("narration") or "") and ve_after["orders"] == [],
          str(can_e))
    # a short till: the rest is lost, and no coin is made
    make_master("probe_cm_m_draper3", "Master Draper the Third", "Draper", draper)
    r3 = cm.commission(conn, pid, draper, {"g": "cotehardie", "fabric": "silk"})
    c3 = te.shop_of(conn, draper)
    c3["shop"]["till"] = 1
    c3["blob"]["shop"] = c3["shop"]
    te._save_blob(conn, draper, c3["blob"])
    conn.execute("MATCH (c:Character {id: 'probe_cm_m_draper3'}) SET c.is_dead = true")
    g0, t0 = gold(pid), till(draper)
    te.counter_view(conn, pid, draper)
    can_3 = cm.cancel_stalled(conn, r3["order_id"], pid)
    check("CM7 a till that cannot meet it returns what it holds: nothing minted, nothing burnt",
          can_3.get("ok") and can_3.get("refunded") == t0 and gold(pid) == g0 + t0 and till(draper) == 0
          and [e for e in orders_of(pid) if e[0] == r3["order_id"]][0][1] == "lapsed",
          f"{can_3} {g0}->{gold(pid)} till {t0}->{till(draper)}")

    # ---- CM8 the smith ----------------------------------------------------------------------------------------
    set_clock(d0)
    qs = cm.commission(conn, pid, smith, {"g": "longsword"}, quote=True)
    check("CM8 the smith's longsword is priced above the off-the-peg sword, in 7 days",
          qs.get("ok") and qs["price"] > te._retail_list_price(te.shop_of(conn, smith), "sword")
          and qs["due_day"] == day0 + 7, str(qs))
    rs = cm.commission(conn, pid, smith, {"g": "hauberk"})
    check("CM8 a hauberk takes 14 days", rs.get("ok") and rs["due_day"] == day0 + 14, str(rs))
    bad = cm.commission(conn, pid, smith, {"g": "cotehardie"})
    check("CM8 the smith does not make clothes", not bad.get("ok") and "does not make" in bad["reason"])
    set_clock(d0 + datetime.timedelta(days=14))
    gs = cm.collect(conn, pid, smith, rs["order_id"])
    gb = json.loads(one("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": gs.get("item_id") or "x"})[0]) \
        if gs.get("item_id") else {}
    check("CM8 collected: a carried hauberk garment", gs.get("ok") and (gb.get("values") or {}).get("g") == "hauberk"
          and outfit_store.is_garment(gb), str(gs))

    # B6 (FIXES-1): a commissioned piece of arms is worth its ARMS price on the ItemNode, not the cloth formula's
    vrow = one("MATCH (i:ItemNode {id: $i}) RETURN i.value", {"i": gs.get("item_id") or "x"})
    check("CM8 the hauberk's ItemNode.value is its arms price (what a buyer-back reads)",
          vrow is not None and int(vrow[0]) == cm.arms_price("hauberk"),
          f"{vrow} vs {cm.arms_price('hauberk')}")

    # ---- CM11 a finished piece is never lapsed; a deposit is not swept with the till (review B3) -------------------
    tailor2, smith2 = "loc_probe_cm_tailor2", "loc_probe_cm_smith2"
    make_shop(tailor2, "Tailor", "Tailor", "probe_cm_m_tailor2")
    make_shop(smith2, "Blacksmith", "Blacksmith", "probe_cm_m_smith2")
    prime(tailor2)
    prime(smith2)
    set_clock(d0)
    ra = cm.commission(conn, pid, tailor2, SPEC)
    rb = cm.commission(conn, pid, tailor2, SPEC)
    check("CM11 (two orders at the second tailor)", ra.get("ok") and rb.get("ok"), f"{ra} {rb}")
    set_clock(d0 + datetime.timedelta(days=30))
    te.counter_view(conn, pid, tailor2)                      # settles: both are ready
    # one is settled ready while its maker lives; the other falls due unread, then the maker dies
    conn.execute("MATCH (e:EventNode {id: $i}) SET e.state = 'ordered'", {"i": rb["order_id"]})
    conn.execute("MATCH (c:Character {id: 'probe_cm_m_tailor2'}) SET c.is_dead = true")
    va = te.counter_view(conn, pid, tailor2)
    states = {e[0]: e[1] for e in orders_of(pid)}
    check("CM11 the maker dies after the work is done, and no master is left: the pieces stay READY, not lapsed",
          states[ra["order_id"]] == "ready" and states[rb["order_id"]] == "ready"
          and len(va["orders"]) == 2 and not va["order_notes"], f"{states} {va['order_notes']}")
    ca = cm.collect(conn, pid, tailor2, ra["order_id"])
    check("CM11 and the lord collects it from the empty bench", ca.get("ok"), str(ca))

    set_clock(d0)
    rc = cm.commission(conn, pid, smith2, {"g": "hauberk"})
    dep = int(rc.get("paid") or 0)
    c2 = te.shop_of(conn, smith2)
    seed2 = tc.till_seed(c2["subcat"], c2["settlement_type"], c2["wealth_mult"])
    check("CM11 (a deposit larger than the shop's own float)", rc.get("ok") and dep > seed2 + 10, f"{dep} vs seed {seed2}")
    c2["shop"]["till"] = dep + 10                              # the float is spent; the deposit is what the till holds
    c2["blob"]["shop"] = c2["shop"]
    te._save_blob(conn, smith2, c2["blob"])
    set_clock(d0 + datetime.timedelta(days=8))                 # the week turns on the next read
    te.shop_of(conn, smith2)
    check("CM11 the week turns: the lord's deposit stays in the till (it is not swept to the Count)",
          till(smith2) >= dep, f"till {till(smith2)} deposit {dep}")

    # ---- CM10 the endpoints ------------------------------------------------------------------------------------
    import trade_api
    trade_api.configure(conn)
    set_clock(d0)

    # SHOPPING HAPPENS INSIDE THE SHOP (user 11-11): the HTTP layer refuses every counter act to a
    # lord standing elsewhere, and serves him once he stands inside (no live map offline: the
    # LOCATED_IN edge is where he stands).
    def stand_lord_in(node):
        conn.execute("MATCH (c:Character {id: $p})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"p": pid})
        conn.execute("MATCH (c:Character {id: $p}), (n:LocationNode {id: $n}) CREATE (c)-[:LOCATED_IN]->(n)",
                     {"p": pid, "n": node})
        live = trade_api._live_locations()          # a wired tick engine's live map wins over the edge
        if isinstance(live, dict):
            live[pid] = node

    away = rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"p": pid})
    if not away or away[0][0] == tailor:
        stand_lord_in(smith2)
    out_v = trade_api.get_shop(tailor)
    out_q = trade_api.post_commission(trade_api.CommissionBody(sid=tailor, spec={"g": "shirt", "fabric": "linen"},
                                                               quote=True))
    out_b = trade_api.post_buy(trade_api.BuyBody(structure_id=tailor, good_key="tunic"))
    out_c = trade_api.post_collect(trade_api.CollectBody(sid=tailor, order_id="nope"))
    out_r = trade_api.post_round(trade_api.RoundBody(structure_id=tailor))
    out_s = trade_api.post_sell(trade_api.SellBody(structure_id=tailor, item_id="nope"))
    check("CM10b from outside the shop every counter endpoint refuses: 'You must be in the shop.'",
          all(not r.get("ok") and r.get("reason") == "You must be in the shop."
              for r in (out_v, out_q, out_b, out_c, out_r, out_s)),
          str([out_v, out_q, out_b, out_c, out_r, out_s])[:400])
    stand_lord_in(tailor)
    ep_q = trade_api.post_commission(trade_api.CommissionBody(sid=tailor, spec={"g": "shirt", "fabric": "linen"},
                                                              quote=True))
    ep_o = trade_api.post_commission(trade_api.CommissionBody(structure_id=tailor,
                                                              spec={"g": "shirt", "fabric": "linen"}))
    check("CM10 POST /api/trade/commission: a quote and an order (`sid` or `structure_id`)",
          ep_q.get("ok") and ep_q.get("quote") and ep_o.get("ok") and ep_o.get("order_id")
          and {"price", "paid", "balance", "due_day", "due_date", "phrase"} <= set(ep_o), str(ep_o))
    set_clock(d0 + datetime.timedelta(days=5))
    ep_c = trade_api.post_collect(trade_api.CollectBody(sid=tailor, order_id=ep_o["order_id"]))
    check("CM10 POST /api/trade/collect: {ok, item_id, paid}",
          ep_c.get("ok") and ep_c.get("item_id", "").startswith("gar_buy_") and ep_c.get("paid") == ep_o["balance"],
          str(ep_c))
    ep_v = trade_api.get_shop(tailor)
    check("CM10 GET /api/trade/shop/{sid} carries clothes, commission and orders",
          ep_v.get("ok") and isinstance(ep_v.get("clothes"), list) and ep_v.get("commission") and "orders" in ep_v)

    # ---- CM9 hygiene ------------------------------------------------------------------------------------------
    check("CM9 a collected or lapsed commission is settled to the prune",
          "collected" in mh.EVENT_SETTLED and "lapsed" in mh.EVENT_SETTLED)
    check("CM9 the prune forgets a collected commission once it is old, and keeps an open one",
          _prune_check(conn, mh, pid, rows, one))


def _prune_check(conn, mh, pid, rows, one):
    set_old = datetime.date(1065, 1, 1)
    open_row = rows("MATCH (e:EventNode) WHERE e.type = 'commission' AND e.subject_id = $p "
                    "AND e.state IN ['ordered', 'ready'] RETURN e.id ORDER BY e.id", {"p": pid})
    coll = rows("MATCH (e:EventNode) WHERE e.type = 'commission' AND e.subject_id = $p "
                "AND e.state = 'collected' RETURN e.id ORDER BY e.id", {"p": pid})
    if not coll:
        return False
    conn.execute("MATCH (e:EventNode {id: $i}) SET e.created_date = $d", {"i": coll[0][0], "d": set_old})
    for r_ in open_row:
        conn.execute("MATCH (e:EventNode {id: $i}) SET e.created_date = $d", {"i": r_[0], "d": set_old})
    mh.prune_events(conn)
    gone = one("MATCH (e:EventNode {id: $i}) RETURN e.id", {"i": coll[0][0]}) is None
    kept = all(one("MATCH (e:EventNode {id: $i}) RETURN e.id", {"i": r_[0]}) is not None for r_ in open_row)
    return gone and kept


if __name__ == "__main__":
    sys.exit(main())
