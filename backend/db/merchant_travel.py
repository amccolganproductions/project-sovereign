"""
merchant_travel.py — Commodities v3 (P4a): real merchant souls, margin-ranked
trains, county store cargo, and road movement.

Where the facts live:
  * the train: a row of GameState.journeys of kind "merchant_run" (outbound,
    carrying cargo) or "merchant_return" (homebound, empty cargo), led by a
    real Merchant Character node (roles ["Resident", "Merchant"]) minted on
    first need into his home Settlement and recorded in
    GameState.econ_state["merchants"][settlement_id];
  * the cargo: taken from the origin county store (db/econ.py take) at spawn
    and given to the destination county store (db/econ.py give) on arrival;
  * the realm's cursors, the log and the pending dues: keys of finance_state
    (train_cursor, train_week, train_noroute, train_log, train_dues, tidings);
  * the static map (terrain flags, county road hops, each county's market
    settlement) is built ONCE per boot and cached on this module.
"""
import copy
import datetime
import json
import math
import sys
import uuid
import zlib
from collections import OrderedDict, deque

from db import econ
from db import econ_catalog as ec
from db import finance_model as fm
from db import placeholder_generator as pg
from db import purse
from db import religion as rel
from db import tolls
from db import trade_catalog as tc
from db import trade_engine as te

KIND = "merchant_run"
RETURN_KIND = "merchant_return"
MERCHANT_KINDS = (KIND, RETURN_KIND)
PILGRIM_KIND = "pilgrimage_run"
PILGRIM_RETURN_KIND = "pilgrimage_return"
KIN_VISIT_KIND = "kin_visit_run"
KIN_VISIT_RETURN_KIND = "kin_visit_return"
TRIP_KINDS = (PILGRIM_KIND, PILGRIM_RETURN_KIND, KIN_VISIT_KIND, KIN_VISIT_RETURN_KIND)
ALL_ROAD_KINDS = MERCHANT_KINDS + TRIP_KINDS
MAX_PILGRIMS = 12              # realm-wide cap on active pilgrimage trips + staying pilgrims
TRAIN_NAME = "A merchant train"
MAX_TRAINS = 6                 # the FLOOR of the active merchant_run cap (merchant_return is never counted); see train_cap
TRAIN_COUNTIES_PER = 3         # scarcity v2.3: one live train per this many counties (cap = max(MAX_TRAINS, counties // 3))
SPAWN_COUNTIES_PER = 6         # scarcity v2.3: the weekly quota is 1 + counties // 6 (was // 12): it rises with the cap
LOTS_MIN, LOTS_MAX = 3, 10     # scarcity v2.3: a margin-ranked train carries 3..10 lots (was 1..3)
LOTS_FULL_MARGIN = 1.0         # a margin this multiple of the origin price fills a train; less, a smaller one
SPONSOR_MIN_MARGIN = 0.10      # scarcity v2.3: an NPC ruler sponsors a run only if its margin is this share of the origin price
LOT_UNITS = 10                 # a lot is ten sacks / barrels / loads
TRAIN_DEPART_MINUTE = 480      # trains set out at eight; never the live clock (replay)
TRAIN_RISK_MULT = 0.5          # a train in company: half a lone party's per-leg odds
DUES_DIVISOR = 10              # a Count's market dues: a tenth of every sale at his county's market (market_dues)
CHARTER_DUES_MULT = 1.5        # a chartered market (works.built.market_charter) takes half as much again: 15% (v2.19 G)
# Trade pays its way (user, 10-25: "capping the dues is not a natural solution"): no coin is minted by
# a train. The merchant BUYS the cargo from the origin county's folk with his own purse; the
# destination county's folk BUY it from him, and each county's Count takes his market dues (v2.19 B:
# the market belongs to its folk). The only coin trade adds is the one-time working stake a new
# merchant soul starts with.
MERCHANT_STAKE_D = 600         # a newly minted merchant's working stake: ~2-3 lots at base price. TUNE.
MERCHANT_RUIN_D = 100          # a home-staying merchant holding less than this is ruined: he leaves the road
                               # (his roster slot is freed for a fresh soul with a stake; bounded by souls)
TRADE_BUY_SHARE = 0.25         # of what its folk hold above their reserve, what a county will lay out on the market
                               # at any one time (a train can never empty the commons). TUNE.
ESCORT_MAX = 12                # men a lord may put on one train
LOG_KEEP = 40
TIDINGS_KEEP = 6               # the plan's cap on finance_state.tidings
WINDOW_DAYS = 30               # "this month" in the book: a rolling month
TOWN_MERCHANT_CAP = 2
CITY_MERCHANT_CAP = 3

_TERRAIN = ("has_river", "has_sea", "has_mountain", "has_forest", "has_plains",
            "on_hills")
_BULK = tuple(sorted(ec.GOODS))
_ROAD_WORDS = {"kings": "king's road", "local": "country road",
               "mountain": "pass", "mixed": "road", "offroad": "track"}
_GOOD_WORD = {k: v[0] for k, v in ec.GOODS.items()}


def h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _good_word(good):
    if good in ec.GOODS:
        return ec.GOODS[good][0]
    return _GOOD_WORD.get(good) or tc.good_name(good)


def _good_price(good):
    if good in ec.GOODS:
        return int(ec.GOODS[good][1])
    return int(tc.good_price(good))


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _loads(raw):
    try:
        v = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}
    return v if isinstance(v, dict) else {}


def _ensure(state):
    state.setdefault("train_cursor", 0)
    state.setdefault("train_week", -1)
    state.setdefault("train_noroute", {})
    state.setdefault("train_log", [])
    state.setdefault("train_dues", [])
    state.setdefault("tidings", [])
    return state


def _active_econ(conn, econ_st=None):
    """Return (econ_dict, should_save). If `econ_st` is passed in, use it directly
    and let the caller save; if an enclosing finance_engine.daily_pass /
    finance_sweep frame already holds a live `econ` dict, share that dict so
    daily_step / produce_of_county never issue redundant Kuzu reads or clobber
    in-flight state; otherwise load and seed via db/econ.py."""
    if isinstance(econ_st, dict):
        if not int(econ_st.get("seeded_day") or 0) or not econ_st.get("counties"):
            econ.ensure_seeded(conn, econ_st)
        return econ_st, False
    try:
        f = sys._getframe(1)
        for _ in range(10):
            if f is None:
                break
            if f.f_code.co_name in ("daily_pass", "weekly", "daily", "_run_month", "daily_step"):
                cand = f.f_locals.get("econ_st") if isinstance(f.f_locals.get("econ_st"), dict) else f.f_locals.get("econ")
                if isinstance(cand, dict) and "counties" in cand:
                    if not int(cand.get("seeded_day") or 0) or not cand.get("counties"):
                        econ.ensure_seeded(conn, cand)
                    return cand, False
            f = f.f_back
    except Exception:
        pass
    st = econ.load(conn)
    if not int(st.get("seeded_day") or 0) or not st.get("counties"):
        econ.ensure_seeded(conn, st)
        econ.save(conn, st)
    return st, True


def _tell(state, text):
    t = state.setdefault("tidings", [])
    t.append(text)
    del t[:-TIDINGS_KEEP]


def _mine(conn, j, *title_ids):
    """Does this train concern the LORD — his sponsorship, or a county of
    his? The tidings are his book's, not a chronicle of every realm's roads
    (live test 10-12: other lords' robberies filled the page)."""
    try:
        pid_row = _rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                              "RETURN p.id ORDER BY p.id LIMIT 1")
        pid = pid_row[0][0] if pid_row else ""
    except Exception:
        return False
    if not pid:
        return False
    if ((j.get("cargo") or {}).get("sponsor_cid") or "") == pid:
        return True
    for tid in title_ids:
        if not tid:
            continue
        try:
            if _rows(conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->"
                           "(t:TitleNode {id: $t}) RETURN t.id", {"p": pid, "t": tid}):
                return True
        except Exception:
            continue
    return False


def _log(state, entry):
    lg = state.setdefault("train_log", [])
    lg.append(entry)
    del lg[:-LOG_KEEP]


# ---------------------------------------------------------------------------
# Trade pays its way: the one place coin changes hands for goods (trains, wains and cogs)
# ---------------------------------------------------------------------------

WORLD = "world"                # settle_goods payee: the coin leaves the map (a foreign ship)
# THE MARKET BELONGS TO ITS FOLK (scarcity v2.19 B, Revision 1 item 1): a county's STOCK is its common
# folk's, purse (FOLK, county). Every sale out of the stock pays the folk, the county's Count title
# taking MARKET DUES on it (market_dues: the one rate, DUES_DIVISOR x the lord's dues_mult); every
# purchase into the stock (a train's cargo, a foreign ship's wares, the lord's barn grain sold to market)
# is paid BY the folk, the seller bearing the same dues. The lord's barns (the render in kind) stay his.
# The folk buy only out of what they hold above their reserve (buying_power): an import they cannot
# afford is not made. A title's OWN purchases and sales (the lord's wains and cogs, a sponsored train)
# are its book's in/out; what the county's market bought and sold, and the dues, are its mkt_* and dues_d.
_TRADE_ZERO = {"in_lots": 0.0, "in_d": 0, "out_lots": 0.0, "out_d": 0,
               "mkt_in_lots": 0.0, "mkt_in_d": 0, "mkt_out_lots": 0.0, "mkt_out_d": 0, "dues_d": 0}
DUES_WHY = "Market dues"


