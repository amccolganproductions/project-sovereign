"""
trade_engine.py — Market Day (finances epic M2): real counters at the
existing charter shops.

KCD-lite by design: abstract per-shop stock and a FINITE till on the shop
Structure's blob (lazy-seeded on first touch, weekly restock ON READ — no
tick cost, no catch-up hazard, only player-touched shops ever carry state).
Every buy/sell moves pence 1:1 between the player's purse and the till.
The till is the COUNTY'S float (coin-conservation 2026-10-25): it is stocked and
restocked toward its seed from the Count title's chest, and what it holds above the
seed goes back to the chest, so no coin is created by the weekly drift. A Market's
wholesale lots are bought and sold by the county's Count title itself (sell_lot /
buy_lot), never through the till.

The merchant is the building's existing master-of-trade (OCCUPATIONS);
their PERSONAL purse is seeded once by trade class — the till is the
business, the purse is the man.

Haggling: the challenge system rolls (ctype "haggle"), the LLM performs
the concession or refusal, and note_haggle() writes the day's price factor
so the panel's numbers actually move.
"""
import datetime
import json
import math
import re
import uuid
import zlib

from db import econ
from db import econ_catalog as ec
from db import holy_day
from db import religion
from db import trade_catalog as tc
from db import finance_model as fm
from db import outfit_store
from db import purse as coin   # NOT `purse`: that is a local in buy/stand_round/counter_view
try:
    from db import workplace as _wp
except ImportError:
    _wp = None

CARRY_LOTS_MAX = tc.CARRY_LOTS_MAX


def h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _today(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = row[0] if row and row[0] else datetime.date(1066, 1, 1)
    if hasattr(d, "date"):
        d = d.date()
    return d


def _load_blob(conn, node_id):
    row = _one(conn, "MATCH (n:LocationNode {id: $id}) RETURN n.blob",
               {"id": node_id})
    try:
        return json.loads(row[0]) if row and row[0] else {}
    except Exception:
        return {}


def _save_blob(conn, node_id, blob):
    conn.execute("MATCH (n:LocationNode {id: $id}) SET n.blob = $b",
                 {"id": node_id, "b": json.dumps(blob)})


def _item_blob(conn, item_id):
    row = _one(conn, "MATCH (i:ItemNode {id: $id}) RETURN i.blob", {"id": item_id})
    try:
        return json.loads(row[0]) if row and row[0] else {}
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# Shop resolution
# ---------------------------------------------------------------------------

COUNTY_MILL_SUBCATS = ("Watermill", "Windmill")


def _county_mill_county(conn, blob, structure_id):
    """COUNTY MILLS (Q4, 11-14): the county id of an open-country Watermill or Windmill that has no
    parent settlement, resolved BY THE STRUCTURE (open_country._county_of), else None. Every other
    landmark kind - a farmstead above all - is not a shop and resolves nothing; a mill that sits under
    no county resolves nothing either."""
    if not structure_id or (blob.get("charter_subcategory") or "") not in COUNTY_MILL_SUBCATS:
        return None
    try:
        from db import open_country
        got = open_country._county_of(conn, structure_id)
    except Exception:
        got = None
    return got["id"] if got and got.get("id") else None


def _settlement_of(conn, blob, structure_id=None):
    """(settlement_id, settlement_type, county_id, wealth_mult) via the
    structure blob's parent_settlement_id — all durable genesis facts.
    A county mill (no parent settlement; `structure_id` given) has no settlement but its county and
    that county's wealth: (None, "Village", county_id, wealth_mult), the village-size till."""
    sid = blob.get("parent_settlement_id")
    if not sid:
        cid = _county_mill_county(conn, blob, structure_id)
        if not cid:
            return None, None, None, 1.0
        row = _one(conn, "MATCH (c:LocationNode {id: $c}) RETURN c.blob", {"c": cid})
        mult = 1.0
        try:
            mult = float((json.loads(row[0] or "{}") or {}).get("wealth_mult") or 1.0)
        except Exception:
            pass
        return None, "Village", cid, mult
    row = _one(conn, "MATCH (s:LocationNode {id: $s}) "
                     "OPTIONAL MATCH (c:LocationNode)-[:CONTAINS]->(s) "
                     "RETURN s.type, c.id, c.blob, s.blob ORDER BY c.id", {"s": sid})
    if not row:
        return sid, None, None, 1.0
    stype, county, cblob, sblob = row[0], row[1], row[2], row[3]
    mult = 1.0
    try:
        mult = float((json.loads(cblob or "{}") or {}).get("wealth_mult") or 1.0)
    except Exception:
        pass
    # The same durable Town/City rule poi_generator uses.
    if stype == "Settlement":
        kind = None
        try:
            kind = (json.loads(sblob or "{}") or {}).get("kind")
        except Exception:
            pass
        stype = kind if kind in ("City", "Town") else ("City" if mult >= fm.CITY_WEALTH_MULT_MIN else "Town")
    return sid, stype, county, mult


def _load_econ(conn):
    """Load econ_state once per trade request; lazily seed if unseeded."""
    st = econ.load(conn)
    if int(st.get("seeded_day") or 0) <= 0 and not st.get("counties"):
        try:
            if econ.ensure_seeded(conn, st):
                econ.save(conn, st)
        except Exception:
            pass
    return st


def _resolve_comm(econ_st, county, good_key):
    """Resolve the active county-store commodity backing retail `good_key`.
    For food/drink goods with a fallback chain (D1: loaf, provisions_day ->
    bread/flour/grain; ale -> ale/grain; salt_fish -> salt fish/fresh fish),
    picks the first commodity in the chain with positive stock (except in a
    famine/dearth county where an explicitly zeroed primary commodity stays
    on that primary commodity rather than drawing raw seed-grain)."""
    if good_key not in tc.RETAIL_OF:
        return None
    primary = tc.RETAIL_OF[good_key]
    if not county or not isinstance(econ_st, dict) or county not in (econ_st.get("counties") or {}):
        return primary
    c_rec = econ.county(econ_st, county)
    c_stock = c_rec.get("stock") or {}
    band = str(c_rec.get("band") or ec.BAND_ENOUGH)
    chain = tc.RETAIL_CHAIN.get(good_key, (primary,))
    for g in chain:
        if g == "grain_sack" and primary != "grain_sack" and band in (ec.BAND_FAMINE, ec.BAND_DEARTH):
            if primary in c_stock:
                break
        if float(c_stock.get(g, 0.0) or 0.0) > 0.0:
            return g
    return primary


def _store_retail_cap(econ_st, county, good_key, base_qty=None):
    """Max retail units of `good_key` that `county`'s store/food-band can back,
    or None when unbacked (or `county` has no store)."""
    if not county or not isinstance(econ_st, dict) or county not in (econ_st.get("counties") or {}):
        return None
    if good_key in tc.RETAIL_OF:
        comm = _resolve_comm(econ_st, county, good_key)
        c_stock = (econ.county(econ_st, county).get("stock") or {})
        units = max(0.0, float(c_stock.get(comm, 0.0) or 0.0))
        per_unit = float(tc.retail_units(good_key if comm == tc.RETAIL_OF[good_key] else comm))
        return max(0, int(math.floor(units * per_unit + 1e-9)))
    if good_key in tc.MACRO_BACKING:
        _anchors, band_scale = tc.MACRO_BACKING[good_key]
        if band_scale:
            mult = tc.FOOD_BAND_MULT.get(econ.band_of(econ_st, county), 1.0)
            if mult <= 0.0:
                return 0
            if base_qty is not None:
                return max(0, int(round(int(base_qty) * mult)))
    return None


def _seeded_shelf(subcat, econ_st, county):
    """Shelf stock dict for `subcat` capped by the county store / food band."""
    out = {}
    for k, base_qty in tc.SHOP_STOCK[subcat]:
        cap = _store_retail_cap(econ_st, county, k, base_qty=base_qty)
        out[k] = min(int(base_qty), cap) if cap is not None else int(base_qty)
    return out


def _ensure_market_day(blob, subcat, settlement, today, shop, econ_st, county, conn=None):
    """MARKET DAY FILLS THE STALLS (Living Towns WP-M2, M2): on the town's market day the Market
    keeps an EXTRA of the food goods (tc.MARKET_DAY_GOODS) on a SIBLING blob key,
    blob["market_day"] = {"day": day_ord, "extra": {good: qty}}, never inside blob["shop"] (whose
    keys till/stock/week/haggle econ_counter_probe and clothes_shop_probe pin) and never by touching
    the weekly shelf. The extra is the good's weekly quantity; for a store-backed good it is capped
    so that shelf + extra never exceeds what the county store can back (_store_retail_cap). Nothing
    is drawn here: a buy draws the store per unit, exactly as a shelf buy does. A later market day
    replaces the key (the old extra is gone); on any other day the key is inert (its day is not
    today). Mutates `blob`; True when it changed."""
    if subcat != "Market" or not settlement:
        return False
    from db.schedule_model import _is_market_day
    # THE FAIR (Living Towns, db/town_fair.py): on a day of the town's yearly fair the stalls stand
    # twice as full - the same extra, doubled (and still never above what the county store backs).
    fair = False
    if conn is not None:
        try:
            from db import town_fair
            fair = town_fair.fair_on(conn, settlement, today)
        except Exception:
            fair = False
    if not (fair or _is_market_day(settlement, today)):
        return False
    day_ord = today.toordinal()
    md = blob.get("market_day")
    if isinstance(md, dict) and int(md.get("day", -1)) == day_ord:
        return False
    base = dict(tc.SHOP_STOCK["Market"])
    stock = (shop or {}).get("stock") or {}
    extra = {}
    for k in tc.MARKET_DAY_GOODS:
        qty = int(base.get(k, 0)) * (2 if fair else 1)
        if k in tc.RETAIL_OF:
            cap = _store_retail_cap(econ_st, county, k)
            if cap is not None:
                qty = max(0, min(qty, cap - int(stock.get(k, 0))))
        elif k in tc.MACRO_BACKING:
            cap = _store_retail_cap(econ_st, county, k, base_qty=qty)
            if cap is not None:
                qty = max(0, min(qty, cap))
        extra[k] = qty
    blob["market_day"] = {"day": day_ord, "extra": extra}
    return True


def _market_extra(ctxt):
    """Today's market-day extra at this counter ({good: qty}, the live dict on the blob), or {}."""
    if not ctxt or ctxt.get("subcat") != "Market":
        return {}
    md = (ctxt.get("blob") or {}).get("market_day")
    if not isinstance(md, dict) or int(md.get("day", -1)) != int(ctxt.get("day_ord", -2)):
        return {}
    ex = md.get("extra")
    return ex if isinstance(ex, dict) else {}


def _econ_price_mult(econ_st, county, good_key, day_ord=None):
    """Economy price multiplier (econ.price_d / base) for a retail good's
    backing commodity or MACRO_BACKING anchors, or 1.0 when unbacked."""
    if not county or not isinstance(econ_st, dict) or county not in (econ_st.get("counties") or {}):
        return 1.0
    if good_key in tc.RETAIL_OF:
        comm = _resolve_comm(econ_st, county, good_key)
        if not comm or comm not in ec.GOODS:
            return 1.0
        mult = float(econ.price_d(econ_st, county, comm)) / float(ec.good_base_d(comm) or 1)
        if good_key in tc.PRICE_BLEND:
            b_comm, b_w = tc.PRICE_BLEND[good_key]
            if b_comm in ec.GOODS:
                b_mult = float(econ.price_d(econ_st, county, b_comm)) / float(ec.good_base_d(b_comm) or 1)
                mult = (1.0 - b_w) * mult + b_w * b_mult
        mult = min(mult, ec.SHOP_PRICE_MULT_CAP)
        chain = tc.RETAIL_CHAIN.get(good_key) or (tc.RETAIL_OF.get(good_key),)
        if good_key == "loaf" or (chain and chain[0] == "bread_batch"):
            today_ord = int(day_ord if day_ord is not None else (econ_st.get("last_day") or 0))
            if econ.edict_active(econ_st, county, "assize", today_ord):
                mult = min(mult, 1.0)
        return mult
    if good_key in tc.MACRO_BACKING:
        anchors = [c for c in tc.MACRO_BACKING[good_key][0] if c in ec.GOODS]
        if anchors:
            ratios = [float(econ.price_d(econ_st, county, c)) / float(ec.good_base_d(c) or 1) for c in anchors]
            return min(sum(ratios) / len(ratios), ec.SHOP_PRICE_MULT_CAP)
    return 1.0


def _retail_list_price(ctxt, good_key):
    """Retail list price in pence: existing trade_catalog.list_price
    multiplied by the commodity's econ price multiplier (econ.price_d / base),
    then gentry recognition markup applied to the floored common price."""
    base_list = tc.list_price(good_key, ctxt["county"], ctxt["quarter_key"],
                              ctxt["wealth_mult"])
    mult = _econ_price_mult(ctxt.get("econ"), ctxt.get("county"), good_key,
                            day_ord=ctxt.get("day_ord"))
    common = max(1, int(round(base_list * mult)))
    return max(1, int(round(common * float(ctxt.get("gentry_mult", 1.0)))))


def _county_title_of(conn, county):
    """The Count title whose chest is this county's till and market buyer (None when the county
    has none - tolls.county_title picks it, the same title merchant_travel pays)."""
    if not county:
        return None
    try:
        from db import tolls
        return tolls.county_title(conn, county)
    except Exception:
        return None


def _holds_title(conn, pid, title_id):
    """True when character `pid` holds title `title_id` (a lord selling in his own county)."""
    if not pid or not title_id:
        return False
    return _one(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                      "RETURN t.id", {"p": pid, "t": title_id}) is not None


def _escrowed_deposits(conn, structure_id):
    """Pence of the lords' deposits (db/commissions.py) on OPEN orders at this house: coin in the
    till that is not the shop's to sweep at a week's turn until the order is collected or lapses."""
    total = 0
    for (det,) in _rows(
            conn, "MATCH (e:EventNode) WHERE e.type = 'commission' AND e.room_id = $s "
                  "AND (e.state = 'ordered' OR e.state = 'ready') RETURN e.detail",
            {"s": structure_id}):
        try:
            total += int((json.loads(det) if det else {}).get("paid") or 0)
        except (TypeError, ValueError):
            continue
    return total


def shop_of(conn, structure_id, econ_st=None, lord_cid=None):
    """The shop context, or None when this building keeps no counter.
    `lord_cid`: the lord at the counter (every player path passes his pid). ctxt["gentry_mult"] is
    computed ONCE from it - the inn's own GENTRY_MULT when the shop's master SEES the lord
    (recognition.sees_lord: met, rank in his clothes, a train, known by sight), else 1.0; a shop
    nobody keeps, and a caller that names no lord, are the common price.
    Seeds (and weekly-restocks) blob.shop lazily; never touches the tick.
    Reading shop_of NEVER drains the county store."""
    row = _one(conn, "MATCH (n:LocationNode {id: $id}) RETURN n.name, n.blob",
               {"id": structure_id})
    if not row:
        return None
    blob = {}
    try:
        blob = json.loads(row[1]) if row[1] else {}
    except Exception:
        blob = {}
    subcat = blob.get("charter_subcategory") or ""
    if subcat not in tc.SHOP_STOCK:
        return None
    # A wilderness landmark of a NEW world stores the kind it is (blob.kind,
    # charter_subcategory = the BIOME_LOCATIONS name) and has no settlement: its
    # "Farmstead" is a farm, not a counter. (An old world's has no blob at all.)
    if blob.get("kind") and not blob.get("parent_settlement_id") \
            and not _county_mill_county(conn, blob, structure_id):
        return None
    settlement, stype, county, mult = _settlement_of(conn, blob, structure_id)
    frozen = tc.trade_frozen(conn, settlement or structure_id)
    today = _today(conn)
    day_ord = today.toordinal()
    master = (
        _master_of(conn, structure_id, subcat, free_on_day=day_ord)
        if subcat in COUNTY_MILL_SUBCATS
        else _master_of(conn, structure_id, subcat)
    )
    if subcat in COUNTY_MILL_SUBCATS and not master:
        return None
    week = day_ord // 7
    econ_st = econ_st if isinstance(econ_st, dict) else _load_econ(conn)

    shop = blob.get("shop") or {}
    seed_till = tc.till_seed(subcat, stype, mult)
    changed = False
    if not shop:
        # The float is lent by the county's Count title (coin-conservation 2026-10-25); a county
        # with no Count title to lend it keeps the old seed.
        t_title = _county_title_of(conn, county)
        first_till = seed_till if not t_title else coin.transfer(
            conn, (coin.TITLE, t_title), None, seed_till, "A shop's till stocked", partial=True)
        shop = {"till": first_till,
                "stock": _seeded_shelf(subcat, econ_st, county),
                "week": week, "haggle": {}}
        changed = True
    elif int(shop.get("week", -1)) != week:
        # The week turns: shelves refill capped by the county store, the till
        # drifts halfway home. Bulk commodity lots live in the county store now
        # and are no longer carried on shop.stock. The drift is REAL coin between the till
        # and the county's Count title (coin-conservation 2026-10-25): a short till is topped up
        # from the chest as far as the chest allows, a till above its seed pays the rest in.
        shop["stock"] = _seeded_shelf(subcat, econ_st, county)
        till = int(shop.get("till", seed_till))
        # A lord's deposit on an open commission sits in this till but is HIS (db/commissions.py
        # refunds it from here if the maker dies): the drift reads only the shop's own coin,
        # so the week's turn never sweeps an escrowed deposit to the Count (review B3).
        free_till = max(0, till - _escrowed_deposits(conn, structure_id))
        drift = (seed_till - free_till) // 2
        t_title = _county_title_of(conn, county)
        if not t_title:
            shop["till"] = till + drift
        elif drift > 0:
            shop["till"] = till + coin.transfer(
                conn, (coin.TITLE, t_title), None, drift, "A shop's till restocked", partial=True)
        elif drift < 0:
            shop["till"] = till + drift
            coin.transfer(conn, None, (coin.TITLE, t_title), -drift, "A shop's takings")
        shop["week"] = week
        changed = True
    # A clothier's garment shelf turns over with the week too (db/clothes_shop.py): on the blob's
    # own "clothes" key, never inside blob["shop"].
    from db import clothes_shop
    if clothes_shop.ensure_shelf(blob, structure_id, subcat, week, mult):
        changed = True
    # The town's market day (WP-M2): its extra on its own key, beside the weekly shelf.
    if _ensure_market_day(blob, subcat, settlement, today, shop, econ_st, county, conn=conn):
        changed = True
    if changed:
        blob["shop"] = shop
        _save_blob(conn, structure_id, blob)

    if master and not (blob.get("shop_master_wealth_seeded")):
        _seed_merchant_wealth(conn, master["cid"], subcat)
        blob["shop_master_wealth_seeded"] = True
        _save_blob(conn, structure_id, blob)

    gentry_mult = 1.0
    if lord_cid and master and master.get("cid") and master["cid"] != lord_cid:
        try:
            from db import recognition
            if recognition.sees_lord(conn, master["cid"], lord_cid):
                gentry_mult = float(tc.GENTRY_MULT)
        except Exception as exc:
            print(f"[trade_engine] recognition skipped for {structure_id}: {exc}")
    qk = tc.price_quarter_key(today)
    haggle = shop.get("haggle") or {}
    hfac = haggle if int(haggle.get("day", -1)) == day_ord else {}
    return {
        "structure_id": structure_id, "name": row[0], "subcat": subcat,
        "settlement": settlement, "settlement_type": stype,
        "county": county, "wealth_mult": mult, "frozen": frozen,
        "day_ord": day_ord, "quarter_key": qk,
        "shop": shop, "blob": blob, "master": master,
        "econ": econ_st,
        "gentry_mult": gentry_mult,
        "haggle_buy": float(hfac.get("buy", 1.0)),
        "haggle_sell": float(hfac.get("sell", 1.0)),
    }


def _master_of(conn, structure_id, subcat, *, free_on_day=None):
    """The building's master of trade — role title from OCCUPATIONS, found
    on the structure or in its rooms. When `free_on_day` is given, gaoled and
    outlawed souls are skipped."""
    from db.placeholder_generator import OCCUPATIONS
    title = OCCUPATIONS.get(subcat, ("Keeper", 1))[0].lower()
    has_gaol = bool(
        free_on_day is not None
        and outfit_store.has_column(conn, "Character", "gaoled_until_day")
    )
    has_outlaw = bool(
        free_on_day is not None
        and outfit_store.has_column(conn, "Character", "outlawed")
    )
    extra_cols = (
        (", coalesce(c.gaoled_until_day, 0)" if has_gaol else ", 0")
        + (", coalesce(c.outlawed, false)" if has_outlaw else ", false")
    )
    # Check WORKS_AT first (commuter & live-in masters), then fall back to LOCATED_IN.
    if _wp is not None:
        try:
            for w in _wp.workers_at(conn, structure_id):
                roles = {str(x).strip().lower() for x in (w.get("roles") or [])}
                if title not in roles:
                    continue
                if free_on_day is not None and (has_gaol or has_outlaw):
                    r = _one(conn, f"MATCH (c:Character {{id: $c}}) RETURN 0{extra_cols}",
                             {"c": w["id"]})
                    if r and (int(r[1] or 0) > int(free_on_day) or bool(r[2])):
                        continue
                return {"cid": w["id"], "name": w.get("name") or "", "title": title}
        except Exception:
            pass
    # The LIVING master, the lowest id first (review 11-10: a dead master found before his
    # living successor left the shop with no keeper; Kuzu returns rows in no set order).
    # Explicit 0/1/2 CONTAINS hops (never *1..2, Kuzu law 2).
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(n:LocationNode {id: $id}) "
        "WHERE coalesce(c.is_dead, false) = false "
        f"RETURN c.id, c.name, c.roles{extra_cols} ORDER BY c.id",
        "MATCH (n:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        f"RETURN c.id, c.name, c.roles{extra_cols} ORDER BY c.id",
        "MATCH (n:LocationNode {id: $id})-[:CONTAINS]->(:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        f"RETURN c.id, c.name, c.roles{extra_cols} ORDER BY c.id",
    ):
        try:
            for r in _rows(conn, q, {"id": structure_id}):
                roles = {str(x).strip().lower() for x in (r[2] or [])}
                if title not in roles:
                    continue
                if free_on_day is not None:
                    if int(r[3] or 0) > int(free_on_day) or bool(r[4]):
                        continue
                return {"cid": r[0], "name": r[1], "title": title}
        except Exception:
            continue
    return None


