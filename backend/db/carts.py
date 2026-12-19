"""The steward's carts (db/carts.py) — Commodities Wave 2 (Phase B1).

A cart is a wain, oxen, and a real Carter soul minted at the lord's seat via
`placeholder_generator.mint_master`. Each week (`carts.weekly`), the steward
routes each idle cart on one run within 3 road hops of the lord's held counties
in order of duty:
  1. Food relief (`buy_grain` edict, a held county Lean or worse, or focus
     `stores` into the barn) from the best-fed county in reach;
  2. Works `extra_want` materials for a held county from the cheapest county
     holding them;
  3. Focus `trade` with a `trade_good` out of a held county with a surplus (or
     into the capital when wanted there);
  4. Best margin of any good out of a held county's surplus (or the barn);
  5. Cross-county merchant arbitrage between any reachable markets with a
     positive margin after market dues and road tolls.

Rules:
  * Never carry food out of a county under `forbid_export`.
  * Never take from the barn to deliver to the barn.
  * GameState.econ_state is loaded/saved ONLY in API entry points (`buy`,
    `sell`); `weekly` mutates the passed-in `econ` dict in memory.
"""
import datetime
import math
import zlib

from db import econ
from db import econ_catalog as ec
from db import finance_engine as fe
from db import finance_model as fm
from db import finance_policy as fp
from db import merchant_travel as mt
from db import placeholder_generator as pg
from db import purse

CART_COST_D = 480
CART_UPKEEP_D = 10
CART_LOTS = ec.CART_LOTS
LOT_UNITS = ec.LOT_UNITS
CART_UNITS = CART_LOTS * LOT_UNITS
ARB_MIN_UNITS = 2.0
CARTER_REPLACE_DAYS = 14
MAX_HOPS = 3
MIN_REACH_MARKETS = 6
EXTRACTIVE_GOODS = frozenset({
    "stone_load", "timber_load", "ore_load", "iron_bar",
    "charcoal_load", "salt_sack", "wine_cask",
})

_TIER_ORDER = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}
_BAND_SEVERITY = {
    ec.BAND_FAMINE: 0,
    ec.BAND_DEARTH: 1,
    ec.BAND_LEAN: 2,
    ec.BAND_ENOUGH: 3,
    ec.BAND_PLENTY: 4,
}


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def cap_for(stw: int) -> int:
    """Maximum carts a lord's steward can oversee: `2 + stw // 5`."""
    return 2 + max(0, int(stw)) // 5


def _held_titles_of(conn, holder_cid: str) -> list:
    if not conn or not holder_cid:
        return []
    return _rows(
        conn,
        "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
        "RETURN t.id, t.tier ORDER BY t.id",
        {"c": holder_cid},
    )


def _top_title_of(conn, holder_cid: str, fallback_tid: str = "") -> str:
    held = _held_titles_of(conn, holder_cid)
    if not held:
        return fallback_tid
    return max(held, key=lambda r: (_TIER_ORDER.get(r[1] or "Count", 1), -held.index(r)))[0]


def _holder_of(conn, title_id: str) -> str:
    if not conn or not title_id:
        return ""
    row = _one(
        conn,
        "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
        "RETURN h.id ORDER BY h.id LIMIT 1",
        {"t": title_id},
    )
    return str(row[0] or "") if row else ""


def _resolve_steward_stw(conn, fin_state: dict, title_id: str,
                         holder_cid: str = "", top_tid: str = "") -> int:
    """Return the steward's 0-20 stewardship via `finance_policy._steward_stw`
    when a steward is on record, or 5 when the lord has no steward."""
    st = fin_state if isinstance(fin_state, dict) else {}
    stewards = st.get("steward") if isinstance(st.get("steward"), dict) else {}
    snap = stewards.get(title_id) or (stewards.get(top_tid) if top_tid else None)
    if isinstance(snap, dict) and (snap.get("cid") or snap.get("stw") is not None):
        return fp._steward_stw(conn, st, title_id, ctx={"steward": snap})
    if conn is not None and holder_cid:
        try:
            for cid, roles, dead in _rows(
                conn,
                "MATCH (c:Character) WHERE c.council_of = $p "
                "RETURN c.id, c.roles, coalesce(c.is_dead, false) ORDER BY c.id",
                {"p": holder_cid},
            ):
                if bool(dead):
                    continue
                rset = {str(x).strip().lower() for x in (roles or [])}
                if "steward" in rset:
                    return fp._steward_stw(conn, st, title_id, ctx={"steward": {"cid": cid}})
        except Exception:
            pass
    return 5


def _held_counties_of(conn, holder_cid: str, title_id: str,
                      demesne: dict = None, titles: dict = None) -> list:
    """Sorted list of county ids held by `holder_cid` (or `title_id`)."""
    cids = set()
    if isinstance(demesne, dict) and isinstance(titles, dict):
        for tid, trow in titles.items():
            if tid == title_id or (holder_cid and trow.get("holder") == holder_cid):
                drow = demesne.get(tid) or {}
                if drow.get("county"):
                    cids.add(drow["county"])
    if conn is not None:
        if holder_cid:
            for r in _rows(
                conn,
                "MATCH (c:Character {id: $h})-[:HOLDS_TITLE]->(:TitleNode)"
                "-[:CAPITAL_LOCATION]->(l:LocationNode {type: 'County'}) "
                "RETURN DISTINCT l.id ORDER BY l.id",
                {"h": holder_cid},
            ):
                if r and r[0]:
                    cids.add(str(r[0]))
        if title_id:
            for r in _rows(
                conn,
                "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->(l:LocationNode) "
                "RETURN l.id, l.type ORDER BY l.id",
                {"t": title_id},
            ):
                if r and r[0]:
                    if r[1] == "County":
                        cids.add(str(r[0]))
                    else:
                        crow = _one(
                            conn,
                            "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(n:LocationNode {id: $n}) "
                            "RETURN c.id ORDER BY c.id LIMIT 1",
                            {"n": r[0]},
                        )
                        if crow and crow[0]:
                            cids.add(str(crow[0]))
            if not cids:
                try:
                    from db import manpower as _mp
                    resolved = _mp.county_of_title(conn, title_id)
                    if resolved:
                        cids.add(str(resolved))
                except Exception:
                    pass
    return sorted(cids)


def _folk_dest(econ_st, county_id):
    """The purse endpoint of `county_id`'s common folk (the wrights, oxherds and carters a wain's
    price and upkeep are paid to), or None when the econ state keeps no such county."""
    if county_id and isinstance(econ_st, dict) and county_id in (econ_st.get("counties") or {}):
        return (purse.FOLK, county_id)
    return None


def _cart_county(conn, cart, titles, demesne):
    """The county a cart's upkeep is paid in: the one it was bought for (`home_cid`), else - a cart
    bought before that was recorded - its owner title's seat county, remembered on the cart."""
    cid = str(cart.get("home_cid") or "")
    if cid:
        return cid
    owner_title = str(cart.get("owner_title") or "")
    owner_cid = str(cart.get("owner_cid") or "")
    held = _held_counties_of(conn, owner_cid, owner_title, demesne, titles)
    _fort, _sid, cid = _seat_and_settlement(
        conn, owner_title, _top_title_of(conn, owner_cid, fallback_tid=owner_title), held)
    cart["home_cid"] = cid or ""
    return cid or ""