def market_dues(value, mult=1.0, dues_div=DUES_DIVISOR):
    """The Count's market dues on a sale of `value` pence at his county's market: value // dues_div x
    `mult` (dues_mult; a cog's customs pass cogs.DUES_DIVISOR), never the whole price. The ONE rate:
    every sale out of a county's stock and every purchase into it pays it (v2.19 B)."""
    v = int(value)
    if v <= 0:
        return 0
    return min(max(0, v - 1), int((v // int(dues_div)) * float(mult)))


def county_titles(conn):
    """{county_id: its Count title id} in one query (the lowest id when two share a capital,
    as tolls.county_title picks it)."""
    out = {}
    for cid, tid in _rows(conn, "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->"
                                "(c:LocationNode) RETURN c.id, t.id ORDER BY c.id, t.id"):
        out.setdefault(cid, tid)
    return out


def _holds_title(conn, cid, title_id):
    if not cid or not title_id:
        return False
    try:
        return bool(_one(
            conn,
            "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN t.id",
            {"c": cid, "t": title_id},
        ))
    except Exception:
        return False


def _county_needs_work_good(econ_st, county_id, good):
    if not county_id or not good:
        return False
    ew = (econ.county(econ_st, county_id).get("extra_want") or {})
    if not isinstance(ew, dict):
        return False
    return any(isinstance(wd, dict) and float(wd.get(good, 0.0) or 0.0) > 0 for wd in ew.values())


def buying_power(conn, state, county_id, inflight=0, econ_st=None, sponsor_cid=None, good=None):
    """Pence a county's FOLK will lay out on goods brought to their market right now (v2.19 B: the
    market is theirs): TRADE_BUY_SHARE of what they hold above their reserve (econ.folk_spare:
    people x FOLK_D_PER_HEAD), less `inflight` already promised to trains on the road. A train
    can therefore never empty the commons, and a county whose folk hold no more than their
    reserve buys nothing. `econ_st` is the econ dict the caller holds (found up the stack, else
    loaded, when omitted). When `sponsor_cid` is set and the destination is the sponsor's own
    county or needs `good` for an active work, the sponsor's available coin (purse + destination
    title treasury when held) is added so a lord can fund imports into their own county."""
    if not county_id:
        return 0
    if econ_st is None:
        econ_st, _own = _active_econ(conn)
    spare = econ.folk_spare(econ_st, county_id)
    room = max(0, int(spare * TRADE_BUY_SHARE) - int(inflight or 0))
    if sponsor_cid:
        d_title = tolls.county_title(conn, county_id)
        mine = _holds_title(conn, sponsor_cid, d_title)
        if mine or _county_needs_work_good(econ_st, county_id, good):
            lord_coin = purse.balance(conn, (purse.CHAR, sponsor_cid), econ_st)
            if mine and d_title:
                lord_coin += purse.balance(conn, (purse.TITLE, d_title), econ_st)
            room += max(0, int(lord_coin))
    return room


def folk_buy(conn, econ_st, county_id, title_id, value, dues, payee, *, key, day_ord, why):
    """The county's folk BUY goods worth `value` into their stock (v2.19 B): the seller (`payee`, a
    purse endpoint, or WORLD when the coin leaves the map) is paid value less the `dues`, which go to
    the county's Count title `title_id` (none without one). A seller who IS that title takes both.
    All or nothing: a folk who cannot cover the whole price pays nothing. The dues leg is struck
    first and keyed (`key`|dues), so a replayed sale pays nothing twice. Returns the pence the folk
    paid (`value`, or 0)."""
    value = int(value)
    dues = int(dues) if title_id else 0
    folk = (purse.FOLK, county_id)
    if value <= 0 or not county_id or payee is None or dues >= value:
        return 0
    to = None if payee == WORLD else (payee[0], payee[1])
    if purse.balance(conn, folk, econ_st) < value:
        return 0
    if to is not None and to[0] in (purse.FOLK, purse.CHURCH):
        if not isinstance(((econ_st or {}).get("counties") or {}).get(to[1]), dict):
            return 0
    elif to is not None and not purse._read(conn, to, econ_st)[0]:
        return 0                                  # no seller to pay: nothing moves
    if title_id and to == (purse.TITLE, title_id):
        return purse.transfer(conn, folk, to, value, why, key=key, day_ord=day_ord, econ_st=econ_st)
    if dues > 0 and not purse.transfer(conn, folk, (purse.TITLE, title_id), dues, DUES_WHY,
                                       key=None if key is None else f"{key}|dues", day_ord=day_ord,
                                       econ_st=econ_st):
        return 0                                  # covered, so a refusal is the ledger's: a replay
    net = purse.transfer(conn, folk, to, value - dues, why, key=key, day_ord=day_ord, econ_st=econ_st)
    return dues + net


def folk_sell(conn, econ_st, county_id, title_id, value, dues, payer, *, key, day_ord, why):
    """The county's folk SELL goods worth `value` out of their stock (v2.19 B): `payer` (a purse
    endpoint, or None for coin entering the map - a foreigner buying) pays the folk value less the
    `dues` and the county's Count title `title_id` the dues. A payer who IS that title keeps the
    dues (they are his own) and pays the folk the rest. All or nothing; the dues leg is struck first
    and keyed, so a replayed sale pays nothing twice. Returns the price of the goods (`value`) when
    paid, else 0."""
    value = int(value)
    dues = int(dues) if title_id else 0
    folk = (purse.FOLK, county_id)
    if value <= 0 or not county_id or dues >= value:
        return 0
    if not isinstance(((econ_st or {}).get("counties") or {}).get(county_id), dict):
        return 0                                  # a county the economy does not keep sells nothing
    src = None if payer is None else (payer[0], payer[1])
    own = bool(title_id) and src == (purse.TITLE, title_id)
    if src is not None and purse.balance(conn, src, econ_st) < (value - dues if own else value):
        return 0
    if dues > 0 and not own and not purse.transfer(conn, src, (purse.TITLE, title_id), dues, DUES_WHY,
                                                   key=None if key is None else f"{key}|dues",
                                                   day_ord=day_ord, econ_st=econ_st):
        return 0                                  # covered, so a refusal is the ledger's: a replay
    net = purse.transfer(conn, src, folk, value - dues, why, key=key, day_ord=day_ord, econ_st=econ_st)
    return value if net >= value - dues else 0


def inflight_pay(journeys):
    """{dest_county: pence the destination's folk were estimated to owe} for every train, wain and cog
    now on the road (cargo['dest_pay_d'], set at spawn): what a county has already promised."""
    out = {}
    for j in journeys or ():
        cg = (j.get("cargo") or {}) if isinstance(j, dict) else {}
        d = int(cg.get("dest_pay_d") or 0)
        if d > 0 and cg.get("dest_county") and j.get("kind") in (KIND, "cog_run"):
            out[cg["dest_county"]] = out.get(cg["dest_county"], 0) + d
    return out


def note_trade(state, title_id, kind, units, pence):
    """Book one purchase ('in': the title's chest paid for goods) or sale ('out': it was paid)
    into the title's running month, for the player's account lines and the Trade tab."""
    if not isinstance(state, dict) or not title_id or int(pence) <= 0:
        return
    now = state.setdefault("trade_book", {}).setdefault(title_id, {}).setdefault("now", dict(_TRADE_ZERO))
    now[f"{kind}_lots"] = round(float(now.get(f"{kind}_lots") or 0.0) + float(units) / LOT_UNITS, 2)
    now[f"{kind}_d"] = int(now.get(f"{kind}_d") or 0) + int(pence)


def note_market(state, title_id, kind, units, pence, dues=0):
    """Book one sale out of ('out') or purchase into ('in') a county's market - the folk's coin, not the
    title's (v2.19 B) - on its Count title's running month (mkt_in_*, mkt_out_*), and the market dues
    the title took on it (dues_d, coin that did reach its chest)."""
    if not isinstance(state, dict) or not title_id or int(pence) <= 0:
        return
    now = state.setdefault("trade_book", {}).setdefault(title_id, {}).setdefault("now", dict(_TRADE_ZERO))
    now[f"mkt_{kind}_lots"] = round(float(now.get(f"mkt_{kind}_lots") or 0.0) + float(units) / LOT_UNITS, 2)
    now[f"mkt_{kind}_d"] = int(now.get(f"mkt_{kind}_d") or 0) + int(pence)
    if int(dues) > 0:
        now["dues_d"] = int(now.get("dues_d") or 0) + int(dues)


def strike_trade_month(state, title_id):
    """Close a title's trade month at its monthly account: the running figures become 'last'
    and a fresh month starts. Returns the month struck {in_lots, in_d, out_lots, out_d}."""
    book = (state.get("trade_book") or {}).get(title_id) if isinstance(state, dict) else None
    if not book:
        return dict(_TRADE_ZERO)
    now = dict(book.get("now") or _TRADE_ZERO)
    book["last"] = now
    book["now"] = dict(_TRADE_ZERO)
    return dict(now)


def trade_month_view(state, title_id):
    """The Trade tab's figures for one title: this month so far and the month last struck."""
    book = (state.get("trade_book") or {}).get(title_id) or {} if isinstance(state, dict) else {}
    return {"this_month": dict(book.get("now") or _TRADE_ZERO),
            "last_month": dict(book.get("last") or _TRADE_ZERO)}


def owns_county(conn, owner_cid, owner_title, county_id):
    """True when the county's Count title is the owner's title or one the owner holds: a lord moving
    goods between his own counties pays and is paid by nobody but himself."""
    t = tolls.county_title(conn, county_id) if county_id else None
    if not t:
        return False
    if t == owner_title:
        return True
    return bool(owner_cid) and bool(_one(
        conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN t.id",
        {"p": owner_cid, "t": t}))


def charter_mult(econ_st, county_id):
    """The market-dues multiplier a CHARTERED market earns its county's Count (v2.19 G: richer counties
    make richer lords): CHARTER_DUES_MULT where the county's econ record carries `charter` (econ_step's
    week step stamps it from works.built.market_charter, one blob read a week for every county, never a
    query per sale), else 1.0. Pure on the econ dict."""
    c = ((econ_st or {}).get("counties") or {}).get(county_id) if county_id else None
    return CHARTER_DUES_MULT if isinstance(c, dict) and c.get("charter") else 1.0


def dues_mult(conn, state, d_title, d_cid, econ_st=None):
    """The destination lord's market-dues multiplier: +10% while he keeps the 'trade' focus
    (finance_policy.focus_dues_mult), x CHARTER_DUES_MULT at a chartered market (charter_mult). It is
    a larger share KEPT out of what the seller pays - not a credit - so neither pays by minting.
    `econ_st` is the econ dict the caller holds (found up the stack, else loaded, when omitted)."""
    try:
        from db import finance_policy as fpol
        from db import knights
        lord, _name = tolls.county_lord(conn, d_cid)
        top = (knights.top_title_of(conn, lord) if lord else None) or d_title
        m = float(fpol.focus_dues_mult(state, top))
    except Exception:
        m = 1.0
    try:
        if econ_st is None:
            econ_st, _own = _active_econ(conn)
        m *= charter_mult(econ_st, d_cid)
    except Exception:
        pass
    return m


def settle_goods(conn, state, d_title, items, payee, *, key, day_ord, why,
                 dues_div=DUES_DIVISOR, mult=1.0, free_of_dues=False, d_cid, econ_st=None):
    """The destination county's FOLK BUY goods into their stock (v2.19 B: the market is theirs):
    they pay the whole price, `payee` gets it less the market dues and the county's Count title
    `d_title` takes the dues (value // dues_div x mult; none when `free_of_dues`, a smuggler's
    landing), for as much as the folk can afford (buying_power) and no more. `items` = [(good,
    units, unit price)]; `payee` = ('char', cid) | ('title', tid) | WORLD (the coin leaves the
    map). A payee who IS the county's title (the lord's own barn goods sold to his folk) takes the
    whole price. Keyed (a replayed arrival pays nothing twice). Returns {"bought": {good: units},
    "unsold": {good: units}, "value_d", "dues_d", "paid_d" (what the seller got)}; the caller moves
    the goods (bought lands in the county's store, unsold goes home with the seller)."""
    out = {"bought": {}, "unsold": {}, "value_d": 0, "dues_d": 0, "paid_d": 0}
    rows = [(g, round(float(u), 2), max(1, int(p))) for g, u, p in items if float(u or 0) >= 0.01]
    if not rows:
        return out
    if not d_cid or payee is None:
        out["unsold"] = {g: u for g, u, _p in rows}
        return out
    if econ_st is None:
        econ_st, _own = _active_econ(conn)
    room = buying_power(conn, state, d_cid, econ_st=econ_st)
    bought, unsold, tot_v, tot_d = {}, {}, 0, 0
    for g, u, p in rows:
        can = math.floor(min(u, room / max(0.01, float(p))) * 100.0) / 100.0
        v = d = 0
        while can >= 0.01:
            v = int(round(can * p))
            if v <= room:
                break
            can = round(can - 0.01, 2)           # integer rounding overshot the room by a penny
        if can < 0.01 or v < 2:
            unsold[g] = u
            continue
        d = 0 if (free_of_dues or not d_title) else market_dues(v, mult, dues_div)
        room -= v
        bought[g] = round(can, 2)
        if can < u:
            unsold[g] = round(u - can, 2)
        tot_v += v
        tot_d += d
    if not bought or tot_v < 2:
        out["unsold"] = {g: u for g, u, _p in rows}
        return out
    paid = folk_buy(conn, econ_st, d_cid, d_title, tot_v, tot_d, payee, key=key, day_ord=day_ord, why=why)
    if paid < tot_v:
        out["unsold"] = {g: u for g, u, _p in rows}
        return out
    n_units = sum(bought.values())
    own = bool(d_title) and payee == (purse.TITLE, d_title)
    to_seller = tot_v if own else tot_v - tot_d
    # a seller who IS the county's title took the whole price (`to_seller` already holds the dues): the
    # dues are not booked a second time as market dues (review F2: income_of summed out_d + dues_d)
    note_market(state, d_title, "in", n_units, tot_v, 0 if own else tot_d)
    if payee != WORLD and payee[0] == purse.TITLE:
        note_trade(state, payee[1], "out", n_units, to_seller)
    out.update({"bought": bought, "unsold": unsold, "value_d": tot_v, "dues_d": tot_d,
                "paid_d": int(to_seller)})
    return out


def pay_origin(conn, state, payer, o_title, units, p_src, *, key, day_ord, why, o_cid, econ_st=None,
               mult=None, dues_div=DUES_DIVISOR):
    """The seller county's FOLK are PAID for the goods a buyer loads out of their stock (v2.19 B):
    `units` x the live origin price, from `payer` ('char'/'title' endpoint) - the folk of `o_cid`
    take it less the market dues, which go to its Count title `o_title` (a payer who IS that title
    keeps them). Returns the price paid, 0 when the payer cannot meet it (nothing moves - the caller
    gives the goods back)."""
    cost = int(round(float(units) * int(p_src)))
    if cost <= 0 or not o_cid or payer is None:
        return 0
    if econ_st is None:
        econ_st, _own = _active_econ(conn)
    if mult is None:
        mult = dues_mult(conn, state, o_title, o_cid) if o_title else 1.0
    dues = market_dues(cost, mult, dues_div) if o_title else 0
    paid = folk_sell(conn, econ_st, o_cid, o_title, cost, dues, payer, key=key, day_ord=day_ord, why=why)
    if paid >= cost:
        note_market(state, o_title, "out", units, cost, 0 if payer == (purse.TITLE, o_title) else dues)
        if payer[0] == purse.TITLE:
            # his own county's dues were never paid out of his chest (folk_sell): the book holds what left it.
            # (The return stays the whole `cost`: the callers test `paid >= cost` and the cog refund counts on it.)
            note_trade(state, payer[1], "in", units, cost - dues if payer == (purse.TITLE, o_title) else cost)
        return cost
    return 0


def pay_route_tolls(conn, j, payer, heads, day_ord):
    """The tolls on the road are really PAID, to the Count of the county each toll house stands in
    (a transfer, not the old 'subtracted from a minted margin'). Rows marked `own` are free. The
    payer pays what he holds. Returns the pence paid."""
    paid = 0
    for i, t in enumerate(j.get("tolls") or []):
        if not isinstance(t, dict) or t.get("own"):
            continue
        amt = tolls.per_head(t) * max(1, int(heads or 1))
        if amt <= 0:
            continue
        title = tolls.county_title(conn, t.get("county")) if t.get("county") else None
        paid += purse.transfer(conn, payer, (purse.TITLE, title) if title else None, amt,
                               "Tolls on the road", partial=True,
                               key=f"trade_toll|{j.get('trip_id')}|{i}" if title else None,
                               day_ord=day_ord)
    return paid


def return_unsold(conn, state, econ_st, unsold, day_ord, trip_id):
    """Goods the destination could not pay for ride home with the seller and are given back to the
    origin county's store (or the lord's barn); the origin county's FOLK buy them back (v2.19 B: the
    store is theirs) at the price the buyer paid, as far as their buying power allows, the seller
    bearing the market dues as on any sale into the store (the buyer bears the rest - the risk of
    trade). Idempotent on the ledger key. Returns the pence refunded to the seller."""
    if not isinstance(unsold, dict):
        return 0
    good, units = unsold.get("good"), round(float(unsold.get("units") or 0.0), 2)
    if good not in ec.GOODS or units < 0.01:
        return 0
    o_cid, barn = unsold.get("origin_county") or "", unsold.get("from_barn") or ""
    if barn:
        econ.barn_give(econ_st, barn, good, units)
        try:
            conn.execute("MATCH (l:LocationNode {id: $f}) SET l.larder = $v",
                         {"f": barn, "v": int(econ.barn_food_pd(econ_st, barn))})
        except Exception:
            pass
    elif o_cid:
        econ.give(econ_st, o_cid, good, units)
    unit_d, payer = int(unsold.get("unit_d") or 0), unsold.get("payer")
    if barn or unit_d <= 0 or not payer or not o_cid:
        return 0
    payer = (payer[0], payer[1])
    o_title = tolls.county_title(conn, o_cid)
    pay = min(int(round(units * unit_d)), buying_power(conn, state, o_cid, econ_st=econ_st))
    if pay < 2:
        return 0
    dues = market_dues(pay, dues_mult(conn, state, o_title, o_cid)) if o_title else 0
    own = bool(o_title) and payer == (purse.TITLE, o_title)
    if own:
        # The lord's OWN county: loading the cargo cost him the price less the dues (the dues were
        # his own and never left his chest, folk_sell), so the folk give back the same, not the whole
        # price - else every unsold return siphoned the dues out of his folk into his chest (review F2)
        pay -= dues
        dues = 0
        if pay < 2:
            return 0
    moved = folk_buy(conn, econ_st, o_cid, o_title, pay, dues, payer,
                     key=f"trade_back|{trip_id}", day_ord=day_ord,
                     why="Goods taken back that the market would not buy")
    if not moved:
        return 0
    note_market(state, o_title, "in", units, moved, dues)
    if payer[0] == purse.TITLE:
        note_trade(state, payer[1], "out", units, moved if own else moved - dues)
    return moved if own else moved - dues


def _load_state(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.finance_state")
    return _loads(row[0] if row else None)


def _save_state(conn, state):
    conn.execute("MATCH (g:GameState) SET g.finance_state = $s",
                 {"s": json.dumps(state)})


def _clock(conn):
    """(day_ord, minute of day) from the GameState clock."""
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    d = row[0] if row and row[0] else datetime.date(1066, 1, 1)
    if hasattr(d, "date"):
        d = d.date()
    return d.toordinal(), int((row[1] if row else 0) or 0)


# ---------------------------------------------------------------------------
# The journeys blob — the same column tick_engine and noble_travel use
# ---------------------------------------------------------------------------

def _journeys(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.journeys, '')")
    try:
        out = json.loads(row[0]) if row and row[0] else []
    except (TypeError, ValueError):
        return []
    if not isinstance(out, list):
        return []
    return hydrate_rows(conn, out)


def _save_journeys(conn, journeys):
    conn.execute("MATCH (g:GameState) SET g.journeys = $j",
                 {"j": json.dumps(lean_rows(journeys))})


# ---------------------------------------------------------------------------
# Lean train rows (scarcity P0). A train's road (the day legs and the path polyline) is ~18 KB
# of a ~20 KB row and NEVER changes while it rides, yet the tick loaded, parsed, re-dumped and
# re-wrote every byte every stride: ~26 ms a tick at 40 trains (logs/scarcity/perf_timing.py).
# So a row whose road came from _carriage_itinerary carries `rk` = [route start, route end] and
# is WRITTEN without `itinerary` and `path`; it is read back by looking the road up in the
# route cache below (the engine's graph is static in a run, so the same pair gives the same
# road). The column stays ONE store of ONE shape: a row with `itinerary` in it (a cart's own
# road, an old save, anything built elsewhere) is written whole, exactly as before.
# ---------------------------------------------------------------------------

LEAN_DROP = ("itinerary", "path")   # the static road of a train, rebuilt from its `rk`


def _is_cached_road(j):
    """True only while the row still holds the VERY legs and path the route cache holds for its
    `rk`: a row whose road was replaced (a probe's synthetic legs), or whose cache entry was
    evicted or dropped, is not stripped - it is written whole, the safe way."""
    ent = _ROUTES["map"].get((j["rk"][0], j["rk"][1]))
    return (ent is not None and j.get("itinerary") is ent.get("legs")
            and j.get("path") is ent.get("path"))


def lean_rows(journeys):
    """The rows as they are WRITTEN: a train row with an `rk` loses its road (kept in the
    route cache) and gains `n_legs`; every other row passes through untouched. Rows are shallow
    copies when stripped, so the in-memory list the caller still holds keeps its road."""
    out = []
    for j in journeys:
        if (isinstance(j, dict) and j.get("kind") in ALL_ROAD_KINDS and j.get("rk")
                and "itinerary" in j and _is_cached_road(j)):
            k = {a: b for a, b in j.items() if a not in LEAN_DROP}
            k["n_legs"] = len(j.get("itinerary") or [])
            out.append(k)
        else:
            out.append(j)
    return out


def hydrate_rows(conn, journeys, engine=None):
    """Put the road back on every lean train row (in place; returns the same list). The road
    objects are SHARED with the route cache and must never be mutated - a train's legs are
    read-only (only the player's own journey is ever re-spliced). A road the engine cannot
    rebuild leaves the row without legs: advance_party then finishes it by its minutes."""
    eng = engine
    tok = None
    for j in journeys:
        if (not isinstance(j, dict) or j.get("kind") not in ALL_ROAD_KINDS
                or not j.get("rk") or "itinerary" in j):
            continue
        try:
            if eng is None:
                eng = _engine_for(conn)
            if tok is None:
                tok = _route_token(eng)
            it = _route_static(eng, j["rk"][0], j["rk"][1], tok)
        except Exception as exc:
            print(f"[trains] road for {j.get('trip_id')} not rebuilt: {exc}")
            it = None
        j["itinerary"] = (it or {}).get("legs") or []
        j["path"] = (it or {}).get("path") or j.get("path") or []
    return journeys


def _is_cart_row(j):
    if not isinstance(j, dict):
        return False
    return bool((j.get("cargo") or {}).get("cart_id") or j.get("cart_id"))


def _live(journeys):
    """Only outbound merchant_run rows (excluding carts) count against _live()
    and MAX_TRAINS; merchant_return and cart rows never do."""
    return [j for j in journeys if j.get("kind") == KIND and not _is_cart_row(j)]


def staying_cids(econ_st):
    """The merchants now STAYING in a town (merchant_stay, econ_state["merchant_stays"]): away from
    home, on no road. Unioned into every "who is free" set; never into travelling_cids."""
    from db import merchant_stay
    return merchant_stay.staying_cids(econ_st)


def release_stays(conn, state, day_ord, econ=None):
    """The day pass of the stays (merchant_stay.daily): the nights just gone are settled and every
    merchant whose depart day has come rides home on his return row. Idempotent per day. Run by
    daily_step, so the live daily pass (finance_sweep.daily), the Span's catch-up and every loop that
    steps merchants by hand release alike. Returns the return rows built."""
    from db import merchant_stay
    econ_st, own_econ = _active_econ(conn, econ)
    rows, changed = merchant_stay.daily(conn, _ensure(state), day_ord, econ_st)
    if changed and own_econ:
        globals()["econ"].save(conn, econ_st)
    return rows


def _is_legacy_train_row(j):
    return (j.get("kind") in MERCHANT_KINDS
            and str(j.get("char_id") or "").startswith("train_"))


def _retire_old_train_rows(conn, journeys, econ_st):
    """Retire any merchant row whose char_id starts with 'train_' (old save
    fake riders): give its cargo (lots * 10 units of its good) to its dest
    county store and drop the row."""
    retired = 0
    for j in journeys:
        if not _is_legacy_train_row(j):
            continue
        retired += 1
        cg = j.get("cargo") or {}
        good = cg.get("good")
        lots = int(cg.get("lots") or 0)
        d_cid = cg.get("dest_county")
        if good in ec.GOODS and lots > 0 and d_cid:
            econ.give(econ_st, d_cid, good, lots * LOT_UNITS)
    return retired


# ---------------------------------------------------------------------------
# The static map: terrain, markets, the county road-hop table
# ---------------------------------------------------------------------------

_W = {"conn": None, "builds": 0}


def hop_table(conn):
    """The static map of the realm, built ONCE per boot and cached on this module:
    {"hops": {county: {county: road hops}}, "market": {county: its market settlement id},
    "settlement_county", "flags": {county: merged terrain flags}, "counties": {id: name},
    "builds": N}."""
    if _W["conn"] is not conn:
        _W.update(_build_world(conn))
        _W["builds"] += 1
        _W["conn"] = conn
    return _W


def _build_world(conn):
    counties, flags = {}, {}
    for cid, name, blob in _rows(
            conn, "MATCH (c:LocationNode) WHERE c.type = 'County' "
                  "RETURN c.id, c.name, c.blob ORDER BY c.id"):
        b = _loads(blob)
        counties[cid] = name or cid
        flags[cid] = {k: True for k in _TERRAIN if b.get(k)}
    market, sett_county = {}, {}
    for cid, sid, stype, blob in _rows(
            conn, "MATCH (c:LocationNode)-[:CONTAINS]->(s:LocationNode) "
                  "WHERE c.type = 'County' AND s.type IN ['Settlement', 'Village'] "
                  "RETURN c.id, s.id, s.type, s.blob ORDER BY c.id, s.id"):
        b = _loads(blob)
        flags.setdefault(cid, {}).update({k: True for k in _TERRAIN if b.get(k)})
        if stype == "Settlement" and cid not in market:
            market[cid] = sid          # the first Settlement is the county's market
            sett_county[sid] = cid
    node_county = {}
    for cid, nid in _rows(
            conn, "MATCH (c:LocationNode)-[:CONTAINS]->(n:LocationNode) "
                  "WHERE c.type = 'County' RETURN c.id, n.id ORDER BY c.id, n.id"):
        node_county.setdefault(nid, cid)
    adj = {}
    for a, b in _rows(conn, "MATCH (a:LocationNode)-[:HAS_ROAD]->(b:LocationNode) "
                            "RETURN a.id, b.id"):
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
    hops = {cid: {} for cid in counties}
    for src, c0 in sett_county.items():
        seen = {src: 0}
        q = deque([src])
        while q:
            n = q.popleft()
            for m in adj.get(n, ()):
                if m not in seen:
                    seen[m] = seen[n] + 1
                    q.append(m)
        for dst, d in seen.items():
            c1 = sett_county.get(dst)
            if c1 is not None and c1 != c0 and d < hops[c0].get(c1, 1 << 30):
                hops[c0][c1] = d
    return {"hops": hops, "market": market, "settlement_county": sett_county,
            "flags": flags, "counties": counties, "node_county": node_county}


def _county_blob(conn, county_id):
    row = _one(conn, "MATCH (c:LocationNode {id: $id}) RETURN c.blob",
               {"id": county_id})
    return _loads(row[0] if row else None)


def _built(blob):
    return (blob.get("works") or {}).get("built") or {}


def _produce(w, county_id, blob):
    return tc.produce_of(w["flags"].get(county_id) or {},
                         has_mine_works=bool(_built(blob).get("mine_works")))


def produce_of_county(conn, county_id, state=None):
    """Facade returning econ.surplus_goods for `county_id` (rulers_api._exports,
    trade_engine.sell_lot, and the Demesne tab call it)."""
    st, _ = _active_econ(conn)
    return econ.surplus_goods(st, county_id)


def market_structure_of(conn, settlement_id):
    """The Market Structure of a settlement, or None — structures are generated on
    demand, so most settlements have none until the lord first walks in."""
    for sid, blob in _rows(
            conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(m:LocationNode) "
                  "WHERE m.type = 'Structure' RETURN m.id, m.blob ORDER BY m.id",
            {"s": settlement_id}):
        if _loads(blob).get("charter_subcategory") == "Market":
            return sid
    return None


def wanting_markets(conn):
    """Every City's market plus any Town whose county has built the market charter
    (blob.works.built.market_charter), each {"settlement_id", "county_id",
    "structure_id" (or None), "kind", "produce"}, ordered by settlement id."""
    w = hop_table(conn)
    econ_st, _ = _active_econ(conn)
    out = []
    for cid in sorted(w["market"], key=lambda c: w["market"][c]):
        blob = _county_blob(conn, cid)
        city = float(blob.get("wealth_mult") or 1.0) >= fm.CITY_WEALTH_MULT_MIN
        if not city and not _built(blob).get("market_charter"):
            continue
        sid = w["market"][cid]
        out.append({"settlement_id": sid, "county_id": cid,
                    "structure_id": market_structure_of(conn, sid),
                    "kind": "City" if city else "Town",
                    "produce": econ.surplus_goods(econ_st, cid)})
    return out


def wants_of(market):
    """The catalog goods a market's own county does not have in surplus."""
    return [g for g in _BULK if g not in (market.get("produce") or [])]


# ---------------------------------------------------------------------------
# Merchant souls — deterministic minting & roster in econ["merchants"]
# ---------------------------------------------------------------------------

def _merchant_cap(conn, county_id):
    blob = _county_blob(conn, county_id) if county_id else {}
    city = float(blob.get("wealth_mult") or 1.0) >= fm.CITY_WEALTH_MULT_MIN
    return CITY_MERCHANT_CAP if city else TOWN_MERCHANT_CAP


def _live_locations():
    try:
        import mainref
        M = mainref.live_main()
        locs = getattr(M, "character_locations", None) if M is not None else None
        return locs if isinstance(locs, dict) else None
    except Exception:
        return None


def _set_live_loc(cid, loc_id):
    if not cid or not loc_id or str(cid).startswith("train_"):
        return
    locs = _live_locations()
    if locs is not None:
        locs[cid] = loc_id


def _move_char_to(conn, cid, loc_id):
    if not cid or not loc_id or str(cid).startswith("train_"):
        return
    _set_live_loc(cid, loc_id)
    try:
        cur = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                         "RETURN l.id ORDER BY l.id LIMIT 1", {"id": cid})
        if not (cur and cur[0] == loc_id):
            conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                         {"id": cid})
            conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) "
                         "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "lid": loc_id})
        if (_one(conn, "MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) "
                       "WHERE l.type = 'Structure' AND coalesce(c.home_id, '') = $lid RETURN l.id",
                 {"id": cid, "lid": loc_id})
                and not _one(conn, "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode)"
                                   "<-[:CONTAINS]-(l:LocationNode {id: $lid}) RETURN r.id ORDER BY r.id LIMIT 1",
                             {"id": cid, "lid": loc_id})):
            from db.sleep_assign import ensure_sleep_assignments
            ensure_sleep_assignments(conn, loc_id)
    except Exception:
        pass


def _is_prisoner(conn, cid):
    if not cid:
        return False
    try:
        return bool(_one(
            conn, "MATCH (c:Character {id: $id})-[:PRISONER_OF]->(:TitleNode) "
                  "RETURN c.id ORDER BY c.id LIMIT 1", {"id": cid}))
    except Exception:
        return False


def _home_target(conn, cid, fallback_sid, alt_sid=""):
    from db import workplace
    for fb in (alt_sid, fallback_sid):
        if fb:
            h = workplace.home_loc_of(conn, cid, fallback_sid=fb)
            if h != fb:
                return h
    return str(fallback_sid or alt_sid or "")


def _seat_merchant_home(conn, cid, settlement_id, slot=""):
    from db import workplace
    house_id, _ = workplace.pick_residential_house(
        conn, settlement_id, prefer_empty=False, seed_key=f"merch|{settlement_id}|{slot}"
    )
    home_loc = house_id or settlement_id
    workplace.anchor_home(conn, cid, home_loc, assign_bed=bool(house_id))
    wp = workplace.find_workplace_in(conn, settlement_id, ("Market",)) or settlement_id
    workplace.set_workplace(conn, cid, wp, role="Merchant")
    _set_live_loc(cid, home_loc)
    return home_loc


def _mint_merchant(conn, settlement_id, county_id, slot):
    """Deterministically mint one commoner Merchant Character at `settlement_id`
    via placeholder_generator.insert_placeholder_char (Kuzu Law 10 safe),
    assign religion from the county's faith, anchor home in a real house if raised,
    and link WORKS_AT to the settlement's Market."""
    cid = f"ch_{zlib.crc32(f'merch|{settlement_id}|{slot}'.encode()):08x}"
    existing = _one(conn, "MATCH (c:Character {id: $id}) "
                          "RETURN c.name, coalesce(c.is_dead, false), "
                          "coalesce(c.gaoled_until_day, 0), coalesce(c.outlawed, false)",
                    {"id": cid})
    if existing:
        today_ord = _clock(conn)[0]
        if (bool(existing[1]) or int(existing[2] or 0) > today_ord
                or bool(existing[3]) or _is_prisoner(conn, cid)):
            return None, None
        _move_char_to(conn, cid, _home_target(conn, cid, settlement_id))
        return cid, str(existing[0] or "Merchant")

    gender = "Female" if h01(f"merch_g|{settlement_id}|{slot}") < 0.30 else "Male"
    first_pool = pg.FEMALE_NAMES if gender == "Female" else pg.MALE_NAMES
    first = first_pool[int(h01(f"merch_fn|{settlement_id}|{slot}") * len(first_pool)) % len(first_pool)]
    last = pg.PEASANT_SURNAMES[int(h01(f"merch_ln|{settlement_id}|{slot}") * len(pg.PEASANT_SURNAMES)) % len(pg.PEASANT_SURNAMES)]
    name = f"{first} {last}"
    age = 22 + int(h01(f"merch_age|{settlement_id}|{slot}") * 31)
    _, cur_date = econ.world_date(conn)
    birth_year = cur_date.year - age
    birth_month = 1 + int(h01(f"merch_bm|{settlement_id}|{slot}") * 12) % 12
    birth_day = 1 + int(h01(f"merch_bd|{settlement_id}|{slot}") * 28) % 28
    dob = datetime.date(birth_year, birth_month, birth_day)

    # county_faith returns the governing state religion's id (a string).
    state_rel = rel.county_faith(conn, county_id or settlement_id)
    faith = rel.roll_faith(state_rel, f"merch|{settlement_id}|{slot}", urban=True)

    pg.insert_placeholder_char(
        conn, cid, name, dob, gender,
        roles=["Resident", "Merchant"],
        religion_id=faith,
    )
    rel.follow(conn, cid, faith)
    _seat_merchant_home(conn, cid, settlement_id, slot)
    # Trade pays its way: a new soul starts with a working stake (the ONLY coin trade adds; bounded
    # by the number of merchant souls) - he pays for his cargo out of it from here on.
    purse.transfer(conn, None, (purse.CHAR, cid), MERCHANT_STAKE_D, "merchant_stake")
    return cid, name


def ensure_merchant_for_settlement(conn, econ_st, settlement_id, county_id=None,
                                   away_cids=None, min_gold=0):
    """Return (cid, name) of an available living merchant for `settlement_id`,
    pruning any dead merchants from `econ_st['merchants'][settlement_id]` and
    minting a new one when under cap (`<= 2` per town, `<= 3` per city).
    Never picks a merchant who is gaoled, outlawed, a prisoner (PRISONER_OF),
    or travelling, nor one whose purse holds less than `min_gold` (he buys his
    cargo himself). A merchant at home holding under MERCHANT_RUIN_D is ruined
    (robbed, or unable to sell): he leaves the roster for good and a fresh soul
    with a stake takes the slot. Returns (None, None) if all cap slots are
    unavailable."""
    from db import journey_runtime
    if not settlement_id:
        return None, None
    w = hop_table(conn)
    if not county_id:
        county_id = w["settlement_county"].get(settlement_id) or ""
    cap = _merchant_cap(conn, county_id)
    merch_map = econ_st.setdefault("merchants", {})
    raw_roster = list(merch_map.get(settlement_id) or [])
    all_js = _journeys(conn)
    away = set(away_cids or ()) | journey_runtime.travelling_cids(all_js) | {
        str(j.get("char_id") or "") for j in all_js if j.get("char_id")
    } | staying_cids(econ_st)         # a merchant staying in a town (merchant_stay) is away from home
    today_ord = _clock(conn)[0]
    retired = econ_st.setdefault("merchants_retired", [])

    alive_roster = []
    avail_roster = []
    alive_names = {}
    alive_gold = {}
    for cid in raw_roster:
        if not cid or cid in alive_roster:
            continue
        row = _one(conn, "MATCH (c:Character {id: $id}) "
                         "RETURN c.name, coalesce(c.is_dead, false), "
                         "coalesce(c.gaoled_until_day, 0), coalesce(c.outlawed, false), "
                         "coalesce(c.gold, 0)",
                   {"id": cid})
        if row and not bool(row[1]):
            if cid not in away and int(row[4] or 0) < MERCHANT_RUIN_D:
                if cid not in retired:
                    retired.append(cid)       # ruined: off the road, the slot is freed
                continue
            alive_roster.append(cid)
            alive_names[cid] = str(row[0] or "Merchant")
            alive_gold[cid] = int(row[4] or 0)
            if (int(row[2] or 0) <= today_ord
                    and not bool(row[3])
                    and not _is_prisoner(conn, cid)):
                avail_roster.append(cid)

    merch_map[settlement_id] = alive_roster

    for cid in avail_roster:
        if cid not in away and alive_gold.get(cid, 0) >= int(min_gold or 0):
            _move_char_to(conn, cid, _home_target(conn, cid, settlement_id))
            return cid, alive_names[cid]

    if len(alive_roster) >= cap:
        return None, None

    for slot in range(cap + 16 + len(retired)):
        cand_id = f"ch_{zlib.crc32(f'merch|{settlement_id}|{slot}'.encode()):08x}"
        if cand_id in alive_roster or cand_id in away or cand_id in retired:
            continue
        cid, name = _mint_merchant(conn, settlement_id, county_id, slot)
        if cid:
            alive_roster.append(cid)
            merch_map[settlement_id] = alive_roster
            if purse.balance(conn, (purse.CHAR, cid)) < int(min_gold or 0):
                return None, None             # a soul that cannot meet even the cargo asked of him
            return cid, name
    return None, None


# ---------------------------------------------------------------------------
# Robbery odds — finance_roads owns them; a local copy if it is absent
# ---------------------------------------------------------------------------

def _finance_roads():
    try:
        from db import finance_roads
        return finance_roads
    except ImportError:
        return None


def _default_robbery_p(banditry, road_kind, escorted):
    fr = _finance_roads()
    if fr is not None:
        return fr.robbery_p(banditry, road_kind, escorted)
    from db import travel_events as te_
    p = (te_.EVENT_BASE_P + te_.ROAD_MOD.get(road_kind, 0)) / 100.0
    others = sum(wt for n, wt in te_.TYPE_WEIGHTS if n != "bandits")
    b = max(0, min(100, int(banditry)))
    bw = max(4, int(dict(te_.TYPE_WEIGHTS)["bandits"] * (0.3 + b / 40.0)))
    p *= bw / float(bw + others)
    return p * 0.5 if escorted else p


_robbery_p = _default_robbery_p


def _note_robbery(state, county_id, day_ord):
    fr = _finance_roads()
    if fr is not None:
        return fr.note_robbery(state, county_id, day_ord)
    state.setdefault("robbed", {})
    state.setdefault("robbed_days", {})
    state["robbed"][county_id] = int(state["robbed"].get(county_id, 0)) + 1
    days = state["robbed_days"].setdefault(county_id, [])
    days.append(int(day_ord))
    del days[:-60]


def _note_ambush_won(state, county_id):
    if not county_id:
        return
    fr = _finance_roads()
    if fr is not None:
        return fr.note_ambush_won(state, county_id)
    state.setdefault("road_wins", {})
    state["road_wins"][county_id] = int(state["road_wins"].get(county_id, 0)) + 1


BANDIT_BASE_LOSS_P = 0.75      # unescorted chance a bandit ambush inflicts a loss (pay or stand-lose)
BANDIT_STAND_LOSE_P = 0.40     # share of losses that are stand-and-lose (all cargo) vs pay (1/3 cargo)
BANDIT_KILL_P = 0.15           # chance a merchant who stands and loses is killed on the road


def escort_weight_of(conn, j_or_cids, state=None):
    """Effective escort weight `sum(lance_strength) / LANCE_REF` of the knights
    escorting a merchant train (or a list of knight cids), falling back to head
    count when only an integer escort count is present."""
    if j_or_cids is None:
        return 0.0
    if isinstance(j_or_cids, (int, float)):
        return max(0.0, float(j_or_cids))
    if isinstance(j_or_cids, (list, tuple, set, frozenset)):
        cids = [str(c) for c in j_or_cids if c]
        if not cids:
            return 0.0
        if conn is None:
            return float(len(cids))
        try:
            from db import knights as _kn, manpower as _mp
            lmap = _kn.lance_strength_many(conn, cids)
            return sum(
                (float(lmap[c]) / _mp.LANCE_REF)
                if float(lmap.get(c) or 0.0) > 0.0 else 1.0
                for c in cids
            )
        except Exception:
            return float(len(cids))
    if isinstance(j_or_cids, dict):
        j = j_or_cids
        cargo = j.get("cargo") or {}
        n = max(0.0, float(cargo.get("escort") or 0.0))
        n_int = int(round(n))
        explicit = [
            str(c) for c in (
                cargo.get("escort_cids")
                or (j.get("party") or {}).get("knights")
                or []
            ) if c
        ]
        if explicit:
            use_cids = explicit[:n_int] if n_int > 0 else explicit
            w = escort_weight_of(conn, use_cids, state=state)
            rem = max(0, n_int - len(use_cids))
            return w + float(rem)
        if n <= 0.0:
            return 0.0
        if conn is not None:
            try:
                if _mine(conn, j, cargo.get("owner_title")):
                    from db import knights as _kn, lieges as _lg
                    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                                      "RETURN p.id ORDER BY p.id LIMIT 1")
                    pid = prow[0] if prow and prow[0] else None
                    top = _lg.top_title(conn, pid) if pid else None
                    if top:
                        fstate = (state if isinstance(state, dict) and "military" in state
                                  else _load_state(conn))
                        mil = (fstate.get("military") or {}).get(top) or {}
                        if isinstance(mil, dict) and mil.get("escort_cids"):
                            ros = _kn.roster(conn, top, state=fstate)
                            active = {k["cid"] for k in ros
                                      if k.get("duty") in ("escort", "hall")}
                            cids = [str(c) for c in (mil.get("escort_cids") or [])
                                    if c in active][:n_int]
                            if cids:
                                w = escort_weight_of(conn, cids, state=fstate)
                                rem = max(0, n_int - len(cids))
                                return w + float(rem)
            except Exception:
                pass
        return float(n)
    return 0.0