def _seed_merchant_wealth(conn, cid, subcat):
    """A master's purse reflects his trade (user call, M2). Only ever
    RAISED into band — the redenomination already gave commoners pence."""
    band = tc.MERCHANT_WEALTH.get(tc.TRADE_WEALTH_CLASS.get(subcat, "middling"))
    if not band:
        return
    lo, hi = band
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)",
               {"c": cid})
    have = int(row[0]) if row else 0
    if have >= lo:
        return
    val = int(lo + h01(f"mwealth|{cid}") * (hi - lo))
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g",
                 {"c": cid, "g": val})


# ---------------------------------------------------------------------------
# The counter — buy and sell against a finite till
# ---------------------------------------------------------------------------

def _lot_of_blob(blob):
    """Return (good, n) for a lot ItemNode blob, or (None, 0)."""
    if not isinstance(blob, dict):
        return None, 0
    lot = blob.get("lot")
    if not isinstance(lot, dict):
        return None, 0
    good = lot.get("good")
    try:
        n = int(lot.get("n") or 0)
    except (TypeError, ValueError):
        n = 0
    if not good or n < 1:
        return None, 0
    if good not in ec.GOODS and (good not in tc.GOODS or tc.good_class(good) != tc.CLS_BULK):
        return None, 0
    return str(good), n


def carried_lots(conn, pid):
    """Carried lot ItemNodes owned by `pid`, sorted by item id:
    [{"item_id", "name", "value_d", "good", "n", "blob"}, ...]."""
    if conn is None or not pid:
        return []
    out = []
    for r in _rows(conn, "MATCH (c:Character {id: $p})-[:OWNS_ITEM]->"
                         "(i:ItemNode) RETURN i.id, i.name, "
                         "coalesce(i.value, 0), i.blob ORDER BY i.id",
                   {"p": pid}):
        try:
            blob = json.loads(r[3]) if r[3] else {}
        except Exception:
            blob = {}
        good, n = _lot_of_blob(blob)
        if not good:
            continue
        out.append({
            "item_id": r[0],
            "name": r[1] or "",
            "value_d": int(r[2] or 0),
            "good": good,
            "n": n,
            "blob": blob,
        })
    return out


def carried_lots_count(conn, pid):
    """Total lots (`sum(n)`) carried by `pid`."""
    return sum(int(x["n"]) for x in carried_lots(conn, pid))


