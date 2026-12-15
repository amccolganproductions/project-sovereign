"""
peddlers - the small lane that keeps no county wholly cut off (scarcity v2.3, Argon F10).

The merchant trains run between chartered markets over the road hop table, which skips a
county with only a village in it; a village-only county 3 hops from a market is invisible to
them. Peddlers walk the other graph: the county BORDERS. Once a week, over every pair of
bordering counties, one county holding a basic good above its surplus line sends a SINGLE LOT
(10 units) of it to a neighbour that is short of it and pays at least 1.35x the price - and
that is all. A county sends at most one lot and receives at most one lot a week, so the whole
world moves at most `counties` lots a week (a tenth of what an uncapped pass would), which is
no rival to the lord's two-lot wains or the merchants' 3-10 lot trains.

VALUE: a peddler is barter at county level. No coin is minted or burned - he is paid in kind:
FREIGHT of the lot (a tenth) is his keep and the wear on his pack and simply vanishes from the
stores (a goods sink); the rest lands in the short county. No dues, no tolls (that is why it is
small). It takes the goods with econ.take and lands them with econ.give, so both counties'
prices move at once; spreads under 1.35x are left alone for the merchants.

DETERMINISTIC: no rolls. The feasible moves are sorted by (price ratio high first, then ids)
and taken greedily under the one-lot caps. Replay-safe: the week is stamped on the econ state
(`peddler_week`), so a replayed week moves nothing.
"""
from db import econ
from db import econ_catalog as ec

LOT_UNITS = ec.LOT_UNITS            # a lot is ten units
SRC_ABOVE = 1.2                     # a county sends only from stock above this x its target
DST_BELOW = 0.6                     # ... to a neighbour holding under this x its target
PRICE_RATIO = 1.35                  # ... and only if the neighbour's price is this x the sender's
FREIGHT = 0.10                      # share of the lot the peddler keeps for himself (goods sink)
# basics: food goods, raw goods, tools and cloth - what a county cannot do without
BASICS = tuple(sorted(
    set(ec.FOOD_GOODS)
    | {g for g, spec in ec.GOODS.items() if spec[4] == ec.CLS_RAW}
    | {"tools_crate", "cloth_bolt"}
))


def borders(conn):
    """{county id: sorted bordering county ids}, cached on the connection (the map is static
    in a run). Kuzu refuses an undirected DELETE but an undirected MATCH is fine; the
    relationship may be stored one way or both, so both ends are folded into one set."""
    d = getattr(conn, "__dict__", None)
    if isinstance(d, dict) and isinstance(d.get("_sov_county_borders"), dict):
        return d["_sov_county_borders"]
    adj = {}
    res = conn.execute(
        "MATCH (a:LocationNode {type: 'County'})-[:BORDERS]-(b:LocationNode {type: 'County'}) "
        "RETURN a.id, b.id")
    while res.has_next():
        a, b = res.get_next()
        if a != b:
            adj.setdefault(a, set()).add(b)
            adj.setdefault(b, set()).add(a)
    out = {k: sorted(v) for k, v in sorted(adj.items())}
    if isinstance(d, dict):
        d["_sov_county_borders"] = out
    return out