def escort_loss_mult(men, conn=None):
    """Diminishing escort factor on bandit loss odds: 1 / (1 + m / 4), where `m`
    is `sum(lance_strength) / LANCE_REF` of the escorting knights (or a count)."""
    if isinstance(men, (list, tuple, set, frozenset, dict)):
        m = escort_weight_of(conn, men)
    else:
        m = max(0.0, float(men or 0.0))
    return 1.0 / (1.0 + m / 4.0)


def bandit_loss_p(men, base_p=BANDIT_BASE_LOSS_P, conn=None):
    """Odds of a loss (PAY or STAND-and-LOSE rather than STAND-and-WIN) for
    a merchant_run with `men` escort weight (`sum(lance_strength) / LANCE_REF`)."""
    return float(base_p) * escort_loss_mult(men, conn=conn)


def _active_state(conn, state=None):
    """Return (finance_state_dict, should_save, day_ord). If `state` is passed in
    or an enclosing daily_step / daily / daily_pass / weekly / _run_month frame
    holds a live `state` dict, mutate that dict in place so the outer caller's
    save (or a probe's in-memory dict) sees the changes and never clobbers them;
    otherwise load and save GameState.finance_state directly."""
    if isinstance(state, dict):
        return _ensure(state), False, None
    try:
        f = sys._getframe(1)
        for _ in range(8):
            if f is None:
                break
            if f.f_code.co_name in ("daily_step", "daily", "daily_pass", "weekly", "_run_month"):
                cand = f.f_locals.get("state")
                d_ord = f.f_locals.get("day_ord") or f.f_locals.get("d_ord")
                if isinstance(cand, dict):
                    return _ensure(cand), False, (int(d_ord) if d_ord is not None else None)
            f = f.f_back
    except Exception:
        pass
    st = _ensure(_load_state(conn))
    return st, True, None


def _banditry(blob):
    try:
        return max(0, min(100, int(blob.get("banditry", 30))))
    except (TypeError, ValueError):
        return 30


# ---------------------------------------------------------------------------
# Building a train
# ---------------------------------------------------------------------------

_E = {"engine": None}


def _engine_for(conn, engine=None):
    if engine is not None:
        return engine
    from db import noble_travel
    if getattr(noble_travel, "_engine", None) is not None:
        return noble_travel._engine
    if _E["engine"] is None:
        from db.travel_routing import RouteEngine
        _E["engine"] = RouteEngine(conn)
    return _E["engine"]


def _leg_counties(engine, legs, dest_county):
    """The counties each day-leg rides through, in order (travel_model.county_of walks the
    engine's containment, no queries). A leg whose nodes sit under no county is credited
    to the destination's."""
    from db.travel_model import county_of
    cache, out = {}, []
    for leg in legs:
        seen = []
        for edge in leg.get("edges") or []:
            for nid in edge:
                c = county_of(engine, nid, cache)
                if c and c not in seen:
                    seen.append(c)
        out.append(seen or [dest_county])
    return out


ROUTE_CACHE_MAX = 400          # roads held (a pair of markets each): a few hundred x ~100 KB
_ROUTES = {"token": None, "map": OrderedDict()}