def delete_lot_items(conn, pid, item_ids):
    """Delete lot ItemNodes owned by `pid` (used when bandits take lots)."""
    if conn is None or not item_ids:
        return 0
    deleted = 0
    for iid in item_ids:
        if not iid:
            continue
        if pid:
            conn.execute("MATCH (c:Character {id: $p})-[r:OWNS_ITEM]->"
                         "(i:ItemNode {id: $i}) DELETE r",
                         {"p": pid, "i": iid})
        else:
            conn.execute("MATCH ()-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r",
                         {"i": iid})
        conn.execute("MATCH (i:ItemNode {id: $i}) "
                     "OPTIONAL MATCH (i)-[r:ITEM_AT]->() DELETE r, i",
                     {"i": iid})
        deleted += 1
    return deleted


def update_lot_item(conn, pid, item_id, new_n):
    """Lower (or set) a lot ItemNode's `blob.lot.n`, `name`, and `value` when
    only part of the node is taken; deletes the node when `new_n < 1`."""
    if conn is None or not item_id:
        return 0
    new_n = int(new_n or 0)
    if new_n < 1:
        delete_lot_items(conn, pid, [item_id])
        return 0
    blob = _item_blob(conn, item_id)
    good, _old_n = _lot_of_blob(blob)
    if not good:
        return 0
    blob.setdefault("lot", {})["good"] = good
    blob["lot"]["n"] = new_n
    name = f"{tc.good_name(good)}, {new_n} {'lot' if new_n == 1 else 'lots'}"
    value = int(new_n * tc.LOT_UNITS * tc.good_price(good))
    conn.execute("MATCH (i:ItemNode {id: $id}) "
                 "SET i.name = $n, i.value = $v, i.blob = $b",
                 {"id": item_id, "n": name, "v": value, "b": json.dumps(blob)})
    return new_n


def take_carried_lots(conn, pid, take_n, lots=None):
    """Take `take_n` lots from `pid`'s carried lot ItemNodes (sorted by id),
    deleting whole nodes when consumed and lowering `blob.lot.n` (and
    `name`/`value`) on a partly-taken node. Returns total lots taken."""
    if conn is None or not pid:
        return 0
    rem = int(take_n or 0)
    if rem < 1:
        return 0
    items = lots if lots is not None else carried_lots(conn, pid)
    taken = 0
    to_delete = []
    for x in items:
        if rem <= 0:
            break
        n = int(x.get("n") or 0)
        if n < 1:
            continue
        iid = x["item_id"]
        if n <= rem:
            to_delete.append(iid)
            taken += n
            rem -= n
        else:
            if to_delete:
                delete_lot_items(conn, pid, to_delete)
                to_delete = []
            update_lot_item(conn, pid, iid, n - rem)
            taken += rem
            rem = 0
    if to_delete:
        delete_lot_items(conn, pid, to_delete)
    return taken


def _lot_offer_d(ctxt, good, n):
    """Price a Market counter offers for `n` lots of `good`:
    LOT_UNITS * n * econ.price_d(county) * haggle_sell."""
    econ_st = ctxt.get("econ")
    county = ctxt.get("county")
    if county and isinstance(econ_st, dict) and good in ec.GOODS:
        unit_d = econ.price_d(econ_st, county, good)
    else:
        unit_d = tc.good_price(good)
    return max(1, int(round(tc.LOT_UNITS * int(n) * unit_d * float(ctxt.get("haggle_sell", 1.0)))))


def _market_bulk_lots(ctxt):
    """Bulk commodity lots (10 units a lot) available in the county store
    at a Market counter."""
    if ctxt.get("subcat") != "Market":
        return []
    econ_st = ctxt.get("econ")
    county = ctxt.get("county")
    if not county or not isinstance(econ_st, dict) or county not in (econ_st.get("counties") or {}):
        return []
    c_stock = (econ.county(econ_st, county).get("stock") or {})
    out = []
    for good in sorted(ec.GOODS):
        units = max(0.0, float(c_stock.get(good, 0.0) or 0.0))
        lots = int(math.floor(units / float(tc.LOT_UNITS) + 1e-9))
        if lots <= 0:
            continue
        unit_d = econ.price_d(econ_st, county, good)
        lot_price = max(1, int(round(tc.LOT_UNITS * unit_d * ctxt.get("haggle_buy", 1.0)
                                     * ctxt.get("gentry_mult", 1.0))))
        out.append({
            "key": good,
            "good": good,
            "name": f"{tc.good_name(good)}, 1 lot",
            "qty": lots,
            "lots": lots,
            "units": round(units, 2),
            "unit_price_d": unit_d,
            "price_d": lot_price,
            "price_s": fm.fmt_lsd(lot_price),
            "bulk": True,
        })
    return out


HOLY_OPEN_SUBCATS = frozenset({"Market", "Fish Market", "Inn", "Tavern"})


def _holy_shut(conn, ctxt):
    """Sentence when the shop's living master keeps his open faith's holy day
    or office hour right now, else None."""
    if not ctxt:
        return None
    # THE MARKET KEEPS ITS DAY (WP-H: the medieval market after mass; the client draws the stalls
    # by market weekday alone), and an inn or tavern keeps its door for travellers and the thirsty.
    if ctxt.get("subcat") in HOLY_OPEN_SUBCATS:
        return None
    master = ctxt.get("master")
    if not master or not master.get("cid"):
        return None
    try:
        dead = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false)",
                    {"id": master["cid"]})
        if dead and bool(dead[0]):
            return None
    except Exception:
        pass
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    date = row[0] if row and row[0] else datetime.date(1066, 1, 1)
    if hasattr(date, "date"):
        date = date.date()
    if not holy_day.any_day_on(date):
        return None
    rid = religion.religion_of(conn, ctxt["master"]["cid"])[0]
    minute = 480 if (not row or row[1] is None) else int(row[1])
    d = holy_day.day_of(rid, date)
    if not d or d["secret"]:
        return None
    if d["rest"] != "full" and holy_day.office_phase(d, minute) is None:
        return None
    # The shop's own name ("Dewi's Bakery", db/shop_names.py) when it has one, else its kind
    # word as a common noun ("the bakery"); read only on this rare, shut path.
    title = ""
    try:
        _t = _one(conn, "MATCH (n:LocationNode {id: $id}) RETURN n.title",
                  {"id": ctxt.get("structure_id")})
        title = str((_t or [""])[0] or "").strip()
    except Exception:
        title = ""
    kind = (ctxt.get("name") or "").strip()
    at = title or (f"the {kind.lower()}" if kind else "the shop")
    if d["rest"] == "full":
        if (d.get("feast") or {}).get("secular"):
            return f"The shutters are up at {at}: the house keeps {d['feast']['name']}."
        return f"The shutters are up at {at}: the house keeps its holy day."
    return f"{at[:1].upper()}{at[1:]} is shut while its keeper is at the holy office."


_PICTORIAL_SIGN_SUBCATS = ("Tavern", "Great Tavern", "Inn", "Merchant's Inn", "Brothel")
_LOT_SEQ_RE = re.compile(r"\s*\[\d+\]\s*$")


def _sign_of(conn, structure_id):
    """The shop's painted name ("Dewi's Bakery", db/shop_names.py), or None when it has none."""
    try:
        row = _one(conn, "MATCH (n:LocationNode {id: $id}) RETURN n.title", {"id": structure_id})
        return (str(row[0] or "").strip() or None) if row else None
    except Exception:
        return None


def _plain_shop_title(subcat, name=""):
    base = str(subcat or "").strip()
    if not base:
        base = _LOT_SEQ_RE.sub("", str(name or "")).strip()
    return f"the {base.lower()}" if base else "the shop"


def _sign_has_person_name(sign, subcat, master=None):
    """True when `sign` is built from a keeper's name ('Dewi's Bakery', 'Widow Fletcher's',
    'Marsh and Sons, Bakers') rather than a pictorial house sign ('The White Hart',
    'The Gilded Needle')."""
    s = str(sign or "").strip()
    if not s or subcat in _PICTORIAL_SIGN_SUBCATS:
        return False
    low = s.lower()
    if low.startswith("the "):
        return False
    if "'s" in s or "\u2019s" in s:
        return True
    if " and son, " in low or " and sons, " in low:
        return True
    if master and master.get("name"):
        skip = {str(subcat or "").strip().lower(), str(master.get("title") or "").strip().lower()}
        for tok in str(master["name"]).split():
            tl = tok.strip(" ,.'\u2019").lower()
            if len(tl) >= 2 and tl not in skip and re.search(rf"\b{re.escape(tl)}\b", low):
                return True
    return False


def _visible_sign(conn, pid, structure_id, subcat, name, master, raw_sign=None):
    """The shop's sign as `pid` may read it on a trade view: a pictorial sign ('The Gilded Needle',
    an inn's sign) is shown as-is; a sign built from a keeper's name ('Dewi's Bakery') shows only
    when `pid` knows the keeper's name (`name_knowledge.knows_name`), else the plain trade title
    ('the bakery')."""
    sign = str(raw_sign).strip() if raw_sign is not None else (_sign_of(conn, structure_id) or "")
    if not sign or not _sign_has_person_name(sign, subcat, master) or not pid:
        return sign or None
    if master and _keeper_named(conn, pid, master):
        return sign
    if not master:
        try:
            from db import name_knowledge
            if name_knowledge.knows_name(conn, pid, "__probe_none__"):
                return sign
        except Exception:
            return sign
    return _plain_shop_title(subcat, name)


def _keeper_named(conn, pid, master):
    """Does the player KNOW this keeper's name (name_knowledge.knows_name, the KNOWS_NAME edge)? Not
    merely met him: HAS_MET is set on the first line of talk, before any name is given (user rule,
    11-14; mill_counter masks its miller the same way through perceived_npc)."""
    try:
        from db import name_knowledge
        return bool(name_knowledge.knows_name(conn, pid, master["cid"]))
    except Exception:
        return True      # fail open to the pre-feature game, as knows_name itself does


def _keeper_name(conn, pid, master):
    """The keeper's name when the player knows it, else his trade ("the smith")."""
    if _keeper_named(conn, pid, master):
        return master["name"]
    return "the " + str(master.get("title") or "keeper").lower()


def _stall_state(conn, ctxt, stall_id=None, keeper_cid=None):
    """Resolve (stall_dict|None, market_hours|None) for a Market; applies per-stall haggle."""
    if not ctxt or ctxt.get("subcat") != "Market":
        return None, None
    from db import market_stalls as ms, merchant_stay as mst
    pack = ms.resolve_market_stalls(conn, ctxt.get("settlement"), ctxt.get("structure_id"))
    mh = pack.get("market_hours")
    if not stall_id and not keeper_cid:
        return None, mh
    stalls = pack.get("stalls") or []
    st_id = ms.get_stall_by_id(stalls, stall_id)
    st_k = ms.stall_for_keeper(stalls, keeper_cid)
    if st_id and (not keeper_cid or str(st_id.get("keeper_cid") or "") == str(keeper_cid)):
        stall = st_id
    elif st_k:
        stall = st_k
    else:
        stall = st_id
    if stall is None and keeper_cid:
        stay = mst.stay_of(ctxt.get("econ"), keeper_cid)
        if stay and stay.get("dst_sid") == ctxt.get("settlement"):
            stall = {"id": stall_id or f"vis_{keeper_cid}", "kind": "visiting", "group": "visiting",
                     "label": tc.STALL_LABELS["visiting"], "keeper_cid": keeper_cid,
                     "keeper_name": str((stay.get("run") or {}).get("char_name") or ""), "keeper_pronoun": "they",
                     "open": bool(pack.get("market_open")), "origin_county": None, "origin_title_id": None,
                     "goods": ms.visiting_stall_goods(stay.get("good") or "", keeper_cid, ctxt["day_ord"])}
    if stall:
        kcid = stall.get("keeper_cid") or keeper_cid
        if stall.get("kind") == "visiting" and kcid:
            stay = mst.stay_of(ctxt.get("econ"), kcid)
            stall = {**stall, "_origin_county_id": str((((stay or {}).get("run") or {}).get("cargo") or {}).get("origin_county") or "")}
        sh = (ctxt["blob"].get("stall_haggle") or {}).get(str(kcid or ""))
        if isinstance(sh, dict) and int(sh.get("day", -1)) == ctxt["day_ord"]:
            ctxt["haggle_buy"], ctxt["haggle_sell"] = float(sh.get("buy", ctxt["haggle_buy"])), float(sh.get("sell", ctxt["haggle_sell"]))
    return stall, mh