def _seat_and_settlement(conn, title_id: str, top_tid: str, held_cids: list) -> tuple:
    """Return `(home_fort, home_sid, cap_cid)` for `title_id`."""
    w = mt.hop_table(conn)
    cap_cid = ""
    if conn is not None and title_id:
        row = _one(
            conn,
            "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->(l:LocationNode) "
            "RETURN l.id, l.type ORDER BY l.id LIMIT 1",
            {"t": title_id},
        )
        if row and row[0]:
            if row[1] == "County":
                cap_cid = str(row[0])
            else:
                crow = _one(
                    conn,
                    "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(n:LocationNode {id: $n}) "
                    "RETURN c.id ORDER BY c.id LIMIT 1",
                    {"n": row[0]},
                )
                if crow and crow[0]:
                    cap_cid = str(crow[0])
        if not cap_cid:
            try:
                from db import manpower as _mp
                cap_cid = str(_mp.county_of_title(conn, title_id) or "")
            except Exception:
                cap_cid = ""
    if not cap_cid and held_cids:
        cap_cid = held_cids[0]
    home_fort = (
        fe._seat_fort(conn, title_id)
        or (fe._seat_fort(conn, top_tid) if top_tid else None)
        or ""
    )
    if not cap_cid and home_fort:
        crow = _one(
            conn,
            "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(f:LocationNode {id: $f}) "
            "RETURN c.id ORDER BY c.id LIMIT 1",
            {"f": home_fort},
        )
        if crow and crow[0]:
            cap_cid = str(crow[0])
    home_sid = ""
    if cap_cid and cap_cid in w["market"]:
        home_sid = w["market"][cap_cid]
    else:
        for cid in held_cids:
            if cid in w["market"]:
                home_sid = w["market"][cid]
                if not cap_cid:
                    cap_cid = cid
                break
    if not home_fort:
        home_fort = home_sid or cap_cid
    return str(home_fort or ""), str(home_sid or ""), str(cap_cid or "")


def _mint_carter(conn, seat_loc: str, cart_id: str, current_date=None, busy=(), home_sid: str = "", home_fort: str = "") -> str:
    """Deterministically mint a fresh Carter soul seated in a real house in `home_sid`
    (falling back to `seat_loc`) and linked via WORKS_AT to Stables or `home_fort`."""
    from db import workplace
    town_sid = str(home_sid or seat_loc or "")
    slot = 0
    while True:
        key = f"carter|{cart_id}|{slot}"
        cand_cid = f"ch_{zlib.crc32(key.encode()) & 0xffffffff:08x}"
        exists = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false)", {"id": cand_cid})
        if exists and not exists[0] and cand_cid not in busy:
            cid = cand_cid
            break
        if not exists:
            cid = pg.mint_master(conn, seat_loc, "Carter", key, current_date=current_date)
            break
        slot += 1
    house_id, _ = workplace.pick_residential_house(conn, town_sid, prefer_empty=False, seed_key=f"carter|{cart_id}|{slot}")
    home_loc = house_id or seat_loc
    workplace.anchor_home(conn, cid, home_loc, assign_bed=bool(house_id))
    wp = workplace.find_workplace_in(conn, town_sid, ("Stables",)) or home_fort or seat_loc
    workplace.set_workplace(conn, cid, wp, role="Carter")
    mt._set_live_loc(cid, home_loc)
    return cid


def _next_cart_id(econ_st: dict, title_id: str) -> str:
    carts = econ_st.get("carts") or {}
    seq = 1
    while f"cart|{title_id}|{seq}" in carts:
        seq += 1
    return f"cart|{title_id}|{seq}"


def buy(conn, pid: str, title_id: str) -> dict:
    """Buy a cart (wain, oxen, and a real Carter soul at the lord's seat).
    Loads and saves `econ_state` directly (API endpoint)."""
    if not title_id:
        return {"ok": False, "reason": "no_such_title", "error": "No title given."}
    trow = _one(
        conn,
        "MATCH (t:TitleNode {id: $t}) RETURN t.id, t.tier, coalesce(t.gold, 0)",
        {"t": title_id},
    )
    if not trow:
        return {"ok": False, "reason": "no_such_title", "error": "No such title."}
    holder = _holder_of(conn, title_id)
    if not holder or (pid and holder != pid):
        return {"ok": False, "reason": "not_yours", "error": "That title is not yours."}
    owner_cid = pid or holder
    top_tid = _top_title_of(conn, owner_cid, fallback_tid=title_id)

    fin_state = fe._load_state(conn)
    econ_st = econ.load(conn)
    today_ord, today_date = econ.world_date(conn)
    econ.ensure_seeded(conn, econ_st, today_ord=today_ord, d=today_date)

    stw = _resolve_steward_stw(conn, fin_state, title_id, holder_cid=owner_cid, top_tid=top_tid)
    cap = cap_for(stw)

    carts_map = econ_st.setdefault("carts", {})
    owned = [
        c for c in carts_map.values()
        if isinstance(c, dict)
        and (c.get("owner_title") == title_id or (owner_cid and c.get("owner_cid") == owner_cid))
    ]
    if len(owned) >= cap:
        return {
            "ok": False,
            "reason": "at_cap",
            "error": "Your steward cannot oversee more carts.",
            "carts": view(conn, econ_st, title_id),
        }

    # The wain, oxen and carter are the seat county's wrights and oxherds: the price reaches that
    # county's folk (was: burned). No such county in the economy, no one to pay: no wain.
    held_cids = _held_counties_of(conn, owner_cid, title_id)
    home_fort, home_sid, cap_cid = _seat_and_settlement(conn, title_id, top_tid, held_cids)
    folk_ep = _folk_dest(econ_st, cap_cid)
    if folk_ep is None:
        return {
            "ok": False,
            "reason": "no_county",
            "error": "There is no county here whose wrights could build a wain.",
            "carts": view(conn, econ_st, title_id),
        }

    # Pay CART_COST_D from the title purse (topped up by top_tid if needed).
    payers = [title_id] + ([top_tid] if top_tid and top_tid != title_id else [])
    avail_title_d = sum(purse.balance(conn, (purse.TITLE, t)) for t in payers)
    why = "Wain, oxen and carter"
    paid_total = 0
    if avail_title_d >= CART_COST_D:
        rem = CART_COST_D
        for t in payers:
            if rem <= 0:
                break
            bal = purse.balance(conn, (purse.TITLE, t))
            if bal <= 0:
                continue
            step_pay = min(rem, bal)
            moved = purse.transfer(conn, (purse.TITLE, t), folk_ep, step_pay, why,
                                   day_ord=today_ord, econ_st=econ_st)
            paid_total += moved
            rem -= moved
    elif owner_cid and avail_title_d == 0 and purse.balance(conn, (purse.CHAR, owner_cid)) >= CART_COST_D:
        paid_total = purse.transfer(
            conn, (purse.CHAR, owner_cid), folk_ep, CART_COST_D, why, day_ord=today_ord,
            econ_st=econ_st
        )
    else:
        return {
            "ok": False,
            "reason": "short_coin",
            "error": "The treasury cannot cover a wain and oxen.",
            "carts": view(conn, econ_st, title_id),
        }

    if paid_total < CART_COST_D:
        if paid_total > 0:
            # (a race only: give back what the folk were paid, from the folk)
            purse.transfer(conn, folk_ep, (purse.TITLE, title_id), paid_total, why,
                           day_ord=today_ord, partial=True, econ_st=econ_st)
        return {
            "ok": False,
            "reason": "short_coin",
            "error": "The treasury cannot cover a wain and oxen.",
            "carts": view(conn, econ_st, title_id),
        }

    seat_loc = home_fort or home_sid
    cart_id = _next_cart_id(econ_st, title_id)
    carter_cid = _mint_carter(conn, seat_loc, cart_id, current_date=today_date,
                              busy={str(c.get("carter") or "") for c in carts_map.values() if isinstance(c, dict)},
                              home_sid=home_sid, home_fort=home_fort)

    carts_map[cart_id] = {
        "owner_title": title_id,
        "owner_cid": owner_cid,
        "carter": carter_cid,
        "home_fort": home_fort,
        "home_sid": home_sid,
        "home_cid": cap_cid,           # the county whose folk the weekly upkeep is paid to
        "bought_day": int(today_ord),
        "trip": "",
        "runs": 0,
        "earned_d": 0,
        "last": {},
        "lost_day": 0,
    }
    econ.save(conn, econ_st)
    return {
        "ok": True,
        "cart_id": cart_id,
        "carter": carter_cid,
        "paid_d": CART_COST_D,
        "carts": view(conn, econ_st, title_id),
    }


