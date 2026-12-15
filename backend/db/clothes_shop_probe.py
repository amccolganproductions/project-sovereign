"""Buying clothes probe — the ready-made half (db/clothes_shop_probe.py; Living Towns, buying clothes).

CS1  Catalogue sanity: every pool / showpiece key is in outfit_catalogue.CATALOGUE; the plain
     goods (tunic, cloak_wool, shoes) map to wearable garments; the three new counters are in
     SHOP_STOCK with goods in GOODS, in BUYS and in TRADE_WEALTH_CLASS; every keeper role exists.
CS2  The weekly roll is deterministic per (structure, week), changes with the week, and keeps
     each shop's own law (a Weaver's cloth is tier <= 1, a Tailor's <= 2, a Mercer's showpieces
     are cloth-of-gold).
CS3  An opened shop keeps blob["shop"] to its four keys, and the shelf lives on blob["clothes"].
CS4  counter_view lists the shelf under "clothes" (id, phrase, price, slot); a garment above the
     buyer's station is SHOWN with its reason; a noble is refused only the cloth above his
     ceiling (a cloth-of-gold piece), never a plain one.
CS5  A purchase moves exactly the price (buyer -price, till +price, no other coin moves), mints
     one carried `gar_buy_` garment the buyer can wear through the dressing deed (and
     outfit_store.wear writes it), and takes the piece off the shelf.
CS6  Refusals move nothing: above his station, purse too short, a sold-out id, a shut counter.
CS7  The plain tunic he could always buy still sells at the same price, now as a garment he can
     wear (a noble may buy it).
CS8  The day's haggle moves a garment's price like any other; a bought garment is not a ware
     (the counter will not buy it back); the shelf turns over with the week.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe clothes_shop_probe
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
    work = tempfile.mkdtemp(prefix="clothes_shop_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "clothes_shop_probe"))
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
    from db import clothes_shop as cs
    from db import dressing
    from db import econ
    from db import econ_catalog as ec
    from db import outfit_catalogue as OC
    from db import outfit_store
    from db import outfit_values as OV
    from db import purse
    from db import trade_catalog as tc
    from db import trade_engine as te
    from db import arms
    from db.placeholder_generator import OCCUPATIONS, insert_placeholder_char

    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    def one(q, p=None):
        r = rows(q, p)
        return r[0] if r else None

    # ---- CS1 catalogue sanity ------------------------------------------------------------
    pool_keys = []
    for sub, spec in tc.SHOP_GARMENT_SHELVES.items():
        pool_keys += list(spec["pool"]) + list(spec.get("showpiece_pool", ()))
    check("CS1 every shelf pool key is an outfit_catalogue key",
          all(k in OC.CATALOGUE for k in pool_keys),
          str([k for k in pool_keys if k not in OC.CATALOGUE]))
    check("CS1 every showpiece can be cloth-of-gold",
          all(tc.SHOWPIECE_FABRIC in OC.CATALOGUE[k]["fabrics"]
              for spec in tc.SHOP_GARMENT_SHELVES.values() for k in spec.get("showpiece_pool", ())))
    check("CS1 the plain goods are wearable garments in the catalogue",
          all(k in tc.GOODS and arms.GOOD_TO_GARMENT.get(k) == g and g in OC.CATALOGUE
              for k, g in (("tunic", "peasant_tunic"), ("cloak_wool", "travel_cloak"),
                           ("shoes", "turnshoes"))), str(arms.GOOD_TO_GARMENT))
    check("CS1 Tailor / Draper / Mercer: stock in GOODS, buys, wealth class, keeper role",
          all(s in tc.SHOP_STOCK and tc.SHOP_STOCK[s] and s in tc.BUYS and s in tc.TRADE_WEALTH_CLASS
              and s in OCCUPATIONS and all(g in tc.GOODS for g, _ in tc.SHOP_STOCK[s])
              for s in ("Tailor", "Draper", "Mercer")))

    # ---- CS2 the weekly roll ---------------------------------------------------------------
    week = 2900
    law = {"Weaver": 1, "Tanner": 1, "Tailor": 2}
    want_n = {"Weaver": 6, "Tanner": 4, "Tailor": 8, "Draper": 0, "Mercer": 2}
    same = True
    law_ok = True
    n_ok = True
    for sub in want_n:
        a = cs.roll_shelf("probe_sid_a", sub, week)
        b = cs.roll_shelf("probe_sid_a", sub, week)
        same = same and json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
        n_ok = n_ok and len(a) == want_n[sub]
        for it in a:
            inst = it["inst"]
            t = OV.instance_tiers(inst)
            if sub in law and max(t.values()) > law[sub]:
                law_ok = False
            if sub == "Mercer" and not (inst["fabric"] == tc.SHOWPIECE_FABRIC and t["fabric"] == 4):
                law_ok = False
            if not (inst["g"] in OC.CATALOGUE and OV.price(inst) > 0 and OV.garment_phrase(inst)):
                law_ok = False
    check("CS2 a shelf is the same for the same (structure, week)", same)
    check("CS2 every shop keeps its own count (6 / 4 / 8 / 0 / 2 showpieces)", n_ok)
    check("CS2 every shop keeps its own cloth law; the Mercer's showpieces are cloth-of-gold", law_ok)
    check("CS2 the next week is another shelf",
          json.dumps(cs.roll_shelf("probe_sid_a", "Weaver", week)) !=
          json.dumps(cs.roll_shelf("probe_sid_a", "Weaver", week + 1)))

    # ---- the fixtures: a settlement, shops with keepers, a lord, a commoner ------------------
    from db import death_engine, religion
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
    pid = one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0]
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 50000", {"p": pid})
    sett = rows("MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode) "
                "WHERE s.type IN ['Settlement', 'Village'] RETURN c.id, s.id ORDER BY c.id, s.id")
    check("CS0 the world has a county settlement", len(sett) >= 1)
    host = sett[0][1]

    def make_shop(sid, subcat, role, master):
        pf.create_full(conn, "LocationNode", {
            "id": sid, "name": f"Probe {subcat}", "type": "Structure",
            "blob": json.dumps({"charter_subcategory": subcat, "parent_settlement_id": host})})
        conn.execute("MATCH (s:LocationNode {id: $s}), (n:LocationNode {id: $n}) "
                     "CREATE (s)-[:CONTAINS]->(n)", {"s": host, "n": sid})
        insert_placeholder_char(conn, master, f"Master {subcat}", datetime.date(1030, 5, 1), "Male",
                                is_noble=False, roles=["Resident", role], dynasty="")
        conn.execute("MATCH (c:Character {id: $c}), (n:LocationNode {id: $n}) "
                     "CREATE (c)-[:LOCATED_IN]->(n)", {"c": master, "n": sid})

    # a Tailor whose week holds a tier-2 piece and a plain one (so the sumptuary check is not vacuous)
    wk = d0.toordinal() // 7
    tailor = None
    for i in range(80):
        sid = f"loc_probe_cs_tailor_{i}"
        its = cs.roll_shelf(sid, "Tailor", wk)
        tiers = [max(OV.instance_tiers(x["inst"]).values()) for x in its]
        if any(t == 2 for t in tiers) and sum(1 for t in tiers if t <= 1) >= 2:
            tailor = sid
            break
    check("CS0 found a Tailor id whose shelf shows both a tier-2 and a plainer piece", tailor is not None)
    mercer, weaver, tanner = "loc_probe_cs_mercer", "loc_probe_cs_weaver", "loc_probe_cs_tanner"
    draper = "loc_probe_cs_draper"
    make_shop(tailor, "Tailor", "Tailor", "probe_cs_m_tailor")
    make_shop(mercer, "Mercer", "Mercer", "probe_cs_m_mercer")
    make_shop(weaver, "Weaver", "Weaver", "probe_cs_m_weaver")
    make_shop(tanner, "Tanner", "Tanner", "probe_cs_m_tanner")
    make_shop(draper, "Draper", "Draper", "probe_cs_m_draper")
    insert_placeholder_char(conn, "probe_cs_buyer", "Hob Carter", datetime.date(1040, 2, 2), "Male",
                            is_noble=False, roles=["Resident", "Carpenter"], dynasty="")
    conn.execute("MATCH (c:Character {id: 'probe_cs_buyer'}) SET c.gold = 5000")
    insert_placeholder_char(conn, "probe_cs_poor", "Pennyless Pol", datetime.date(1040, 2, 2), "Male",
                            is_noble=False, roles=["Resident", "Carpenter"], dynasty="")
    conn.execute("MATCH (c:Character {id: 'probe_cs_poor'}) SET c.gold = 1")
    buyer, poor = "probe_cs_buyer", "probe_cs_poor"

    def gold(cid):
        return int(one("MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})[0])

    def till(sid):
        return purse.balance(conn, ("till", sid))

    def prime(sid, goods=()):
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
        for g in goods:
            ctxt["shop"].setdefault("stock", {})[g] = max(int(ctxt["shop"]["stock"].get(g, 0)), 4)
        ctxt["shop"]["till"] = max(int(ctxt["shop"].get("till", 0)), 5000)
        ctxt["blob"]["shop"] = ctxt["shop"]
        te._save_blob(conn, sid, ctxt["blob"])
        return te.shop_of(conn, sid)

    for sid in (tailor, mercer, weaver, tanner, draper):
        prime(sid, ("tunic", "cloak_wool", "shoes"))

    # ---- CS3 the blob ---------------------------------------------------------------------
    blob = te._load_blob(conn, tailor)
    check("CS3 blob['shop'] keeps exactly till / stock / week / haggle",
          set((blob.get("shop") or {}).keys()) == {"till", "stock", "week", "haggle"},
          str(sorted((blob.get("shop") or {}).keys())))
    check("CS3 the Tailor's shelf is on blob['clothes'] with this week's garments",
          isinstance(blob.get("clothes"), dict) and int(blob["clothes"]["week"]) == wk
          and len(blob["clothes"]["items"]) == 8)
    check("CS3 the Draper keeps an empty shelf (his cloth is made to measure)",
          te._load_blob(conn, draper).get("clothes", {}).get("items") == [])

    # ---- CS4 the counter's list -------------------------------------------------------------
    lord_caps = cs.buyer_caps(conn, pid)
    check("CS4 the lord's ceiling is a noble's (fabric 3)", lord_caps["fabric"] >= 3 and lord_caps["fabric"] < 4,
          str(lord_caps))
    v = te.counter_view(conn, pid, tailor)
    rows_t = v.get("clothes") or []
    check("CS4 counter_view lists the Tailor's garments (id, phrase, price, slot)",
          v.get("ok") and len(rows_t) == 8
          and all(r.get("id") and r.get("phrase") and r.get("price", 0) > 0 and r.get("slot")
                  for r in rows_t), str(v)[:300])
    check("CS4 a noble is refused nothing at the Tailor (his ceiling is above tier 2)",
          not any(r.get("refused") for r in rows_t))
    vc = te.counter_view(conn, buyer, tailor)
    rows_c = vc.get("clothes") or []
    refused_c = [r for r in rows_c if r.get("refused")]
    check("CS4 a commoner is SHOWN the tier-2 pieces with the plain reason, and the plainer ones are open",
          refused_c and len(refused_c) < len(rows_c)
          and all("sumptuary law" in r["refused"] for r in refused_c), str(rows_c)[:400])
    vm = te.counter_view(conn, pid, mercer)
    rows_m = vm.get("clothes") or []
    check("CS4 the Mercer's two showpieces are SHOWN and refused to a lord who is not royal",
          len(rows_m) == 2 and all(r.get("refused") and "sumptuary law" in r["refused"] for r in rows_m),
          str(rows_m)[:300])
    vw = te.counter_view(conn, buyer, weaver)
    check("CS4 a commoner is refused nothing at the Weaver (plain cloth)",
          len(vw.get("clothes") or []) == 6 and not any(r.get("refused") for r in vw["clothes"]))
    check("CS4 a counter with no shelf lists none (the Draper)",
          te.counter_view(conn, pid, draper).get("clothes") == [])

    # ---- CS5 a purchase -----------------------------------------------------------------------
    pick = next(r_ for r_ in rows_c if not r_.get("refused"))      # a plain piece (open to both)
    g0, t0, m0 = gold(pid), till(tailor), gold("probe_cs_m_tailor")
    r = te.buy(conn, pid, tailor, pick["id"])
    check("CS5 buy of a shelf garment succeeds at its listed price",
          r.get("ok") and r.get("paid_d") == pick["price"] and r.get("item_id"), str(r))
    check("CS5 exactly the price left the purse and entered the till; no other coin moved",
          gold(pid) == g0 - pick["price"] and till(tailor) == t0 + pick["price"]
          and gold("probe_cs_m_tailor") == m0, f"{g0}->{gold(pid)} {t0}->{till(tailor)}")
    iid = r.get("item_id") or ""
    irow = one("MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
               "RETURN i.name, i.value, i.blob", {"p": pid, "i": iid})
    ib = json.loads(irow[2]) if irow else {}
    check("CS5 one carried garment ItemNode, owned, `gar_buy_` id (never the redress prefix)",
          irow is not None and iid.startswith("gar_buy_") and not iid.startswith(f"gar_{pid}_")
          and outfit_store.is_garment(ib) and ib.get("kept") == outfit_store.CARRIED
          and not ib.get("good_key"), str(irow)[:200])
    check("CS5 the piece is off the shelf",
          pick["id"] not in [x["id"] for x in te.counter_view(conn, pid, tailor)["clothes"]])
    slot = pick["slot"]
    d = dressing.enact(conn, pid, "dress", {slot: iid}, name="Probe Lord")
    rec = outfit_store.load_outfit(conn, pid)
    check("CS5 the dressing deed puts it on, and outfit_store.wear wrote it",
          d.get("ok") and ((rec.get("worn") or {}).get(slot) or {}).get("item_id") == iid, str(d)[:200])
    ib2 = json.loads(one("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": iid})[0])
    check("CS5 and the garment is now marked worn", ib2.get("kept") == outfit_store.WORN)

    # ---- CS6 refusals move nothing ---------------------------------------------------------------
    def snapshot():
        return (gold(pid), gold(buyer), gold(poor), till(tailor), till(mercer),
                json.dumps(te._load_blob(conn, tailor).get("clothes"), sort_keys=True),
                json.dumps(te._load_blob(conn, mercer).get("clothes"), sort_keys=True))

    s0 = snapshot()
    r1 = te.buy(conn, buyer, tailor, refused_c[0]["id"])
    check("CS6 above his station: refused with the plain reason, nothing moves",
          not r1.get("ok") and "sumptuary law" in (r1.get("reason") or "") and snapshot() == s0, str(r1))
    r2 = te.buy(conn, pid, mercer, rows_m[0]["id"])
    check("CS6 a lord who is not royal is refused the cloth-of-gold piece, nothing moves",
          not r2.get("ok") and "sumptuary law" in (r2.get("reason") or "") and snapshot() == s0, str(r2))
    open_c = next(r_ for r_ in rows_c if not r_.get("refused") and r_["id"] != pick["id"])
    r3 = te.buy(conn, poor, tailor, open_c["id"])
    check("CS6 a purse too short: refused, nothing moves",
          not r3.get("ok") and "purse" in (r3.get("reason") or "") and snapshot() == s0, str(r3))
    r4 = te.buy(conn, pid, tailor, "sg_1_99")
    check("CS6 an id that is not on the shelf (sold, or last week's): refused, nothing moves",
          not r4.get("ok") and snapshot() == s0, str(r4))
    r4b = te.buy(conn, pid, tailor, pick["id"])
    check("CS6 the same garment twice: the second is refused", not r4b.get("ok") and snapshot() == s0, str(r4b))
    real_shut = te._holy_shut
    te._holy_shut = lambda conn_, ctxt_: "The shutters are up: the house keeps its holy day."
    try:
        r5 = te.buy(conn, pid, tailor, open_c["id"])
        v5 = te.counter_view(conn, pid, tailor)
    finally:
        te._holy_shut = real_shut
    check("CS6 a shut counter (keeper at mass): the shelf is shut too, nothing moves",
          not r5.get("ok") and "shutters" in (r5.get("reason") or "") and not v5.get("ok")
          and snapshot() == s0, str(r5))
    frozen_real = tc.trade_frozen
    tc.trade_frozen = lambda conn_, settlement_: "No trade: the town is shut up."
    try:
        r6 = te.buy(conn, pid, tailor, open_c["id"])
    finally:
        tc.trade_frozen = frozen_real
    check("CS6 a frozen town: the shelf is shut, nothing moves", not r6.get("ok") and snapshot() == s0, str(r6))
    # a commoner may buy what is open to him
    gb, tb = gold(buyer), till(tailor)
    r7 = te.buy(conn, buyer, tailor, open_c["id"])
    check("CS6 what the law lets a commoner wear he may buy (coin exact)",
          r7.get("ok") and gold(buyer) == gb - open_c["price"] and till(tailor) == tb + open_c["price"], str(r7))

    # ---- CS7 the plain tunic ---------------------------------------------------------------------
    ctx_t = te.shop_of(conn, weaver)
    want_price = max(1, int(round(te._retail_list_price(ctx_t, "tunic") * ctx_t["haggle_buy"])))
    gw, tw = gold(pid), till(weaver)
    rt = te.buy(conn, pid, weaver, "tunic")
    check("CS7 the plain tunic still sells, at the counter's own price",
          rt.get("ok") and rt.get("paid_d") == want_price and gold(pid) == gw - want_price
          and till(weaver) == tw + want_price, str(rt))
    tid = rt.get("item_id") or ""
    trow = one("MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.name, i.blob",
               {"p": pid, "i": tid})
    tb_ = json.loads(trow[1]) if trow else {}
    tvals = tb_.get("values") or {}
    check("CS7 it is a carried wearable garment (a peasant tunic of plain cloth) that keeps its good_key",
          trow is not None and outfit_store.is_garment(tb_) and tb_.get("good_key") == "tunic"
          and tb_.get("kept") == outfit_store.CARRIED and tvals.get("g") == "peasant_tunic"
          and max(OV.instance_tiers(tvals).values()) <= 1 and tid.startswith("item_"), str(trow)[:240])
    d2 = dressing.enact(conn, pid, "dress", {"body": tid}, name="Probe Lord")
    rec2 = outfit_store.load_outfit(conn, pid)
    check("CS7 the lord can put the tunic on", d2.get("ok")
          and ((rec2.get("worn") or {}).get("body") or {}).get("item_id") == tid, str(d2)[:200])
    vt = te.counter_view(conn, pid, tailor)
    check("CS7 the Tailor's own list holds the staples too",
          {"tunic", "cloak_wool"} <= {g["key"] for g in vt["goods"]})
    rs = te.buy(conn, pid, tanner, "shoes")
    sb = json.loads(one("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": rs.get("item_id") or "x"})[0]) \
        if rs.get("item_id") else {}
    check("CS7 shoes from the Tanner are a wearable garment too",
          rs.get("ok") and (sb.get("values") or {}).get("g") == "turnshoes" and outfit_store.is_garment(sb), str(rs))

    # ---- CS9 only what is on his person can be laid on a counter (review B5) --------------------------
    prime(weaver, ("tunic",))
    r9 = te.buy(conn, pid, weaver, "tunic")
    g9 = r9.get("item_id") or ""
    shown = lambda: {x["item_id"] for x in te.counter_view(conn, pid, weaver)["sellables"]}  # noqa: E731
    check("CS9 a tunic he carries is offered back at the Weaver's counter", r9.get("ok") and g9 in shown(), str(r9))

    def set_kept(item_id, kept, carrier):
        b = json.loads(one("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": item_id})[0])
        b["kept"], b["carrier"] = kept, carrier
        conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": item_id, "b": json.dumps(b)})

    set_kept(g9, "loc_far_castle_chest_room", None)          # left in the chest at home
    rs_far = te.sell(conn, pid, weaver, g9)
    check("CS9 a tunic left in a chest far away is neither offered nor sold",
          g9 not in shown() and not rs_far.get("ok")
          and one("MATCH (:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.id",
                  {"p": pid, "i": g9}) is not None, str(rs_far))
    set_kept(g9, outfit_store.CARRIED, "probe_cs_buyer")     # packed on a page who is not here
    check("CS9 nor one carried by someone else", g9 not in shown() and not te.sell(conn, pid, weaver, g9).get("ok"))
    set_kept(g9, outfit_store.CARRIED, pid)                  # back on his own person
    rec9 = outfit_store.load_outfit(conn, pid) or {}
    outfit_store.wear(conn, pid, rec9.get("worn") or {}, station=rec9.get("station"), tag=rec9.get("tag"),
                      band=rec9.get("band"), last={"body": {"item_id": g9, "g": "peasant_tunic"}})
    r9b = te.sell(conn, pid, weaver, g9)
    last9 = (outfit_store.load_outfit(conn, pid) or {}).get("last")
    check("CS9 on his own person it sells, and the sold tunic leaves his 'dress again' set",
          r9b.get("ok") and not (last9 or {}) , f"{r9b} last={last9}")

    # ---- CS10 a city's Great Tavern keeps a till, and a house with none pays its keeper (A3) -------------
    from db import lodging
    check("CS10 Great Tavern: stock in GOODS, buys, wealth class, a keeper role",
          "Great Tavern" in tc.SHOP_STOCK and "Great Tavern" in tc.BUYS
          and "Great Tavern" in tc.TRADE_WEALTH_CLASS and "Great Tavern" in OCCUPATIONS
          and all(g in tc.GOODS for g, _ in tc.SHOP_STOCK.get("Great Tavern", ())))
    gt, hovel = "loc_probe_cs_greattavern", "loc_probe_cs_hovel"
    make_shop(gt, "Great Tavern", "Tavern Keeper", "probe_cs_m_gt")
    make_shop(hovel, "Hovel", "Keeper", "probe_cs_m_hovel")
    check("CS10 the Great Tavern opens a counter", te.shop_of(conn, gt) is not None)
    gb0, kb0 = gold(buyer), gold("probe_cs_m_gt")
    tl0 = till(gt)
    paid_gt = lodging.pay_till(conn, buyer, gt, 40, "a bed")
    check("CS10 rent at the Great Tavern goes to its till (nothing burnt, nothing to the keeper's purse)",
          paid_gt == 40 and gold(buyer) == gb0 - 40 and till(gt) == tl0 + 40
          and gold("probe_cs_m_gt") == kb0, f"paid {paid_gt}, till {tl0}->{till(gt)}")
    hb0, hk0 = gold(buyer), gold("probe_cs_m_hovel")
    paid_hv = lodging.pay_till(conn, buyer, hovel, 40, "a bed")            # lenient caller, no counter
    check("CS10 a house with no counter pays its KEEPER even for a lenient caller (not burnt)",
          paid_hv == 40 and gold(buyer) == hb0 - 40 and gold("probe_cs_m_hovel") == hk0 + 40,
          f"paid {paid_hv}, keeper {hk0}->{gold('probe_cs_m_hovel')}")

    # ---- CS8 haggle, not a ware, the week -------------------------------------------------------------
    ctx_h = te.shop_of(conn, weaver)
    row_w = te.counter_view(conn, pid, weaver)["clothes"][0]
    inst_w = next(it["inst"] for it in ctx_h["blob"]["clothes"]["items"] if it["id"] == row_w["id"])
    ctx_h["shop"]["haggle"] = {"day": ctx_h["day_ord"], "buy": 0.85, "sell": 1.1}
    ctx_h["blob"]["shop"] = ctx_h["shop"]
    te._save_blob(conn, weaver, ctx_h["blob"])
    row_h = next(x for x in te.counter_view(conn, pid, weaver)["clothes"] if x["id"] == row_w["id"])
    check("CS8 the day's haggle moves a garment's price (x0.85)",
          row_h["price"] == max(1, int(round(OV.price(inst_w) * 0.85))), f"{row_h['price']} vs {OV.price(inst_w)}")
    ctx_h = te.shop_of(conn, weaver)
    ctx_h["shop"]["haggle"] = {}
    ctx_h["blob"]["shop"] = ctx_h["shop"]
    te._save_blob(conn, weaver, ctx_h["blob"])
    sold_ids = [x["item_id"] for x in te.counter_view(conn, pid, tailor)["sellables"]]
    check("CS8 a garment bought off the shelf is not a ware: the counter lists no offer for it",
          iid not in sold_ids)
    rsell = te.sell(conn, pid, tailor, iid)
    check("CS8 and will not buy it back", not rsell.get("ok"), str(rsell))
    old_ids = {x["id"] for x in te.counter_view(conn, pid, tailor)["clothes"]}
    set_clock(d0 + datetime.timedelta(days=7))
    new_view = te.counter_view(conn, pid, tailor)
    new_ids = {x["id"] for x in new_view["clothes"]}
    check("CS8 the shelf turns over with the week: eight new pieces, none of last week's ids",
          len(new_ids) == 8 and not (new_ids & old_ids) and not (new_ids & {pick["id"]}), str(new_ids))
    check("CS8 and blob['shop'] still keeps its four keys after the turn",
          set((te._load_blob(conn, tailor).get("shop") or {}).keys()) == {"till", "stock", "week", "haggle"})


if __name__ == "__main__":
    sys.exit(main())