def _stall_closed_reason(stall, mh, requested):
    if requested and stall is None:
        return "No open stall stands at that pitch."
    if stall is not None and not stall.get("open"):
        return (mh or {}).get("closed_reason") or "This stall is unmanned right now."
    return None


def _stall_bin(ctxt, tag, goods):
    """Daily stock dict on sibling blob['stall_stock'] (never inside blob['shop']). -> (bin, dirty)."""
    from db import market_stalls as ms
    d_ord, ss = int(ctxt["day_ord"]), ctxt["blob"].get("stall_stock")
    dirty = not isinstance(ss, dict) or int(ss.get("day", -1)) != d_ord
    if dirty:
        ss = ctxt["blob"]["stall_stock"] = {"day": d_ord, "bins": {}}
    bins = ss.setdefault("bins", {})
    if tag not in bins:
        is_v = str(tag).startswith("v:")
        bins[tag], dirty = ms.stall_stock_seed(
            goods, tag, d_ord, econ_st=None if is_v else ctxt.get("econ"), county=None if is_v else ctxt.get("county")), True
    return bins[tag], dirty


def _stall_price(ctxt, stall, key):
    from db import market_stalls as ms
    p = _retail_list_price(ctxt, key)
    if stall and stall.get("kind") == "visiting":
        p *= ms.visiting_price_mult(ctxt.get("econ"), stall.get("_origin_county_id"),
                                    ctxt.get("county"), key, ctxt["quarter_key"], ctxt["wealth_mult"])
    return max(1, int(round(p * ctxt["haggle_buy"])))


def counter_view(conn, pid, structure_id, stall_id=None, keeper_cid=None):
    """Everything the TradePanel shows. Reading never drains the county store."""
    ctxt = shop_of(conn, structure_id, lord_cid=pid)
    if not ctxt:
        return {"ok": False, "reason": "no counter here"}
    if ctxt["frozen"]:
        return {"ok": False, "reason": ctxt["frozen"]}
    shut = _holy_shut(conn, ctxt) or _market_shut(conn, ctxt)
    if shut:
        return {"ok": False, "reason": shut}
    stall, mh = _stall_state(conn, ctxt, stall_id, keeper_cid)
    if (st_why := _stall_closed_reason(stall, mh, bool(stall_id or keeper_cid))):
        return {"ok": False, "reason": st_why}
    purse = int((_one(conn, "MATCH (c:Character {id: $p}) RETURN "
                            "coalesce(c.gold, 0)", {"p": pid}) or [0])[0])
    goods = []
    md_extra = _market_extra(ctxt)    # the market day's extra (WP-M2); {} on any other day
    mkt_keys = {k for k, _ in tc.SHOP_STOCK["Market"]} if ctxt["subcat"] == "Market" else set()
    dirty_blob = False
    if stall and stall.get("kind") != "warden":
        s_kind = stall.get("kind")
        s_tag = f"v:{stall.get('keeper_cid') or stall['id']}" if s_kind == "visiting" else stall["id"]
        extra_keys = stall["goods"] if s_kind == "visiting" else [k for k in stall["goods"] if k not in mkt_keys]
        sbin, d_flag = _stall_bin(ctxt, s_tag, extra_keys) if extra_keys else ({}, False)
        dirty_blob = dirty_blob or d_flag
        good_list = [(k, 0) for k in stall["goods"] if k in tc.GOODS]
    else:
        sbin, good_list = {}, tc.SHOP_STOCK[ctxt["subcat"]]
    for key, _base_qty in good_list:
        if stall and stall.get("kind") != "warden" and (stall.get("kind") == "visiting" or key not in mkt_keys):
            qty = int(sbin.get(key, 0))
        else:
            qty = int((ctxt["shop"].get("stock") or {}).get(key, 0)) + int(md_extra.get(key, 0) or 0)
        price = _stall_price(ctxt, stall, key) if stall else max(1, int(round(_retail_list_price(ctxt, key) * ctxt["haggle_buy"])))
        row = {"key": key, "name": tc.good_name(key), "qty": qty,
               "price_d": price, "price_s": fm.fmt_lsd(price)}
        from db import arms as _arms_jw
        if key in _arms_jw.JEWELLERY_GOODS:
            from db import clothes_shop as _cs_jw
            why = _cs_jw.refusal(_arms_jw.make_jewellery_instance(key),
                                 _cs_jw.buyer_caps(conn, pid))
            if why:
                row["refused"] = why
        goods.append(row)
    if dirty_blob:
        _save_blob(conn, structure_id, ctxt["blob"])
    bulk_lots = [] if (stall and stall.get("kind") != "warden") else _market_bulk_lots(ctxt)
    if bulk_lots:
        goods.extend(bulk_lots)
    from db import clothes_shop
    clothes = clothes_shop.clothes_rows(conn, pid, ctxt)
    # Made to measure (db/commissions.py): the order picker's menu, this lord's open orders at
    # this counter, and a plain line for an order that lapsed with its maker. Settling first, so a
    # dead maker's work has passed to the house's master (or been refunded) before it is shown.
    from db import commissions
    order_notes, commission, orders = [], None, []
    if ctxt["subcat"] in commissions.COMMISSION_SHOPS:
        order_notes = commissions.settle(conn, ctxt, pid)
        commission = commissions.menu(conn, pid, ctxt)
        orders = commissions.orders_view(conn, pid, ctxt)
    till = int(ctxt["shop"].get("till", 0))
    till_band = ("full" if till >= 600 else "comfortable" if till >= 180
                 else "thin" if till > 0 else "empty")
    sellables = []
    # Garments are not wares until the buying epic (clothes-values review
    # decision 1): non-trade garments are not listed here, and _offer_for
    # refuses them (and worn arms) to sell(). Bought arms carry good_key.
    for r in _rows(conn, "MATCH (c:Character {id: $p})-[:OWNS_ITEM]->"
                         "(i:ItemNode) WHERE (" + outfit_store.not_garment("i") +
                         ' OR coalesce(i.blob, \'\') CONTAINS \'"good_key"\')'
                         " RETURN i.id, i.name, "
                         "coalesce(i.value, 0), i.blob", {"p": pid}):
        try:
            iblob = json.loads(r[3]) if r[3] else {}
        except Exception:
            iblob = {}
        lot_good, lot_n = _lot_of_blob(iblob)
        if lot_good:
            if ctxt["subcat"] != "Market" or (stall and stall.get("kind") != "warden"):
                continue
            prov = iblob.get("prov") if isinstance(iblob, dict) else None
            bought_county = prov.get("county") if isinstance(prov, dict) else None
            same_county = bool(
                bought_county and ctxt.get("county") and bought_county == ctxt.get("county")
            )
            # what the county's folk can truly pay (coin-conservation 2026-10-25; v2.19 B: the
            # market is theirs, the Count takes his dues out of the price)
            terms = {"lots": lot_n, "pay_d": 0, "to_stores": False} if same_county else \
                _lot_terms(conn, ctxt, pid, lot_good, lot_n)
            offer = int(terms["pay_d"]) - int(terms.get("dues_d") or 0)     # what reaches his purse
            refused = "bought at this market" if same_county else (
                "the townsfolk cannot pay for it just now" if terms["lots"] < 1 else None)
            sellables.append({
                "item_id": r[0],
                "name": r[1],
                "offer_d": 0 if (same_county or refused) else offer,
                "offer_s": None if (same_county or refused or terms["to_stores"]) else fm.fmt_lsd(offer),
                "price_d": 0 if (same_county or refused) else offer,
                "price_s": None if (same_county or refused or terms["to_stores"]) else fm.fmt_lsd(offer),
                "refused": refused,
                "to_stores": bool(terms["to_stores"]),
                "lots_taken": int(terms["lots"]),
                "lot": {"good": lot_good, "n": lot_n},
                "good_key": lot_good,
                "lots": lot_n,
                "bulk": True,
            })
            continue
        offer, why = _offer_for(conn, ctxt, r[0], r[1], int(r[2]), r[3], pid=pid, stall=stall)
        if offer is None and why is None:
            continue  # this counter has no use for it — not even a refusal
        if stall and stall.get("kind") == "visiting" and stall.get("keeper_cid") and offer and not why:
            v_bal = coin.balance(conn, (coin.CHAR, stall["keeper_cid"]))
            if v_bal <= 0:
                offer, why = 0, "the trader's purse is empty"
            else:
                offer = min(offer, v_bal)
        sellables.append({"item_id": r[0], "name": r[1],
                          "offer_d": offer or 0,
                          "offer_s": fm.fmt_lsd(offer) if offer else None,
                          "refused": why})
    stall_meta = None
    if stall:
        from db import market_crimes as _mc_st
        kcid = stall.get("keeper_cid")
        k_known = _keeper_named(conn, pid, {"cid": kcid}) if kcid else False
        checked = int((ctxt["blob"].get("stall_measures") or {}).get(stall["id"], -1)) == ctxt["day_ord"]
        stall_meta = {
            "id": stall["id"], "label": stall["label"], "kind": stall["kind"], "group": stall["group"],
            "keeper_cid": kcid, "keeper_name": (stall.get("keeper_name") if k_known else None) if kcid else None,
            "keeper_pronoun": stall.get("keeper_pronoun", "they"), "origin_county": stall.get("origin_county"),
            "origin_title_id": stall.get("origin_title_id"), "can_haggle": bool(stall.get("open") and kcid and kcid != pid),
            "can_inspect": bool(stall.get("open") and kcid and kcid != pid and not checked and _mc_st.can_inspect_measures(conn, pid)),
            "closed_reason": None if stall.get("open") else (mh or {}).get("closed_reason") or "This stall is shut.",
        }
    out = {
        "ok": True,
        "shop": {"id": structure_id, "name": ctxt["name"],
                 "sign": _visible_sign(conn, pid, structure_id, ctxt["subcat"], ctxt["name"], ctxt["master"]),
                 "subcat": ctxt["subcat"], "till_band": till_band,
                 "haggled": ctxt["haggle_buy"] != 1.0 or ctxt["haggle_sell"] != 1.0,
                 "can_round": ctxt["subcat"] in ("Tavern", "Inn")},
        "merchant": ({"id": ctxt["master"]["cid"], "name": _keeper_name(conn, pid, ctxt["master"]),
                      "known": _keeper_named(conn, pid, ctxt["master"])} if ctxt["master"] else None),
        "stall": stall_meta, "purse_d": purse, "purse_s": fm.fmt_lsd(purse),
        "goods": goods, "clothes": clothes, "commission": commission, "orders": orders,
        "order_notes": order_notes, "lots": bulk_lots, "bulk_goods": bulk_lots,
        "sellables": sellables, "buys_note": _buys_note(ctxt["subcat"], stall),
    }
    if mh is not None:
        out["market_hours"] = mh
    return out


get_shop_view = counter_view


def _buys_note(subcat, stall=None):
    classes = tc.STALL_BUYS.get(stall["group"]) if (stall and stall.get("group") in tc.STALL_BUYS) else (tc.BUYS.get(subcat) or set())
    return "Buys " + ", ".join(sorted(classes)) + " at less than it sells." if classes else "This counter buys nothing."


def is_fence(structure_id, subcat):
    """A tavern with a back door (M5) — h01-keyed per structure, forever."""
    return subcat in ("Tavern", "Inn") and \
        h01(f"fence|{structure_id}") < tc.FENCE_P


def garment_off_person(blob, pid):
    """True when a garment is NOT on the lord's person: kept in a chest in some room (a castle
    bedroom he is miles from) or carried by someone else (a page who is not here). Only a garment
    he wears (handled apart) or carries himself can be laid on a counter (review B5)."""
    if not outfit_store.is_garment(blob):
        return False
    if blob.get("kept") != outfit_store.CARRIED:
        return True
    return bool(blob.get("carrier")) and blob.get("carrier") != pid