def sell(conn, pid: str, title_id: str, cart_id: str) -> dict:
    """Sell a cart at home for half its cost (`CART_COST_D // 2`). Refused while
    the cart is out on the road. The carter remains a resident."""
    econ_st = econ.load(conn)
    today_ord, today_date = econ.world_date(conn)
    econ.ensure_seeded(conn, econ_st, today_ord=today_ord, d=today_date)
    carts_map = econ_st.get("carts") or {}
    cart = carts_map.get(cart_id)
    if not isinstance(cart, dict):
        return {
            "ok": False,
            "reason": "no_such_cart",
            "error": "No such cart.",
            "carts": view(conn, econ_st, title_id),
        }
    cart_owner_title = str(cart.get("owner_title") or "")
    cart_holder = _holder_of(conn, cart_owner_title) if cart_owner_title else ""
    if pid:
        if not cart_holder or cart_holder != pid:
            return {
                "ok": False,
                "reason": "not_yours",
                "error": "That cart is not yours.",
                "carts": view(conn, econ_st, title_id),
            }
    else:
        holder = _holder_of(conn, title_id) if title_id else ""
        if not cart_holder or (cart_owner_title != title_id and (not holder or cart_holder != holder)):
            return {
                "ok": False,
                "reason": "not_yours",
                "error": "That cart is not yours.",
                "carts": view(conn, econ_st, title_id),
            }

    # Check if the cart is currently out (outbound or returning).
    trip_id = str(cart.get("trip") or "")
    journeys = mt._journeys(conn)
    live_j = next(
        (
            j for j in journeys
            if not j.get("dissolved")
            and (
                (trip_id and j.get("trip_id") == trip_id)
                or (j.get("cargo") or {}).get("cart_id") == cart_id
            )
        ),
        None,
    )
    if trip_id or live_j is not None:
        return {
            "ok": False,
            "reason": "cart_out",
            "error": "Cannot sell a cart while it is on the road.",
            "carts": view(conn, econ_st, title_id),
        }

    pay_tid = str(cart.get("owner_title") or title_id)
    carts_map.pop(cart_id, None)

    # The wrights and oxherds of the cart's home county buy it back out of their own purse (was:
    # minted from nowhere). What they cannot afford, they do not pay.
    refund_d = CART_COST_D // 2
    folk_ep = _folk_dest(econ_st, _cart_county(conn, cart, None, None))
    if pay_tid and folk_ep is not None:
        refund_d = purse.transfer(
            conn, folk_ep, (purse.TITLE, pay_tid), refund_d,
            "Sold wain and oxen", day_ord=today_ord, partial=True, econ_st=econ_st,
        )
    else:
        refund_d = 0
    econ.save(conn, econ_st)
    return {
        "ok": True,
        "cart_id": cart_id,
        "refund_d": refund_d,
        "carts": view(conn, econ_st, title_id),
    }


def _carter_status_map(conn, carter_cids: list, day_ord: int) -> dict:
    """Batch-read `{cid: (alive_and_free: bool, name: str)}` for `carter_cids`."""
    cids = sorted({str(c) for c in carter_cids if c})
    if not cids or conn is None:
        return {}
    out = {}
    try:
        for cid, name, is_dead, gaoled_until, outlawed in _rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, c.name, coalesce(c.is_dead, false), "
            "coalesce(c.gaoled_until_day, 0), coalesce(c.outlawed, false) "
            "ORDER BY c.id",
            {"ids": cids},
        ):
            ok = (
                not bool(is_dead)
                and int(gaoled_until or 0) <= int(day_ord)
                and not bool(outlawed)
                and not mt._is_prisoner(conn, cid)
            )
            out[str(cid)] = (ok, str(name or "Carter"))
    except Exception:
        pass
    return out


def _reachable_counties(w: dict, held_cids: list) -> list:
    """Sorted list of market counties within `MAX_HOPS` (3) road hops of any
    county in `held_cids` (including `held_cids` themselves when they have a
    market)."""
    markets = w.get("market") or {}
    hops = w.get("hops") or {}
    reach = {c for c in held_cids if c in markets}
    for hc in held_cids:
        for dst, d in (hops.get(hc) or {}).items():
            if dst in markets and 1 <= int(d) <= MAX_HOPS:
                reach.add(dst)
    # Top up with nearest connected markets when fewer than MIN_REACH_MARKETS
    # non-held markets sit within MAX_HOPS (sparse road graphs often have 0-2).
    if len(reach - set(held_cids)) < MIN_REACH_MARKETS:
        nearest = sorted(
            (int(d), dst)
            for hc in held_cids
            for dst, d in (hops.get(hc) or {}).items()
            if dst in markets and dst not in reach
        )
        for _d, dst in nearest:
            reach.add(dst)
            if len(reach - set(held_cids)) >= MIN_REACH_MARKETS:
                break
    return sorted(reach)


def _resolve_policy(conn, fin_state: dict, owner_title: str,
                    owner_cid: str = "", top_tid: str = "") -> dict:
    """Resolve the active policy envelope for `owner_title`, falling back to
    `top_tid` (or any held title / `policy_next`) when `owner_title` is at the
    default `'accounts'` focus."""
    pol = fp.policy_of(fin_state, owner_title)
    if pol.get("focus") not in (None, "", "none", "accounts"):
        return pol
    if top_tid and top_tid != owner_title:
        top_pol = fp.policy_of(fin_state, top_tid)
        if top_pol.get("focus") not in (None, "", "none", "accounts"):
            return top_pol
    if isinstance(fin_state, dict):
        pol_map = fin_state.get("policy") or {}
        if owner_cid and conn is not None:
            for tid, _tier in _held_titles_of(conn, owner_cid):
                if tid in pol_map:
                    cand = fp.policy_of(fin_state, tid)
                    if cand.get("focus") not in (None, "", "none", "accounts"):
                        return cand
        nxt_map = fin_state.get("policy_next") or {}
        for tid in (owner_title, top_tid):
            if tid and isinstance(nxt_map.get(tid), dict):
                cand = {**pol, **nxt_map[tid]}
                if cand.get("focus") in ("trade", "stores"):
                    return cand
    return pol


def _barn_min_food_pd(conn, owner_title: str, top_tid: str = "") -> int:
    """Minimum food person-days to keep in the lord's barn: 8 weeks of the
    household's need (`finance_policy.FOCUS_STORES_WEEKS`)."""
    tid = top_tid or owner_title
    tier = "Count"
    if conn is not None and tid:
        row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": tid})
        if row and row[0]:
            tier = str(row[0])
    htier = fm.HOUSEHOLD_TIER.get(tier, 2)
    heads = max(1, int(fe._wage_quota(htier)[1] or 8))
    return int(round(fp.FOCUS_STORES_WEEKS * heads * (fm.EAT_DAYS_PER_HEAD_M / 4.0)))


def _siege_cut(econ_st, cid="", fort=""):
    from db import econ_war as _ew
    return _ew.is_cut(econ_st, cid, fort)


def _pay_title_for(conn, owner_title: str, top_tid: str = "") -> str:
    """Choose the paying title chest: `owner_title` when it holds coin, falling
    back to `top_tid` only when `owner_title` is empty (`<= 0`)."""
    bal_own = purse.balance(conn, (purse.TITLE, owner_title)) if owner_title else 0
    if bal_own <= 0 and top_tid and top_tid != owner_title and purse.balance(conn, (purse.TITLE, top_tid)) > 0:
        return top_tid
    return owner_title