def weekly(conn, econ_st, state, day_ord):
    """One week of peddling over the county borders (call it right after econ_step.week_step).
    Returns {"moved": lots moved, "units": units landed, "kept": units the peddlers kept}."""
    out = {"moved": 0, "units": 0.0, "kept": 0.0}
    week = int(day_ord) // 7
    if int(econ_st.get("peddler_week", -1)) >= week:
        return out                       # this week was already walked (a replay)
    econ_st["peddler_week"] = week
    adj = borders(conn)
    if not adj:
        return out
    counties = econ_st.get("counties") or {}
    shut = set(econ_st.get("blockade") or ()) | set(econ_st.get("siege_cut") or ())     # a blockaded or besieged county trades with no one

    # one snapshot a county: per basic good (stock, target, demanded, price) - only for the
    # counties on the border graph, only the numbers the rules read
    snap = {}
    for cid in adj:
        if cid not in counties or cid in shut:
            continue
        stock = (econ.county(econ_st, cid).get("stock") or {})
        row = {}
        for g in BASICS:
            stk = float(stock.get(g, 0.0) or 0.0)
            rt = econ.raw_target_of(econ_st, cid, g)
            tgt = rt if rt > 0.0 else 1.0
            row[g] = (stk, tgt, rt > 0.0)
        snap[cid] = row

    moves = []
    for src in sorted(snap):
        forbid_food = econ.edict_active(econ_st, src, "forbid_export", day_ord)
        for g in BASICS:
            stk, tgt, _dem = snap[src][g]
            if stk <= SRC_ABOVE * tgt or stk - SRC_ABOVE * tgt < 1.0:
                continue
            if forbid_food and ec.is_food(g):
                continue                 # the lord's own ban binds the peddler too
            p_src = None
            for dst in adj.get(src, ()):
                if dst not in snap:
                    continue
                d_stk, d_tgt, d_dem = snap[dst][g]
                if not d_dem or d_stk >= DST_BELOW * d_tgt:
                    continue
                if p_src is None:
                    p_src = econ.price_d(econ_st, src, g)
                p_dst = econ.price_d(econ_st, dst, g)
                if p_dst < PRICE_RATIO * p_src:
                    continue
                moves.append((-(p_dst / float(p_src)), dst, g, src))
    moves.sort()

    sent, got = set(), set()
    for _neg_ratio, dst, g, src in moves:
        if src in sent or dst in got:
            continue
        # one lot, but never more than the sender holds above his surplus line
        stk, tgt, _d = snap[src][g]
        lot = min(float(LOT_UNITS), round(stk - SRC_ABOVE * tgt, 2))
        if lot < 1.0:
            continue
        taken = econ.take(econ_st, src, g, lot)
        if taken <= 0.0:
            continue
        landed = round(taken * (1.0 - FREIGHT), 2)
        econ.give(econ_st, dst, g, landed)
        sent.add(src)
        got.add(dst)
        out["moved"] += 1
        out["units"] = round(out["units"] + landed, 2)
        out["kept"] = round(out["kept"] + (taken - landed), 2)
    return out


def peddler_stall_wares(conn, settlement_id, g_date, *, county_id=None, econ_st=None):
    """Thematic wares and border-trade cue for a physical peddler's stall on `g_date`."""
    import zlib
    from db import merchant_stay as ms, trade_catalog as tc
    day_ord = g_date.toordinal() if hasattr(g_date, "toordinal") else int(g_date or 1)
    cty = county_id or (ms.county_of(conn, settlement_id) if settlement_id else "")
    nbrs = borders(conn).get(cty, []) if cty else []
    st = econ_st if isinstance(econ_st, dict) else econ.load(conn)
    border_cid = nbrs[zlib.crc32(f"ped|{settlement_id}|{day_ord}".encode()) % len(nbrs)] if nbrs else None
    border_name, border_goods, border_news = None, [], ""
    if border_cid:
        r = conn.execute("MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": border_cid})
        border_name = str(r.get_next()[0] or "") if r.has_next() else None
        b_rec = (st.get("counties") or {}).get(border_cid) or {}
        b_stk = b_rec.get("stock") or {}
        surplus = sorted((g for g in BASICS if float(b_stk.get(g, 0.0) or 0.0)
                          > SRC_ABOVE * max(1.0, econ.raw_target_of(st, border_cid, g))),
                         key=lambda g: -float(b_stk.get(g, 0.0) or 0.0))
        border_goods = [rk for g in surplus[:2] for rk in tc.CARGO_TO_STALL_GOODS.get(g, ()) if rk in tc.GOODS]
        if border_name and surplus:
            border_news = f"{ec.GOODS[surplus[0]][0].capitalize()} is plentiful over the border in {border_name}."
        elif border_name and b_rec.get("band") in (ec.BAND_LEAN, ec.BAND_DEARTH, ec.BAND_FAMINE):
            border_news = f"Food runs short across the border in {border_name}."
    base = list(tc.PEDDLER_STALL_GOODS)
    rot = zlib.crc32(f"pedg|{settlement_id}|{day_ord}".encode()) % len(base)
    goods = list(dict.fromkeys(k for k in base[rot:] + base[:rot] + border_goods if k in tc.GOODS))
    return {"goods": goods[:7], "border_county": border_name, "border_news": border_news}