def _offer_for(conn, ctxt, item_id, name, value, blob_raw, pid=None, stall=None):
    """(offer_pence, refusal_reason) — (None, None) means 'not shown'. `pid` is the seller: a
    garment must be on his person (garment_off_person) to be offered."""
    try:
        blob = json.loads(blob_raw) if blob_raw else {}
    except Exception:
        blob = {}
    if blob.get("kind") == "letter":
        return None, None  # letters are words, not wares
    if outfit_store.is_garment(blob) and not blob.get("good_key"):
        return None, None  # garments: not sellable until the buying epic
    if outfit_store.is_garment(blob) and blob.get("kept") == "worn":
        return None, None  # a bought arm on his back or belt: take it off first
    if pid and garment_off_person(blob, pid):
        return None, None  # in a chest back home, or on a page who is not here
    if blob.get("unsellable") or isinstance((blob.get("horse") or {}).get("hired"), dict):
        return None, None
    if _lot_of_blob(blob)[0]:
        return None, None  # bulk lots sell through sell_lot at a Market, never sell()
    good_key = blob.get("good_key")
    cls = tc.good_class(good_key) if good_key in tc.GOODS else None
    prov = blob.get("prov") or {}
    fence = is_fence(ctxt["structure_id"], ctxt["subcat"])
    if fence and value > 0:
        return max(1, int(round(int(value) * tc.FENCE_RATE))), None
    buys = tc.STALL_BUYS.get(stall["group"]) if (stall and stall.get("group") in tc.STALL_BUYS) else (tc.BUYS.get(ctxt["subcat"]) or set())
    if cls is None:
        is_book = blob.get("kind") == "book"
        stall_odd = stall and stall.get("kind") in ("warden", "peddler", "visiting")
        if (stall and not stall_odd) or (not stall and ctxt["subcat"] not in tc.NO_KEY_SELL_SUBCATS
                                         and not (is_book and ctxt["subcat"] in tc.BOOK_BUYER_SUBCATS)):
            return None, None
    elif cls not in buys:
        return None, None
    if prov.get("public"):
        return 0, "that one has a name on it — not at my counter"
    if value <= 0:
        return None, None
    offer = tc.sell_price(value, ctxt["county"], cls, ctxt["quarter_key"],
                          ctxt["wealth_mult"])
    if good_key in tc.RETAIL_OF or good_key in tc.MACRO_BACKING:
        offer = max(1, int(round(offer * _econ_price_mult(
            ctxt.get("econ"), ctxt.get("county"), good_key,
            day_ord=ctxt.get("day_ord")))))
    offer = max(1, int(round(offer * ctxt.get("haggle_sell", 1.0))))
    return offer, None


def _forget_in_last(conn, pid, item_id):
    """A garment he sold must not stay in his "Dress again" set (outfit.last): the one writer,
    outfit_store.wear, rewrites the record with that slot dropped and everything else as it was."""
    rec = outfit_store.load_outfit(conn, pid)
    last = (rec or {}).get("last")
    if not isinstance(last, dict):
        return
    kept = {s: i for s, i in last.items() if (i or {}).get("item_id") != item_id}
    if len(kept) == len(last):
        return
    outfit_store.wear(conn, pid, rec.get("worn") or {}, station=rec.get("station"),
                      tag=rec.get("tag"), band=rec.get("band"), last=kept or None)


def stand_round(conn, pid, structure_id):
    """Ale for the room (M5): 1d a head warms every commoner present —
    the cheapest 'money buys love, witnessed' in the game. Once a day."""
    ctxt = shop_of(conn, structure_id)
    if not ctxt or ctxt["subcat"] not in ("Tavern", "Inn"):
        return {"ok": False, "reason": "no taproom here"}
    if ctxt["frozen"]:
        return {"ok": False, "reason": ctxt["frozen"]}
    rounds = ctxt["blob"].setdefault("rounds", {})
    if int(rounds.get("day", -1)) == ctxt["day_ord"]:
        return {"ok": False, "reason": "you have stood the room its round today"}
    patrons = []
    for q in ("MATCH (c:Character)-[:LOCATED_IN]->(n:LocationNode {id: $id}) "
              "RETURN c.id, coalesce(c.is_noble, false)",
              "MATCH (n:LocationNode {id: $id})-[:CONTAINS*1..2]->"
              "(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
              "RETURN c.id, coalesce(c.is_noble, false)"):
        try:
            for r in _rows(conn, q, {"id": structure_id}):
                if r[0] != pid and not bool(r[1]):
                    patrons.append(r[0])
        except Exception:
            continue
    patrons = sorted(set(patrons))[:12]
    if not patrons:
        return {"ok": False, "reason": "the room stands empty"}
    cost = min(tc.ROUND_CAP_PENCE, tc.ROUND_PENCE_PER_HEAD * len(patrons))
    purse = int((_one(conn, "MATCH (c:Character {id: $p}) RETURN "
                            "coalesce(c.gold, 0)", {"p": pid}) or [0])[0])
    if purse < cost:
        return {"ok": False, "reason": "your purse cannot stand it"}
    coin.transfer(conn, ("char", pid), None, cost, "ale for the room")
    ctxt["shop"]["till"] = int(ctxt["shop"].get("till", 0)) + cost
    ctxt["blob"]["shop"] = ctxt["shop"]
    rounds["day"] = ctxt["day_ord"]
    ctxt["blob"]["rounds"] = rounds
    _save_blob(conn, structure_id, ctxt["blob"])
    for cid in patrons:
        _bump_opinion_trade(conn, cid, pid, tc.ROUND_OPINION)
    return {"ok": True, "heads": len(patrons), "cost_d": cost,
            "cost_s": fm.fmt_lsd(cost),
            "note": f"Ale for {len(patrons)} — there's a lord as knows us."}


def _bump_opinion_trade(conn, a_id, b_id, delta):
    try:
        row = _one(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->"
                         "(b:Character {id: $b}) RETURN r.score",
                   {"a": a_id, "b": b_id})
        if row is not None:
            new = max(-100, min(100, int(row[0] or 0) + delta))
            conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->"
                         "(b:Character {id: $b}) SET r.score = $s",
                         {"a": a_id, "b": b_id, "s": new})
        else:
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:OPINION_OF {score: $s}]->(b)",
                         {"a": a_id, "b": b_id, "s": delta})
    except Exception:
        pass


def buy_lot(conn, pid, structure_id, good_key, n=1, _ctxt=None):
    """Buy `n` lots (10 units a lot) of a bulk commodity from the county store
    at a Market counter, minting a lot ItemNode the way merchant_travel.mint_lot
    does."""
    ctxt = _ctxt or shop_of(conn, structure_id, lord_cid=pid)
    if not ctxt:
        return {"ok": False, "reason": "no counter here"}
    if ctxt["frozen"]:
        return {"ok": False, "reason": ctxt["frozen"]}
    if _ctxt is None:
        shut = _holy_shut(conn, ctxt) or _market_shut(conn, ctxt)
        if shut:
            return {"ok": False, "reason": shut}
    if ctxt["subcat"] != "Market":
        return {"ok": False, "reason": "only a market counter sells lots"}
    if good_key not in ec.GOODS or good_key not in tc.GOODS or tc.good_class(good_key) != tc.CLS_BULK:
        return {"ok": False, "reason": "that is not a bulk good"}
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = 0
    if n < 1:
        return {"ok": False, "reason": "a lot is at least one"}
    if carried_lots_count(conn, pid) + n > CARRY_LOTS_MAX:
        return {"ok": False, "reason": "Your wains are full."}
    econ_st = ctxt["econ"]
    county = ctxt["county"]
    if not county:
        return {"ok": False, "reason": "no county store here"}
    t_title = _county_title_of(conn, county)
    need_units = float(n * tc.LOT_UNITS)
    c_stock = (econ.county(econ_st, county).get("stock") or {})
    have_units = float(c_stock.get(good_key, 0.0) or 0.0)
    if have_units + 1e-9 < need_units:
        return {"ok": False, "reason": "sold out this week"}
    econ.take(econ_st, county, good_key, need_units)
    unit_d = econ.price_d(econ_st, county, good_key)
    price = max(1, int(round(need_units * unit_d * ctxt["haggle_buy"] * ctxt.get("gentry_mult", 1.0))))
    purse = int((_one(conn, "MATCH (c:Character {id: $p}) RETURN "
                            "coalesce(c.gold, 0)", {"p": pid}) or [0])[0])
    if purse < price:
        c_stock[good_key] = round(have_units, 2)
        econ._update_good_price(econ_st, county, good_key)
        return {"ok": False, "reason": "your purse cannot meet it"}

    # The county's store is its FOLK's (v2.19 B): the buyer pays them the price, the county's Count
    # title taking the market dues out of it (a lord buying in his own county keeps his dues); the
    # folk purse lives in the econ state, so it is paid before the save. Not a till.
    from db import merchant_travel as mt
    dues = mt.market_dues(price, mt.dues_mult(conn, mt._load_state(conn), t_title, county)) if t_title else 0
    paid = mt.folk_sell(conn, econ_st, county, t_title, price, dues, (coin.CHAR, pid),
                        key=None, day_ord=None, why="bought a lot at a market")
    if paid < price:
        c_stock[good_key] = round(have_units, 2)
        econ._update_good_price(econ_st, county, good_key)
        return {"ok": False, "reason": "your purse cannot meet it"}
    econ.save(conn, econ_st)

    item_id = f"item_{uuid.uuid4().hex[:12]}"
    value = int(n * tc.LOT_UNITS * tc.good_price(good_key))
    blob = {"good_key": good_key, "lot": {"good": good_key, "n": n},
            "prov": {"bought": structure_id, "county": county, "day": ctxt["day_ord"]}}
    name = f"{tc.good_name(good_key)}, {n} {'lot' if n == 1 else 'lots'}"
    conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, "
                 "bonus: '', blob: $b})",
                 {"id": item_id, "n": name, "v": value, "b": json.dumps(blob)})
    conn.execute("MATCH (c:Character {id: $p}), (i:ItemNode {id: $i}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)",
                 {"p": pid, "i": item_id})
    return {"ok": True, "paid_d": price, "paid_s": fm.fmt_lsd(price),
            "item_id": item_id, "good_key": good_key, "lots": n,
            "name": name, "value_d": value}


def _mint_bought_item(conn, pid, structure_id, good_key, day_ord):
    """Mint one bought catalog ItemNode (with wearable garment/jewellery or horse blob if applicable)."""
    if good_key == "provisions_day":
        return None, tc.good_name(good_key)
    item_id = f"item_{uuid.uuid4().hex[:12]}"
    blob_obj = {"good_key": good_key, "prov": {"bought": structure_id, "day": day_ord}}
    item_name = tc.good_name(good_key)
    if good_key == "riding_horse":
        try:
            from db import stables as _stables_buy
            has_pri = any(h.get("primary") for h in (_stables_buy.horses_of(conn, pid)
                                                     + _stables_buy.livery_of(conn, pid)))
            _stables_buy.stamp_horse_blob(blob_obj, item_id, breed="rouncy", primary=not has_pri)
        except Exception as exc:
            print(f"[stables] horse blob stamp skipped: {exc}")
    blob_raw = json.dumps(blob_obj)
    try:
        from db import arms as _arms_mod
        if good_key in _arms_mod.GOOD_TO_GARMENT:
            _named = good_key in _arms_mod.CLOTHES_GOODS or good_key in _arms_mod.JEWELLERY_GOODS
            if _named:
                from db import outfit_values as _OV, wardrobe as _wardrobe
                _wardrobe.ensure(conn, pid)
            blob_raw = _arms_mod.garment_blob_for_good(good_key, item_id, pid, structure_id=structure_id, day_ord=day_ord)
            if _named:
                _phrase = _OV.garment_phrase(json.loads(blob_raw).get("values") or {}, detail=True)
                if _phrase:
                    item_name = _phrase[0].upper() + _phrase[1:]
    except Exception as exc:
        print(f"[arms] garment blob for {good_key} skipped: {exc}")
    conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', blob: $b})",
                 {"id": item_id, "n": item_name, "v": tc.good_price(good_key), "b": blob_raw})
    conn.execute("MATCH (c:Character {id: $p}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)",
                 {"p": pid, "i": item_id})
    return item_id, item_name