def _pick_cart_run(conn, eng, w: dict, econ_st: dict, fin_state: dict,
                   cart_id: str, cart: dict, held_cids: list, cap_cid: str,
                   home_fort: str, stw: int, d_ord: int, week: int,
                   inflight_extra: dict, ctitles: dict = None, flying: dict = None,
                   taken_routes: set = None):
    """Pick ONE `(origin_cid, dest_cid, good, units, from_barn, to_barn, itinerary)`
    for `cart_id` across the 5 duties, or None when no valid run exists.
    Trade pays its way, and the market belongs to its folk (v2.19 B): a county's STORE sells him
    only what his chest can pay for, and its folk buy from him only what THEIR purse can
    (`mt.buying_power`, `flying` = what trains on the road already owe each county) - his own
    counties' stores as much as another lord's (he keeps the dues there). Only his barns are his
    own: a load out of a barn costs nothing, a load into one is paid by nobody."""
    ctitles = ctitles if ctitles is not None else mt.county_titles(conn)
    flying = flying if flying is not None else {}
    reach_cids = _reachable_counties(w, held_cids)
    if len(reach_cids) < 2:
        return None
    held_mkt = [c for c in held_cids if c in w["market"]]
    if not held_mkt:
        held_mkt = [cap_cid] if cap_cid in w["market"] else reach_cids[:1]

    owner_title = str(cart.get("owner_title") or "")
    owner_cid = str(cart.get("owner_cid") or "")
    top_tid = _top_title_of(conn, owner_cid, fallback_tid=owner_title)
    pol = _resolve_policy(conn, fin_state, owner_title, owner_cid=owner_cid, top_tid=top_tid)
    focus = str(pol.get("focus") or "accounts")
    trade_good = str(pol.get("trade_good") or "")
    min_barn_pd = _barn_min_food_pd(conn, owner_title, top_tid)

    pay_title = _pay_title_for(conn, owner_title, top_tid)
    treasury = purse.balance(conn, (purse.TITLE, pay_title)) if pay_title else 0

    def _try_candidate(o_cid: str, d_cid: str, good: str, want_units: float = None,
                       from_barn: str = "", to_barn: str = "", min_units: float = None):
        if not o_cid or not d_cid or o_cid == d_cid:
            return None
        if _siege_cut(econ_st, o_cid, from_barn) or _siege_cut(econ_st, d_cid, to_barn):
            return None
        if from_barn and to_barn:
            return None  # Review RV B1: never take from the barn to deliver to the barn
        if ec.is_food(good) and econ.edict_active(econ_st, o_cid, "forbid_export", d_ord):
            return None
        src_sid = w["market"].get(o_cid)
        dst_sid = w["market"].get(d_cid)
        if not src_sid or not dst_sid or src_sid == dst_sid:
            return None
        if from_barn:
            if ec.is_food(good) and focus == "stores":
                return None
            have = float(econ.barn(econ_st, from_barn).get(good, 0.0) or 0.0)
            if ec.is_food(good):
                pd_per_u = max(1, int(ec.good_food_pd(good)))
                spare_pd = max(0, int(econ.barn_food_pd(econ_st, from_barn)) - min_barn_pd)
                spare_u = math.floor((spare_pd / float(pd_per_u)) * 100.0) / 100.0
                have = min(have, spare_u)
        else:
            c_stock = (econ.county(econ_st, o_cid).get("stock") or {})
            have = float(c_stock.get(good, 0.0) or 0.0)
        min_u = float(min_units) if min_units is not None else (1.0 if want_units is not None else float(LOT_UNITS))
        if have < min_u:
            return None
        desired = float(CART_UNITS) if want_units is None else min(float(CART_UNITS), max(float(LOT_UNITS), float(want_units)))
        units = round(min(float(CART_UNITS), desired, have), 2)
        if not from_barn:
            # a county's store sells to him (v2.19 B: it is its folk's, his own county's too): his
            # chest pays the folk the price, the Count the dues
            if o_cid not in (econ_st.get("counties") or {}):
                return None
            p_src = max(1, int(econ.price_d(econ_st, o_cid, good)))
            affordable = treasury // p_src
            if affordable < min_u:
                return None
            units = round(min(units, float(affordable)), 2)
        if not to_barn:
            # a county's folk buy from him: they must be able to pay the whole price of the load,
            # unless the cart is fetching needed active-work materials for the lord's own county.
            p_dst = max(1, int(econ.price_d(econ_st, d_cid, good)))
            _sp = owner_cid if (owner_cid and d_cid in held_mkt
                                and mt._county_needs_work_good(econ_st, d_cid, good)) else None
            room = mt.buying_power(conn, fin_state, d_cid, flying.get(d_cid, 0),
                                   econ_st=econ_st, sponsor_cid=_sp, good=good if _sp else None)
            can_u = math.floor(room / p_dst * 100.0) / 100.0
            if can_u < min_u:
                return None
            units = round(min(units, can_u), 2)
        if units <= 0:
            return None
        itin = mt._carriage_itinerary(eng, src_sid, dst_sid)
        if itin is None:
            return None
        return (o_cid, d_cid, good, units, from_barn, to_barn, itin)

    # -----------------------------------------------------------------------
    # Duty 1: `buy_grain` edict, a held county Lean or worse, or focus `stores`
    # -----------------------------------------------------------------------
    wanting_food_targets = []
    for hc in held_mkt:
        band = econ.band_of(econ_st, hc)
        has_buy_edict = econ.edict_active(econ_st, hc, "buy_grain", d_ord)
        if has_buy_edict or band in (ec.BAND_LEAN, ec.BAND_DEARTH, ec.BAND_FAMINE):
            f_pd = int(econ.food_pd((econ.county(econ_st, hc).get("stock") or {})))
            wanting_food_targets.append((
                0 if band in (ec.BAND_FAMINE, ec.BAND_DEARTH, ec.BAND_LEAN) else 1,
                _BAND_SEVERITY.get(band, 3),
                0 if has_buy_edict else 1,
                f_pd,
                hc,
                "",
            ))
    wanting_food_targets.sort()
    barn_cid = cap_cid if cap_cid in w["market"] else (held_mkt[0] if held_mkt else "")
    if focus == "stores" and barn_cid and home_fort:
        wanting_food_targets.append((2, 3, 1, 0, barn_cid, home_fort))

    for _p0, _sev, _ed, _fpd, d_cid, to_barn in wanting_food_targets:
        # Find well-fed counties in reach holding >= LOT_UNITS of food
        fed_sources = []
        for o_cid in reach_cids:
            if o_cid == d_cid:
                continue
            if econ.edict_active(econ_st, o_cid, "forbid_export", d_ord):
                continue
            o_band = econ.band_of(econ_st, o_cid)
            if o_band in (ec.BAND_DEARTH, ec.BAND_FAMINE):
                continue
            o_stock = (econ.county(econ_st, o_cid).get("stock") or {})
            avail_foods = [
                g for g in ("grain_sack", "flour_sack", "fish_barrel", "bread_batch", "ale_cask", "fresh_fish_load")
                if float(o_stock.get(g, 0.0) or 0.0) >= LOT_UNITS
            ]
            if not avail_foods:
                continue
            fed_sources.append((
                -_BAND_SEVERITY.get(o_band, 2),
                -int(econ.food_pd(o_stock)),
                o_cid,
                avail_foods[0],
            ))
        if not fed_sources:
            continue
        fed_sources.sort()
        # Group by best band tier so we fetch from the best-fed counties in reach,
        # ranked by `finance_policy.rank_trade_runs`.
        best_tier = fed_sources[0][0]
        top_fed = [s for s in fed_sources if s[0] == best_tier]
        chosen_good = top_fed[0][3]
        cands = [(s[2], d_cid) for s in top_fed]
        ranked = fp.rank_trade_runs(
            econ_st, chosen_good, cap_cid, cands, stw,
            seed_key=f"cart|{cart_id}|{week}|d1|{d_cid}",
        )
        good_by_orig = {s[2]: s[3] for s in fed_sources}
        for r in ranked:
            o_cid = r["origin_cid"]
            g = good_by_orig.get(o_cid, chosen_good)
            picked = _try_candidate(o_cid, d_cid, g, from_barn="", to_barn=to_barn)
            if picked is not None:
                return picked
        for _bt, _neg_pd, o_cid, g in fed_sources:
            picked = _try_candidate(o_cid, d_cid, g, from_barn="", to_barn=to_barn)
            if picked is not None:
                return picked

    # -----------------------------------------------------------------------
    # Duty 2: Held county's works `extra_want` materials
    # -----------------------------------------------------------------------
    for d_cid in held_mkt:
        ew = (econ.county(econ_st, d_cid).get("extra_want") or {})
        if not isinstance(ew, dict) or not ew:
            continue
        wanted_mats = {}
        for _wk, wdict in sorted(ew.items()):
            if not isinstance(wdict, dict):
                continue
            for g, u in sorted(wdict.items()):
                if g in ec.GOODS and u and float(u) > 0:
                    wanted_mats[g] = wanted_mats.get(g, 0.0) + float(u)
        for good, raw_need in sorted(wanted_mats.items()):
            rem_need = raw_need - float(inflight_extra.get((d_cid, good), 0.0))
            if rem_need <= 0:
                continue
            cands = []
            for o_cid in reach_cids:
                if o_cid == d_cid:
                    continue
                if ec.is_food(good) and econ.edict_active(econ_st, o_cid, "forbid_export", d_ord):
                    continue
                o_stock = (econ.county(econ_st, o_cid).get("stock") or {})
                if float(o_stock.get(good, 0.0) or 0.0) >= 1.0:
                    cands.append((o_cid, d_cid))
            if not cands:
                continue
            ranked = fp.rank_trade_runs(
                econ_st, good, cap_cid, cands, stw,
                seed_key=f"cart|{cart_id}|{week}|d2|{d_cid}|{good}",
            )
            for r in ranked:
                picked = _try_candidate(
                    r["origin_cid"], d_cid, good, want_units=rem_need,
                    from_barn="", to_barn="",
                )
                if picked is not None:
                    inflight_extra[(d_cid, good)] = inflight_extra.get((d_cid, good), 0.0) + picked[3]
                    return picked

    # -----------------------------------------------------------------------
    # Duty 3: Focus `trade` with a `trade_good`
    # -----------------------------------------------------------------------
    if focus == "trade" and trade_good in ec.GOODS:
        cands = []
        # Out of a held county with a surplus to the best market in reach
        for o_cid in held_mkt:
            if ec.is_food(trade_good) and econ.edict_active(econ_st, o_cid, "forbid_export", d_ord):
                continue
            c_stock = (econ.county(econ_st, o_cid).get("stock") or {})
            if (trade_good in econ.surplus_goods(econ_st, o_cid)
                    and float(c_stock.get(trade_good, 0.0) or 0.0) >= LOT_UNITS):
                for d_cid in reach_cids:
                    if d_cid != o_cid:
                        cands.append((o_cid, d_cid))
        # Or into the capital if wanted there
        if cap_cid in w["market"] and trade_good in econ.wanted_goods(econ_st, cap_cid):
            for o_cid in reach_cids:
                if o_cid == cap_cid:
                    continue
                if ec.is_food(trade_good) and econ.edict_active(econ_st, o_cid, "forbid_export", d_ord):
                    continue
                c_stock = (econ.county(econ_st, o_cid).get("stock") or {})
                if float(c_stock.get(trade_good, 0.0) or 0.0) >= LOT_UNITS:
                    if (o_cid, cap_cid) not in cands:
                        cands.append((o_cid, cap_cid))
        if cands:
            ranked = fp.rank_trade_runs(
                econ_st, trade_good, cap_cid, cands, stw,
                seed_key=f"cart|{cart_id}|{week}|d3|{trade_good}",
            )
            for r in ranked:
                if r["true_margin"] <= 0 and r["dest_cid"] != cap_cid:
                    continue
                picked = _try_candidate(
                    r["origin_cid"], r["dest_cid"], trade_good,
                    from_barn="", to_barn="",
                )
                if picked is not None:
                    return picked

    # -----------------------------------------------------------------------
    # Duty 4: Best margin of any good out of a held county's surplus (or barn)
    # -----------------------------------------------------------------------
    taken = taken_routes if taken_routes is not None else set()
    best_d4 = []
    for good in sorted(ec.GOODS):
        cands = []
        barn_origins = set()
        for o_cid in held_mkt:
            if ec.is_food(good) and econ.edict_active(econ_st, o_cid, "forbid_export", d_ord):
                continue
            c_stock = (econ.county(econ_st, o_cid).get("stock") or {})
            has_store_surplus = (
                good in econ.surplus_goods(econ_st, o_cid)
                and float(c_stock.get(good, 0.0) or 0.0) >= LOT_UNITS
            )
            has_barn_surplus = False
            if (not has_store_surplus and o_cid == cap_cid and home_fort
                    and float(econ.barn(econ_st, home_fort).get(good, 0.0) or 0.0) >= LOT_UNITS):
                if not ec.is_food(good):
                    has_barn_surplus = True
                    barn_origins.add(o_cid)
                elif focus != "stores":
                    pd_per_u = max(1, int(ec.good_food_pd(good)))
                    spare_pd = int(econ.barn_food_pd(econ_st, home_fort)) - min_barn_pd
                    if spare_pd >= int(LOT_UNITS) * pd_per_u:
                        has_barn_surplus = True
                        barn_origins.add(o_cid)
            if not has_store_surplus and not has_barn_surplus:
                continue
            p_src = econ.price_d(econ_st, o_cid, good)
            for d_cid in reach_cids:
                if d_cid != o_cid and econ.price_d(econ_st, d_cid, good) > p_src:
                    cands.append((o_cid, d_cid))
        if not cands:
            continue
        ranked = fp.rank_trade_runs(
            econ_st, good, cap_cid, cands, stw,
            seed_key=f"cart|{cart_id}|{week}|d4|{good}",
        )
        for r in ranked:
            if r["true_margin"] <= 0:
                continue
            dup = 1 if (r["origin_cid"], r["dest_cid"], good) in taken else 0
            best_d4.append((
                dup,
                -float(r["noisy_margin"]),
                -float(r["true_margin"]),
                good,
                r["origin_cid"],
                r["dest_cid"],
                home_fort if r["origin_cid"] in barn_origins else "",
            ))
    best_d4.sort()
    for _dup, _nm, _tm, good, o_cid, d_cid, from_barn in best_d4:
        picked = _try_candidate(o_cid, d_cid, good, from_barn=from_barn, to_barn="")
        if picked is not None:
            return picked

    # -----------------------------------------------------------------------
    # Duty 5: Cross-county merchant arbitrage between reachable markets
    # -----------------------------------------------------------------------
    hops_map = w.get("hops") or {}
    best_d5 = []
    for good in sorted(ec.GOODS):
        is_fd = ec.is_food(good)
        cands = []
        margin_by_pair = {}
        for o_cid in reach_cids:
            if _siege_cut(econ_st, o_cid):
                continue
            if is_fd and (econ.edict_active(econ_st, o_cid, "forbid_export", d_ord)
                          or econ.band_of(econ_st, o_cid) in (ec.BAND_DEARTH, ec.BAND_FAMINE)):
                continue
            c_stock = (econ.county(econ_st, o_cid).get("stock") or {})
            if float(c_stock.get(good, 0.0) or 0.0) < ARB_MIN_UNITS:
                continue
            p_src = max(1, int(econ.price_d(econ_st, o_cid, good)))
            if treasury // p_src < ARB_MIN_UNITS:
                continue
            for d_cid in reach_cids:
                if d_cid == o_cid or _siege_cut(econ_st, d_cid):
                    continue
                p_dst = int(econ.price_d(econ_st, d_cid, good))
                dues_u = (p_dst / float(mt.DUES_DIVISOR)) if d_cid not in held_mkt else 0.0
                hops = max(1, int((hops_map.get(o_cid) or {}).get(d_cid, 1)))
                unit_margin = p_dst - dues_u - p_src
                # Optimistic ceiling check at full cart load; exact check runs after sizing.
                if unit_margin * float(CART_UNITS) > hops * 4.0:
                    cands.append((o_cid, d_cid))
                    margin_by_pair[(o_cid, d_cid)] = (unit_margin, hops)
        if not cands:
            continue
        ranked = fp.rank_trade_runs(
            econ_st, good, cap_cid, cands, stw,
            seed_key=f"cart|{cart_id}|{week}|d5|{good}",
        )
        for r in ranked:
            if r["true_margin"] <= 0:
                continue
            o_c, d_c = r["origin_cid"], r["dest_cid"]
            um, hops = margin_by_pair.get((o_c, d_c), (0.0, 1))
            if um <= 0.0:
                continue
            dup = 1 if (o_c, d_c, good) in taken else 0
            best_d5.append((dup, -float(r["noisy_margin"]), -um, -float(r["true_margin"]), good, o_c, d_c, um, hops))
    best_d5.sort()
    for _dup, _nm, _um_neg, _tm, good, o_cid, d_cid, um, hops in best_d5:
        picked = _try_candidate(o_cid, d_cid, good, from_barn="", to_barn="", min_units=ARB_MIN_UNITS)
        if picked is not None and picked[3] * um > hops * 4.0:
            return picked

    return None


