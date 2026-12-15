"""
merchant_purse.py - scarcity tuning 2: the traders' purses flow back into the realm.

The 10-25 five-year sim (s2_base) kept the lords' coin flat but the traders' purses grew from
nothing to ~0.9M pence: the 26 living shipmasters alone held 651k (the richest 142k), piling up
voyage margins with nothing to spend them on. A medieval merchant spent: his household and his
crew, his guild and the market's dues to the lord of the town he lived in.

Once a month, every LIVING Merchant / Shipmaster / Carter soul holding more than SPEND_STAKE_D
spends SPEND_PCT of the excess:
  * half is his household and crew - spent where he lives, so it goes to that county's common
    folk (purse.FOLK; scarcity v2.15 B - it used to leave the map). A trader with no county in the
    econ state still lets it leave;
  * half is guild and market dues to the Count of the county he lives in (purse.transfer to the
    title) - coin recycled into the realm, not minted.
A trader with no county lord in reach pays it all as household. Replay-safe by the month stamp
(state["merchant_spend_month"]); the transfers are keyed by trader and month.
"""
SPEND_STAKE_D = 2400            # a working stake a trader keeps (his cargo money), never spent
SPEND_PCT = 0.04                # of the purse above the stake, a month
SPEND_DUES_SHARE = 0.5          # of what he spends, the share that goes to the lord as dues
TRADER_ROLES = ("Merchant", "Shipmaster", "Carter")


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _traders(conn):
    """[(cid, gold, county_id or '')] for every living trader over the stake (one bulk read).
    Resolves home county via `c.home_id` first (falling back to `LOCATED_IN` only if empty) so
    a merchant staying abroad pays dues to their OWN home county, not a foreign Count."""
    rows = _rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                       "AND coalesce(c.gold, 0) > $s "
                       "AND ('Merchant' IN c.roles OR 'Shipmaster' IN c.roles OR 'Carter' IN c.roles) "
                       "RETURN c.id, coalesce(c.gold, 0), coalesce(c.home_id, '') ORDER BY c.id",
                 {"s": int(SPEND_STAKE_D)})
    if not rows:
        return []
    cur = {cid: str(hid) for cid, _g, hid in rows if hid}
    missing = [cid for cid, _g, hid in rows if not hid]
    if missing:
        for cid, lid in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                                    "WHERE c.id IN $i RETURN c.id, l.id ORDER BY c.id, l.id", {"i": missing}):
            cur.setdefault(cid, str(lid))
    where = {}
    for _ in range(5):
        pending = sorted({lid for cid, lid in cur.items() if cid not in where and lid})
        if not pending:
            break
        types = {str(r[0]): str(r[1] or "") for r in _rows(
            conn, "MATCH (l:LocationNode) WHERE l.id IN $i RETURN l.id, l.type", {"i": pending})}
        need_up = set()
        for cid, lid in list(cur.items()):
            if cid in where or not lid:
                continue
            if types.get(lid) == "County":
                where[cid] = lid
            elif lid in types:
                need_up.add(lid)
        if not need_up:
            break
        parents = {}
        for pid, ch in _rows(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode) "
                                   "WHERE l.id IN $i RETURN p.id, l.id ORDER BY l.id, p.id", {"i": sorted(need_up)}):
            parents.setdefault(str(ch), str(pid))
        for cid, lid in list(cur.items()):
            if cid not in where:
                cur[cid] = parents.get(lid, "")
    return [(cid, int(g), where.get(cid, "")) for cid, g, _h in rows]


def month_step(conn, state, d_ord, month_key, econ_st=None):
    """Spend the traders' excess for `month_key` (once). Returns (burned, dues) pence. `burned`
    is the household spend (now paid to the folk, not burnt - the name is kept for the callers).
    `econ_st` is the econ state the caller holds; the folk purse is credited in it in place."""
    if state.get("merchant_spend_month") == month_key:
        return 0, 0
    state["merchant_spend_month"] = month_key
    from db import purse, tolls
    burned = dues = 0
    lords = {}
    for cid, gold, county in _traders(conn):
        spend = int((gold - SPEND_STAKE_D) * SPEND_PCT)
        if spend <= 0:
            continue
        to_lord = int(spend * SPEND_DUES_SHARE)
        if county and county not in lords:
            lords[county] = tolls.county_title(conn, county) or ""
        lord = lords.get(county, "") if county else ""
        if lord and to_lord > 0:
            dues += purse.transfer(conn, (purse.CHAR, cid), (purse.TITLE, lord), to_lord,
                                   "Guild and market dues of the traders",
                                   key=f"trader_dues|{cid}|{month_key}", day_ord=d_ord)
        else:
            to_lord = 0
        home = None
        if county:
            st_h = econ_st if isinstance(econ_st, dict) else None
            if st_h is None:
                live = getattr(conn, "__dict__", {}).get("_sov_econ_live")
                st_h = live if isinstance(live, dict) else None
            if st_h is None or county in (st_h.get("counties") or {}):
                home = (purse.FOLK, county)
        burned += purse.transfer(conn, (purse.CHAR, cid), home, spend - to_lord,
                                 "trader_household", key=f"trader_house|{cid}|{month_key}",
                                 day_ord=d_ord, econ_st=econ_st)
    return burned, dues