def buy(conn, pid, structure_id, good_key, n=1, stall_id=None, keeper_cid=None):
    ctxt = shop_of(conn, structure_id, lord_cid=pid)
    if not ctxt:
        return {"ok": False, "reason": "no counter here"}
    if ctxt["frozen"]:
        return {"ok": False, "reason": ctxt["frozen"]}
    shut = _holy_shut(conn, ctxt) or _market_shut(conn, ctxt)
    if shut:
        return {"ok": False, "reason": shut}
    stall, _mh = _stall_state(conn, ctxt, stall_id, keeper_cid)
    if (st_why := _stall_closed_reason(stall, _mh, bool(stall_id or keeper_cid))):
        return {"ok": False, "reason": st_why}
    from db import clothes_shop
    if str(good_key).startswith(clothes_shop.SHELF_PREFIX):
        return clothes_shop.buy_garment(conn, pid, structure_id, good_key, ctxt, _save_blob)
    if good_key in ec.GOODS or (good_key in tc.GOODS and tc.good_class(good_key) == tc.CLS_BULK):
        if stall and stall.get("kind") != "warden":
            return {"ok": False, "reason": "only the market warden deals in wholesale lots"}
        return buy_lot(conn, pid, structure_id, good_key, n=n, _ctxt=ctxt)
    if stall and stall.get("kind") != "warden" and good_key not in (stall.get("goods") or ()):
        return {"ok": False, "reason": "this stall does not carry that"}
    from db import arms as _arms_jw
    if good_key in _arms_jw.JEWELLERY_GOODS:
        why = clothes_shop.refusal(_arms_jw.make_jewellery_instance(good_key), clothes_shop.buyer_caps(conn, pid))
        if why:
            return {"ok": False, "reason": why}
    purse = int((_one(conn, "MATCH (c:Character {id: $p}) RETURN coalesce(c.gold, 0)", {"p": pid}) or [0])[0])
    is_vis = bool(stall and stall.get("kind") == "visiting")
    mkt_keys = {k for k, _ in tc.SHOP_STOCK["Market"]} if ctxt["subcat"] == "Market" else set()
    use_bin = is_vis or bool(stall and stall.get("kind") in ("local", "peddler") and good_key not in mkt_keys)
    stock, md_extra, sbin, from_extra = ctxt["shop"].get("stock") or {}, _market_extra(ctxt), {}, False
    if use_bin:
        k_vis = stall.get("keeper_cid") if is_vis else None
        if (is_vis and not k_vis) or good_key not in (stall.get("goods") or ()):
            return {"ok": False, "reason": "this stall does not carry that"}
        tag = f"v:{k_vis}" if is_vis else stall["id"]
        sbin, _ = _stall_bin(ctxt, tag, stall["goods"] if is_vis else [k for k in stall["goods"] if k not in mkt_keys])
        if int(sbin.get(good_key, 0)) <= 0:
            return {"ok": False, "reason": "sold out today"}
    else:
        from_extra = int(md_extra.get(good_key, 0) or 0) > 0
        if not from_extra and int(stock.get(good_key, 0)) <= 0:
            return {"ok": False, "reason": "sold out this week"}
    price = _stall_price(ctxt, stall, good_key) if stall else max(1, int(round(_retail_list_price(ctxt, good_key) * ctxt["haggle_buy"])))
    if purse < price:
        return {"ok": False, "reason": "your purse cannot meet it"}
    if use_bin:
        sbin[good_key] = int(sbin[good_key]) - 1
    elif from_extra:
        md_extra[good_key] = int(md_extra[good_key]) - 1
    else:
        stock[good_key] = int(stock[good_key]) - 1
    if is_vis:
        _save_blob(conn, structure_id, ctxt["blob"])
        from db import merchant_travel as mt
        t_title = _county_title_of(conn, ctxt["county"])
        dues = mt.market_dues(price, mt.dues_mult(conn, mt._load_state(conn), t_title, ctxt["county"], econ_st=ctxt["econ"])) if t_title else 0
        if dues > 0 and t_title:
            coin.transfer(conn, (coin.CHAR, pid), (coin.TITLE, t_title), dues, mt.DUES_WHY)
        coin.transfer(conn, (coin.CHAR, pid), (coin.CHAR, stall["keeper_cid"]), price - dues, "bought from a visiting merchant")
    else:
        kcid = stall.get("keeper_cid") if (stall and stall.get("kind") in ("local", "peddler")) else None
        cut = (price * 18) // 100 if (kcid and kcid != pid) else 0
        till_part = price - cut
        ctxt["shop"]["till"] = int(ctxt["shop"].get("till", 0)) + till_part
        ctxt["blob"]["shop"] = ctxt["shop"]
        _save_blob(conn, structure_id, ctxt["blob"])
        if good_key in tc.RETAIL_OF and ctxt["county"]:
            with econ.mutate(conn) as _est:
                comm = _resolve_comm(_est, ctxt["county"], good_key)
                if comm:
                    per = float(tc.retail_units(good_key if comm == tc.RETAIL_OF[good_key] else comm))
                    econ.take(_est, ctxt["county"], comm, 1.0 / per)
        if cut > 0:
            coin.transfer(conn, (coin.CHAR, pid), (coin.CHAR, kcid), cut, "stallholder's share")
        if till_part > 0:
            coin.transfer(conn, (coin.CHAR, pid), None, till_part, "bought at a counter")
    item_id, item_name = _mint_bought_item(conn, pid, structure_id, good_key, ctxt["day_ord"])
    return {"ok": True, "paid_d": price, "paid_s": fm.fmt_lsd(price),
            "item_id": item_id, "good_key": good_key, "name": item_name}


def sell(conn, pid, structure_id, item_id, stall_id=None, keeper_cid=None):
    ctxt = shop_of(conn, structure_id)
    if not ctxt:
        return {"ok": False, "reason": "no counter here"}
    if ctxt["frozen"]:
        return {"ok": False, "reason": ctxt["frozen"]}
    shut = _holy_shut(conn, ctxt) or _market_shut(conn, ctxt)
    if shut:
        return {"ok": False, "reason": shut}
    stall, _mh = _stall_state(conn, ctxt, stall_id, keeper_cid)
    if (st_why := _stall_closed_reason(stall, _mh, bool(stall_id or keeper_cid))):
        return {"ok": False, "reason": st_why}
    row = _one(conn, "MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
                     "RETURN i.name, coalesce(i.value, 0), i.blob", {"p": pid, "i": item_id})
    if not row:
        return {"ok": False, "reason": "you do not hold that"}
    try:
        _sblob = json.loads(row[2]) if row[2] else {}
    except Exception:
        _sblob = {}
    if garment_off_person(_sblob, pid):
        return {"ok": False, "reason": "that is not on your person to sell"}
    if isinstance((_sblob.get("horse") or {}).get("hired"), dict):
        return {"ok": False, "reason": "a hired horse is not yours to sell"}
    offer, why = _offer_for(conn, ctxt, item_id, row[0], int(row[1]), row[2], pid=pid, stall=stall)
    if why or offer is None:
        return {"ok": False, "reason": why or "this counter has no use for it"}
    if stall and stall.get("kind") == "visiting" and stall.get("keeper_cid"):
        kcid = stall["keeper_cid"]
        pay = min(offer, coin.balance(conn, (coin.CHAR, kcid)))
        if pay <= 0:
            return {"ok": False, "reason": "the trader has no coin left to buy it"}
        coin.transfer(conn, (coin.CHAR, kcid), (coin.CHAR, pid), pay, "sold to a visiting merchant")
        conn.execute("MATCH (c:Character {id: $p})-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r", {"p": pid, "i": item_id})
        if outfit_store.is_garment(_sblob):
            _forget_in_last(conn, pid, item_id)
        if _sblob.get("good_key") in tc.GOODS:
            conn.execute("MATCH (i:ItemNode {id: $i}) OPTIONAL MATCH (i)-[r:ITEM_AT]->() DELETE r, i", {"i": item_id})
        else:
            conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": kcid, "i": item_id})
        return {"ok": True, "paid_d": pay, "paid_s": fm.fmt_lsd(pay),
                "note": f"Sold for {fm.fmt_lsd(pay)}{' (all the trader could spare)' if pay < offer else ''}."}
    till = int(ctxt["shop"].get("till", 0))
    pay = min(offer, till)
    if pay <= 0:
        return {"ok": False, "reason": "the till has no more coin this week"}

    ctxt["shop"]["till"] = till - pay
    try:
        blob = json.loads(row[2]) if row[2] else {}
    except Exception:
        blob = {}
    good_key = blob.get("good_key")
    if good_key in tc.GOODS:
        stock = ctxt["shop"].setdefault("stock", {})
        stock[good_key] = int(stock.get(good_key, 0)) + 1
    ctxt["blob"]["shop"] = ctxt["shop"]
    _save_blob(conn, structure_id, ctxt["blob"])
    if good_key in tc.RETAIL_OF and ctxt["county"]:
        with econ.mutate(conn) as _est:
            comm = _resolve_comm(_est, ctxt["county"], good_key)
            if comm:
                per = float(tc.retail_units(good_key if comm == tc.RETAIL_OF[good_key] else comm))
                econ.give(_est, ctxt["county"], comm, 1.0 / per)
    coin.transfer(conn, None, ("char", pid), pay, "sold at a counter")
    conn.execute("MATCH (c:Character {id: $p})-[r:OWNS_ITEM]->"
                 "(i:ItemNode {id: $i}) DELETE r", {"p": pid, "i": item_id})
    if outfit_store.is_garment(blob):
        _forget_in_last(conn, pid, item_id)
    if good_key in tc.GOODS:
        # Catalog goods dissolve into the abstract shelf stock.
        conn.execute("MATCH (i:ItemNode {id: $i}) "
                     "OPTIONAL MATCH (i)-[r:ITEM_AT]->() DELETE r, i",
                     {"i": item_id})
    elif ctxt["master"]:
        # Odd wares pass to the master's own keeping.
        conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) "
                     "CREATE (c)-[:OWNS_ITEM]->(i)",
                     {"c": ctxt["master"]["cid"], "i": item_id})
    short = " (the till ran short)" if pay < offer else ""
    return {"ok": True, "paid_d": pay, "paid_s": fm.fmt_lsd(pay),
            "note": f"Sold for {fm.fmt_lsd(pay)}{short}."}


def _lot_terms(conn, ctxt, pid, good, n):
    """What the market's wholesale buyer - the county's FOLK, whose store it is (v2.19 B) - will do
    with `n` lots of `good`: they pay the price the counter shows out of their buying power
    (merchant_travel.buying_power), the county's Count title taking the market dues out of it.
    -> {"lots": lots they take, "pay_d": pence they pay (the whole price), "dues_d": the title's
    share of it, "own": the seller holds the county's title (he is paid by his own folk and keeps
    the dues), "to_stores": always False now - no lot goes into a lord's store for no coin -
    "title": id|None}. Folk who cannot afford the whole lot take as many lots as they can pay for."""
    from db import merchant_travel as mt
    county = ctxt.get("county")
    title = _county_title_of(conn, county)
    if not county:
        return {"lots": 0, "pay_d": 0, "dues_d": 0, "own": False, "to_stores": False, "title": title}
    own = bool(title) and _holds_title(conn, pid, title)
    room = mt.buying_power(conn, None, county, econ_st=ctxt["econ"])
    k = int(n)
    while k >= 1 and _lot_offer_d(ctxt, good, k) > room:
        k -= 1
    if k < 1:
        return {"lots": 0, "pay_d": 0, "dues_d": 0, "own": own, "to_stores": False, "title": title}
    pay = _lot_offer_d(ctxt, good, k)
    dues = mt.market_dues(pay, mt.dues_mult(conn, mt._load_state(conn), title, county)) if title else 0
    return {"lots": k, "pay_d": pay, "dues_d": dues, "own": own, "to_stores": False, "title": title}