def _avail_escort_for_title(conn, fin_state: dict, top_tid: str) -> int:
    if not isinstance(fin_state, dict) or not top_tid:
        return 0
    mil = (fin_state.get("military") or {}).get(top_tid)
    if not isinstance(mil, dict):
        return 0
    if "escort_cids" in mil:
        try:
            from db import knights
            ros = knights.roster(conn, top_tid, state=fin_state)
            active = {k["cid"] for k in ros if k.get("duty") in ("escort", "hall")}
            return sum(1 for c in (mil.get("escort_cids") or []) if c in active)
        except Exception:
            return 0
    return max(0, int(mil.get("escort") or 0))


def _stamp_stopover(cart: dict, carter_name: str = "") -> None:
    """Stamp `last_carter_day` and `last_carter_name` on `econ_st['carts'][id]` when a run finishes."""
    if not isinstance(cart, dict):
        return
    last = cart.get("last")
    if not isinstance(last, dict):
        return
    day = int(last.get("day") or 0)
    if day <= 0 or last.get("outcome") not in (None, "", "arrived"):
        return
    if day >= int(cart.get("last_carter_day") or 0):
        cart["last_carter_day"] = day
        cart["last_carter_name"] = str(carter_name or cart.get("last_carter_name") or "Carter")


def record_bandit_memory(conn, carter_cid, county_id, good, day_ord, *, outcome="robbed", outlaw_cid="", trip_id="", deed_id=""):
    """Write a deterministic Law-#10 first-person bandit witness MemoryNode on a living Carter."""
    if not (conn and carter_cid): return None
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false)", {"id": str(carter_cid)})
    if not row or bool(row[0]): return None
    crow = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name ORDER BY l.id LIMIT 1", {"id": str(county_id)}) if county_id else None
    cname, gword = (str(crow[0]) if crow and crow[0] else str(county_id or "the county")), (ec.good_name(good).lower() if good in ec.GOODS else str(good or "goods"))
    from db import render_ride as rr
    return rr._write_bandit_memory(conn, carter_cid, f"mem_rob_cart_{trip_id or int(day_ord)}_{carter_cid}",
                                   f"Bandits ambushed my wain carrying {gword} on the road in {cname} and took {'a third of the load' if outcome == 'pay' else 'the wain load'}.",
                                   int(day_ord), int(day_ord) * 1440 + 720, outlaw_cid=outlaw_cid or "", deed_id=deed_id or "")


