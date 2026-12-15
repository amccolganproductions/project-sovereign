"""Jewellery probe - the jeweller (db/jewellery_probe.py; Living Towns, 2026-11-12).

"If I buy something, can I give it to them, and can they wear it - clothes or jewellery? Do we have a
jeweller? That would be a fun money sink." (user 11-12).  One check or more per adopted decision of
logs/towns2/outRevJ.json:

J1  Slots: the accessory slots exist, cover nothing; a worn set stays {slot: ONE instance}; the second
    ring is the slot "ring_2" (SLOT_ACCEPTS); the roller never names an accessory slot (no worldgen
    stream moves: a soul's rolled worn set and wardrobe carry none).
J2  METALS and STONES are their own tables, apart from FABRICS and TRIMS (no "none" stone, "pearl" is not
    "pearls"); their tiers ride the sumptuary axes (a commoner: pewter, bronze, glass, jet; a knight:
    silver, gilt, amber, garnet; gold and the great stones the noble's).
J3  Price = slot base x metal + stone + the engraver's fee, so EVERY step moves the quote (gold and gems
    are the sink); a silver ring is the old 60d.
J4  The words: the clothing text names worn jewellery ("a gold ring set with a garnet"), a soul in nothing
    but a ring reads "Nothing but ...", jewellery makes no stranger a noble (claimed_station), an
    engraving shows in the piece's name.
J5  Dressing: PLACES carries "jewellery"; two rings go in ring and ring_2, the same piece never in both,
    a third replaces one; a circlet clashes with a helm; the wardrobe payload and the deed menu serve the
    new slots; an owner of no jewellery sees no change.
J6  The Jeweler's weekly shelf on blob["clothes"] (blob["shop"] keeps its four keys), capped by the
    county's wealth, deterministic per (structure, week); buying one moves exactly the price, mints a
    `gar_buy_` piece he can wear; the sumptuary law shows and refuses.
J7  The old goods (silver_ring, arm_ring) are wearable silver, always; the law refuses them to a
    commoner; they sell back; an old world's satchel ring converts.
J8  Commissions: the menu serves the engraving chips (none / arms / pious word / known names, never
    typed); an order with an engraving end to end (deposit, due, collect, minted, wearable); the
    sumptuary law and the maker's trade; a name the lord cannot put to anyone is refused; coin is
    conserved.
J9  Given: a bought ring is giftable; the real value rides the ledger; a ring engraved with the
    receiver's own name doubles the gift's weight (and one engraved with another's name does not); the
    same ring cannot be given twice; the receiver can wear it.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe jewellery_probe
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
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402
from db import probe_fixtures as pf  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="jewellery_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "jewellery_probe"))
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
    import dialogue_actions as dax
    from db import arms
    from db import clothes_shop as cs
    from db import commissions as cm
    from db import deed_menu
    from db import deeds
    from db import dressing
    from db import econ
    from db import name_knowledge
    from db import outfit_catalogue as OC
    from db import outfit_store
    from db import outfit_values as OV
    from db import purse
    from db import trade_catalog as tc
    from db import trade_engine as te
    from db import visits
    from db import wardrobe
    from db.placeholder_generator import insert_placeholder_char

    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    def one(q, p=None):
        r = rows(q, p)
        return r[0] if r else None

    # ------------------------------------------------------------------ J1 slots
    acc = OC.ACCESSORY_SLOTS
    check("J1 the accessory slots exist, ring_2 takes a ring, and nothing else is a ring slot",
          all(s in OC.SLOTS for s in acc) and OC.SLOT_ACCEPTS == {"ring_2": "ring"}
          and {g["slot"] for g in OC.JEWELLERY.values()} <= set(acc) - {"ring_2"},
          str((acc, OC.SLOT_ACCEPTS)))
    check("J1 every jewellery piece is a catalogue entry in its own slot with metals and stones of its own",
          all(k in OC.CATALOGUE for k in OC.JEWELLERY)
          and all(f in OC.METALS for g in OC.JEWELLERY.values() for f in g["fabrics"])
          and all(t in OC.STONES for g in OC.JEWELLERY.values() for t in g["trims"]))
    check("J1 the roller names no accessory slot (so no worldgen stream moves)",
          not (set(acc) & (set(OV.ESSENTIAL_ORDER) | set(OV.OPTIONAL_ORDER) | set(OV.SPARE_W)
                           | set(OV.SHED_ORDER))))
    souls = rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                 "RETURN c.id ORDER BY c.id LIMIT 40")
    clean = True
    for (cid,) in souls:
        soul = outfit_store.soul_of(conn, cid)
        if not soul:
            continue
        w = OV.roll_worn(soul)
        wd = OV.roll_wardrobe(soul, worn=w)
        if set(w) & set(acc) or any(i.get("slot") in acc for i in wd):
            clean = False
    check("J1 a rolled worn set and wardrobe carry no jewellery, for forty souls", clean)

    # ------------------------------------------------------------------ J2 metals, stones, law
    check("J2 metals and stones are apart from cloth: no overlap, no 'none' stone, pearl is not pearls",
          not (set(OC.METALS) & set(OC.FABRICS)) and not (set(OC.STONES) & set(OC.TRIMS))
          and "none" not in OC.STONES and "pearl" in OC.STONES and "pearls" in OC.TRIMS
          and "pearl" not in OC.TRIMS)
    comm, merch, knight, noble, royal = (OV.caps_for((s,)) for s in
                                         ("commoner", "merchant", "martial", "noble", "royal"))

    def allowed(inst, caps):
        return cs.refusal(inst, caps) is None

    def ring(metal, stone=None):
        inst = {"g": "plain_ring", "slot": "ring", "fabric": metal, "pattern": "plain"}
        if stone:
            inst["trim"] = stone
        return inst
    check("J2 a commoner may wear pewter, bronze, paste and jet - not silver, gold or a garnet",
          allowed(ring("pewter"), comm) and allowed(ring("bronze", "glass paste"), comm)
          and allowed(ring("bronze", "jet"), comm)
          and not allowed(ring("silver"), comm) and not allowed(ring("gold"), comm)
          and not allowed(ring("bronze", "garnet"), comm))
    check("J2 a knight or merchant: silver, gilt, amber, garnet - not gold, a pearl, a ruby",
          all(allowed(ring(m), c) for c in (knight, merch) for m in ("silver", "gilt"))
          and all(allowed(ring("silver", s), c) for c in (knight, merch) for s in ("amber", "garnet"))
          and all(not allowed(ring("silver", s), c) for c in (knight, merch) for s in ("pearl", "ruby"))
          and all(not allowed(ring("gold"), c) for c in (knight, merch)))
    check("J2 a noble wears gold and the great stones",
          allowed(ring("gold", "ruby"), noble) and allowed(ring("gold", "sapphire"), noble)
          and allowed(ring("gold", "pearl"), royal))
    check("J2 distinctive: a silver or engraved ring is known on another's hand; a pewter band is not",
          OV.is_distinctive(ring("silver")) and not OV.is_distinctive(ring("pewter"))
          and OV.is_distinctive({**ring("pewter"), "params": {"engraving": "the name A"}})
          and OV.is_distinctive(ring("iron", "jet")))

    # ------------------------------------------------------------------ J3 price
    p = OV.price
    check("J3 a silver ring is the old good's 60d", p(ring("silver")) == tc.good_price("silver_ring") == 60,
          str((p(ring("silver")), tc.good_price("silver_ring"))))
    ladder = [p(ring(m)) for m in ("iron", "pewter", "bronze", "silver", "gilt", "gold")]
    check("J3 each metal costs more than the last", ladder == sorted(ladder) and len(set(ladder)) == 6,
          str(ladder))
    check("J3 a stone adds its price on a GOLD ring too (the max-tier bug), and the great ones are dear",
          p(ring("gold", "garnet")) == p(ring("gold")) + OC.STONES["garnet"]["price"]
          and p(ring("gold", "sapphire")) > p(ring("gold", "garnet")) > p(ring("gold"))
          and p(ring("gold", "ruby")) > p(ring("gold", "sapphire")) > 240)
    eng = {**ring("gold"), "params": {"engraving": "the name Aelfgifu", "engraved_kind": "name"}}
    check("J3 an engraving adds the engraver's fee", p(eng) == p(ring("gold")) + OC.ENGRAVING_FEE)
    check("J3 cloth is priced as it always was (the dearest tier x the slot)",
          p({"g": "cotehardie", "slot": "body", "fabric": "silk", "pattern": "plain"})
          == 12 * OC.PRICE["tier_mult"][3])

    # ------------------------------------------------------------------ J4 words
    gold_garnet = {**ring("gold", "garnet"), "item_id": "j4_a"}
    silver_br = {"g": "ring_brooch", "slot": "brooch", "fabric": "silver", "pattern": "plain",
                 "item_id": "j4_b"}
    base = OV.roll_worn(outfit_store.soul_of(conn, souls[0][0]))
    text0 = OV.describe_outfit(base)
    worn = dict(base)
    worn["ring"] = gold_garnet
    worn["brooch"] = silver_br
    text = OV.describe_outfit(worn)
    check("J4 the clothing text names a worn ring with its stone and a brooch",
          "gold ring set with a garnet" in text and "silver ring brooch" in text and len(text) <= OV.DESCRIBE_MAX,
          text)
    check("J4 a soul with no jewellery reads exactly as before", OV.describe_outfit(base) == text0)
    only = OV.describe_outfit({"ring": gold_garnet})
    check("J4 nothing but a ring reads 'Nothing but ...'", only.startswith("Nothing but a gold ring"), only)
    check("J4 a stranger sees no noble in a gold ring: claimed_station ignores jewellery",
          OV.claimed_station({"ring": gold_garnet}) == "commoner"
          and OV.descriptor_of({"ring": gold_garnet}) == "a naked figure")
    engraved = {**ring("gold", "garnet"),
                "params": {"engraving": "the name Aelfgifu", "engraved_kind": "name"}}
    check("J4 an engraving shows in the piece's phrase, not in the clothing text",
          OV.garment_phrase(engraved, detail=True).endswith("engraved with the name Aelfgifu")
          and "Aelfgifu" not in OV.describe_outfit({**base, "ring": {**engraved, "item_id": "j4_c"}}))

    # ------------------------------------------------------------------ the world: a Jeweler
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
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 90000", {"p": pid})
    sett = rows("MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode) "
                "WHERE s.type IN ['Settlement', 'Village'] RETURN c.id, s.id, s.type, s.blob "
                "ORDER BY c.id, s.id")
    host = next((r[1] for r in sett if r[2] == "Settlement"), sett[0][1])
    # a CITY's jeweller (a city works gold; a town's does not)
    hb = json.loads(next(r[3] for r in sett if r[1] == host) or "{}")
    hb["kind"] = "City"
    conn.execute("MATCH (s:LocationNode {id: $s}) SET s.blob = $b", {"s": host, "b": json.dumps(hb)})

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
    jw = "loc_probe_jw_jeweler"
    make_shop(jw, "Jeweler", "Jeweler", "probe_jw_master")
    insert_placeholder_char(conn, "probe_jw_buyer", "Hob Carter", datetime.date(1040, 2, 2), "Male",
                            is_noble=False, roles=["Resident", "Carpenter"], dynasty="")
    conn.execute("MATCH (c:Character {id: 'probe_jw_buyer'}) SET c.gold = 90000")
    insert_placeholder_char(conn, "probe_jw_ally", "Aelfgifu Ashdown", datetime.date(1045, 4, 4), "Female",
                            is_noble=False, roles=["Resident", "Weaver"], dynasty="")
    insert_placeholder_char(conn, "probe_jw_dead", "Godwin Ashdown", datetime.date(1020, 4, 4), "Male",
                            is_noble=False, roles=["Resident", "Weaver"], dynasty="")
    conn.execute("MATCH (c:Character {id: 'probe_jw_dead'}) SET c.is_dead = true")
    insert_placeholder_char(conn, "probe_jw_stranger", "Wulfric Nobody", datetime.date(1040, 4, 4), "Male",
                            is_noble=False, roles=["Resident", "Weaver"], dynasty="")
    name_knowledge.ensure_schema(conn)
    for other in ("probe_jw_ally", "probe_jw_dead"):
        name_knowledge.ensure_knows_name(conn, pid, other, "probe", 0)

    def prime(sid):
        ctxt = te.shop_of(conn, sid)
        county = ctxt.get("county")
        if county:
            est = econ.load(conn)
            crec = econ.county(est, county)
            from db import econ_catalog as ec
            for gk in ec.GOODS:
                crec["stock"][gk] = max(float(crec["stock"].get(gk, 0.0) or 0.0), 50.0)
            econ.reprice_county(est, county)
            econ.save(conn, est)
        ctxt = te.shop_of(conn, sid)
        ctxt["shop"]["till"] = max(int(ctxt["shop"].get("till", 0)), 9000)
        ctxt["blob"]["shop"] = ctxt["shop"]
        te._save_blob(conn, sid, ctxt["blob"])
    prime(jw)

    def gold(cid):
        return int(one("MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})[0])

    def till(sid):
        return purse.balance(conn, ("till", sid))

    def blob(iid):
        r = rows("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": iid})
        return json.loads(r[0][0]) if r and r[0][0] else None

    def worn_ids(cid):
        return {i.get("item_id") for i in ((outfit_store.load_outfit(conn, cid) or {}).get("worn") or {}).values()
                if i}

    def clothing(cid):
        return one("MATCH (c:Character {id: $c}) RETURN c.clothing", {"c": cid})[0]
    for c in (pid, "probe_jw_buyer", "probe_jw_ally"):
        outfit_store.ensure_dressed(conn, c)
        wardrobe.ensure(conn, c)

    # ------------------------------------------------------------------ J6 the shelf
    v = te.counter_view(conn, pid, jw)
    shelf = v.get("clothes") or []
    ctxt = te.shop_of(conn, jw)
    check("J6 the Jeweler keeps a weekly shelf of ready pieces on blob['clothes']; blob['shop'] keeps its keys",
          v.get("ok") and len(shelf) >= 4 and isinstance(ctxt["blob"].get("clothes"), dict)
          and set(ctxt["blob"]["shop"]) == {"till", "stock", "week", "haggle"}
          and all(r["slot"] in acc for r in shelf), str((len(shelf), sorted(ctxt["blob"]["shop"]))))
    a = cs.roll_shelf("probe_sid", "Jeweler", 2900, 1.0)
    b = cs.roll_shelf("probe_sid", "Jeweler", 2900, 1.0)
    check("J6 a shelf is the same for the same (structure, week), another the next week",
          json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
          and json.dumps(a) != json.dumps(cs.roll_shelf("probe_sid", "Jeweler", 2901, 1.0)))

    def tier_top(wealth):
        top = 0
        for wk in range(2900, 2960):
            for it in cs.roll_shelf("probe_sid", "Jeweler", wk, wealth):
                top = max(top, max(OV.instance_tiers(it["inst"]).values()))
        return top
    check("J6 the shelf is capped by the county's wealth: a poor town 1, a prosperous one 2, a city 3",
          tier_top(0.6) == 1 and tier_top(1.2) == 2 and tier_top(2.0) == 3,
          str((tier_top(0.6), tier_top(1.2), tier_top(2.0))))
    check("J6 the Jeweler's count and its showpieces fit the clothes probe's expectations (none)",
          int(tc.SHOP_GARMENT_SHELVES["Jeweler"].get("showpieces") or 0) == 0
          and all(k in OC.CATALOGUE for k in tc.SHOP_GARMENT_SHELVES["Jeweler"]["pool"]))

    # a piece within the player's law: buy it off the shelf
    pcaps = cs.buyer_caps(conn, pid)
    pick = next((r for r in shelf if not r.get("refused")), None)
    if pick is None:
        # make sure the lord is shown a piece he can buy: re-roll against his own ceiling
        check("J6 (setup) the lord has an affordable piece on this week's shelf", False,
              str([(r["name"], r.get("refused")) for r in shelf]))
    else:
        g0, t0 = gold(pid), till(jw)
        res = te.buy(conn, pid, jw, pick["id"])
        iid = res.get("item_id")
        check("J6 buying a shelf piece moves exactly its price, buyer to till",
              res.get("ok") and gold(pid) == g0 - pick["price"] and till(jw) == t0 + pick["price"],
              str(res))
        b1 = blob(iid) or {}
        check("J6 ...mints one carried `gar_buy_` piece, and the shelf no longer lists it",
              str(iid).startswith("gar_buy_") and b1.get("kept") == "carried" and b1.get("carrier") == pid
              and all(r["id"] != pick["id"] for r in te.counter_view(conn, pid, jw)["clothes"]))
        slot = b1["values"]["slot"]
        d = dressing.dress(conn, pid, {slot: iid}, name="Lord")
        check("J6 ...and he can put it on; the clothing text follows",
              d.get("ok") and iid in worn_ids(pid) and OC.CATALOGUE[b1["values"]["g"]]["noun"].split()[-1]
              in clothing(pid), str(d))
        check("J6 a piece bought off the shelf is not a ware (the counter will not buy it back)",
              all(s["item_id"] != iid for s in te.counter_view(conn, pid, jw)["sellables"]))
        dax_ok = dax.giftable_item(conn, pid, iid)
        check("J9 bought jewellery is giftable (the `gar_buy_` rule)", dax_ok[0] is not None, str(dax_ok))
    # the law shows and refuses (a commoner against the same shelf)
    vb = te.counter_view(conn, "probe_jw_buyer", jw)
    refused = [r for r in vb["clothes"] if r.get("refused")]
    if refused:
        g0, t0 = gold("probe_jw_buyer"), till(jw)
        res = te.buy(conn, "probe_jw_buyer", jw, refused[0]["id"])
        check("J6 a commoner is SHOWN what is above his rank, with the reason, and refused: nothing moves",
              "sumptuary law" in refused[0]["refused"] and not res.get("ok")
              and gold("probe_jw_buyer") == g0 and till(jw) == t0, str(res))
    else:
        check("J6 (setup) a commoner meets something above his rank on the shelf", False,
              str([(r["name"]) for r in vb["clothes"]]))

    # ------------------------------------------------------------------ J7 the old goods
    check("J7 silver_ring and arm_ring map to wearable silver; glass_cup stays a plain good",
          arms.GOOD_TO_GARMENT["silver_ring"] == "plain_ring" and arms.GOOD_TO_GARMENT["arm_ring"] == "arm_ring"
          and "glass_cup" not in arms.GOOD_TO_GARMENT and tc.SHOP_STOCK["Jeweler"][0][0] == "silver_ring")
    a1 = arms.make_jewellery_instance("silver_ring", "x1")
    a2 = arms.make_jewellery_instance("silver_ring", "x2")
    check("J7 the old goods are silver, always (no rolled metal)",
          a1["fabric"] == a2["fabric"] == "silver"
          and arms.make_jewellery_instance("arm_ring")["slot"] == "wrist")
    # the stock needs a shelf this week: the Jeweler's staples
    ctxt = te.shop_of(conn, jw)
    stock = ctxt["shop"].get("stock") or {}
    stock["silver_ring"] = max(2, int(stock.get("silver_ring", 0)))
    stock["arm_ring"] = max(2, int(stock.get("arm_ring", 0)))
    ctxt["shop"]["stock"] = stock
    ctxt["blob"]["shop"] = ctxt["shop"]
    te._save_blob(conn, jw, ctxt["blob"])
    vg = te.counter_view(conn, pid, jw)
    check("J7 the counter still lists the old goods at 60d, unrefused for the lord",
          {g["key"]: g["price_d"] for g in vg["goods"] if g["key"] in ("silver_ring", "arm_ring")}
          .get("silver_ring") is not None and not any(g.get("refused") for g in vg["goods"]
                                                      if g["key"] in ("silver_ring", "arm_ring")),
          str(vg["goods"]))
    rb = te.buy(conn, "probe_jw_buyer", jw, "silver_ring")
    check("J7 the sumptuary law reaches the old goods: a commoner is refused silver before a penny moves",
          not rb.get("ok") and "sumptuary law" in str(rb.get("reason")), str(rb))
    g0, t0 = gold(pid), till(jw)
    r1 = te.buy(conn, pid, jw, "silver_ring")
    r2 = te.buy(conn, pid, jw, "arm_ring")
    check("J7 buying silver_ring and arm_ring moves exactly their prices",
          r1.get("ok") and r2.get("ok")
          and gold(pid) == g0 - r1["paid_d"] - r2["paid_d"] and till(jw) == t0 + r1["paid_d"] + r2["paid_d"],
          str((r1, r2)))
    bs1, bs2 = blob(r1["item_id"]) or {}, blob(r2["item_id"]) or {}
    check("J7 ...each a garment ItemNode with its good_key, silver, valued at the good's price",
          bs1.get("kind") == "garment" and bs1.get("good_key") == "silver_ring"
          and bs1["values"]["fabric"] == "silver" and bs1["values"]["slot"] == "ring"
          and bs2["values"]["slot"] == "wrist"
          and one("MATCH (i:ItemNode {id: $i}) RETURN i.value", {"i": r1["item_id"]})[0] == 60
          and r1["name"] == "Silver ring" and r2["name"] == "Silver arm-ring", str((r1["name"], r2["name"])))
    d1 = dressing.dress(conn, pid, {"ring": r1["item_id"], "wrist": r2["item_id"]}, name="Lord")
    check("J7 ...and he wears them: outfit, blob and the clothing text agree",
          d1.get("ok") and {r1["item_id"], r2["item_id"]} <= worn_ids(pid)
          and "silver ring" in clothing(pid) and "silver arm-ring" in clothing(pid)
          and (blob(r1["item_id"]) or {}).get("kept") == "worn", clothing(pid))
    # worn ones are not offered to the counter; one carried is, as it always was
    r3 = te.buy(conn, pid, jw, "silver_ring")
    vs = te.counter_view(conn, pid, jw)
    check("J7 a carried silver ring sells back; a worn one is not offered",
          any(s["item_id"] == r3["item_id"] and s.get("offer_d") for s in vs["sellables"])
          and all(s["item_id"] != r1["item_id"] for s in vs["sellables"]), str(vs["sellables"]))
    # an old world's satchel ring: a plain item with a good_key converts and is wearable
    conn.execute("CREATE (i:ItemNode {id: 'probe_jw_old', name: 'A silver ring', value: 60, bonus: '', "
                 "blob: $b})", {"b": json.dumps({"good_key": "silver_ring", "prov": {}})})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: 'probe_jw_old'}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"c": pid})
    arms._migrate_satchel_arms(conn, pid)
    bo = blob("probe_jw_old") or {}
    check("J7 an old world's satchel silver_ring converts to a wearable silver ring (good_key kept)",
          bo.get("kind") == "garment" and bo.get("good_key") == "silver_ring"
          and bo["values"]["fabric"] == "silver", str(bo))

    # ------------------------------------------------------------------ J5 dressing
    # ring (worn r1) + ring_2 via the dressing deed; a third replaces one; never in both slots
    ring_b = cs.mint_for(conn, pid, ring("bronze", "jet"))
    ring_c = cs.mint_for(conn, pid, ring("pewter"))
    pl = dressing.view(conn, pid)
    check("J5 the wardrobe payload serves the jewellery place with its six slots and labels",
          any(p_["key"] == "jewellery" and set(p_["slots"]) == set(acc)
              and p_["slot_labels"]["ring_2"] == "Second ring" for p_ in pl["places"])
          and all(c["place"] == "jewellery" for c in pl["items"] if c["slot"] in acc)
          and any(c["slot"] == "ring" and c["hex"] == OC.METALS["silver"]["hex"] for c in pl["items"]),
          str([(p_["key"]) for p_ in pl["places"]]))
    worn_now = (outfit_store.load_outfit(conn, pid) or {}).get("worn") or {}
    d2 = dressing.dress(conn, pid, {"ring": r1["item_id"], "ring_2": ring_b}, name="Lord")
    w2 = (outfit_store.load_outfit(conn, pid) or {}).get("worn") or {}
    check("J5 two rings are the two slots ring and ring_2, each ONE instance",
          d2.get("ok") and w2["ring"]["item_id"] == r1["item_id"] and w2["ring_2"]["item_id"] == ring_b
          and w2["ring_2"]["slot"] == "ring" and isinstance(w2["ring"], dict), str(d2))
    d3 = dressing.dress(conn, pid, {"ring": r1["item_id"], "ring_2": r1["item_id"]}, name="Lord")
    check("J5 the same piece is never worn in two places", not d3.get("ok") and d3.get("reason") == "place",
          str(d3))
    d4 = dressing.dress(conn, pid, {"ring_2": ring_c}, name="Lord")
    w4 = (outfit_store.load_outfit(conn, pid) or {}).get("worn") or {}
    check("J5 a third ring replaces the one it is put in place of; the other stays; the first goes back to hand",
          d4.get("ok") and w4["ring"]["item_id"] == r1["item_id"] and w4["ring_2"]["item_id"] == ring_c
          and (blob(ring_b) or {}).get("kept") != "worn", str(d4))
    d5 = dressing.dress(conn, pid, {"brooch": ring_c}, name="Lord")
    check("J5 a ring does not go in the brooch's place", not d5.get("ok") and d5.get("reason") == "place")
    # a circlet clashes with a helm
    circ = cs.mint_for(conn, pid, {"g": "circlet", "slot": "circlet", "fabric": "silver", "pattern": "plain"})
    helm = cs.mint_for(conn, pid, {"g": "great_helm", "slot": "head", "fabric": "plate", "pattern": "plain"})
    dh = dressing.dress(conn, pid, {"head": helm}, name="Lord")
    dc = dressing.dress(conn, pid, {"circlet": circ}, name="Lord")
    check("J5 a circlet over a great helm is refused (a clash), the helm stays on",
          dh.get("ok") and not dc.get("ok") and dc.get("reason") == "clash" and helm in worn_ids(pid), str(dc))
    dhat = dressing.dress(conn, pid, {"head": None}, name="Lord")
    dc2 = dressing.dress(conn, pid, {"circlet": circ}, name="Lord")
    check("J5 bare-headed, the circlet goes on; and then a helm over it is refused",
          dhat.get("ok") and dc2.get("ok") and circ in worn_ids(pid)
          and dressing.dress(conn, pid, {"head": helm}, name="Lord").get("reason") == "clash")
    ok_view = dressing.view(conn, pid)
    check("J5 the wardrobe payload and its sentence hold with jewellery on (no unknown slot breaks them)",
          ok_view["ok"] and ok_view["sentence"] and all(isinstance(n, dict) for n in ok_view["notes"])
          and dressing.preview(conn, pid, {"ring": r1["item_id"]}).get("ok"))
    # the NPC's dress act offers the second ring slot too
    menu = {"garments": [{"id": "g1", "place": "ring", "worn": False, "phrase": "a ring"},
                         {"id": "g2", "place": "ring", "worn": False, "phrase": "a ring"}],
            "aliases": {}}
    try:
        wear = deed_menu.dress_wear(menu)
    except Exception as e:                      # alias_for needs a real menu; fall back to the slots
        wear = {"error": str(e)}
    check("J5 the dress act's `wear` offers ring and ring_2 for an owner of rings",
          "ring" in wear and "ring_2" in wear, str(wear)[:200])
    # undress and redress carry jewellery back like any garment
    du = dressing.undress(conn, pid, name="Lord")
    dr = dressing.redress(conn, pid, name="Lord")
    check("J5 undress and dress-again take jewellery off and put it back",
          du.get("ok") and dr.get("ok") and {r1["item_id"], ring_c} <= worn_ids(pid), str((du, dr)))

    # ------------------------------------------------------------------ J8 commissions
    ctxt = te.shop_of(conn, jw)
    mcaps = cm.maker_caps(ctxt)
    check("J8 a city's jeweller works gold; a town's does not",
          mcaps["fabric"] == 4 and cm.maker_caps({"subcat": "Jeweler", "settlement_type": "Town"})["fabric"] == 2)
    v = te.counter_view(conn, pid, jw)
    mn = v.get("commission") or {}
    kinds = {k["g"]: k for k in mn.get("kinds") or []}
    engr = {e["kind"]: e for e in mn.get("engravings") or []}
    check("J8 the Jeweler's counter carries the picker's menu: kinds with metals, stones, days, the dearness of each rung",
          mn.get("jewel") and "plain_ring" in kinds and kinds["plain_ring"]["fabrics"]
          and kinds["plain_ring"]["trims"] and 3 <= kinds["plain_ring"]["days"] <= 7
          and kinds["plain_ring"]["metal_price"]["gold"] > kinds["plain_ring"]["metal_price"]["silver"]
          and kinds["plain_ring"]["stone_price"]["ruby"] == OC.STONES["ruby"]["price"]
          and mn.get("engraving_fee") == OC.ENGRAVING_FEE, str(mn)[:300])
    check("J8 a cross is made for a Catholic's lord, not served to one of another faith",
          all((OC.CATALOGUE[g]["faiths"] is None or cm._lord_faith(conn, pid) in OC.CATALOGUE[g]["faiths"])
              for g in kinds))
    check("J8 the engraving chips are the server's list: none; names the lord can name (kin first, the dead too)",
          "none" in engr and {n["cid"] for n in engr["name"]["names"]} >= {"probe_jw_ally", "probe_jw_dead"}
          and "probe_jw_stranger" not in {n["cid"] for n in engr["name"]["names"]}
          and not any("text" in e and e["kind"] == "name" for e in engr.values()), str(engr)[:300])
    check("J8 a pious word is offered by the lord's faith, the arms only if his house has arms",
          ("faith" in engr) == bool(OC.PIOUS_WORDS.get(cm._lord_faith(conn, pid) or "")), str(list(engr)))
    forb = mn["forbidden"]
    lord_caps = cs.buyer_caps(conn, pid)
    check("J8 rungs above the lord's law carry the sumptuary reason, worded for metal and stones",
          all("sumptuary law" in why for k, why in forb["fabric"].items() if OV._mat_tier(k) > lord_caps["fabric"])
          and all("metal" in why for why in forb["fabric"].values())
          and all("stones" in why for why in forb["trim"].values()), str(forb))
    spec = {"g": "plain_ring", "fabric": "gold", "trim": "garnet",
            "engraving": {"kind": "name", "cid": "probe_jw_ally"}}
    if OV._mat_tier("gold") > lord_caps["fabric"] or OV._trim_tier("garnet") > lord_caps["trim"]:
        spec = {"g": "plain_ring", "fabric": "silver", "trim": "garnet",
                "engraving": {"kind": "name", "cid": "probe_jw_ally"}}
    q = cm.commission(conn, pid, jw, spec, quote=True)
    plain_spec = {k: v_ for k, v_ in spec.items() if k != "engraving"}
    q0 = cm.commission(conn, pid, jw, plain_spec, quote=True)
    check("J8 the quote moves with the engraving (the fee x the fitting) and ready takes a day more",
          q.get("ok") and q0.get("ok")
          and abs((q["price"] - q0["price"]) - OC.ENGRAVING_FEE * cm.COMMISSION_MULT) <= 1
          and q["due_day"] - q0["due_day"] == cm.INSCRIBE_DAYS, str((q, q0)))
    check("J8 ...engraved with the name Aelfgifu, in the phrase", "engraved with the name Aelfgifu Ashdown"
          in q.get("phrase", ""), q.get("phrase"))
    # what he cannot do
    bad_name = cm.commission(conn, pid, jw, {**spec, "engraving": {"kind": "name", "cid": "probe_jw_stranger"}})
    typed = cm.commission(conn, pid, jw, {**spec, "engraving": {"kind": "text", "text": "hello"}})
    typed2 = cm.commission(conn, pid, jw, {**spec, "engraving": "Hello there"})
    smuggled = cm.commission(conn, pid, jw, {**spec, "engraving": {"kind": "name", "cid": "probe_jw_ally",
                                                                    "text": "the name Bogus"}}, quote=True)
    check("J8 a name the lord cannot put to anyone, a typed line, a smuggled text: refused or ignored",
          not bad_name.get("ok") and not typed.get("ok") and not typed2.get("ok")
          and "Bogus" not in smuggled.get("phrase", "") and "Aelfgifu" in smuggled.get("phrase", ""),
          str((bad_name, typed, typed2, smuggled)))
    nonsense = [cm.commission(conn, pid, jw, {"g": "plain_ring", "fabric": "wool"}),
                cm.commission(conn, pid, jw, {"g": "plain_ring", "fabric": "gold", "trim": "none"}),
                cm.commission(conn, pid, jw, {"g": "cotehardie", "fabric": "silk"}),
                cm.commission(conn, pid, jw, {"g": "signet_ring", "fabric": "silver", "trim": "ruby"})]
    check("J8 the wrong metal, a 'none' stone, a garment, a stone a signet cannot take: all refused",
          not any(r_.get("ok") for r_ in nonsense), str(nonsense))
    cb = cm.commission(conn, "probe_jw_buyer", jw, {"g": "plain_ring", "fabric": "gold"})
    cb2 = cm.commission(conn, "probe_jw_buyer", jw, {"g": "plain_ring", "fabric": "bronze", "trim": "ruby"})
    check("J8 a commoner is refused gold and a ruby by the sumptuary law",
          not cb.get("ok") and not cb2.get("ok") and "sumptuary law" in cb["reason"]
          and "sumptuary law" in cb2["reason"], str((cb, cb2)))
    _own = cm.build_jewellery(conn, pid, {"g": "plain_ring", "fabric": "gold"}, knight, mcaps)
    _town = cm.build_jewellery(conn, pid, {"g": "plain_ring", "fabric": "gold"}, noble,
                               cm.maker_caps({"subcat": "Jeweler", "settlement_type": "Town"}))
    _ok = cm.build_jewellery(conn, pid, {"g": "plain_ring", "fabric": "silver", "trim": "amber"}, knight, mcaps)
    check("J8 a lowly knight cannot buy gold (the law), a town jeweller cannot work it (his trade), silver and amber he can",
          _own[0] is None and "sumptuary law" in _own[1] and _town[0] is None and "nobody here" in _town[1]
          and _ok[0] is not None, str((_own, _town, _ok)))

    # the order, end to end
    snap = lambda: (gold(pid), till(jw))  # noqa: E731
    g0, t0 = snap()
    day0 = te.shop_of(conn, jw)["day_ord"]
    placed = cm.commission(conn, pid, jw, spec)
    check("J8 an order is taken: half now, into the till; the coin only moved from lord to till",
          placed.get("ok") and placed["paid"] == placed["price"] // 2
          and gold(pid) == g0 - placed["paid"] and till(jw) == t0 + placed["paid"]
          and (gold(pid) + till(jw)) == (g0 + t0), str(placed))
    due = placed["due_day"]
    check("J8 ...ready in 3 to 7 days by the work, the inscription a day more",
          3 + 1 <= due - day0 <= 7 + 1, str(due - day0))
    early = cm.collect(conn, pid, jw, placed["order_id"])
    check("J8 it cannot be collected before it is ready", not early.get("ok") and "not be ready" in early["reason"],
          str(early))
    ov = te.counter_view(conn, pid, jw)["orders"]
    check("J8 the counter lists the open order with its phrase and what is owed",
          len(ov) == 1 and ov[0]["owed"] == placed["balance"] and "Aelfgifu" in ov[0]["phrase"], str(ov))
    set_clock(datetime.date.fromordinal(due))
    te.shop_of(conn, jw)
    g1, t1 = snap()
    got = cm.collect(conn, pid, jw, placed["order_id"])
    iid = got.get("item_id")
    check("J8 on its day he collects it, paying the rest, till +owed",
          got.get("ok") and got["paid"] == placed["balance"] and gold(pid) == g1 - got["paid"]
          and till(jw) == t1 + got["paid"], str(got))
    bj = blob(iid) or {}
    pj = (bj.get("values") or {}).get("params") or {}
    check("J8 ...minted as a carried `gar_buy_` jewel carrying the engraving and the soul's id; value = its price",
          str(iid).startswith("gar_buy_") and bj.get("kept") == "carried" and pj.get("engraved_cid") == "probe_jw_ally"
          and pj.get("engraving") == "the name Aelfgifu Ashdown"
          and one("MATCH (i:ItemNode {id: $i}) RETURN i.value", {"i": iid})[0] == OV.price(bj["values"])
          and "engraved with the name Aelfgifu Ashdown" in one("MATCH (i:ItemNode {id: $i}) RETURN i.name",
                                                              {"i": iid})[0], str(bj))
    twice = cm.collect(conn, pid, jw, placed["order_id"])
    check("J8 an order is collected once", not twice.get("ok"), str(twice))
    de = dressing.dress(conn, pid, {"ring_2": iid}, name="Lord")
    check("J8 ...and the commissioned ring is wearable (its engraving not in the clothing text)",
          de.get("ok") and iid in worn_ids(pid) and "Aelfgifu" not in clothing(pid), str(de))
    # the dead: a name of someone gone is fine; and a dead maker's order is the existing path (commission_probe)
    dead_q = cm.commission(conn, pid, jw, {**plain_spec, "engraving": {"kind": "name", "cid": "probe_jw_dead"}},
                           quote=True)
    check("J8 engraving the name of someone dead is allowed (a remembrance)",
          dead_q.get("ok") and "Godwin" in dead_q["phrase"], str(dead_q))
    arms_q = cm.commission(conn, pid, jw, {**plain_spec, "engraving": {"kind": "arms"}}, quote=True)
    has_arms = any(e["kind"] == "arms" for e in mn["engravings"])
    check("J8 the lord's arms engrave only if his house has arms",
          arms_q.get("ok") == has_arms, str((arms_q, has_arms)))
    faith_q = cm.commission(conn, pid, jw, {**plain_spec, "engraving": {"kind": "faith"}}, quote=True)
    check("J8 a pious word engraves by the lord's own faith",
          faith_q.get("ok") == ("faith" in engr), str(faith_q))

    # ------------------------------------------------------------------ J9 given
    # the engraved ring, given to the woman whose name it bears; and the same sort given to another
    pennies = []
    _orig = visits.on_gift
    visits.on_gift = lambda c, g, r, p_, n="": pennies.append((g, r, int(p_), n))
    try:
        # a second, engraved with someone else's name, to compare the weight
        spec_dead = {**plain_spec, "engraving": {"kind": "name", "cid": "probe_jw_dead"}}
        placed2 = cm.commission(conn, pid, jw, spec_dead)
        set_clock(datetime.date.fromordinal(placed2["due_day"]))
        te.shop_of(conn, jw)
        got2 = cm.collect(conn, pid, jw, placed2["order_id"])
        iid2 = got2["item_id"]
        w_before = worn_ids(pid)
        gw = dax.giftable_item(conn, pid, iid)
        check("J9 a commissioned jewel is giftable", gw[0] is not None, str(gw))
        res = dax._give_item(conn, pid, "probe_jw_ally", iid)
        res2 = dax._give_item(conn, pid, "probe_jw_buyer", iid2)
    finally:
        visits.on_gift = _orig
    check("J9 the gift is done: hers, off his hand, taken off his back (it was worn)",
          res.get("ok") and res2.get("ok") and iid not in worn_ids(pid)
          and rows("MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN c.id", {"i": iid}) == [["probe_jw_ally"]]
          and iid in w_before, str((res, res2)))
    check("J9 the ledger reads the gift's REAL value, not 0d",
          [p_[2] for p_ in pennies if p_[3]] and all(p_[2] > 0 for p_ in pennies), str(pennies))

    def gift_deed(item_name_part):
        for d_ in deeds.deeds_of(conn, pid, limit=20):
            if d_["kind"] == "gift" and any(item_name_part in f for f in d_["facts"]):
                return d_
        return None
    dd = [d_ for d_ in deeds.deeds_of(conn, pid, limit=40) if d_["kind"] == "gift"]
    mine = [d_ for d_ in dd if "engraved_cid:probe_jw_ally" in d_["facts"]]
    other = [d_ for d_ in dd if "engraved_cid:probe_jw_ally" not in d_["facts"]
             and any(f.startswith("item:") for f in d_["facts"])]
    check("J9 the ring bearing HER name is marked in the gift deed; the one bearing another's name is not",
          len(mine) == 1 and "engraved:Aelfgifu Ashdown" in mine[0]["facts"] and len(other) >= 1, str(dd)[:400])
    sf_mine = deeds.severity_factor(mine[0]) if mine else None
    sf_other = deeds.severity_factor(other[0]) if other else None
    check("J9 an engraved-with-her-name gift counts DOUBLE (severity_factor), the other as an ordinary gift",
          sf_mine and sf_other and abs(sf_mine - 2 * sf_other) < 1e-9, str((sf_mine, sf_other)))
    again = dax._give_item(conn, pid, "probe_jw_ally", iid)
    check("J9 the same ring cannot be given twice: he no longer carries it",
          not again.get("ok"), str(again))
    r_reach = dressing.reach(conn, "probe_jw_ally", mint=True)
    e = next((x for x in r_reach["items"] if x["item_id"] == iid), None)
    dw = dressing.dress(conn, "probe_jw_ally", {"ring": iid}, name="Aelfgifu")
    check("J9 the receiver can wear it: reachable, dressed, her clothing names it",
          e is not None and e["reach"] in dressing.SELECTABLE and dw.get("ok")
          and iid in worn_ids("probe_jw_ally") and "ring" in clothing("probe_jw_ally"), str((e, dw)))
    gnone = dax._give_item(conn, pid, "probe_jw_ally", "no_such_item")
    check("J9 a thing he does not own is refused", not gnone.get("ok"))

    # the jeweller's other staple stays a plain good; the garment gift rules are unchanged
    glass = te.buy(conn, pid, jw, "glass_cup")
    check("J7 a glass cup is still a plain good: not a garment",
          glass.get("ok") and (blob(glass["item_id"]) or {}).get("kind") != "garment", str(glass))
    roll = [i_ for i_, _b in dressing._owned_garments(conn, pid) if not i_.startswith(("gar_buy_", "item_"))]
    if roll:
        check("J9 the household's own roll is still no gift", dax.giftable_item(conn, pid, roll[0])[0] is None)


if __name__ == "__main__":
    sys.exit(main())