def sell_lot(conn, pid, structure_id, item_id):
    """Sell a lot of bulk goods at a Market counter:
    LOT_UNITS * n * econ.price_d(county) * haggle_sell, paid by the county's FOLK, whose store it is
    (v2.19 B), the county's Count title taking the market dues out of it; the goods go into the
    county store. Folk who cannot pay for all of it buy what they can afford and the rest stays
    with the seller. A lord selling in his OWN county is paid by his own folk and keeps the dues."""
    ctxt = shop_of(conn, structure_id)
    if not ctxt:
        return {"ok": False, "reason": "no counter here"}
    if ctxt["frozen"]:
        return {"ok": False, "reason": ctxt["frozen"]}
    shut = _holy_shut(conn, ctxt) or _market_shut(conn, ctxt)
    if shut:
        return {"ok": False, "reason": shut}
    if ctxt["subcat"] != "Market":
        return {"ok": False, "reason": "only a market counter takes a lot"}
    row = _one(conn, "MATCH (c:Character {id: $p})-[:OWNS_ITEM]->"
                     "(i:ItemNode {id: $i}) RETURN i.blob", {"p": pid, "i": item_id})
    if not row:
        return {"ok": False, "reason": "you do not hold that"}
    try:
        blob = json.loads(row[0]) if row[0] else {}
    except Exception:
        blob = {}
    good, n = _lot_of_blob(blob)
    if not good or n < 1:
        return {"ok": False, "reason": "that is not a lot of goods"}
    prov = blob.get("prov") if isinstance(blob, dict) else None
    bought_county = prov.get("county") if isinstance(prov, dict) else None
    if bought_county and ctxt.get("county") and bought_county == ctxt.get("county"):
        return {"ok": False, "reason": "bought at this market"}
    offer = _lot_offer_d(ctxt, good, n)
    terms = _lot_terms(conn, ctxt, pid, good, n)
    if terms["lots"] < 1:
        if not ctxt.get("county"):
            return {"ok": False, "reason": "no buyer here"}
        return {"ok": False, "reason": "the townsfolk cannot pay for it just now"}
    sold = int(terms["lots"])
    from db import merchant_travel as mt
    econ_st = ctxt["econ"]
    paid = mt.folk_buy(conn, econ_st, ctxt["county"], terms["title"], terms["pay_d"], terms["dues_d"],
                       (coin.CHAR, pid), key=None, day_ord=None, why="a lot sold at a market")
    if paid <= 0:
        return {"ok": False, "reason": "the townsfolk cannot pay for it just now"}
    pay = int(terms["pay_d"]) - int(terms["dues_d"])        # what reached the seller's purse
    econ.give(econ_st, ctxt["county"], good, sold * tc.LOT_UNITS)
    econ.save(conn, econ_st)
    left = int(n) - sold
    if left >= 1:
        update_lot_item(conn, pid, item_id, left)
    else:
        conn.execute("MATCH (c:Character {id: $p})-[r:OWNS_ITEM]->"
                     "(i:ItemNode {id: $i}) DELETE r", {"p": pid, "i": item_id})
        conn.execute("MATCH (i:ItemNode {id: $i}) "
                     "OPTIONAL MATCH (i)-[r:ITEM_AT]->() DELETE r, i", {"i": item_id})
    dues_s = fm.fmt_lsd(int(terms["dues_d"])) if int(terms["dues_d"]) > 0 else ""
    if left >= 1:
        note = (f"Sold {sold} of {n} lots for {fm.fmt_lsd(pay)}; the townsfolk could pay "
                f"for no more, and {left} {'lot stays' if left == 1 else 'lots stay'} with you.")
    else:
        note = f"Sold for {fm.fmt_lsd(pay)}."
    if dues_s:
        note += (f" Your own market dues of {dues_s} went to your chest." if terms["own"]
                 else f" The market dues, {dues_s}, went to the county's lord.")
    return {"ok": True, "paid_d": pay, "paid_s": fm.fmt_lsd(pay),
            "offer_d": offer, "good_key": good, "lots": sold, "lots_left": left,
            "units": sold * tc.LOT_UNITS, "to_stores": bool(terms["to_stores"]),
            "note": note}


# ---------------------------------------------------------------------------
# Haggling — the challenge system's hands at the counter
# ---------------------------------------------------------------------------

def _is_wild_yard(conn, room_id):
    """The outdoor yard room a hosted open-country landmark carries (`<structure>_wild`,
    room_role 'wild', open_country.ensure_landmark_host): the Structure CONTAINS it, but standing in
    it is standing OUTSIDE the building - never inside the shop."""
    if not room_id:
        return False
    if str(room_id).endswith("_wild"):
        return True
    row = _one(conn, "MATCH (n:LocationNode {id: $id}) RETURN n.blob", {"id": room_id})
    try:
        return bool(row and row[0] and (json.loads(row[0]) or {}).get("room_role") == "wild")
    except Exception:
        return False


def _structure_of_room(conn, room_id):
    """The Structure this room belongs to (or the room itself if it IS one). None for a landmark's
    outdoor `_wild` yard (Q4: the yard of a county mill is not inside the shop)."""
    row = _one(conn, "MATCH (n:LocationNode {id: $id}) RETURN n.type",
               {"id": room_id})
    if row and row[0] == "Structure":
        return room_id
    if _is_wild_yard(conn, room_id):
        return None
    row = _one(conn, "MATCH (s:LocationNode)-[:CONTAINS]->"
                     "(n:LocationNode {id: $id}) "
                     "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1",
               {"id": room_id})
    return row[0] if row else None


def _counter_blob(conn, structure_id):
    """(name, title, blob) of a Structure that keeps a counter, else None. Read-only: never
    seeds the shop (shop_of does that on the first real look at the counter)."""
    row = _one(conn, "MATCH (n:LocationNode {id: $id}) WHERE n.type = 'Structure' "
                     "RETURN n.name, n.title, n.blob", {"id": structure_id})
    if not row:
        return None
    try:
        blob = json.loads(row[2]) if row[2] else {}
    except Exception:
        blob = {}
    if not isinstance(blob, dict) or (blob.get("charter_subcategory") or "") not in tc.SHOP_STOCK:
        return None
    if blob.get("kind") and not blob.get("parent_settlement_id") \
            and not _county_mill_county(conn, blob, structure_id):
        return None                     # a wilderness landmark's "Farmstead" (see shop_of)
    return row[0], row[1], blob


def room_shop(conn, room_id, pid=None):
    """SHOPPING HAPPENS INSIDE THE SHOP (user 11-11): the counter of the building the lord stands
    in, for the room payload — {structure_id, name, sign, subcat, keeper: {id, name, gender} |
    None, shut: sentence | None}, or None outside a shop. Read-only (no seeding, no restock):
    the counter itself is read through counter_view when he opens it."""
    sid = _structure_of_room(conn, room_id) if room_id else None
    got = _counter_blob(conn, sid) if sid else None
    kind = None
    if not got and sid:
        # A BARBER keeps no counter but sells a service inside his shop (bugs/triaged/20261120-
        # 220110-...-change-my-hai): the same payload, `kind: "barber"`, so the client offers the
        # cut (never the wares) with its keeper; main.py's room payload needs no change.
        row = _one(conn, "MATCH (n:LocationNode {id: $id}) WHERE n.type = 'Structure' "
                         "RETURN n.name, n.title, n.blob", {"id": sid})
        try:
            b = json.loads(row[2]) if row and row[2] else {}
        except Exception:
            b = {}
        if isinstance(b, dict) and b.get("charter_subcategory") == "Barber-Surgeon":
            got, kind = (row[0], row[1], b), "barber"
    if not got:
        return None
    name, title, blob = got
    subcat = blob.get("charter_subcategory") or ""
    if subcat in COUNTY_MILL_SUBCATS:
        master = _master_of(conn, sid, subcat, free_on_day=_today(conn).toordinal())
        if not master:
            return None
    else:
        master = _master_of(conn, sid, subcat)
    if pid is None:     # main.py's room payload passes no pid: the lord is the one who stands here
        try:
            from db import passage as _passage
            pid = _passage.player_id(conn)
            if not pid:
                pr = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                                "RETURN c.id ORDER BY c.id LIMIT 1")
                pid = pr[0] if pr else None
        except Exception:
            pid = None
    keeper = None
    if master:
        g = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.gender", {"c": master["cid"]})
        keeper = {"id": master["cid"],
                  "name": _keeper_name(conn, pid, master) if pid else master["name"],
                  "known": _keeper_named(conn, pid, master) if pid else True,
                  "gender": (g[0] if g else None)}
    shut = tc.trade_frozen(conn, blob.get("parent_settlement_id") or sid)
    if not shut:
        try:
            shut = _holy_shut(conn, {"subcat": subcat, "master": master, "structure_id": sid,
                                     "name": name})
        except Exception:
            shut = None
    if not shut and subcat in MARKET_SUBCATS:
        try:
            shut = _market_shut(conn, {"subcat": subcat, "structure_id": sid})
        except Exception:
            shut = None
    if kind == "barber" and not shut:
        # A barber abed (night, or he sleeps) shuts the shop, so the parley bar's "Have my hair
        # cut" disables rather than opening a window that refuses (diff review N7/C12).
        try:
            from db import town_services
            shut = town_services.barber_abed(conn, master["cid"] if master else None) or None
        except Exception:
            shut = None
    out = {"structure_id": sid, "name": name,
           "sign": _visible_sign(conn, pid, sid, subcat, name, master, raw_sign=title),
           "subcat": subcat, "keeper": keeper, "shut": shut}
    if kind:
        out["kind"] = kind
    return out


def _ancestry(conn, node_id, max_hops=8):
    """The CONTAINS chain leaf->root, the node itself first (move_engine.ancestry on this conn)."""
    chain, cur = [], node_id
    while cur and cur not in chain and len(chain) < max_hops:
        chain.append(cur)
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
                        "RETURN p.id ORDER BY p.id LIMIT 1", {"id": cur})
        cur = up[0] if up else None
    return chain


MARKET_SUBCATS = frozenset({"Market"})
_MARKET_SHUT_CARD = "The market stalls are shut until morning."
# (the talk must know the stalls are shut out of market hours, as it knows the day of rest)
_MARKET_SHUT_FACT = "NOW the market is shut: you do no trade until it opens again in the morning."


def _market_shut(conn, ctxt):
    """Card/panel narration sentence when an open-air Market counter is outside
    its seasonal daylight hours (market_stalls.market_hours_for -> world_clock.market_hours)."""
    if not ctxt or ctxt.get("subcat") not in MARKET_SUBCATS:
        return None
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    g_date = row[0] if row and row[0] else None
    if hasattr(g_date, "date"):
        g_date = g_date.date()
    minute = 480 if (not row or row[1] is None) else int(row[1]) % 1440
    from db import market_stalls as _ms_mh, town_fair as _tf_ms
    town = _market_town_of(conn, ctxt.get("structure_id"))
    is_fair = False
    if town and g_date:
        try:
            is_fair = bool(_tf_ms.fair_on(conn, town, g_date))
        except Exception:
            is_fair = False
    mh = _ms_mh.market_hours_for(g_date, is_fair=is_fair)
    if minute < mh["open_min"] or minute >= mh["close_min"]:
        return f"The market stalls are shut — opens at {mh['open_label']}."
    return None


def _market_town_of(conn, structure_id):
    """Parent Settlement/Village of a Market Structure, else None."""
    got = _counter_blob(conn, structure_id) if structure_id else None
    if not got or (got[2].get("charter_subcategory") or "") not in MARKET_SUBCATS:
        return None
    town = got[2].get("parent_settlement_id")
    if not town:
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(n:LocationNode {id: $id}) "
                        "RETURN p.id ORDER BY p.id LIMIT 1", {"id": structure_id})
        town = up[0] if up else None
    return town or None


def _lord_at_market_ring(conn, town_id, *, pid=None, master_cid=None, spot=None):
    """Is the lord standing ON `town_id` (his live node is `town_id` or on its
    grounds) AND at its market ring (his live street pose on/near the Market lot
    via StreetPlan.on_market, or within earshot of `master_cid` at the market)?
    A pose whose `ref` names another room/fort/town is never at the market.
    Returns True unplaced ONLY when on `town_id` with no pose pinned yet (or a
    town/village with no market lot rect)."""
    if not town_id:
        return False
    if pid is None:
        try:
            pr = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                            "RETURN p.id ORDER BY p.id LIMIT 1")
            pid = pr[0] if pr else None
        except Exception:
            pid = None
    lord_loc = spot
    if lord_loc is None and pid:
        try:
            import mainref as _mr_mr
            _m_mr = _mr_mr.live_main()
            if _m_mr is not None:
                lord_loc = (_m_mr.character_locations or {}).get(pid)
        except Exception:
            lord_loc = None
        if not lord_loc:
            _lr = _one(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
                             "RETURN l.id ORDER BY l.id LIMIT 1", {"p": pid})
            lord_loc = _lr[0] if _lr else None
    if lord_loc != town_id:
        _on_t = False
        if lord_loc:
            try:
                import move_engine as _me_mr
                if _me_mr._conn is not None:
                    _on_t = _me_mr.on_grounds(lord_loc, town_id)
            except Exception:
                _on_t = False
            if not _on_t:
                _s_mr = _structure_of_room(conn, lord_loc)
                if _s_mr and _market_town_of(conn, _s_mr) == town_id:
                    _on_t = True
        if not _on_t:
            return False
    pose = None
    if pid:
        try:
            from db import pose_store as _ps_mr
            pose = _ps_mr.get_pose(conn, pid)
        except Exception:
            pose = None
    if isinstance(pose, dict) and pose:
        if (pose.get("ref") != town_id
                or not isinstance(pose.get("x"), (int, float))
                or not isinstance(pose.get("z"), (int, float))):
            return False
    else:
        return True
    px, pz = float(pose["x"]), float(pose["z"])
    try:
        from db import generate_on_demand as _god_mr
        from db import street_crowd as _sc_mr
        lay = _god_mr.load_cached_layout(town_id)
        if not lay:
            return True
        plan = _sc_mr.plan_for(town_id, lay)
    except Exception:
        return True
    if plan.market is None:
        return True
    if plan.on_market(px, pz):
        return True
    try:
        from db import drama_engine as _de_mr, earshot as _ear_mr
        spots = _ear_mr._fresh(town_id, int(_de_mr.now_abs(conn)))
        if spots and master_cid and master_cid in spots:
            sx, sz = spots[master_cid][0], spots[master_cid][1]
            if (math.hypot(px - sx, pz - sz) <= _ear_mr.HEARD_M
                    and plan.on_market(sx, sz, reach=8.0)):
                return True
    except Exception:
        pass
    return False