def sync_bandit_memories(conn, econ_st, fin_state, d_ord):
    carts_map = (econ_st or {}).get("carts") if isinstance(econ_st, dict) else None
    if not (conn and isinstance(carts_map, dict) and carts_map): return 0
    carters = {str(c.get("carter") or "") for c in carts_map.values() if isinstance(c, dict) and c.get("carter")}
    n = sum(1 for e in ((fin_state or {}).get("train_log") or [])
            if isinstance(e, dict) and e.get("kind") == "robbed" and not e.get("killed") and str(e.get("char_id") or "") in carters
            and record_bandit_memory(conn, e["char_id"], e.get("county") or e.get("origin_county") or "", e.get("good") or "",
                                     int(e.get("day") or d_ord), outcome=str(e.get("outcome") or "robbed"), trip_id=str(e.get("trip_id") or "")))
    for cid_k, c in sorted(carts_map.items()):
        last = (c.get("last") or {}) if isinstance(c, dict) else {}
        if last.get("outcome") == "robbed" and c.get("carter") and record_bandit_memory(
                conn, c["carter"], last.get("from") or c.get("home_cid") or "", last.get("good") or "",
                int(last.get("day") or d_ord), trip_id=f"{cid_k}_{int(last.get('day') or d_ord)}"): n += 1
    return n


def has_cart_bandit_memory(conn, econ_st, county_id="", mkey=""):
    carts_map = (econ_st or {}).get("carts") if isinstance(econ_st, dict) else None
    if not (conn and isinstance(carts_map, dict)): return False
    from db import render_ride as rr
    return any(rr.has_bandit_memory(conn, c["carter"], mkey) for c in carts_map.values() if isinstance(c, dict) and c.get("carter")
               and (not county_id or county_id in (c.get("home_cid"), (c.get("last") or {}).get("from"), (c.get("last") or {}).get("to"))))


def last_carter_stopover(conn, econ_st: dict, county_id: str) -> dict | None:
    """Pure read of the latest finished county carter stopover touching `county_id`."""
    cid = str(county_id or "").strip()
    carts_map = (econ_st or {}).get("carts") if isinstance(econ_st, dict) else None
    if not cid or not isinstance(carts_map, dict) or not carts_map:
        return None
    best = None
    for cart_id in sorted(carts_map):
        cart = carts_map.get(cart_id)
        if not isinstance(cart, dict):
            continue
        last = cart.get("last") if isinstance(cart.get("last"), dict) else {}
        frm, to = str(last.get("from") or ""), str(last.get("to") or "")
        day = max(int(cart.get("last_carter_day") or 0), int(last.get("day") or 0))
        if day <= 0 or (cid not in (frm, to) and str(cart.get("home_cid") or "") != cid):
            continue
        good = str(last.get("good") or "")
        cand = (1 if cid in (frm, to) else 0, day, 1 if good in EXTRACTIVE_GOODS else 0, cart_id, cart, last)
        if best is None or cand[:4] > best[:4]:
            best = cand
    if best is None:
        return None
    _direct, day, _ext, cart_id, cart, last = best
    name = str(cart.get("last_carter_name") or "").strip()
    if not name and conn is not None and cart.get("carter"):
        row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": str(cart["carter"])})
        name = str(row[0] or "") if row and row[0] else ""
    return {
        "cart_id": cart_id,
        "last_carter_day": day,
        "last_carter_name": name or "Carter",
        "good": str(last.get("good") or ""),
        "units": round(float(last.get("units") or 0.0), 2),
        "from": str(last.get("from") or ""),
        "to": str(last.get("to") or ""),
    }