def _route_token(engine):
    """What the cached roads were drawn from: the engine, its synced hidden-site set, and the
    size of its graph. Syncing hidden sites first reloads the graph when a site is found, so a
    reload or a rebuilt engine shows up here as a different token and drops every cached road."""
    sync = getattr(engine, "_sync_hidden", None)
    if callable(sync):
        sync()
    g = getattr(engine, "G", None)
    return (id(engine),
            g.number_of_nodes() if g is not None else -1,
            g.number_of_edges() if g is not None else -1,
            len(getattr(engine, "toll_edges", None) or ()),
            len(getattr(engine, "inns", None) or ()),
            frozenset(getattr(engine, "_hidden_ids", None) or ()))


def _route_static(engine, src_sid, dst_sid, tok=None):
    """The UNFILTERED carriage itinerary between two settlements, cached by (src, dst) - or
    None when no road joins them. The object is SHARED: callers read it, never mutate it
    (_carriage_itinerary hands out copies of the two small mutable parts)."""
    from db.travel_model import build_itinerary
    tok = tok if tok is not None else _route_token(engine)
    if _ROUTES["token"] != tok:
        _ROUTES["map"].clear()
        _ROUTES["token"] = tok
    cache = _ROUTES["map"]
    key = (src_sid, dst_sid)
    if key in cache:
        cache.move_to_end(key)
        return cache[key]
    route = engine.get_route_between(src_sid, dst_sid, mode="carriage")
    itinerary = None
    if route.get("success"):
        itinerary = build_itinerary(engine, route, "carriage", TRAIN_DEPART_MINUTE)
        if itinerary is not None and not itinerary.get("legs"):
            itinerary = None
    cache[key] = itinerary
    while len(cache) > ROUTE_CACHE_MAX:
        cache.popitem(last=False)
    return itinerary


def _carriage_itinerary(engine, src_sid, dst_sid, min_minutes=60):
    if not src_sid or not dst_sid or src_sid == dst_sid:
        return None
    itinerary = _route_static(engine, src_sid, dst_sid)
    if itinerary is None or itinerary["riding_minutes"] <= min_minutes:
        return None
    # legs and path are shared with the cache (read-only); tolls are stamped `own` per leader
    # by tolls.mark_own and borders ride in the row, so those two are the caller's own copy.
    out = dict(itinerary)
    out["tolls"] = copy.deepcopy(itinerary.get("tolls") or [])
    out["borders"] = copy.deepcopy(itinerary.get("borders") or [])
    out["rk"] = [src_sid, dst_sid]
    return out