def _street_market_for(conn, node_id, *, pid=None, master_cid=None):
    """When `node_id` is a Settlement/Village and the lord stands at its market ring,
    return that town's Market Structure id; else None."""
    if not node_id:
        return None
    row = _one(conn, "MATCH (n:LocationNode {id: $id}) RETURN n.type", {"id": node_id})
    if not row or row[0] not in ("Settlement", "Village"):
        return None
    from db import merchant_travel as _mt_sm
    msid = _mt_sm.market_structure_of(conn, node_id)
    if not msid:
        return None
    if not _lord_at_market_ring(conn, node_id, pid=pid, master_cid=master_cid):
        return None
    return msid


def lord_at_counter(conn, structure_id, spot):
    """Does the lord, standing at `spot`, stand at this counter? Inside the Structure itself or a
    room it CONTAINS; for a Market (its stalls stand in the street) also on the street of the town
    that holds it — the town node or below it, never inside another building of it — while his
    live street position is at the market ring or beside its keeper."""
    if not spot or not structure_id:
        return False
    chain = _ancestry(conn, spot)
    if structure_id in chain:
        # the outdoor yard of a hosted landmark sits under its Structure but is not inside it
        return not any(_is_wild_yard(conn, n) for n in chain[:chain.index(structure_id)])
    town = _market_town_of(conn, structure_id)
    if not town or town not in chain:
        return False
    # On the street: no Structure between him and the town.
    for node in chain[:chain.index(town)]:
        t = _one(conn, "MATCH (n:LocationNode {id: $id}) RETURN n.type", {"id": node})
        if t and t[0] == "Structure":
            return False
    got = _counter_blob(conn, structure_id)
    sub = (got[2].get("charter_subcategory") or "") if got else ""
    mcid = (_master_of(conn, structure_id, sub) or {}).get("cid") if sub else None
    return _lord_at_market_ring(conn, town, master_cid=mcid, spot=spot)


def _haggle_ctxt(conn, player_room, master_cid):
    """Shop context when `player_room` stands at an open counter kept by `master_cid`,
    or at an open Market ring beside any active stallholder or visiting merchant."""
    if not player_room or not master_cid:
        return None
    sid = _structure_of_room(conn, player_room)
    if not sid:
        sid = _street_market_for(conn, player_room, master_cid=master_cid)
    else:
        _mtown = _market_town_of(conn, sid)
        if _mtown and not _lord_at_market_ring(conn, _mtown, master_cid=master_cid, spot=player_room):
            sid = None
    if not sid:
        return None
    ctxt = shop_of(conn, sid)
    if not ctxt or ctxt["frozen"] or _holy_shut(conn, ctxt) or _market_shut(conn, ctxt):
        return None
    if ctxt["master"] and ctxt["master"]["cid"] == master_cid:
        return ctxt
    if ctxt["subcat"] == "Market":
        from db import market_stalls as _ms_hg, merchant_stay as _mst_hg
        st = _ms_hg.stall_for_keeper(_ms_hg.resolve_market_stalls(conn, ctxt["settlement"], sid).get("stalls"), master_cid)
        stay = _mst_hg.stay_of(ctxt.get("econ"), master_cid)
        if (st and st.get("open")) or (stay and stay.get("dst_sid") == ctxt["settlement"]):
            ctxt["_stall_haggle_cid"] = master_cid
            return ctxt
    return None


def can_haggle(conn, player_room, master_cid=None, *, keeper_cid=None):
    """True when `player_room` stands at an open counter or market stall kept by `master_cid`."""
    return _haggle_ctxt(conn, player_room, keeper_cid or master_cid) is not None


def note_haggle(conn, player_room, master_cid, band, *, keeper_cid=None):
    """Updates today's price factor for the shop or per-stall keeper (sibling blob['stall_haggle'])."""
    ctxt = _haggle_ctxt(conn, player_room, keeper_cid or master_cid)
    if not ctxt:
        return None
    sid, day_ord = ctxt["structure_id"], ctxt["day_ord"]
    fac = tc.HAGGLE_FACTORS.get(band) or tc.HAGGLE_FACTORS["partial_failure"]
    entry = {"day": day_ord, "buy": fac["buy"], "sell": fac["sell"]}
    if (scid := ctxt.get("_stall_haggle_cid")):
        sh = {k: v for k, v in (ctxt["blob"].get("stall_haggle") or {}).items()
              if isinstance(v, dict) and int(v.get("day", -1)) == day_ord}
        if scid in sh:
            return "the day's price already stands"
        sh[scid] = entry
        ctxt["blob"]["stall_haggle"] = sh
    else:
        if int((ctxt["shop"].get("haggle") or {}).get("day", -1)) == day_ord:
            return "the day's price already stands"
        ctxt["shop"]["haggle"] = entry
        ctxt["blob"]["shop"] = ctxt["shop"]
    _save_blob(conn, sid, ctxt["blob"])
    return f"haggle {band}: buy x{fac['buy']}, sell x{fac['sell']} today"


def stall_facts_for(conn, cid, settlement_id, g_date, minute) -> str:
    """Compact <=2 short-sentence YOUR STALL prompt block for an active stallholder, else ''."""
    if not cid or not settlement_id:
        return ""
    from db import market_stalls as _ms_sf, merchant_stay as _mst_sf, merchant_travel as _mt_sf
    pack = _ms_sf.resolve_market_stalls(conn, settlement_id, _mt_sf.market_structure_of(conn, settlement_id), g_date, minute)
    stall = _ms_sf.stall_for_keeper(pack.get("stalls"), cid)
    return _ms_sf.stall_facts_text(conn, stall, settlement_id, _mst_sf.county_of(conn, settlement_id), g_date) if stall and stall.get("open") else ""


# ---------------------------------------------------------------------------
# The shop-master FACTS block (≤3 clipped lines, scene-scoped)
# ---------------------------------------------------------------------------

def _shut_shop_away(conn, npc_cid, here_sid):
    """A keeper met AWAY from his counter (the street, the church door) on his holy day: the
    one fact that his shop is shut today, so he does not offer to sell (review 11-10). [] on an
    open day, for a soul who keeps no shop, or when he stands in it (master_facts' own path).
    One anchor read; shop_of only when that anchor is a counter kind."""
    try:
        row = None
        if _wp is not None:
            wp_id = _wp.workplace_of(conn, npc_cid)
            if wp_id:
                row = _one(conn, "MATCH (n:LocationNode {id: $id}) WHERE n.type = 'Structure' "
                                 "RETURN n.id, n.blob", {"id": wp_id})
        if not row:
            row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(n:LocationNode) "
                             "WHERE n.type = 'Structure' RETURN n.id, n.blob ORDER BY n.id LIMIT 1",
                       {"c": npc_cid})
        if not row or row[0] == here_sid:
            return []
        sub = (json.loads(row[1]) if row[1] else {}).get("charter_subcategory")
        if sub not in tc.SHOP_STOCK:
            return []
        ctxt = shop_of(conn, row[0])
        if not ctxt or not ctxt["master"] or ctxt["master"]["cid"] != npc_cid:
            return []
        shut = _holy_shut(conn, ctxt)
        if not shut:
            return []
        if "holy day" in shut:
            return ["YOUR SHOP: TODAY is your faith's holy day: your shop is shut and you do no trade until tomorrow."[:140]]
        return ["YOUR SHOP: NOW is the hour of your faith's office: your shop is shut until it is over."[:140]]
    except Exception:
        return []


def master_facts(conn, npc_cid, npc_room):
    """Lines for the dialogue prompt when the parley partner keeps the shop
    they stand in (or keeps the town's open-air Market while the lord stands at
    the market ring). Empty list otherwise — absence is the rule.
    Reading master_facts NEVER drains the county store."""
    if not npc_room:
        return []
    # (review 2026-11-12) the lord at the counter is passed to shop_of: the keeper's
    # quoted prices are the counter's (the gentry mark-up he sees on the TradePanel),
    # not the commoner's
    _pid = None
    try:
        _pr = conn.execute("MATCH (p:Character) WHERE 'Player' IN p.roles "
                           "RETURN p.id ORDER BY p.id LIMIT 1")
        _pid = _pr.get_next()[0] if _pr.has_next() else None
    except Exception as e:
        print(f"[trade] master_facts lord read skipped: {e}")
    sid = _structure_of_room(conn, npc_room)
    if not sid:
        sid = _street_market_for(conn, npc_room, pid=_pid, master_cid=npc_cid)
    else:
        _mtown = _market_town_of(conn, sid)
        if _mtown and not _lord_at_market_ring(conn, _mtown, pid=_pid, master_cid=npc_cid):
            sid = None
    if not sid:
        return _shut_shop_away(conn, npc_cid, None)
    ctxt = shop_of(conn, sid, lord_cid=_pid)
    if not ctxt or not ctxt["master"] or ctxt["master"]["cid"] != npc_cid:
        return _shut_shop_away(conn, npc_cid, sid)
    till = int(ctxt["shop"].get("till", 0))
    till_band = ("full" if till >= 600 else "comfortable" if till >= 180
                 else "thin" if till > 0 else "empty")
    tops = []
    for key, _n in tc.SHOP_STOCK[ctxt["subcat"]][:6]:
        price = _retail_list_price(ctxt, key)
        tops.append(f"{tc.good_name(key)} {fm.fmt_lsd(price)}")
    # THE DAY OF REST (WP-H): on his faith's day (or its office hour) the counter is shut, and the
    # talk must know it, or he offers to sell what the counter will refuse.
    shut = ctxt["frozen"] or _holy_shut(conn, ctxt)
    mshut = None if shut else _market_shut(conn, ctxt)
    if ctxt["frozen"]:
        trade_line = "NOW the town is under siege: the shutters are barred and you do no trade."
    elif shut and "holy day" in shut:
        trade_line = "TODAY is your faith's holy day: the shop is shut and you do no trade until tomorrow."
    elif shut:
        trade_line = "NOW is the hour of your faith's office: the shop is shut until it is over."
    elif mshut:
        trade_line = _MARKET_SHUT_FACT
    else:
        trade_line = "Trade settles at the counter; you may talk prices, quality, and who has been buying."
    lines = [f"YOUR SHOP: You keep {ctxt['name']}. The till is {till_band} this week."[:140]]
    if not shut and not mshut:
        lines.append(("FOR SALE: " + "; ".join(tops))[:140])   # nothing is for sale while shut
    lines.append(trade_line[:140])
    # HIS ORDERS WITH YOU (Living Towns WP-C): a maker knows the work the lord
    # has ordered at his bench, so the talk agrees with the counter.
    # PROMPT TEXT - orchestrator owns wording
    try:
        from db import commissions as _cm
        for _o in (_cm.orders_view(conn, _pid, ctxt) if _pid else [])[:2]:
            if _o["ready"]:
                _when = "finished and waiting for him"
            elif _o.get("minutes_left") is not None:
                # a key copy is an hour's work: by the minute, never "0 days"
                _ml = int(_o["minutes_left"])
                _when = (f"to be ready in {_ml} minute{'' if _ml == 1 else 's'}" if _ml < 120
                         else f"to be ready in {_ml // 60} hours")
            else:
                _when = (f"to be ready in {_o['days_left']} day"
                         f"{'' if _o['days_left'] == 1 else 's'}")
            lines.append((f"THE LORD'S ORDER AT YOUR BENCH: {_o['phrase']}, {_when}; "
                          f"{_o['owed_s']} still owed on it."))     # no cap: a garment's phrase is long
    except Exception as e:
        print(f"[trade] master's order lines skipped: {e}")
    if is_fence(ctxt["structure_id"], ctxt["subcat"]):
        lines.append("You quietly buy what honest counters refuse — coin "
                     "for goods, no questions. You never SAY so plainly."[:140])
    return lines