def weekly(conn, fe_mod, fin_state: dict, d: datetime.date, d_ord: int,
           econ: dict = None) -> dict:
    """Weekly sweep step for the steward's carts.

    Mutates `econ` in memory when passed in (never calls `econ.save` inside the
    daily pass). Returns `{"lines": [...], "gold_delta": int, "tidings": [...]}`."""
    from db import econ as _econ_mod

    if fin_state is None:
        fin_state = fe_mod._load_state(conn)
    if d_ord is None:
        d_ord, d = _econ_mod.world_date(conn)
    elif d is None:
        d = datetime.date.fromordinal(int(d_ord))
    week = int(d_ord) // 7

    econ_st, own_econ = mt._active_econ(conn, econ)
    carts_map = econ_st.get("carts")
    if not isinstance(carts_map, dict) or not carts_map:
        return {"lines": [], "gold_delta": 0, "tidings": []}

    titles, _lieges, demesne = fe_mod._bulk_world(conn)
    journeys = mt._journeys(conn)
    existing_ids = {j.get("trip_id") for j in journeys if j.get("trip_id")}
    w = mt.hop_table(conn)
    eng = mt._engine_for(conn)

    # Batch-check all carter characters in ONE query.
    carter_status = _carter_status_map(
        conn,
        [c.get("carter") for c in carts_map.values() if isinstance(c, dict)],
        d_ord,
    )
    sync_bandit_memories(conn, econ_st, fin_state, d_ord)

    # Track already in-flight cart material deliveries and active (origin, dest, good) routes
    # so a second cart picks the next missing material or diversifies onto another arbitrage route.
    inflight_extra = {}
    taken_routes = set()
    for j in journeys:
        if j.get("kind") == mt.KIND and mt._is_cart_row(j) and not j.get("dissolved"):
            cg = j.get("cargo") or {}
            oc = cg.get("origin_county")
            dc = cg.get("dest_county")
            g = cg.get("good")
            u = float(cg.get("units") or 0.0)
            if dc and g and u > 0:
                inflight_extra[(dc, g)] = inflight_extra.get((dc, g), 0.0) + u
            if oc and dc and g:
                taken_routes.add((oc, dc, g))

    lines = []
    gold_delta = 0
    tidings = []
    journeys_dirty = False
    ctitles = mt.county_titles(conn)
    flying = mt.inflight_pay(journeys)

    for cart_id in sorted(carts_map.keys()):
        cart = carts_map.get(cart_id)
        if not isinstance(cart, dict):
            continue
        owner_title = str(cart.get("owner_title") or "")
        if owner_title in titles and titles[owner_title].get("holder"):
            cart["owner_cid"] = str(titles[owner_title]["holder"])
        owner_cid = str(cart.get("owner_cid") or "")

        # Weekly upkeep (10d a week from the owner title's purse, keyed per week).
        # (the oxherds, wrights and fodder-sellers of the cart's home county are paid it: was
        # burned. A cart whose county the economy does not keep owes nobody and is not charged.)
        up_to = _folk_dest(econ_st, _cart_county(conn, cart, titles, demesne)) if owner_title else None
        if owner_title and up_to is not None:
            paid_up = purse.transfer(
                conn, (purse.TITLE, owner_title), up_to, CART_UPKEEP_D,
                "Cart & oxen weekly upkeep", partial=True,
                key=f"cart_upkeep|{cart_id}|{week}", day_ord=d_ord, econ_st=econ_st,
            )
            if paid_up > 0:
                gold_delta -= paid_up
                lines.append({
                    "step": "works",
                    "label": "Cart & oxen weekly upkeep",
                    "amount": -paid_up,
                })

        # Stamp read-safe stopover fields on econ_st["carts"] whenever a run finishes.
        _ccid = str(cart.get("carter") or "")
        _stamp_stopover(cart, carter_status.get(_ccid, (False, "Carter"))[1])

        # Check if this cart is currently out on a live journey.
        trip_id = str(cart.get("trip") or "")
        live_j = next(
            (
                j for j in journeys
                if not j.get("dissolved")
                and (
                    (trip_id and j.get("trip_id") == trip_id)
                    or (j.get("cargo") or {}).get("cart_id") == cart_id
                )
            ),
            None,
        )
        if live_j is not None:
            cart["trip"] = str(live_j.get("trip_id") or "")
            continue
        if trip_id:
            cart["trip"] = ""

        # Check carter availability; if dead/gaoled/outlawed, idle 2 weeks then
        # mint a replacement carter.
        carter_cid = str(cart.get("carter") or "")
        ok_carter, carter_name = carter_status.get(carter_cid, (False, "Carter"))
        if not ok_carter:
            lost_day = int(cart.get("lost_day") or 0)
            if lost_day <= 0:
                cart["lost_day"] = int(d_ord)
                continue
            if int(d_ord) - lost_day < CARTER_REPLACE_DAYS:
                continue
            seat_loc = str(cart.get("home_fort") or cart.get("home_sid") or "")
            new_cid = _mint_carter(conn, seat_loc, cart_id, current_date=d,
                                   busy={str(c.get("carter") or "") for c in carts_map.values() if isinstance(c, dict)},
                                   home_sid=str(cart.get("home_sid") or ""),
                                   home_fort=str(cart.get("home_fort") or ""))
            cart["carter"] = new_cid
            cart["lost_day"] = 0
            carter_cid = new_cid
            row_nm = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": new_cid})
            carter_name = str(row_nm[0] if row_nm and row_nm[0] else "Carter")
            carter_status[new_cid] = (True, carter_name)
        else:
            cart["lost_day"] = 0

        top_tid = _top_title_of(conn, owner_cid, fallback_tid=owner_title)
        held_cids = _held_counties_of(conn, owner_cid, owner_title, demesne=demesne, titles=titles)
        if not held_cids:
            continue
        home_fort = str(cart.get("home_fort") or "")
        home_sid = str(cart.get("home_sid") or "")
        cap_cid = w["settlement_county"].get(home_sid) if home_sid else ""
        if not cap_cid or not home_fort:
            hf, hs, cc = _seat_and_settlement(conn, owner_title, top_tid, held_cids)
            if not home_fort:
                home_fort = hf
                cart["home_fort"] = home_fort
            if not home_sid:
                home_sid = hs
                cart["home_sid"] = home_sid
            if not cap_cid:
                cap_cid = cc
        if not cap_cid:
            cap_cid = held_cids[0]
        if _siege_cut(econ_st, cap_cid, home_fort):
            continue

        stw = _resolve_steward_stw(conn, fin_state, owner_title, holder_cid=owner_cid, top_tid=top_tid)
        picked = _pick_cart_run(
            conn, eng, w, econ_st, fin_state, cart_id, cart,
            held_cids, cap_cid, home_fort, stw, d_ord, week, inflight_extra,
            ctitles=ctitles, flying=flying, taken_routes=taken_routes,
        )
        if picked is None:
            continue

        o_cid, d_cid, good, units, from_barn, to_barn, itin = picked
        p_src = max(1, int(_econ_mod.price_d(econ_st, o_cid, good)))
        if from_barn:
            taken = _econ_mod.barn_take(econ_st, from_barn, good, units)
        else:
            taken = _econ_mod.take(econ_st, o_cid, good, units)
        if taken <= 0:
            continue

        dest_dict = {
            "settlement_id": w["market"][d_cid],
            "county_id": d_cid,
            "structure_id": mt.market_structure_of(conn, w["market"][d_cid]),
        }
        pay_title = _pay_title_for(conn, owner_title, top_tid)
        row = mt._build_row(
            conn, eng, o_cid, dest_dict, good, d_ord, existing_ids,
            sponsor_cid=owner_cid, econ_st=econ_st, itinerary=itin,
            cart_id=cart_id, owner_title=pay_title,
            leader_cid=carter_cid, leader_name=carter_name,
            units_override=taken, from_barn=from_barn, to_barn=to_barn,
            paid_d=0,
        )
        if row is None:
            # Refund store/barn if building the row failed
            if from_barn:
                _econ_mod.barn_give(econ_st, from_barn, good, taken)
            else:
                _econ_mod.give(econ_st, o_cid, good, taken)
            continue

        paid_d = 0
        if from_barn:
            try:
                conn.execute(
                    "MATCH (l:LocationNode {id: $f}) SET l.larder = $v",
                    {"f": from_barn, "v": int(_econ_mod.barn_food_pd(econ_st, from_barn))},
                )
            except Exception:
                pass
        else:
            cost_d = int(round(taken * p_src))
            if cost_d > 0:
                # Trade pays its way, and the store is its folk's (v2.19 B): the county sells him the
                # load - his chest pays its folk, its Count the market dues (his own county's dues
                # are his own and stay in his chest); nothing is burned or made
                o_title = ctitles.get(o_cid)
                if pay_title:
                    paid_d = mt.pay_origin(
                        conn, fin_state, (purse.TITLE, pay_title), o_title, taken, p_src,
                        key=f"cart_buy|{cart_id}|{d_ord}", day_ord=d_ord,
                        why=f"Goods bought at market: {ec.good_name(good)} for a cart",
                        o_cid=o_cid, econ_st=econ_st)
                if paid_d < cost_d:
                    _econ_mod.give(econ_st, o_cid, good, taken)
                    seat_back = str(home_fort or home_sid or "")
                    if seat_back and carter_cid:
                        mt._move_char_to(conn, carter_cid, mt._home_target(conn, carter_cid, seat_back, alt_sid=home_sid))
                    continue
                gold_delta -= paid_d
                row["cargo"]["paid_d"] = int(paid_d)

        row["cargo"]["origin_price_d"] = p_src
        row["cargo"]["units"] = taken
        if to_barn:
            row["cargo"]["dest_pay_d"] = 0       # his own barn: nobody owes him
        flying[d_cid] = flying.get(d_cid, 0) + int(row["cargo"].get("dest_pay_d") or 0)
        journeys.append(row)
        existing_ids.add(row["trip_id"])
        cart["trip"] = row["trip_id"]
        taken_routes.add((o_cid, d_cid, good))
        journeys_dirty = True

    if journeys_dirty:
        # Share each owner's escort-duty men across his live outbound carts,
        # then clamp via clamp_train_escorts.
        live_carts_by_top = {}
        used_on_trains_by_top = {}
        for j in journeys:
            if j.get("kind") != mt.KIND or j.get("dissolved"):
                continue
            cg = j.get("cargo") or {}
            if mt._is_cart_row(j):
                cid_ = str(cg.get("cart_id") or "")
                crec = carts_map.get(cid_) or {}
                ocid = str(cg.get("sponsor_cid") or crec.get("owner_cid") or "")
                otid = str(cg.get("owner_title") or crec.get("owner_title") or "")
                top_ = _top_title_of(conn, ocid, fallback_tid=otid)
                if top_:
                    live_carts_by_top.setdefault(top_, []).append(j)
            else:
                scid = str(cg.get("sponsor_cid") or "")
                if scid:
                    top_ = _top_title_of(conn, scid)
                    if top_:
                        used_on_trains_by_top[top_] = (
                            used_on_trains_by_top.get(top_, 0) + max(0, int(cg.get("escort") or 0))
                        )
        for top_, c_rows in sorted(live_carts_by_top.items()):
            avail = _avail_escort_for_title(conn, fin_state, top_)
            rem = max(0, avail - used_on_trains_by_top.get(top_, 0))
            n_carts = len(c_rows)
            for i, cj in enumerate(c_rows):
                share = (rem // n_carts) + (1 if i < (rem % n_carts) else 0)
                cj["cargo"]["escort"] = min(mt.ESCORT_MAX, share)
        mt.clamp_train_escorts(conn, state=fin_state, journeys=journeys)
        mt._save_journeys(conn, journeys)

    if own_econ:
        _econ_mod.save(conn, econ_st)

    return {"lines": lines, "gold_delta": gold_delta, "tidings": tidings}


def view(conn, econ_arg=None, title_id="", ctx=None) -> dict:
    """Trade tab view for `title_id`:
    `{cap, cost_d, upkeep_d, carts: [{id, carter, carter_name, state: home|out|returning|idle_no_carter, where, good, units, last, runs, earned_d}]}`."""
    # Support both `carts.view(conn, econ, title_id)` and generic
    # `m.view(conn, state, trow, ctx)` callers.
    if isinstance(title_id, dict):
        fin_state = econ_arg if isinstance(econ_arg, dict) else fe._load_state(conn)
        tid = str(title_id.get("id") or "")
        holder_cid = str(title_id.get("holder_cid") or title_id.get("holder") or _holder_of(conn, tid))
        econ_st = (ctx or {}).get("econ") if isinstance(ctx, dict) else None
    else:
        fin_state = fe._load_state(conn)
        tid = str(title_id or "")
        holder_cid = _holder_of(conn, tid)
        econ_st = econ_arg if isinstance(econ_arg, dict) else None

    if not isinstance(econ_st, dict):
        econ_st = econ.load(conn)

    top_tid = _top_title_of(conn, holder_cid, fallback_tid=tid)
    stw = _resolve_steward_stw(conn, fin_state, tid, holder_cid=holder_cid, top_tid=top_tid)
    cap = cap_for(stw)

    carts_map = econ_st.get("carts") or {}
    my_carts = [
        (cid, c) for cid, c in sorted(carts_map.items())
        if isinstance(c, dict)
        and (c.get("owner_title") == tid or (holder_cid and c.get("owner_cid") == holder_cid))
    ]

    today_ord = econ.world_date(conn)[0] if conn is not None else int(econ_st.get("last_day") or 0)
    carter_status = _carter_status_map(
        conn, [c.get("carter") for _, c in my_carts], today_ord
    )
    journeys = mt._journeys(conn) if conn is not None else []
    w = mt.hop_table(conn) if conn is not None else {"counties": {}, "settlement_county": {}}
    county_names = w.get("counties") or {}
    sett_county = w.get("settlement_county") or {}

    out_list = []
    for cart_id, cart in my_carts:
        carter_cid = str(cart.get("carter") or "")
        ok_carter, carter_name = carter_status.get(carter_cid, (False, ""))
        trip_id = str(cart.get("trip") or "")
        live_j = next(
            (
                j for j in journeys
                if not j.get("dissolved")
                and (
                    (trip_id and j.get("trip_id") == trip_id)
                    or (j.get("cargo") or {}).get("cart_id") == cart_id
                )
            ),
            None,
        )
        home_sid = str(cart.get("home_sid") or "")
        home_cid = sett_county.get(home_sid) or ""
        home_where = county_names.get(home_cid) or home_cid or str(cart.get("home_fort") or "")

        if live_j is not None and live_j.get("kind") == mt.KIND:
            c_state = "out"
            cg = live_j.get("cargo") or {}
            d_cid = str(cg.get("dest_county") or "")
            where = county_names.get(d_cid) or d_cid or home_where
            good = str(cg.get("good") or "")
            units = round(float(cg.get("units") or 0.0), 2)
        elif live_j is not None and live_j.get("kind") == mt.RETURN_KIND:
            c_state = "returning"
            where = home_where
            good = ""
            units = 0.0
        elif int(cart.get("lost_day") or 0) > 0 or not ok_carter:
            c_state = "idle_no_carter"
            where = home_where
            good = ""
            units = 0.0
        else:
            c_state = "home"
            where = home_where
            good = ""
            units = 0.0

        out_list.append({
            "id": cart_id,
            "carter": carter_cid,
            "carter_name": carter_name,
            "state": c_state,
            "where": where,
            "good": good,
            "units": units,
            # the book shows county NAMES; the record keeps ids
            "last": {k: (county_names.get(v) or v) if k in ("from", "to") else v
                     for k, v in (cart.get("last") or {}).items()},
            "runs": int(cart.get("runs") or 0),
            "earned_d": int(cart.get("earned_d") or 0),
        })

    return {
        "cap": cap,
        "cost_d": CART_COST_D,
        "upkeep_d": CART_UPKEEP_D,
        "carts": out_list,
    }