def _build_row(conn, engine, origin_cid, dest, good, day_ord, existing_ids,
               sponsor_cid=None, econ_st=None, away_cids=None, lots_override=None,
               itinerary=None, cart_id=None, owner_title=None, leader_cid=None,
               leader_name=None, units_override=None, from_barn="", to_barn="",
               paid_d=0, escort=0, merchant_pays=True, room_d=None):
    """One train row from `origin_cid`'s market to the wanting market `dest`, or None
    when no carriage road joins them, the county holds under one lot, or no merchant
    is available. ONE get_route_between call; nothing is saved.
    Trade pays its way: a merchant's own train (`merchant_pays`) is sized to the lots his
    purse can buy at the origin price (a merchant without coin is not picked), and `room_d`
    - what the destination's folk can still pay for - trims it further; fewer than one lot
    is no train. A sponsored run (`merchant_pays=False`) is paid for by its sponsor, who
    checks his own purse."""
    w = hop_table(conn)
    src_sid = w["market"].get(origin_cid)
    dst_sid = dest.get("settlement_id") or w["market"].get(dest.get("county_id") or "")
    if not src_sid or not dst_sid:
        return None
    st, own_econ = _active_econ(conn, econ_st)
    if cart_id:
        cart_rec = (st.get("carts") or {}).get(cart_id) or {}
        if not owner_title:
            owner_title = cart_rec.get("owner_title") or ""
        if not sponsor_cid:
            sponsor_cid = cart_rec.get("owner_cid") or None
        if from_barn:
            b_stock = econ.barn(st, from_barn)
            have = float(b_stock.get(good, 0.0) or 0.0)
        else:
            c_stock = (econ.county(st, origin_cid).get("stock") or {})
            have = float(c_stock.get(good, 0.0) or 0.0)
        if units_override is not None:
            have = max(have, float(units_override))
        if have < 1.0:
            return None
        if itinerary is None:
            itinerary = _carriage_itinerary(engine, src_sid, dst_sid)
            if itinerary is None:
                return None
        merch_cid = str(leader_cid or cart_rec.get("carter") or "")
        if not merch_cid:
            return None
        crow = _one(conn, "MATCH (c:Character {id: $id}) "
                          "RETURN c.name, coalesce(c.is_dead, false), "
                          "coalesce(c.gaoled_until_day, 0), coalesce(c.outlawed, false)",
                    {"id": merch_cid})
        if (not crow or bool(crow[1]) or int(crow[2] or 0) > day_ord
                or bool(crow[3]) or _is_prisoner(conn, merch_cid)):
            return None
        merch_name = str(leader_name or crow[0] or "Carter")
        _move_char_to(conn, merch_cid, src_sid)
    else:
        c_stock = (econ.county(st, origin_cid).get("stock") or {})
        have = float(c_stock.get(good, 0.0) or 0.0)
        if have < LOT_UNITS:
            return None
        if itinerary is None:
            itinerary = _carriage_itinerary(engine, src_sid, dst_sid)
            if itinerary is None:
                return None
        p_src0 = econ.price_d(st, origin_cid, good) if good in ec.GOODS else _good_price(good)
        merch_cid, merch_name = ensure_merchant_for_settlement(
            conn, st, src_sid, county_id=origin_cid, away_cids=away_cids,
            min_gold=(LOT_UNITS * p_src0) if merchant_pays else 0
        )
        if not merch_cid:
            return None
        if own_econ:
            econ.save(conn, st)

    base = f"mrun_{day_ord}_{zlib.crc32(src_sid.encode()):08x}"
    trip_id, n = base, 0
    while trip_id in existing_ids:
        n += 1
        trip_id = f"{base}_{n}"
    if cart_id:
        raw_lots = int(lots_override) if lots_override else ec.CART_LOTS
        if units_override is not None:
            units = round(float(units_override), 2)
            lots = max(1, int(round(units / LOT_UNITS)))
        else:
            max_lots = max(1, int(have // LOT_UNITS))
            lots = max(1, min(raw_lots, max_lots))
            units = round(min(float(lots * LOT_UNITS), have), 2)
    else:
        max_lots = int(have // LOT_UNITS)
        raw_lots = int(lots_override) if lots_override else (1 + int(h01(f"lots|{trip_id}") * 3))
        lots = max(1, min(raw_lots, max_lots))
        p_o = econ.price_d(st, origin_cid, good) if good in ec.GOODS else _good_price(good)
        if merchant_pays:                 # he buys the cargo: whole lots his purse covers
            lots = min(lots, int(purse.balance(conn, (purse.CHAR, merch_cid)) // max(1, LOT_UNITS * p_o)))
        if room_d is not None:            # ...and the destination's folk must be able to pay for it
            p_d = econ.price_d(st, dest["county_id"], good) if good in ec.GOODS else _good_price(good)
            lots = min(lots, int(room_d // max(1.0, LOT_UNITS * p_d)))
        if lots < 1:
            return None
        units = round(float(lots * LOT_UNITS), 2)
    price = _good_price(good)
    p_src = econ.price_d(st, origin_cid, good) if good in ec.GOODS else price
    p_dst0 = econ.price_d(st, dest["county_id"], good) if good in ec.GOODS else price
    origin_struct = market_structure_of(conn, src_sid)
    warden = None
    if origin_struct:
        master = te._master_of(conn, origin_struct, "Market")
        warden = master["cid"] if master else None
    legs = itinerary["legs"]
    toll_rows = tolls.mark_own(conn, list(itinerary.get("tolls") or []),
                               sponsor_cid if (cart_id and sponsor_cid) else merch_cid)
    cargo = {
        "good": good, "lots": lots,
        "units": units,
        # a cart: its worth at the base price; a train: what the cargo cost at the origin price
        # (the stake). dest_pay_d: what the destination's folk are estimated to pay on arrival -
        # the whole price, the dues inside it (their promise, counted against their buying power
        # while the train is on the road).
        "value_d": int(round(units * price)) if cart_id else int(round(units * p_src)),
        "dest_pay_d": int(units * p_dst0),
        "origin_price_d": p_src,
        "origin_county": origin_cid, "dest_county": dest["county_id"],
        "origin_market": origin_struct, "dest_market": dest.get("structure_id"),
        "dest_settlement": dst_sid, "warden_cid": warden or "",
        "sponsor_cid": sponsor_cid, "escort": int(escort or 0),
    }
    if cart_id:
        cargo["cart_id"] = str(cart_id)
        cargo["owner_title"] = str(owner_title or "")
        if from_barn:
            cargo["from_barn"] = str(from_barn)
        if to_barn:
            cargo["to_barn"] = str(to_barn)
        if paid_d:
            cargo["paid_d"] = int(paid_d)
    return {
        "char_id": merch_cid, "char_name": merch_name,
        "from": src_sid, "to": dst_sid, "path": itinerary["path"],
        "minutes_total": itinerary["riding_minutes"], "minutes_done": 0,
        "is_player": False, "v": 2, "kind": KIND, "public": True,
        "trip_id": trip_id, "mode": "carriage", "tier": 1,
        "party": {"leader": merch_cid, "companions": [], "guards": [],
                  "wounded": [], "carriage": True},
        "provisions": len(legs), "provision_cap": max(6, len(legs)),
        "itinerary": legs, "borders": list(itinerary.get("borders") or []),
        "rk": itinerary.get("rk"),     # the road is rebuilt from this (see lean_rows)
        "tolls": toll_rows,
        "leg_index": 0, "state": "riding", "auto": True,
        "pending_event": None, "delay_min": 0, "resolved": [], "visit": None,
        "last_day": day_ord,           # spawned today; it first moves tomorrow
        "clock_day": -1,
        "clock_min": 0,
        "leg_counties": _leg_counties(engine, legs, dest["county_id"]),
        "cargo": cargo,
    }


def _build_return_row(conn, j, day_ord, engine=None, from_sid=None, unsold=None):
    """Build the homebound `merchant_return` journey (empty cargo, or only the goods the
    destination could not pay for - `unsold`, see return_unsold) from `from_sid`
    (or `j['to']`) back to `j['from']` for `j['char_id']`. Returns the row or None."""
    merch_cid = str(j.get("char_id") or "")
    if not merch_cid or merch_cid.startswith("train_"):
        return None
    crow = _one(conn, "MATCH (c:Character {id: $id}) "
                      "RETURN c.name, coalesce(c.is_dead, false)", {"id": merch_cid})
    if not crow or bool(crow[1]):
        return None
    merch_name = str(crow[0] or j.get("char_name") or "Merchant")
    w = hop_table(conn)
    cargo = j.get("cargo") or {}
    home_sid = j.get("from") or w["market"].get(cargo.get("origin_county") or "")
    here_sid = (from_sid or j.get("to") or cargo.get("dest_settlement")
                or w["market"].get(cargo.get("dest_county") or ""))
    if not home_sid or not here_sid or home_sid == here_sid:
        return None
    eng = _engine_for(conn, engine)
    itinerary = _carriage_itinerary(eng, here_sid, home_sid, min_minutes=0)
    if itinerary is None:
        return None
    legs = itinerary["legs"]
    home_cid = w["settlement_county"].get(home_sid) or cargo.get("origin_county") or ""
    toll_rows = tolls.mark_own(conn, list(itinerary.get("tolls") or []),
                               cargo.get("sponsor_cid") if cargo.get("cart_id") and cargo.get("sponsor_cid") else merch_cid)
    raw_tid = str(j.get("trip_id") or day_ord)
    ret_tid = raw_tid if raw_tid.startswith("mret_") else f"mret_{raw_tid}"
    ret_cargo = {}
    if cargo.get("cart_id"):
        ret_cargo["cart_id"] = str(cargo["cart_id"])
        ret_cargo["owner_title"] = str(cargo.get("owner_title") or "")
        if cargo.get("sponsor_cid"):
            ret_cargo["sponsor_cid"] = cargo["sponsor_cid"]
    if unsold:
        ret_cargo["unsold"] = unsold
    return {
        "char_id": merch_cid, "char_name": merch_name,
        "from": here_sid, "to": home_sid, "path": itinerary["path"],
        "minutes_total": itinerary["riding_minutes"], "minutes_done": 0,
        "is_player": False, "v": 2, "kind": RETURN_KIND, "public": True,
        "trip_id": ret_tid, "mode": "carriage", "tier": 1,
        "party": {"leader": merch_cid, "companions": [], "guards": [],
                  "wounded": [], "carriage": True},
        "provisions": len(legs), "provision_cap": max(6, len(legs)),
        "itinerary": legs, "borders": list(itinerary.get("borders") or []),
        "rk": itinerary.get("rk"),     # the road is rebuilt from this (see lean_rows)
        "tolls": toll_rows,
        "leg_index": 0, "state": "riding", "auto": True,
        "pending_event": None, "delay_min": 0, "resolved": [], "visit": None,
        "last_day": day_ord,
        "clock_day": day_ord if j.get("clock_day") == day_ord else -1,
        "clock_min": 1440 if j.get("clock_day") == day_ord else 0,
        "leg_counties": _leg_counties(eng, legs, home_cid),
        "cargo": ret_cargo,
    }


def _is_cut(econ_st, cid="", fort=""):
    from db import econ_war as _ew
    return _ew.is_cut(econ_st, cid, fort)


def _nearest_wanting(w, markets, origin_cid, goods, noroute, econ_st=None):
    """(market, good_list) for the nearest wanting market that wants one of `goods`,
    hop distance first, settlement id breaking ties; falls back to the nearest
    reachable market when all counties share the same initial surplus on Day 0."""
    if econ_st is not None and _is_cut(econ_st, origin_cid):
        return None
    best = None
    fallback = None
    for m in markets:
        c = m["county_id"]
        d = w["hops"].get(origin_cid, {}).get(c)
        if c == origin_cid or d is None or f"{origin_cid}|{c}" in noroute:
            continue
        if econ_st is not None and _is_cut(econ_st, c):
            continue
        want = [g for g in wants_of(m) if g in goods]
        if econ_st is not None and not want:
            w_econ = set(econ.wanted_goods(econ_st, c))
            want = [g for g in goods if g in w_econ or econ.price_d(econ_st, c, g) > econ.price_d(econ_st, origin_cid, g)]
        if want:
            if best is None or (d, m["settlement_id"]) < best[0]:
                best = ((d, m["settlement_id"]), m, want)
        elif goods:
            if fallback is None or (d, m["settlement_id"]) < fallback[0]:
                fallback = ((d, m["settlement_id"]), m, list(goods))
    if best is not None:
        return best[1:]
    return fallback[1:] if fallback else None


def train_cap(conn):
    """The active merchant_run cap (scarcity v2.3): one live train per TRAIN_COUNTIES_PER
    counties, never fewer than MAX_TRAINS (was a flat 6 for the whole world)."""
    return max(MAX_TRAINS, len(hop_table(conn)["counties"]) // TRAIN_COUNTIES_PER)


def _lots_for_margin(margin, p_src, key):
    """Lots a margin-ranked train loads (scarcity v2.3): LOTS_MIN..LOTS_MAX by how fat the
    margin is against the origin price (a bigger margin, a bigger train), nudged by one
    lot either way on a keyed roll so two equal runs do not always match."""
    frac = max(0.0, min(1.0, float(margin) / max(1.0, float(p_src)) / LOTS_FULL_MARGIN))
    lots = LOTS_MIN + int(round(frac * (LOTS_MAX - LOTS_MIN))) + int(h01(f"lots|{key}") * 3) - 1
    return max(LOTS_MIN, min(LOTS_MAX, lots))


MARKET_ORDER = 0.10   # economy round 2 S2: a fully well-kept pair of counties ranks 10% fatter


def _rank_score(margin, econ_st, src_cid, dst_cid):
    """Economy round 2 (S2/R3): the margin a train is RANKED by. A well-run county both sells its
    folk's surplus out and draws what it lacks (honest weights, a clerk of the market, safe stalls), so
    the pair's stewards' effective skills (econ_st["stw"], the weekly map; 0 = no steward = neutral)
    lift the score by MARKET_ORDER x (eff_src + eff_dst)/40. For RANKING only: the lots a train loads
    (_lots_for_margin), the sponsors' floor and every coin figure read the TRUE margin."""
    stw = (econ_st or {}).get("stw") or {}
    eff = float(stw.get(src_cid, 0) or 0) + float(stw.get(dst_cid, 0) or 0)
    return float(margin) * (1.0 + MARKET_ORDER * eff / 40.0)


def _county_candidates(w, markets, econ_st, cid, day_ord, noroute, room=None):
    """Every profitable run out of county `cid` (the ONE ranking: merchants and NPC
    sponsors read it): [(margin, hops, dest settlement id, good, dest market, p_src)] for
    each good the county holds in surplus (a lot or more, not a banned food export) that a
    chartered market elsewhere pays more for than the origin price + the road's estimated
    tolls and risk. The margin is the merchant's: what the destination's folk will pay him
    (the price less the market dues) less what he pays the origin. Perfect price knowledge, as the
    merchants have. `room` ({county: pence its folk can still pay, see spawn_weekly}) drops a
    destination that cannot pay for even one lot - trains are not sent where the buyer cannot
    pay."""
    out = []
    if _is_cut(econ_st, cid):
        return out
    surplus = econ.surplus_goods(econ_st, cid)
    if not surplus:
        return out
    forbid_food = econ.edict_active(econ_st, cid, "forbid_export", day_ord)
    c_stock = (econ.county(econ_st, cid).get("stock") or {})
    for good in surplus:
        if forbid_food and ec.is_food(good):
            continue
        have = float(c_stock.get(good, 0.0) or 0.0)
        if have < LOT_UNITS:
            continue
        p_src = econ.price_d(econ_st, cid, good)
        for m in markets:
            dst_cid = m["county_id"]
            if dst_cid == cid or _is_cut(econ_st, dst_cid) or f"{cid}|{dst_cid}" in noroute:
                continue
            d_hops = w["hops"].get(cid, {}).get(dst_cid)
            if d_hops is None:
                continue
            p_dst = econ.price_d(econ_st, dst_cid, good)
            if p_dst <= p_src:
                continue
            net_dst = p_dst * (1.0 - charter_mult(econ_st, dst_cid) / DUES_DIVISOR)   # what the merchant takes a unit, the dues off
            if room is not None and room.get(dst_cid, 0) < LOT_UNITS * p_dst:
                continue                                       # ...the folk there pay the whole price
            tolls_est = 0.2 * d_hops
            risk_est = 0.1 * d_hops
            margin = net_dst - p_src - tolls_est - risk_est
            if margin > 0:
                out.append((margin, d_hops, m["settlement_id"], good, m, p_src))
    return out


def _dest_room(conn, state, markets, journeys, titles, econ_st=None):
    """{market county: pence its folk can still pay on arrival}: their buying power less what
    the trains, wains and cogs already on the road have been promised (`inflight_pay`).
    (`titles` is kept for the callers' signature; the market's buyer is its folk, v2.19 B.)"""
    flying = inflight_pay(journeys)
    if econ_st is None:
        econ_st, _own = _active_econ(conn)
    return {m["county_id"]: buying_power(conn, state, m["county_id"], flying.get(m["county_id"], 0),
                                         econ_st=econ_st)
            for m in markets}


def _load_row(conn, state, row, econ_st, cid, good, o_title, payer, day_ord, why):
    """Take the cargo out of the origin store and PAY the origin county's folk for it, its Count
    title taking the market dues (pay_origin, v2.19 B). Returns the pence paid, or 0 with the store
    untouched when the payer cannot meet it (no train goes)."""
    cg = row["cargo"]
    taken = econ.take(econ_st, cid, good, cg["lots"] * LOT_UNITS)
    if taken <= 0:
        return 0
    paid = pay_origin(conn, state, payer, o_title, taken, int(cg["origin_price_d"]),
                      key=f"trade_buy|{row['trip_id']}", day_ord=day_ord, why=why,
                      o_cid=cid, econ_st=econ_st)
    if paid <= 0:
        econ.give(econ_st, cid, good, taken)
        return 0
    cg["units"] = taken
    cg["value_d"] = int(paid)
    cg["paid_d"] = int(paid)
    return int(paid)


def _fill_mandates(conn, state, w, markets, eng, econ_st, journeys, day_ord, week, cap,
                   existing_ids, away_cids, noroute, titles=None, room=None):
    """The NPC ruler's sponsored trains (scarcity v2.3). ruler_ai.month leaves a mandate in
    finance_state["train_mandates"][top title] when a solvent ruler with a glut in a held
    county rolls to send one: his reserve, the most he may stake, his counties, a deadline.
    Here - the weekly beat, with live econ and the road - the best run out of his counties
    (the SAME ranking the merchants use, SPONSOR_MIN_MARGIN or better) is built and the
    stake (lots x 10 x the live origin price) is PAID to the origin county's title out of his
    top title's treasury, never taking it below his reserve; the cargo comes out of the county
    store. On arrival the destination's title pays him for it (on_arrival). A mandate nothing
    fits stays until its deadline. Returns the rows spawned."""
    spawned = []
    mand = state.get("train_mandates")
    if not isinstance(mand, dict) or not mand:
        return spawned
    titles = titles if titles is not None else county_titles(conn)
    for top in sorted(mand):
        m = mand[top]
        if not isinstance(m, dict) or int(m.get("until") or 0) < day_ord:
            mand.pop(top, None)
            continue
        if len(_live(journeys)) >= cap:
            break
        best = None
        for cid in sorted(m.get("counties") or ()):
            if cid not in w["market"] or cid not in titles:
                continue
            for margin, d_hops, dsid, good, dest, p_src in _county_candidates(
                    w, markets, econ_st, cid, day_ord, noroute, room=room):
                if margin < SPONSOR_MIN_MARGIN * p_src:
                    continue
                key = (-round(_rank_score(margin, econ_st, cid, dest["county_id"]), 4),
                       d_hops, dsid, good, cid)
                if best is None or key < best[0]:
                    best = (key, cid, good, dest, margin, p_src, d_hops)
        if best is None:
            continue
        _k, cid, good, dest, margin, p_src, d_hops = best
        itinerary = _carriage_itinerary(eng, w["market"][cid], dest["settlement_id"])
        if itinerary is None:
            noroute[f"{cid}|{dest['county_id']}"] = True
            continue
        per_lot = LOT_UNITS * p_src
        chest = purse.balance(conn, (purse.TITLE, top)) - int(m.get("reserve") or 0)
        lots = min(_lots_for_margin(margin, p_src, f"{week}|{top}|{cid}|{good}"),
                   min(chest, int(m.get("max_d") or 0)) // max(1, per_lot))
        if lots < 1:
            continue                      # the chest cannot stake even one lot above his reserve
        row = _build_row(conn, eng, cid, dest, good, day_ord, existing_ids,
                         econ_st=econ_st, away_cids=away_cids, itinerary=itinerary,
                         lots_override=lots, merchant_pays=False,
                         room_d=(room or {}).get(dest["county_id"]))
        if row is None:
            continue
        stake = _load_row(conn, state, row, econ_st, cid, good, titles.get(cid),
                          (purse.TITLE, top), day_ord,
                          f"Goods bought for a sponsored train ({_good_word(good)})")
        if stake <= 0:
            continue                      # a title with no purse sends nothing
        row["cargo"]["sponsor_title"] = top
        if room is not None:
            room[dest["county_id"]] = room.get(dest["county_id"], 0) - int(row["cargo"]["dest_pay_d"])
        journeys.append(row)
        spawned.append(row)
        away_cids.add(row["char_id"])
        existing_ids.add(row["trip_id"])
        mand.pop(top, None)
        try:
            from db import ruler_ai
            ruler_ai.ai_log(state, day_ord, "sponsor", ruler=m.get("holder") or "", top=top,
                            good=good, lots=int(row["cargo"]["lots"]), stake=stake,
                            frm=cid, to=dest["county_id"], margin=round(margin, 2))
        except Exception as exc:
            print(f"[trains] sponsor log skipped: {exc}")
    return spawned


def spawn_weekly(conn, state, week, day_ord, econ=None, engine=None):
    """Weekly realm merchant train spawn.

    Uses the LIVE `econ` dict when passed in (e.g. from finance_sweep.weekly);
    loads and saves `econ` itself only when `econ is None`. Retires any legacy
    'train_' rows first. Ranks candidate runs `(origin_county, dest_market, good)`
    where `good in surplus_goods(origin)` and the destination's title will pay more for it
    than the origin price + tolls + risk (`_county_candidates`: the destination must also be
    able to pay for at least one lot), spawning at most `1 + len(counties) // SPAWN_COUNTIES_PER`
    new trains (capped at `train_cap` active `merchant_run` rows, lots 3..10 by margin, then
    trimmed to what the merchant's purse and the destination's chest can pay). The merchant PAYS
    the origin county's title for the cargo (`db.econ.take` out of its store); nothing is minted.
    Falls back to the round-robin cursor when all counties sit at uniform Day-0 seed prices.
    Returns the first spawned row, or None."""
    from db import journey_runtime
    if econ is not None and not isinstance(econ, dict):
        engine, econ = econ, None
    _ensure(state)
    econ_st, own_econ = _active_econ(conn, econ)
    journeys = _journeys(conn)
    retired = _retire_old_train_rows(conn, journeys, econ_st)
    if retired:
        journeys = [j for j in journeys if not _is_legacy_train_row(j)]

    if int(state["train_week"]) >= week:
        if retired:
            _save_journeys(conn, journeys)
            if own_econ:
                globals()["econ"].save(conn, econ_st)
        return None
    state["train_week"] = week

    live_runs = _live(journeys)
    cap = train_cap(conn)
    if len(live_runs) >= cap:
        if retired:
            _save_journeys(conn, journeys)
            if own_econ:
                globals()["econ"].save(conn, econ_st)
        return None

    w = hop_table(conn)
    producers = sorted(w["market"])
    if not producers:
        return None
    markets = wanting_markets(conn)
    if not markets:
        return None

    eng = _engine_for(conn, engine)
    away_cids = journey_runtime.travelling_cids(journeys) | {
        str(j.get("char_id") or "") for j in journeys if j.get("char_id")
    } | staying_cids(econ_st)
    existing_ids = {j.get("trip_id") for j in journeys}
    noroute = state["train_noroute"]
    start = int(state["train_cursor"]) % len(producers)
    order_idx = {producers[(start + i) % len(producers)]: i for i in range(len(producers))}
    # Trade pays its way: every county with a Count title can sell; a destination can only be sent
    # what its folk can pay for (their buying power less the trains already promised to it).
    titles = county_titles(conn)
    room = _dest_room(conn, state, markets, journeys, titles, econ_st=econ_st)

    # NPC realms first: a ruler_ai mandate (his month said "send one") is filled from his own
    # counties' best run, the stake paid from his treasury (scarcity v2.3).
    spawned = _fill_mandates(conn, state, w, markets, eng, econ_st, journeys, day_ord, week,
                             cap, existing_ids, away_cids, noroute, titles=titles, room=room)
    live_runs = _live(journeys)

    # Tier 1: positive price-margin runs across the realm.
    candidates = []
    for cid in producers:
        if cid not in titles or _is_cut(econ_st, cid):
            continue                      # no Count title or besieged
        for margin, d_hops, dsid, good, m, p_src in _county_candidates(
                w, markets, econ_st, cid, day_ord, noroute, room=room):
            candidates.append((
                -round(_rank_score(margin, econ_st, cid, m["county_id"]), 4),
                order_idx.get(cid, 0),
                d_hops,
                dsid,
                good,
                cid,
                m,
                margin,
                p_src,
            ))
    candidates.sort(key=lambda x: x[:5])

    quota = min(cap - len(live_runs), max(1, 1 + len(w["counties"]) // SPAWN_COUNTIES_PER))
    used_origins = {r["cargo"]["origin_county"] for r in spawned}
    n_merchant = 0
    for _neg_m, _ord, _dh, _dsid, good, cid, dest, margin, p_src in candidates:
        if n_merchant >= quota or len(_live(journeys)) >= cap:
            break
        if cid in used_origins:
            continue
        c_stock = (globals()["econ"].county(econ_st, cid).get("stock") or {})
        have = float(c_stock.get(good, 0.0) or 0.0)
        if have < LOT_UNITS:
            continue
        itinerary = _carriage_itinerary(eng, w["market"][cid], dest["settlement_id"])
        if itinerary is None:
            noroute[f"{cid}|{dest['county_id']}"] = True
            continue
        lots = _lots_for_margin(margin, p_src, f"{week}|{cid}|{dest['county_id']}|{good}")
        row = _build_row(conn, eng, cid, dest, good, day_ord, existing_ids,
                         econ_st=econ_st, away_cids=away_cids, itinerary=itinerary,
                         lots_override=lots, room_d=room.get(dest["county_id"], 0))
        if row is None:
            continue
        if _load_row(conn, state, row, econ_st, cid, good, titles.get(cid),
                     (purse.CHAR, row["char_id"]), day_ord,
                     f"Goods sold abroad ({_good_word(good)})") <= 0:
            continue
        room[dest["county_id"]] = room.get(dest["county_id"], 0) - int(row["cargo"]["dest_pay_d"])
        journeys.append(row)
        spawned.append(row)
        n_merchant += 1
        used_origins.add(cid)
        away_cids.add(row["char_id"])
        existing_ids.add(row["trip_id"])
        state["train_cursor"] = (producers.index(cid) + 1) % len(producers)

    # Tier 2 fallback: uniform seed prices (e.g. Day 0 before week_step) - walk
    # the round-robin cursor so a fresh world still dispatches a train.
    if not spawned:
        for step in range(len(producers)):
            cid = producers[(start + step) % len(producers)]
            if cid not in titles or _is_cut(econ_st, cid):
                continue
            forbid_food = globals()["econ"].edict_active(econ_st, cid, "forbid_export", day_ord)
            surplus = globals()["econ"].surplus_goods(econ_st, cid)
            c_stock = (globals()["econ"].county(econ_st, cid).get("stock") or {})
            goods = [g for g in surplus
                     if float(c_stock.get(g, 0.0) or 0.0) >= LOT_UNITS
                     and not (forbid_food and ec.is_food(g))]
            if not goods:
                goods = [g for g in _produce(w, cid, _county_blob(conn, cid))
                         if float(c_stock.get(g, 0.0) or 0.0) >= LOT_UNITS
                         and not (forbid_food and ec.is_food(g))]
            if not goods:
                continue
            pick = _nearest_wanting(w, markets, cid, goods, noroute, econ_st=econ_st)
            if pick is None:
                continue
            dest, want = pick
            state["train_cursor"] = (start + step + 1) % len(producers)
            good = want[int(h01(f"traingood|{week}|{cid}") * len(want)) % len(want)]
            itinerary = _carriage_itinerary(eng, w["market"][cid], dest["settlement_id"])
            if itinerary is None:
                noroute[f"{cid}|{dest['county_id']}"] = True
                if retired:
                    _save_journeys(conn, journeys)
                    if own_econ:
                        globals()["econ"].save(conn, econ_st)
                return None
            row = _build_row(conn, eng, cid, dest, good, day_ord, existing_ids,
                             econ_st=econ_st, away_cids=away_cids, itinerary=itinerary,
                             room_d=room.get(dest["county_id"], 0))
            if row is None:
                continue
            if _load_row(conn, state, row, econ_st, cid, good, titles.get(cid),
                         (purse.CHAR, row["char_id"]), day_ord,
                         f"Goods sold abroad ({_good_word(good)})") <= 0:
                continue
            room[dest["county_id"]] = room.get(dest["county_id"], 0) - int(row["cargo"]["dest_pay_d"])
            journeys.append(row)
            spawned.append(row)
            break

    if spawned or retired:
        _save_journeys(conn, journeys)
        if own_econ:
            globals()["econ"].save(conn, econ_st)
    return spawned[0] if spawned else None


# ---------------------------------------------------------------------------
# The daily legs
# ---------------------------------------------------------------------------

def _worst_county(conn, j, idx, blobs):
    """(county_id, banditry) of the lawless-most county on the leg being ridden — the
    one the robbery is charged to. Live values, read from the county blobs; ties go to
    the lower id."""
    per_leg = j.get("leg_counties") or []
    ids = per_leg[min(idx, len(per_leg) - 1)] if per_leg else []
    best = None
    for cid in ids:
        if cid not in blobs:
            blobs[cid] = _county_blob(conn, cid)
        b = _banditry(blobs[cid])
        if best is None or (-b, cid) < (-best[1], best[0]):
            best = (cid, b)
    fallback_cid = (j.get("cargo") or {}).get("dest_county") or ""
    return best or (fallback_cid, 30)


def clamp_train_escorts(conn, state=None, journeys=None):
    """If the lord recalled a knight from `escort_cids` while a train is on the
    road (Knights P3 edge guard), clamp active trains' `cargo['escort']` so no
    train keeps an escort that is no longer assigned."""
    changed = False
    try:
        own_j = journeys is None
        if own_j:
            journeys = _journeys(conn)
        if not any(int((j.get("cargo") or {}).get("escort") or 0) > 0
                   for j in journeys if j.get("kind") == KIND):
            return False        # no escorted train rides: nothing to clamp, no queries to spend (scarcity P0)
        from db import knights, lieges
        prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                          "RETURN p.id ORDER BY p.id LIMIT 1")
        if not prow or not prow[0]:
            return False
        pid = prow[0]
        top = lieges.top_title(conn, pid)
        if not top:
            return False
        fstate = state if isinstance(state, dict) and "military" in state else _load_state(conn)
        mil = (fstate.get("military") or {}).get(top)
        if not isinstance(mil, dict):
            return False
        if "escort_cids" in mil:
            ros = knights.roster(conn, top, state=fstate)
            active = {k["cid"] for k in ros if k.get("duty") in ("escort", "hall")}
            avail = sum(1 for c in (mil.get("escort_cids") or []) if c in active)
        elif "escort" in mil:
            avail = max(0, int(mil.get("escort") or 0))
        else:
            return False
        left = avail
        for j in journeys:
            if j.get("kind") != KIND:
                continue
            cg = j.get("cargo") or {}
            cur = max(0, int(cg.get("escort") or 0))
            if cur <= 0:
                continue                # (checked before _mine: it is two queries a train)
            if not _mine(conn, j, cg.get("owner_title")):
                continue
            take = min(cur, left)
            if take != cur:
                cg["escort"] = take
                changed = True
            left = max(0, left - take)
        if changed and own_j:
            _save_journeys(conn, journeys)
    except Exception:
        pass
    return changed


def daily_step(conn, state, day_ord, econ=None):
    """Fallback for days the clock did not cover: for each merchant row
    ('merchant_run' or 'merchant_return') that existed before P = day_ord - 1
    (spawn day < day_ord), advance by (1440 - moved) minutes for day P via
    journey_runtime.advance_party, stamp fallback_day = P, and call on_arrival
    on 'arrived' (appending any return row to the saved journeys). A row is
    never moved by daily_step for the current day. Also retires legacy 'train_'
    rows from old saves. Returns {"moved", "robbed", "arrived"} (trip ids)."""
    from db import journey_runtime
    _ensure(state)
    econ_st, own_econ = _active_econ(conn, econ)
    # the stays first: a merchant whose depart day has come gets his return row (saved into the
    # journeys) BEFORE the rows are read, and the row is stamped today so nothing moves it today
    from db import merchant_stay
    _stay_rows, _stay_changed = merchant_stay.daily(conn, state, day_ord, econ_st)
    journeys = _journeys(conn)
    retired = _retire_old_train_rows(conn, journeys, econ_st)
    if retired:
        journeys = [j for j in journeys if not _is_legacy_train_row(j)]
    clamped = clamp_train_escorts(conn, state=state, journeys=journeys)
    clock_end_min = (journey_runtime.WAKE_MINUTE + journey_runtime.BREAK_CAMP_MIN) % 1440
    keep, robbed, arrived, moved = [], [], [], 0
    events = []
    P = day_ord - 1
    for j in journeys:
        if j.get("dissolved"):
            continue
        kind = j.get("kind")
        if kind not in ALL_ROAD_KINDS:
            keep.append(j)
            continue
        if int(j.get("clock_day", -1)) == day_ord or int(j.get("last_day", -1)) >= day_ord:
            keep.append(j)
            continue
        moved_min = int(j.get("clock_min", 0) or 0) if j.get("clock_day") == P else 0
        if j.get("fallback_day") == P or moved_min >= 1440:
            keep.append(j)
            continue
        legs = j.get("itinerary") or []
        idx = int(j.get("leg_index", 0) or 0)
        if idx >= len(legs):                 # finished on a day the effects were lost
            j["fallback_day"] = P
            j["last_day"] = day_ord
            arrived.append(j)
            continue
        status = journey_runtime.advance_party(
            j, 1440 - moved_min, events, clock_end_min, conn=conn
        )
        j["fallback_day"] = P
        j["last_day"] = day_ord
        if moved_min == 0:
            j["clock_day"] = P
            j["clock_min"] = 1440
        moved += 1
        if j.get("robbed_day") in (P, day_ord):
            robbed.append(j["trip_id"])
        if status == "dissolved" or j.get("dissolved"):
            continue
        legs = j.get("itinerary") or []
        if status == "arrived" or int(j.get("leg_index", 0) or 0) >= len(legs):
            arrived.append(j)
        else:
            keep.append(j)
    ret_rows = []
    for j in arrived:
        try:
            journey_runtime.arrive_party(conn, j, _set_live_loc, events)
        except Exception:
            pass
        ret = on_arrival(conn, j, state=state, day_ord=day_ord, events=events, econ=econ_st)
        if ret:
            ret_rows.append(ret)
            keep.append(ret)
    if len(keep) != len(journeys) or moved or clamped or retired or ret_rows:
        _save_journeys(conn, keep)
    if own_econ and (retired or arrived or robbed or _stay_changed):
        globals()["econ"].save(conn, econ_st)
    return {"moved": moved, "robbed": robbed,
            "arrived": [j["trip_id"] for j in arrived]}


def _names(conn, *county_ids):
    names = hop_table(conn)["counties"]
    return [names.get(c) or c for c in county_ids]


def on_bandits(conn, j, ev, state=None, day_ord=None):
    """Resolve a bandit ambush on a merchant journey (`merchant_run`; also
    tolerates `merchant_return` without killing).

    Escort men from `j['cargo']['escort']` lower the loss odds with diminishing
    returns (`1 / (1 + men / 4)`). Deterministic `h01` rolls keyed on `trip_id`
    and `leg` choose:
      * PAY: lose a third of the cargo; the train rides on;
      * STAND and WIN: keep all cargo; `finance_roads.note_ambush_won` for the county;
      * STAND and LOSE: all cargo gone; the merchant is wounded; with probability
        0.15 (`BANDIT_KILL_P`) he is killed (first move `LOCATED_IN` to the next
        stop or destination, then `death_engine.kill(conn, cid, 'road',
        killer_cid=outlaw)`, then `j['dissolved'] = True`); a wounded survivor
        who loses everything turns the row into a fresh `merchant_return` (empty
        cargo) riding home from where he stands.
    Every loss records `note_robbery` (+1 banditry for the county) - the goods
    are gone and so is the coin the merchant paid for them (no coin is made for
    the outlaw) - pushes a tiding for the origin/destination lords when relevant, and appends
    an entry to `state['train_log']` with the outcome."""
    ev = ev or {}
    trip_id = str(j.get("trip_id") or "")
    leg_no = int(ev.get("leg") if ev.get("leg") is not None
                 else (int(j.get("leg_index", 0) or 0) + 1))
    key = str(ev.get("key") or f"{trip_id}_{leg_no}_bandits")
    merch_cid = str((j.get("party") or {}).get("leader") or j.get("char_id") or "")

    # A merchant_return carries no cargo: bandits only rob him of coin (pay) or
    # wound him; never kill on the way home in this phase.
    if j.get("kind") == RETURN_KIND:
        old_cg = j.get("cargo") or {}
        if old_cg.get("cart_id"):
            j["cargo"] = {k: old_cg[k] for k in ("cart_id", "owner_title", "sponsor_cid", "unsold") if k in old_cg}
        else:
            # the goods the market would not buy ride home still: bandits take coin, not the
            # empty wagon's one unsold lot (they were not what the outlaws were after)
            j["cargo"] = {k: old_cg[k] for k in ("unsold",) if k in old_cg}
        from db import justice_engine
        outlaw, _ = justice_engine.pick_outlaw(conn, f"mret|{trip_id}|{leg_no}")
        effects = []
        if h01(f"mret_bandit|{trip_id}|{leg_no}") < 0.60 and merch_cid:
            have = purse.balance(conn, (purse.CHAR, merch_cid))
            take = min(have, 60)
            if take > 0:
                purse.transfer(conn, (purse.CHAR, merch_cid),
                               (purse.CHAR, outlaw) if outlaw else None,
                               take, "paid off bandits on the road", partial=True)
                effects.append(f"Paid {fm.fmt_lsd(take)} to bandits on the road.")
            outcome = "pay"
            narration = "Coin changes hands on the road home."
        else:
            party = j.setdefault("party", {})
            wounded = list(party.get("wounded") or [])
            if merch_cid and merch_cid not in wounded:
                wounded.append(merch_cid)
            party["wounded"] = wounded
            outcome = "lose"
            narration = "Bandits rough the empty wagon on the road home."
        resolved = list(j.get("resolved") or [])
        if key and key not in resolved:
            resolved.append(key)
        j["resolved"] = resolved
        return {"outcome": outcome, "killed": False, "wounded": outcome == "lose",
                "lost_lots": 0, "lost_units": 0.0, "lost_value_d": 0,
                "outlaw_cid": outlaw, "narration": narration,
                "effects": effects, "journal": None, "resolved": True}

    st, own_state, frame_day = _active_state(conn, state)
    if day_ord is None:
        day_ord = frame_day if frame_day is not None else _clock(conn)[0]

    legs = j.get("itinerary") or []
    idx = max(0, min(len(legs) - 1, leg_no - 1)) if legs else int(j.get("leg_index", 0) or 0)
    leg = legs[idx] if (legs and 0 <= idx < len(legs)) else {}
    road = ev.get("road") or leg.get("road") or "kings"
    cargo = j.get("cargo") or {}
    cart_id = str(cargo.get("cart_id") or j.get("cart_id") or "")
    owner_title = str(cargo.get("owner_title") or "")
    paid_d_orig = int(cargo.get("paid_d") or 0)
    o_cid = cargo.get("origin_county") or ""
    d_cid = cargo.get("dest_county") or ""
    county = ev.get("county") or _worst_county(conn, j, idx, {})[0] or o_cid or d_cid

    esc_w = escort_weight_of(conn, j, state=st)
    loss_p = bandit_loss_p(esc_w)
    r_loss = h01(f"mbandit_loss|{trip_id}|{leg_no}")
    r_mode = h01(f"mbandit_mode|{trip_id}|{leg_no}")
    r_kill = h01(f"mbandit_kill|{trip_id}|{leg_no}")

    forced = str(ev.get("outcome") or ev.get("force") or "").lower().strip()
    if forced in ("win", "stand_win", "stand-win"):
        outcome, killed = "win", False
    elif forced == "pay":
        outcome, killed = "pay", False
    elif forced in ("kill", "killed"):
        outcome, killed = "lose", True
    elif forced in ("lose", "stand_lose", "stand-lose"):
        outcome = "lose"
        killed = bool(ev["kill"]) if "kill" in ev else False
    else:
        if r_loss >= loss_p:
            outcome, killed = "win", False
        elif r_mode >= BANDIT_STAND_LOSE_P:
            outcome, killed = "pay", False
        else:
            outcome = "lose"
            killed = (bool(ev["kill"]) if "kill" in ev else (r_kill < BANDIT_KILL_P))

    good = cargo.get("good") or "grain_sack"
    price = _good_price(good)
    cur_lots = float(cargo.get("lots") or 0)
    cur_units = float(cargo.get("units") if "units" in cargo else cur_lots * LOT_UNITS)
    cur_val = int(cargo.get("value_d") if "value_d" in cargo else round(cur_units * price))

    effects = []
    if outcome == "win":
        _note_ambush_won(st, county)
        if own_state:
            _save_state(conn, st)
        resolved = list(j.get("resolved") or [])
        if key and key not in resolved:
            resolved.append(key)
        j["resolved"] = resolved
        narration = "The merchant train's guard holds the road; the bandits scatter into the brush."
        return {
            "outcome": "win", "killed": False, "wounded": False,
            "lost_lots": 0, "lost_units": 0.0, "lost_value_d": 0,
            "outlaw_cid": None, "county": county,
            "narration": narration, "effects": effects,
            "journal": "A merchant train beat off bandits on the road.",
            "resolved": True,
        }

    from db import justice_engine
    outlaw, _outlaw_name = justice_engine.pick_outlaw(conn, f"mrun|{trip_id}|{leg_no}")

    if outcome == "pay":
        lost_units = round(cur_units / 3.0, 2)
        rem_units = round(max(0.0, cur_units - lost_units), 2)
        lost_val = max(1, int(round(cur_val / 3.0))) if cur_val > 0 else 0
        rem_val = max(0, cur_val - lost_val)
        rem_lots_f = round(rem_units / LOT_UNITS, 2)
        rem_lots = int(round(rem_lots_f)) if abs(rem_lots_f - round(rem_lots_f)) < 1e-6 else rem_lots_f
        lost_lots_f = round(lost_units / LOT_UNITS, 2)
        lost_lots = int(round(lost_lots_f)) if abs(lost_lots_f - round(lost_lots_f)) < 1e-6 else lost_lots_f
        cargo["units"] = rem_units
        cargo["lots"] = rem_lots
        cargo["value_d"] = rem_val
        if cur_units > 0:                 # the destination owes for what is left, no more
            cargo["dest_pay_d"] = int(int(cargo.get("dest_pay_d") or 0) * rem_units / cur_units)
        wounded = False
        log_outcome = "pay"
        narration = "The merchant parts with a third of the load to buy the road."
    else:
        lost_units = round(cur_units, 2)
        lost_lots = int(round(cur_lots)) if abs(cur_lots - round(cur_lots)) < 1e-6 else round(cur_lots, 2)
        lost_val = cur_val
        wounded = True
        log_outcome = "killed" if killed else "stand_lose"
        narration = ("Bandits take the whole train and leave the merchant dead on the road."
                     if killed else
                     "Bandits take the whole train; the wounded merchant turns back empty-handed.")

    o_name, d_name = _names(conn, o_cid, d_cid)
    way = _ROAD_WORDS.get(road, "road")
    _note_robbery(st, county, day_ord)
    if county and lost_units > 0:
        try:
            from db import outlaw_sites as _os_mt
            _os_mt.stash_robbed_goods(conn, county, good, lost_units, day_ord)
        except Exception as _ose:
            print(f"[merchant] outlaw stash skipped: {_ose}")
    j["robbed_day"] = day_ord
    o_title, d_title = tolls.county_title(conn, o_cid), tolls.county_title(conn, d_cid)
    sponsored = bool((cargo.get("sponsor_cid") or "") and _mine(conn, j, owner_title))
    g_word = _good_word(good)
    if outcome == "pay":
        lines = [
            (owner_title or o_title, (f"your train out of {o_name} lost a third of its load on the {way}" if sponsored
                                      else f"the {o_name} train lost a third of its load on the {way}")),
            (d_title, f"a third of the {g_word} bound for {d_name} was taken on the {way}"),
        ]
    else:
        if cart_id and killed:
            first_line = f"your carter was slain on the {way} out of {o_name} and the cart was lost"
        elif sponsored:
            first_line = f"your train out of {o_name} was taken on the {way}"
        else:
            first_line = f"the {o_name} train was taken on the {way}"
        lines = [
            (owner_title or o_title, first_line),
            (d_title, f"the {g_word} bound for {d_name} was taken on the {way}"),
        ]
    told = False
    for title_id, line in lines:
        if not told and (sponsored or _mine(conn, j, title_id, owner_title)):
            _tell(st, line)
            told = True
        _log(st, {"kind": "robbed", "outcome": log_outcome, "killed": bool(killed),
                  "day": day_ord, "trip_id": trip_id, "char_id": merch_cid,
                  "good": good, "lots": lost_lots, "value_d": lost_val,
                  "origin_county": o_cid, "dest_county": d_cid,
                  "county": county, "title_id": title_id, "line": line})
    if own_state:
        _save_state(conn, st)

    # Trade pays its way: the outlaw takes the GOODS, which leave the economy; no coin is made
    # for him (the old "a train taken on the road" credit minted lost_val into his purse). The
    # merchant lost his goods AND the coin he paid for them - the risk of the trade.

    if outcome == "lose":
        if killed:
            dest = None
            try:
                from db.journey_runtime import current_stop
                stop = (leg.get("stop") if isinstance(leg, dict) else None) or current_stop(j) or {}
                if stop.get("type") in ("inn", "settlement"):
                    dest = stop.get("poi_id") or stop.get("id")
            except Exception:
                pass
            dest = dest or j.get("to")
            if dest and merch_cid:
                _move_char_to(conn, merch_cid, dest)
            if merch_cid:
                from db import death_engine
                death_engine.kill(conn, merch_cid, "road", killer_cid=outlaw or "")
                if dest:
                    try:
                        from db import deeds
                        deeds.record_death(conn, merch_cid, "road",
                                           killer_id=outlaw or "", place_id=dest)
                    except Exception:
                        pass
            if cart_id:
                econ_st, own_econ = _active_econ(conn)
                (econ_st.get("carts") or {}).pop(cart_id, None)
                if own_econ:
                    globals()["econ"].save(conn, econ_st)
            j["cargo"] = {}
            j["dissolved"] = True
        else:
            if merch_cid:
                try:
                    conn.execute(
                        "MATCH (c:Character {id: $id}) "
                        "SET c.health = CASE WHEN coalesce(c.health, 100) - 25 < 15 "
                        "THEN 15 ELSE coalesce(c.health, 100) - 25 END",
                        {"id": merch_cid})
                    from db import conditions
                    c_day, c_min = _clock(conn)
                    now_min = int(day_ord if day_ord is not None else c_day) * 1440 + int(c_min)
                    conditions.add(conn, merch_cid, "wound", 3, now_min, source="road",
                                   detail="road hazard wound", hp_cost=0)
                except Exception:
                    pass
            w = hop_table(conn)
            home_sid = j.get("from") or w["market"].get(o_cid)
            stop_sid = None
            try:
                from db.journey_runtime import current_stop
                stop = (leg.get("stop") if isinstance(leg, dict) else None) or current_stop(j) or {}
                stop_sid = stop.get("poi_id") or stop.get("id")
            except Exception:
                pass
            dest_sid = j.get("to") or cargo.get("dest_settlement") or w["market"].get(d_cid)
            ret_row = None
            if stop_sid and stop_sid != home_sid:
                ret_row = _build_return_row(conn, j, day_ord, from_sid=stop_sid)
            if ret_row is None and dest_sid and dest_sid != home_sid:
                ret_row = _build_return_row(conn, j, day_ord, from_sid=dest_sid)
            if ret_row is not None:
                prev_clock_day = j.get("clock_day")
                prev_clock_min = j.get("clock_min")
                prev_fallback_day = j.get("fallback_day")
                j.clear()
                j.update(ret_row)
                if prev_clock_day is not None:
                    j["clock_day"] = prev_clock_day
                if prev_clock_min is not None:
                    j["clock_min"] = prev_clock_min
                if prev_fallback_day is not None:
                    j["fallback_day"] = prev_fallback_day
                j["robbed_day"] = day_ord
            else:
                if home_sid and merch_cid:
                    _move_char_to(conn, merch_cid, _home_target(conn, merch_cid, home_sid))
                j["cargo"] = {}
                j["dissolved"] = True
            if cart_id:
                econ_st, own_econ = _active_econ(conn)
                cart_rec = (econ_st.get("carts") or {}).get(cart_id)
                if isinstance(cart_rec, dict):
                    cart_rec["trip"] = "" if j.get("dissolved") else str(j.get("trip_id") or "")
                    cart_rec["last"] = {
                        "good": good,
                        "units": 0.0,
                        "from": o_cid,
                        "to": d_cid,
                        "net_d": -paid_d_orig,
                        "day": int(day_ord),
                        "outcome": "robbed",
                    }
                    if own_econ:
                        globals()["econ"].save(conn, econ_st)

    resolved = list(j.get("resolved") or [])
    if key and key not in resolved:
        resolved.append(key)
    j["resolved"] = resolved

    return {
        "outcome": "killed" if killed else outcome,
        "killed": bool(killed),
        "wounded": bool(wounded),
        "lost_lots": lost_lots,
        "lost_units": lost_units,
        "lost_value_d": lost_val,
        "outlaw_cid": outlaw,
        "county": county,
        "narration": narration,
        "effects": effects,
        "journal": narration,
        "resolved": True,
    }


# ---------------------------------------------------------------------------
# Arrival
# ---------------------------------------------------------------------------

def claim_pending(conn, structure_id):
    """Compatibility helper: fold any legacy `market_stock` on a Settlement blob
    into its county's store (never writing a Structure blob)."""
    sblob = te._load_blob(conn, structure_id)
    settlement = sblob.get("parent_settlement_id")
    if not settlement:
        return 0
    pblob = te._load_blob(conn, settlement)
    pend = pblob.pop("market_stock", None)
    if not pend:
        return 0
    w = hop_table(conn)
    cid = w["settlement_county"].get(settlement)
    econ_st, own_econ = _active_econ(conn)
    moved = 0
    if cid:
        for good, n in pend.items():
            if good in ec.GOODS and int(n) > 0:
                econ.give(econ_st, cid, good, int(n))
                moved += int(n)
    te._save_blob(conn, settlement, pblob)
    if own_econ and moved > 0:
        econ.save(conn, econ_st)
    return moved


def _unsold_payload(good, units, o_cid, unit_d, payer, from_barn=""):
    """What rides home when the destination could not pay for everything (return_unsold)."""
    return {"good": good, "units": round(float(units), 2), "origin_county": o_cid,
            "unit_d": int(unit_d or 0), "payer": list(payer) if payer else None,
            "from_barn": from_barn or ""}


# ---------------------------------------------------------------------------
# Layer-B personal round-trips (pilgrimages & commoner kin visits)
# ---------------------------------------------------------------------------

def road_node_for(conn, loc_id, county_hint="", engine=None):
    """Resolve any LocationNode (Room, Structure, Hamlet, Settlement, Village, Fortification, County)
    to a reachable node id in RouteEngine.G, or '' when none is connected."""
    eng = _engine_for(conn, engine)
    g = getattr(eng, "G", None)
    if g is None:
        return ""
    cur, cty = str(loc_id or ""), str(county_hint or "")
    for _ in range(7):
        if not cur:
            break
        if cur in g:
            return cur
        row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type, coalesce(l.blob, '')", {"id": cur})
        if not row:
            break
        ltype, blob = str(row[0] or ""), row[1]
        if ltype == "County":
            cty = cur
            break
        if ltype == "Hamlet":
            fid = str(_loads(blob).get("fort_id") or "")
            if fid and fid in g:
                return fid
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
                        "RETURN p.id ORDER BY p.id LIMIT 1", {"id": cur})
        cur = str(up[0] or "") if up else ""
    if cty:
        w = hop_table(conn)
        mkt = w["market"].get(cty) or ""
        if mkt and mkt in g:
            return mkt
        for (nid,) in _rows(
                conn, "MATCH (:LocationNode {id: $c})-[:CONTAINS]->(n:LocationNode) "
                      "WHERE n.type IN ['Settlement', 'Village', 'Fortification'] "
                      "RETURN n.id ORDER BY n.id", {"c": cty}):
            if nid in g:
                return str(nid)
    return ""


def build_trip_row(conn, cid, kind, from_node, to_node, day_ord, *,
                   home_loc="", meta=None, existing_ids=None, engine=None):
    """Build a lean v2 personal round-trip row (`pilgrimage_run` / `kin_visit_run` or its return).
    Never counts against MAX_TRAINS and moves zero coin."""
    cid = str(cid or "")
    if not cid or not from_node or not to_node or from_node == to_node:
        return None
    crow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name, coalesce(c.is_dead, false)", {"id": cid})
    if not crow or bool(crow[1]):
        return None
    eng = _engine_for(conn, engine)
    itinerary = _carriage_itinerary(eng, from_node, to_node, min_minutes=0)
    if itinerary is None:
        return None
    legs = itinerary["legs"]
    pre = {"pilgrimage_run": "plg", "pilgrimage_return": "plgr",
           "kin_visit_run": "kvis", "kin_visit_return": "kvisr"}.get(kind, "trip")
    base = f"{pre}_{int(day_ord)}_{zlib.crc32(f'{cid}|{from_node}|{to_node}'.encode()):08x}"
    seen = set(existing_ids or ())
    trip_id, n = base, 0
    while trip_id in seen:
        n += 1
        trip_id = f"{base}_{n}"
    w = hop_table(conn)
    dst_cid = w["settlement_county"].get(to_node) or w["node_county"].get(to_node) or ""
    toll_rows = tolls.mark_own(conn, list(itinerary.get("tolls") or []), cid)
    return {
        "char_id": cid, "char_name": str(crow[0] or "Traveller"),
        "from": str(from_node), "to": str(to_node), "path": itinerary["path"],
        "minutes_total": itinerary["riding_minutes"], "minutes_done": 0,
        "is_player": False, "v": 2, "kind": str(kind), "public": False,
        "trip_id": trip_id, "mode": "carriage", "tier": 1,
        "party": {"leader": cid, "companions": [], "guards": [], "wounded": []},
        "provisions": len(legs), "provision_cap": max(6, len(legs)),
        "itinerary": legs, "borders": list(itinerary.get("borders") or []),
        "rk": itinerary.get("rk"), "tolls": toll_rows,
        "leg_index": 0, "state": "riding", "auto": True,
        "pending_event": None, "delay_min": 0, "resolved": [], "visit": None,
        "last_day": int(day_ord), "clock_day": -1, "clock_min": 0,
        "leg_counties": _leg_counties(eng, legs, dst_cid),
        "home_loc": str(home_loc or ""), "trip_meta": dict(meta or {}), "cargo": {},
    }


def build_trip_return_row(conn, j, day_ord, *, from_sid=None, engine=None):
    """Build the homebound return row for a `pilgrimage_run` or `kin_visit_run`, keeping `home_loc`."""
    kind = str(j.get("kind") or "")
    ret_kind = PILGRIM_RETURN_KIND if kind == PILGRIM_KIND else KIN_VISIT_RETURN_KIND
    here = str(from_sid or j.get("to") or "")
    back = str(j.get("from") or "")
    row = build_trip_row(conn, j.get("char_id"), ret_kind, here, back, day_ord,
                         home_loc=str(j.get("home_loc") or ""),
                         meta=dict(j.get("trip_meta") or {}), engine=engine)
    if row is not None and j.get("clock_day") == day_ord:
        row["clock_day"] = int(day_ord)
        row["clock_min"] = 1440
    return row


def _restore_trip_home(conn, cid, home_loc, fallback_sid=""):
    """Restore LOCATED_IN to the soul's exact residential home_loc (verified to exist)."""
    from db import merchant_stay
    merchant_stay._drop_role(conn, cid)
    cand = str(home_loc or "")
    if cand and _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": cand}):
        _move_char_to(conn, cid, cand)
        return
    fb = _home_target(conn, cid, fallback_sid)
    if fb:
        _move_char_to(conn, cid, fb)


def _split_pilgrim_budget(total_d, toll_rows):
    tot = max(0, int(total_d or 0))
    rt = 2 * tolls.route_tolls_d(toll_rows, heads=1) if tot > 0 else 0
    road = min(rt, tot // 2) if rt > 0 else 0
    rem = tot - road
    lodg = min(max(4, rem // 4), rem // 2) if rem >= 2 else 0
    return {"road_tolls_d": int(road), "lodging_d": int(lodg), "shrine_offering_d": int(max(0, rem - lodg))}

def _pay_trip_tolls(conn, j, econ_st=None):
    """Pay road tolls strictly from `(purse.CHAR, cid)` via `tolls.credit_treasury` (0 minted coin)."""
    if j.get("tolls_paid") or j.get("kind") not in (PILGRIM_KIND, PILGRIM_RETURN_KIND): return 0
    cid, rows_t, j["tolls_paid"] = str(j.get("char_id") or ""), j.get("tolls") or [], True
    if not cid or not rows_t: return 0
    b = (j.get("trip_meta") or {}).get("budget")
    cap = int(b.get("road_tolls_d") or 0) if isinstance(b, dict) else None
    da = getattr(conn, "__dict__", None)
    prev = da.get("_sov_econ_live") if isinstance(da, dict) else None
    if isinstance(econ_st, dict) and isinstance(da, dict): da["_sov_econ_live"] = econ_st
    paid = 0
    try:
        for t in rows_t:
            if not isinstance(t, dict) or t.get("own") or not t.get("county"): continue
            amt = tolls.per_head(t)
            if cap is not None: amt = min(amt, max(0, cap - paid))
            if amt > 0: paid += int(tolls.credit_treasury(conn, t.get("county"), amt, payer=(purse.CHAR, cid)) or 0)
    finally:
        if isinstance(econ_st, dict) and isinstance(da, dict):
            da.pop("_sov_econ_live", None) if prev is None else da.__setitem__("_sov_econ_live", prev)
    if paid > 0:
        meta = j.setdefault("trip_meta", {})
        meta["tolls_paid_d"] = int(meta.get("tolls_paid_d") or 0) + paid
        if isinstance(b, dict): b["road_tolls_d"] = max(0, int(b.get("road_tolls_d") or 0) - paid)
    return paid

def sort_pilgrims(conn, items):
    from db import merchant_stay
    pcos = set(merchant_stay.lord_counties(conn)) | {
        str(r[0]) for r in _rows(conn, "MATCH (p:Character)-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->"
                                       "(c:LocationNode {type: 'County'}) WHERE 'Player' IN p.roles RETURN DISTINCT c.id ORDER BY c.id") if r and r[0]}
    hops = (hop_table(conn) or {}).get("hops") or {}
    near = {str(nb) for pc in pcos for nb, d in (hops.get(pc) or {}).items() if int(d or 99) <= 2}
    items.sort(key=lambda x: (
        0 if (str(x.get("origin_county") or "") in pcos or str(x.get("site_county") or "") in pcos) else (
            1 if (str(x.get("origin_county") or "") in near or str(x.get("site_county") or "") in near) else 2),
        min((0 if str(x.get("site_county") or "") == pc else int((hops.get(pc) or {}).get(str(x.get("site_county") or ""), 99)) for pc in pcos), default=99),
        str(x.get("cid") or "")))
    return items


def _on_trip_arrival(conn, j, day_ord=None, econ=None):
    """Shared arrival handler for pilgrimage & commoner kin-visit round-trips."""
    from db import merchant_stay
    kind = str(j.get("kind") or "")
    cid = str(j.get("char_id") or "")
    d_ord = int(day_ord if day_ord is not None else _clock(conn)[0])
    econ_st, own_econ = _active_econ(conn, econ)
    paid_t = _pay_trip_tolls(conn, j, econ_st=econ_st)
    if kind in (PILGRIM_RETURN_KIND, KIN_VISIT_RETURN_KIND):
        if own_econ and paid_t > 0:
            globals()["econ"].save(conn, econ_st)
        _restore_trip_home(conn, cid, j.get("home_loc") or "", fallback_sid=j.get("to") or "")
        return None
    stayed = merchant_stay.begin_travel_stay(conn, j, econ_st, d_ord)
    if not stayed and kind == PILGRIM_KIND and cid:
        merchant_stay.complete_pilgrim_shrine(conn, cid, j.get("trip_meta") or {}, econ_st, d_ord)
    if own_econ and (stayed or paid_t > 0 or kind == PILGRIM_KIND):
        globals()["econ"].save(conn, econ_st)
    if stayed:
        return None
    ret = build_trip_return_row(conn, j, d_ord)
    if ret is None and cid:
        _restore_trip_home(conn, cid, j.get("home_loc") or "", fallback_sid=j.get("from") or "")
    return ret


def dispatch_pilgrimage(conn, cid, site_loc, site_county, site_name, home_loc,
                        origin_county, day_ord, econ_st=None, *,
                        earmark_church_d=0, earmark_folk_d=0):
    """Dispatch a capped round-trip v2 pilgrimage journey (`pilgrimage_run`) to an in-world holy site."""
    from db import journey_runtime, lieges, merchant_stay, visits, workplace
    cid = str(cid or "")
    if not cid or not site_county:
        return None
    st, own_econ = _active_econ(conn, econ_st)
    journeys = _journeys(conn)
    active_p = (sum(1 for j in journeys if j.get("kind") in (PILGRIM_KIND, PILGRIM_RETURN_KIND))
                + sum(1 for s in merchant_stay._travel_stays(st).values()
                      if isinstance(s, dict) and s.get("kind") == PILGRIM_KIND))
    if active_p >= MAX_PILGRIMS:
        return None
    away = journey_runtime.travelling_cids(journeys) | merchant_stay.staying_cids(st) | visits.live_cids(conn)
    if cid in away or lieges.is_ruler(conn, cid) or _is_prisoner(conn, cid):
        return None
    crow = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false), "
                      "coalesce(c.gaoled_until_day, 0), coalesce(c.outlawed, false), c.roles", {"id": cid})
    if not crow or bool(crow[0]) or int(crow[1] or 0) > int(day_ord) or bool(crow[2]):
        return None
    roles = list(crow[3] or [])
    if "Player" in roles or merchant_stay.ROLE in roles:
        return None
    cur_loc = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                         "RETURN l.id ORDER BY l.id LIMIT 1", {"id": cid})
    real_home = workplace.home_loc_of(conn, cid, fallback_sid=str(home_loc or (cur_loc[0] if cur_loc else "")))
    src_node = road_node_for(conn, real_home or home_loc, county_hint=origin_county)
    dst_node = road_node_for(conn, site_loc, county_hint=site_county)
    if not src_node or not dst_node or src_node == dst_node:
        return None
    row = build_trip_row(
        conn, cid, PILGRIM_KIND, src_node, dst_node, day_ord,
        home_loc=real_home or src_node,
        meta={"site_loc": str(site_loc or ""), "site_county": str(site_county or ""),
              "site_name": str(site_name or ""), "origin_county": str(origin_county or "")},
        existing_ids={j.get("trip_id") for j in journeys},
    )
    if row is None:
        return None
    moved = 0
    for ep, amt in (((purse.CHURCH, str(site_county)), int(earmark_church_d or 0)),
                    ((purse.FOLK, str(site_county)), int(earmark_folk_d or 0))):
        if amt > 0:
            moved += purse.transfer(conn, ep, (purse.CHAR, cid), amt, "Pilgrimage road earmark", partial=True, econ_st=st)
    if own_econ and moved > 0: globals()["econ"].save(conn, st)
    has_em = int(earmark_church_d or 0) > 0 or int(earmark_folk_d or 0) > 0
    row["trip_meta"]["budget"] = _split_pilgrim_budget(moved if has_em else min(purse.balance(conn, (purse.CHAR, cid)), 120), row.get("tolls"))
    journeys.append(row)
    _save_journeys(conn, journeys)
    return row


def on_arrival(conn, j, state=None, day_ord=None, events=None, econ=None):
    """Handle arrival of a `merchant_run` or `merchant_return` journey.

    For `merchant_return`: places the merchant back at his home settlement and
    returns None (if a cart return, also clears the cart's `trip`; goods that rode home
    unsold are given back to the origin store and the origin county's folk take them back at
    what the buyer paid, as far as they can).
    For `merchant_run`: the destination county's FOLK BUY the cargo (`settle_goods`, v2.19 B):
    they pay the merchant (or the sponsor) the price less the market dues, which their Count's
    title takes - nothing is minted - for as much as they can afford (`buying_power`); what is
    bought lands in the county store, what they cannot pay for rides home on the
    `merchant_return` row. The route tolls are really paid, to the Counties the toll houses
    stand in. A cart row runs its dedicated branch: delivers to the destination barn (the lord's,
    no coin) or store (its folk pay the owner's title, less the dues - his own county's folk
    too, the dues then his as well); updates the cart's `last`, `runs`, `earned_d`, and returns a
    return row carrying `cargo.cart_id` and `owner_title`."""
    kind = str(j.get("kind") or "")
    if kind in TRIP_KINDS:
        return _on_trip_arrival(conn, j, day_ord=day_ord, econ=econ)
    merch_cid = str(j.get("char_id") or "")
    if kind == RETURN_KIND:
        cart_id = str((j.get("cargo") or {}).get("cart_id") or j.get("cart_id") or "")
        home_loc = j.get("to")
        cart_home_sid = ""
        unsold = (j.get("cargo") or {}).get("unsold")
        if cart_id or unsold:
            econ_st, own_econ = _active_econ(conn, econ)
            cart_rec = (econ_st.get("carts") or {}).get(cart_id) if cart_id else None
            if isinstance(cart_rec, dict):
                cart_rec["trip"] = ""
                cart_home_sid = str(cart_rec.get("home_sid") or "")
                home_loc = cart_rec.get("home_fort") or cart_home_sid or home_loc
            if unsold:
                own_s = state is None
                st = _ensure(_load_state(conn)) if own_s else _ensure(state)
                return_unsold(conn, st, econ_st, unsold,
                              day_ord if day_ord is not None else _clock(conn)[0],
                              j.get("trip_id"))
                if own_s:
                    _save_state(conn, st)
            if own_econ:
                globals()["econ"].save(conn, econ_st)
        _move_char_to(conn, merch_cid, _home_target(conn, merch_cid, home_loc, alt_sid=cart_home_sid))
        return None

    own = state is None
    if own:
        state = _load_state(conn)
    _ensure(state)
    if day_ord is None:
        day_ord = _clock(conn)[0]
    econ_st, own_econ = _active_econ(conn, econ)

    cargo = j.get("cargo") or {}
    good = cargo.get("good") or "grain_sack"
    lots = cargo.get("lots") or 1
    if "units" in cargo and cargo["units"] is not None:
        units = float(cargo["units"])
    else:
        units = round(float(lots) * LOT_UNITS, 2)
    o_cid = cargo.get("origin_county") or ""
    d_cid = cargo.get("dest_county") or ""
    o_name, d_name = _names(conn, o_cid, d_cid)
    trip_id = j.get("trip_id")

    cart_id = str(cargo.get("cart_id") or j.get("cart_id") or "")
    if cart_id:
        cart_rec = (econ_st.get("carts") or {}).get(cart_id)
        owner_title = str(cargo.get("owner_title") or (cart_rec.get("owner_title") if isinstance(cart_rec, dict) else "") or "")
        owner_cid = str(cargo.get("sponsor_cid") or (cart_rec.get("owner_cid") if isinstance(cart_rec, dict) else "") or "")
        to_barn = str(cargo.get("to_barn") or "")
        p_dst = (globals()["econ"].price_d(econ_st, d_cid, good)
                 if d_cid and good in ec.GOODS else _good_price(good))
        d_title = tolls.county_title(conn, d_cid)
        unsold = None
        sale_d = 0
        dues = 0
        siege_blocked = _is_cut(econ_st, d_cid, to_barn)
        if siege_blocked:
            paid_back = int(cargo.get("origin_price_d") or 0) if (
                int(cargo.get("paid_d") or 0) > 0 and not cargo.get("from_barn")) else 0
            unsold = _unsold_payload(good, units, o_cid, paid_back,
                                     (purse.TITLE, owner_title) if owner_title else None,
                                     cargo.get("from_barn") or "")
        elif to_barn:
            if good in ec.GOODS:
                globals()["econ"].barn_give(econ_st, to_barn, good, units)
                try:
                    conn.execute(
                        "MATCH (l:LocationNode {id: $f}) SET l.larder = $v",
                        {"f": to_barn, "v": int(globals()["econ"].barn_food_pd(econ_st, to_barn))},
                    )
                except Exception:
                    pass
        else:
            # the county's folk BUY them (v2.19 B: the market is theirs; his own county's as much as
            # another lord's - the lord takes the dues, or in his own county the whole price): the
            # owner's title is paid the price less the dues; what they cannot pay for rides home
            res = settle_goods(
                conn, state, d_title, [(good, units, p_dst)] if owner_title else [],
                (purse.TITLE, owner_title) if owner_title else None,
                key=f"trade_sale|{trip_id}", day_ord=day_ord,
                why=f"Goods bought at market: {_good_word(good)} from {o_name}",
                mult=dues_mult(conn, state, d_title, d_cid), d_cid=d_cid, econ_st=econ_st)
            got = res["bought"].get(good, 0.0)
            if got > 0 and d_cid and good in ec.GOODS:
                globals()["econ"].give(econ_st, d_cid, good, got)
            sale_d, dues = int(res["paid_d"]), int(res["dues_d"])
            left = res["unsold"].get(good, 0.0) if owner_title else units
            if (left >= 0.01 and owner_title and d_title == owner_title
                    and d_cid and good in ec.GOODS
                    and _county_needs_work_good(econ_st, d_cid, good)):
                globals()["econ"].give(econ_st, d_cid, good, left)
                left = 0.0
            if left >= 0.01:
                paid_back = int(cargo.get("origin_price_d") or 0) if (
                    int(cargo.get("paid_d") or 0) > 0 and not cargo.get("from_barn")) else 0
                unsold = _unsold_payload(good, left, o_cid, paid_back,
                                         (purse.TITLE, owner_title) if owner_title else None,
                                         cargo.get("from_barn") or "")

        ret_row = _build_return_row(conn, j, day_ord, unsold=unsold)
        if unsold and ret_row is None:
            return_unsold(conn, state, econ_st, unsold, day_ord, trip_id)
        if isinstance(cart_rec, dict):
            paid_d = int(cargo.get("paid_d") or 0)
            net_d = 0 if to_barn else (int(sale_d) - paid_d)
            cart_rec["runs"] = int(cart_rec.get("runs") or 0) + 1
            cart_rec["earned_d"] = int(cart_rec.get("earned_d") or 0) + int(net_d)
            cart_rec["last"] = {
                "good": good,
                "units": round(float(units - (unsold or {}).get("units", 0.0)), 2),
                "from": o_cid,
                "to": d_cid,
                "net_d": int(net_d),
                "day": int(day_ord),
                "outcome": "arrived",
            }
            cart_rec["trip"] = str(ret_row["trip_id"]) if ret_row else ""
        if own_econ:
            globals()["econ"].save(conn, econ_st)

        g_word = _good_word(good)
        line = (f"your {g_word} cart turned back from {d_name} — the siege lines bar the road"
                if siege_blocked else f"your {g_word} cart out of {o_name} has come in at {d_name}")
        if _mine(conn, j, owner_title, d_title, tolls.county_title(conn, o_cid)):
            _tell(state, line)
        _log(state, {"kind": "arrived", "day": day_ord, "trip_id": j["trip_id"],
                     "char_id": merch_cid, "cart_id": cart_id,
                     "good": good, "lots": lots, "origin_county": o_cid,
                     "dest_county": d_cid, "title_id": owner_title or d_title,
                     "paid_d": int(sale_d), "dues_d": int(dues),
                     "unsold_units": round(float((unsold or {}).get("units", 0.0)), 2), "line": line})
        if own:
            _save_state(conn, state)

        if ret_row is None and merch_cid and not merch_cid.startswith("train_"):
            crow = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false)",
                        {"id": merch_cid})
            if crow and not bool(crow[0]):
                home_sid = (
                    (cart_rec.get("home_fort") or cart_rec.get("home_sid"))
                    if isinstance(cart_rec, dict)
                    else (j.get("from") or hop_table(conn)["market"].get(o_cid))
                )
                alt_sid = str(cart_rec.get("home_sid") or "") if isinstance(cart_rec, dict) else ""
                if home_sid:
                    _move_char_to(conn, merch_cid, _home_target(conn, merch_cid, home_sid, alt_sid=alt_sid))
        return ret_row

    # Read prices BEFORE adding the cargo to d_cid's store.
    p_src = int(cargo.get("origin_price_d") or (
        globals()["econ"].price_d(econ_st, o_cid, good) if o_cid and good in ec.GOODS else _good_price(good)
    ))
    p_dst = (globals()["econ"].price_d(econ_st, d_cid, good)
             if d_cid and good in ec.GOODS else _good_price(good))

    # Trade pays its way. The destination county's FOLK BUY the cargo (v2.19 B: the market is theirs):
    # they pay whoever owns it (the sponsor - the lord or an NPC ruler's top title - else the merchant
    # himself) the price less the market dues, which their Count's title takes, for as much as they
    # can bear; nothing is minted. What they cannot pay for rides home with the train.
    d_title = tolls.county_title(conn, d_cid)
    sponsor_cid = cargo.get("sponsor_cid")
    sponsor_title = cargo.get("sponsor_title")
    if sponsor_cid:
        owner = (purse.CHAR, sponsor_cid)
    elif sponsor_title:
        owner = (purse.TITLE, sponsor_title)
    elif merch_cid and not merch_cid.startswith("train_"):
        owner = (purse.CHAR, merch_cid)
    else:
        owner = None
    g_word = _good_word(good)
    siege_blocked = _is_cut(econ_st, d_cid)
    if siege_blocked:
        res = {"bought": {}, "unsold": {good: units}, "paid_d": 0, "dues_d": 0}
        got, left, dues = 0.0, units, 0
    else:
        res = settle_goods(conn, state, d_title, [(good, units, p_dst)], owner,
                           key=f"trade_sale|{trip_id}", day_ord=day_ord,
                           why=f"Goods bought at market: {g_word} from {o_name}",
                           mult=dues_mult(conn, state, d_title, d_cid), d_cid=d_cid, econ_st=econ_st)
        got = res["bought"].get(good, 0.0)
        if got > 0 and d_cid and good in ec.GOODS:
            globals()["econ"].give(econ_st, d_cid, good, got)
        left = res["unsold"].get(good, 0.0)
        if (left >= 0.01 and sponsor_cid and d_cid and good in ec.GOODS
                and _holds_title(conn, sponsor_cid, d_title)):
            # Lord-funded import into their own county: already paid at origin, deliver remainder to store.
            globals()["econ"].give(econ_st, d_cid, good, left)
            left = 0.0
        dues = int(res["dues_d"])

    # Route tolls (never inside a batch): really paid, by the owner, to the counties the toll
    # houses stand in.
    heads = 1 + max(0, int(cargo.get("escort") or 0))
    if owner is not None:
        pay_route_tolls(conn, j, owner, heads, day_ord)

    unsold = None
    if left >= 0.01:
        unsold = _unsold_payload(good, left, o_cid, p_src if int(cargo.get("paid_d") or 0) > 0 else 0,
                                 owner)
    # THE STAY (WP-M3): a merchant who reaches a raised town stays a day or two (merchant_stay): the
    # return row, with whatever the town could not pay for, is built on his depart day instead of now.
    # Never a steward's cart (its own branch above) nor a legacy 'train_' row.
    stayed = False
    if not siege_blocked:
        from db import merchant_stay
        clk_day, clk_min = _clock(conn)
        stayed = merchant_stay.begin(conn, j, econ_st, day_ord, unsold,
                                     minute=clk_min if clk_day == day_ord else 0)
    if own_econ:
        globals()["econ"].save(conn, econ_st)

    line = f"the {g_word} train out of {o_name} has come in at {d_name}"
    if _mine(conn, j, d_title, tolls.county_title(conn, o_cid)):
        _tell(state, line)
    _log(state, {"kind": "arrived", "day": day_ord, "trip_id": j["trip_id"],
                 "char_id": merch_cid,
                 "good": good, "lots": lots, "origin_county": o_cid,
                 "dest_county": d_cid, "title_id": d_title,
                 "paid_d": int(res["paid_d"]), "dues_d": dues,
                 "unsold_units": round(float(left), 2), "line": line})

    if sponsor_cid or sponsor_title:
        if sponsor_cid:
            _tell(state, f"your train has come in at {d_name}"
                         + (f"; {d_name} could not pay for all of it, and the rest comes home"
                            if left >= 0.01 else ""))
        _log(state, {"kind": "sponsor_paid", "day": day_ord, "trip_id": j["trip_id"],
                     "char_id": merch_cid,
                     "pence": int(res["paid_d"]), "title_id": sponsor_title or None,
                     "line": f"your train has come in at {d_name}" if sponsor_cid
                             else f"a train sent by {sponsor_title} has come in at {d_name}"})
    if own:
        _save_state(conn, state)

    if stayed:
        return None
    ret_row = _build_return_row(conn, j, day_ord, unsold=unsold)
    if unsold and ret_row is None:
        # no road home to carry it: it goes back at once
        return_unsold(conn, state, econ_st, unsold, day_ord, trip_id)
        if own_econ:
            globals()["econ"].save(conn, econ_st)
        if own:
            _save_state(conn, state)
    if ret_row is None and merch_cid and not merch_cid.startswith("train_"):
        crow = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false)",
                    {"id": merch_cid})
        if crow and not bool(crow[0]):
            home_sid = j.get("from") or hop_table(conn)["market"].get(o_cid)
            if home_sid:
                _move_char_to(conn, merch_cid, _home_target(conn, merch_cid, home_sid))
    return ret_row


def take_dues(state, title_id):
    """Strike a title's pending dues off finance_state and return their sum in pence:
    a credit to the Count, for the orchestrator to put on his next account."""
    _ensure(state)
    mine = [d for d in state["train_dues"] if d.get("title_id") == title_id]
    state["train_dues"] = [d for d in state["train_dues"] if d.get("title_id") != title_id]
    return sum(int(d.get("pence") or 0) for d in mine)


# ---------------------------------------------------------------------------
# The lord's levers (actions — plain functions, mounted as routes by the orchestrator)
# ---------------------------------------------------------------------------

def sponsor(conn, pid, market_structure_id, good, engine=None, econ=None):
    """Sponsor a train out of `market_structure_id` (which may be a Market
    Structure id, an origin County id, or a Market Settlement id): accepts any
    `econ_catalog.GOODS` key, pays the stake, takes the cargo from the origin
    county store, and sends the train now."""
    from db import journey_runtime
    if good not in ec.GOODS:
        return {"ok": False, "error": "that is not a good the trains carry"}
    w = hop_table(conn)
    origin = None
    origin_struct = None
    if market_structure_id in w["market"]:
        origin = market_structure_id
        origin_struct = market_structure_of(conn, w["market"][origin])
    elif market_structure_id in w["settlement_county"]:
        origin = w["settlement_county"][market_structure_id]
        origin_struct = market_structure_of(conn, market_structure_id)
    else:
        ctxt = te.shop_of(conn, market_structure_id)
        if not ctxt or ctxt.get("subcat") != "Market":
            return {"ok": False, "error": "no market counter here"}
        origin = ctxt["county"]
        origin_struct = market_structure_id
    if not origin or origin not in w["market"]:
        return {"ok": False, "error": "no market here to send a train from"}
    econ_st, own_econ = _active_econ(conn, econ)
    if ec.is_food(good) and globals()["econ"].edict_active(econ_st, origin, "forbid_export", _clock(conn)[0]):
        # the lord's own ban binds his own sponsored trains too
        return {"ok": False, "reason": "forbid_export",
                "error": "food export is forbidden in this county"}
    c_stock = (globals()["econ"].county(econ_st, origin).get("stock") or {})
    have = float(c_stock.get(good, 0.0) or 0.0)
    if good not in produce_of_county(conn, origin) and have < LOT_UNITS:
        return {"ok": False, "error": "this county does not grow that"}
    if have < LOT_UNITS:
        return {"ok": False, "error": "not enough in the county store to load a train"}
    journeys = _journeys(conn)
    retired = _retire_old_train_rows(conn, journeys, econ_st)
    if retired:
        journeys = [j for j in journeys if not _is_legacy_train_row(j)]
    if len(_live(journeys)) >= train_cap(conn):
        if retired:
            _save_journeys(conn, journeys)
            if own_econ:
                globals()["econ"].save(conn, econ_st)
        return {"ok": False, "error": "the roads carry no more trains just now"}
    pick = _nearest_wanting(w, wanting_markets(conn), origin, [good], {}, econ_st=econ_st)
    if pick is None:
        return {"ok": False, "error": "no market wants it"}
    away_cids = journey_runtime.travelling_cids(journeys) | {
        str(j.get("char_id") or "") for j in journeys if j.get("char_id")
    } | staying_cids(econ_st)
    # Trade pays its way: the lord pays the ORIGIN county's folk for the cargo out of his purse, its
    # Count's title taking the market dues (v2.19 B) - and the destination's folk pay him when the
    # train comes in (less the dues there, and the tolls he owes the roads).
    st, own_state, _fd = _active_state(conn)
    o_title = tolls.county_title(conn, origin)
    if not o_title:
        return {"ok": False, "error": "no one here to sell the goods"}
    d_cid = pick[0]["county_id"]
    d_title = tolls.county_title(conn, d_cid)
    room = buying_power(conn, st, d_cid, inflight_pay(journeys).get(d_cid, 0),
                        econ_st=econ_st, sponsor_cid=pid, good=good)
    day_now = _clock(conn)[0]
    row = _build_row(conn, _engine_for(conn, engine), origin, pick[0], good,
                     day_now, {j.get("trip_id") for j in journeys},
                     sponsor_cid=pid, econ_st=econ_st, away_cids=away_cids,
                     merchant_pays=False, room_d=room)
    if row is None:
        return {"ok": False, "error": "no carriage road leads there, or the town there cannot pay for a load"}
    row["cargo"]["origin_market"] = origin_struct
    master = te._master_of(conn, origin_struct, "Market") if origin_struct else None
    row["cargo"]["warden_cid"] = master["cid"] if master else ""
    p_src = int(row["cargo"]["origin_price_d"])
    est = int(round(row["cargo"]["lots"] * LOT_UNITS * p_src))
    if purse.balance(conn, (purse.CHAR, pid)) < est:
        return {"ok": False, "error": "your purse cannot meet it"}
    stake = _load_row(conn, st, row, econ_st, origin, good, o_title, (purse.CHAR, pid), day_now,
                      f"Goods sold abroad ({_good_word(good)})")
    if stake <= 0:
        return {"ok": False, "error": "your purse cannot meet it"}
    journeys.append(row)
    _save_journeys(conn, journeys)
    if own_econ:
        globals()["econ"].save(conn, econ_st)
    if own_state:
        _save_state(conn, st)
    return {"ok": True, "trip_id": row["trip_id"], "good": good,
            "lots": row["cargo"]["lots"], "stake_d": stake,
            "stake_s": fm.fmt_lsd(stake),
            "to": _names(conn, d_cid)[0]}


def escort(conn, pid, trip_id, men):
    """Put `men` of the retinue on a train (0 takes them off): robbery odds halve while any
    ride. The lord must have sponsored it or hold the Count's title at either end. Records
    the number only — the retinue accounting is finance_military's; `delta` is the change
    in men committed, for the orchestrator to debit."""
    try:
        men = int(men)
    except (TypeError, ValueError):
        return {"ok": False, "error": "how many men?"}
    if not 0 <= men <= ESCORT_MAX:
        return {"ok": False, "error": f"between none and {ESCORT_MAX} men"}
    journeys = _journeys(conn)
    row = next((j for j in _live(journeys) if j.get("trip_id") == trip_id), None)
    if row is None:
        return {"ok": False, "error": "no such train on the road"}
    cargo = row["cargo"]
    mine = cargo.get("sponsor_cid") == pid
    for c in (cargo["origin_county"], cargo["dest_county"]):
        t = tolls.county_title(conn, c)
        if not mine and t and _one(
                conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                      "RETURN t.id", {"p": pid, "t": t}):
            mine = True
    if not mine:
        return {"ok": False, "error": "it is not your train to guard"}
    prev = int(cargo.get("escort") or 0)
    cargo["escort"] = men
    _save_journeys(conn, journeys)
    return {"ok": True, "trip_id": trip_id, "men": men, "delta": men - prev}


def mint_lot(conn, pid, good, n, provenance_structure_id):
    """A lot of `n` lots of a bulk good in the lord's satchel: one ItemNode (every STRING
    column written — AGENTS.md Kuzu law 10) carrying blob.lot for sell_lot. Its value is
    the honest worth, n x 10 x the good's price."""
    if good not in ec.GOODS and (good not in tc.GOODS or tc.good_class(good) != tc.CLS_BULK):
        return {"ok": False, "error": "that is not a bulk good"}
    n = int(n)
    if n < 1:
        return {"ok": False, "error": "a lot is at least one"}
    item_id = f"item_{uuid.uuid4().hex[:12]}"
    value = n * LOT_UNITS * _good_price(good)
    blob = {"good_key": good, "lot": {"good": good, "n": n},
            "prov": {"bought": str(provenance_structure_id or ""), "day": _clock(conn)[0]}}
    disp = tc.good_name(good) if good in tc.GOODS else ec.good_name(good)
    name = f"{disp}, {n} {'lot' if n == 1 else 'lots'}"
    conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', "
                 "blob: $b})",
                 {"id": item_id, "n": name, "v": value, "b": json.dumps(blob)})
    conn.execute("MATCH (c:Character {id: $p}), (i:ItemNode {id: $i}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"p": pid, "i": item_id})
    return {"ok": True, "item_id": item_id, "name": name, "value_d": value}


# ---------------------------------------------------------------------------
# The Roads tab
# ---------------------------------------------------------------------------

def _counties_of(conn, title, ctx):
    if ctx and ctx.get("county_ids"):
        return list(ctx["county_ids"])
    if title.get("county_ids"):
        return list(title["county_ids"])
    return [r[0] for r in _rows(
        conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->(c:LocationNode) "
              "RETURN c.id ORDER BY c.id", {"t": title["id"]})]


def view(conn, state, title, ctx=None):
    """What the Economy book's Roads tab shows for a title: the trains live on its
    counties' roads (origin, destination, good, leg, escort, sponsored), those robbed and
    arrived in the last month, and what the title's chest laid out on / took for goods this
    month (Trade pays its way: `imports_month` = goods the title bought - its wains, cogs and
    sponsored trains; `exports_month` = goods it sold; `market_month` = what its county's market,
    the folk, bought in and sold out and the market dues the title took on it (v2.19 B);
    `trade_last_month` the month last struck on the account). `dues_pending` is the legacy queue of old saves - trains no longer
    queue dues (a county keeps them out of what it pays). Pence as ints."""
    _ensure(state)
    mine = set(_counties_of(conn, title, ctx))
    names = hop_table(conn)["counties"]
    live = []
    for j in _live(_journeys(conn)):
        cg = j["cargo"]
        passing = {c for leg in (j.get("leg_counties") or []) for c in leg}
        if not mine & ({cg["origin_county"], cg["dest_county"]} | passing):
            continue
        g_key = cg["good"]
        g_name = tc.good_name(g_key) if g_key in tc.GOODS else ec.good_name(g_key)
        live.append({
            "trip_id": j["trip_id"], "good": g_key,
            "good_name": g_name, "lots": cg["lots"],
            "value_d": cg["value_d"], "dest_pay_d": int(cg.get("dest_pay_d") or 0),
            "origin_county": cg["origin_county"],
            "origin_name": names.get(cg["origin_county"]),
            "dest_county": cg["dest_county"], "dest_name": names.get(cg["dest_county"]),
            "leg": min(int(j.get("leg_index", 0)) + 1, len(j.get("itinerary") or [])),
            "legs": len(j.get("itinerary") or []), "escort": int(cg.get("escort") or 0),
            "sponsored": bool(cg.get("sponsor_cid")),
            "mine": bool(cg.get("sponsor_cid"))
                    and cg.get("sponsor_cid") == title.get("holder_cid"),
        })
    log, seen = [], set()
    for e in state["train_log"]:
        if e.get("title_id") == title["id"] and (e["kind"], e["trip_id"]) not in seen:
            seen.add((e["kind"], e["trip_id"]))
            log.append(e)
    today = (ctx or {}).get("day_ord")
    ref = int(today) if today is not None else max((e["day"] for e in log), default=0)
    recent = [e for e in log if ref - int(e["day"]) < WINDOW_DAYS]
    dues = [d for d in state["train_dues"] if d.get("title_id") == title["id"]]
    tm = trade_month_view(state, title["id"])
    return {"max_trains": train_cap(conn), "live": live,
            "robbed_month": [e for e in recent if e["kind"] == "robbed"],
            "arrived_month": [e for e in recent if e["kind"] == "arrived"],
            "imports_month": {"lots": tm["this_month"]["in_lots"], "pence": tm["this_month"]["in_d"]},
            "exports_month": {"lots": tm["this_month"]["out_lots"], "pence": tm["this_month"]["out_d"]},
            # the county market's own trade - the folk's coin - and the dues the title took on it (v2.19 B)
            "market_month": {"in_lots": tm["this_month"].get("mkt_in_lots", 0.0),
                             "in_d": tm["this_month"].get("mkt_in_d", 0),
                             "out_lots": tm["this_month"].get("mkt_out_lots", 0.0),
                             "out_d": tm["this_month"].get("mkt_out_d", 0),
                             "dues_d": tm["this_month"].get("dues_d", 0)},
            "trade_last_month": tm["last_month"],
            "dues_pending": dues,
            "dues_pending_d": sum(int(d.get("pence") or 0) for d in dues)}
