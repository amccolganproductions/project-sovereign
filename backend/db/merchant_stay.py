"""merchant_stay.py - the merchant who stays a day or two (Living Towns WP-M3).

A merchant train that reaches a RAISED town (one with a Market or an Inn Structure standing) does not
turn for home in the same tick. He stays one or two days: he keeps a stall in the market from eight to
half past three (his cargo's kind, trade_catalog.stall_for_cargo), sleeps in the inn's loft, and rides
home on the depart day, on the same `merchant_return` row he would have ridden at once - cargo and
whatever the town could not pay for (`unsold`) unchanged.

THE ONE STORE is econ_state["merchant_stays"], keyed by the merchant's id:
    {trip_id, arrive_day, depart_day, dst_sid, home_sid, base_sid, inn_sid, market_sid, good,
     unsold, paid_to, booking_ids, paid_d, run}
`run` is the lean copy of the merchant_run row the return row is built from. NO GameState column, no
journey row: a stay is not a road, so the rider fog and the map are untouched, and merchant_travel
keeps a staying merchant out of every "who is free" question by unioning staying_cids() into `away`
(never into journey_runtime.travelling_cids, which stays road-only).

THE ROLE MARKER. While he stays, the merchant's roles carry "Visiting" (ROLE). It is not a second store
but the cheap handle on the first: the schedule, the street crowd and the news guard all read a
character's roles for free, whereas econ_state is a multi-megabyte blob nobody may load per soul per
poll. It is added in begin() and dropped in leave()/settle_gone(), the only two doors out.

WHERE HE IS. begin() moves him LOCATED_IN the inn (else the Market structure) of the town: a house
under the settlement, so the street sweep takes him home from the street like any townsman, and
schedule_model's staying-merchant branch answers 08:00-15:30 "At the market", the rest of the day
about the town or at table, and the night abed in the inn (his loft booking, else the taproom floor).

WHAT HE PAYS. A bed is paid on the daily pass (never inside on_arrival, whose caller may hold the
econ state mid-trade), for the night just gone: from his own purse to the inn's living keeper, else to
the county's folk purse - NEVER pay_till (a counter's till would be seeded out of a title's gold) and
never to nobody (coin is not burnt). A purse too short for the bed beds down on the taproom floor
unbooked. All of it idempotent: `paid_to` is the last night settled.

WHAT HE BRINGS. When the town is in the county the lord holds or the one he stands in, the news of the
county he came from (common_knowledge.grant_county_knowledge, at most MERCHANT_NEWS_MAX deeds) is told
to the town's written souls (word_spread.carry); everywhere else he brings nothing the lord could hear,
and the thin-soul DB law keeps the Word from running through placeholders.

WHEN HE LEAVES. release_stays/daily() on every day pass: the live game reaches it through
finance_sweep.daily -> merchant_travel.daily_step, and so do the Span's catch-up and every probe that
steps merchants by hand - one door, whichever clock runs. A merchant dead, taken or gaoled in town
leaves no return row: what the town could not pay for goes back to its origin store at once
(merchant_travel.return_unsold) and the stay is struck (on_death for the kill, settle_gone otherwise).
"""
import zlib

from db import merchant_travel as mt
from db import purse

ROLE = "Visiting"
STORE = "merchant_stays"
TRAVEL_STORE = "travel_stays"
MARKET_OPEN_MIN = 8 * 60
MARKET_CLOSE_MIN = 15 * 60 + 30          # = schedule_model.MARKET_CLOSE_MIN
NIGHT_FROM_MIN = 18 * 60                 # a night's lease runs from dusk ...
NIGHT_UNTIL_MIN = 12 * 60                # ... to noon the next day
NEWS_WHY = "a night's lodging"
SETTLEMENT_TYPES = ("Settlement", "Village")
TRAVEL_DEST_TYPES = ("Settlement", "Village", "Hamlet", "Fortification")
_CHURCH_SUBS = frozenset({"Cathedral", "Church", "Chapel", "Monastery", "Isolated Monastery", "Shrine", "Synagogue", "Mosque", "Temple"})
_MONASTERY_SUBS = frozenset({"Monastery", "Isolated Monastery"})
MONASTERY_LODGING_D = 4


# ---------------------------------------------------------------------------
# reads
# ---------------------------------------------------------------------------
def _stays(econ_st, make=False):
    if not isinstance(econ_st, dict):
        return {}
    cur = econ_st.get(STORE)
    if not isinstance(cur, dict):
        if not make:
            return {}
        cur = econ_st.setdefault(STORE, {})
    return cur


def _travel_stays(econ_st, make=False):
    if not isinstance(econ_st, dict):
        return {}
    cur = econ_st.get(TRAVEL_STORE)
    if not isinstance(cur, dict):
        if not make:
            return {}
        cur = econ_st.setdefault(TRAVEL_STORE, {})
    return cur


def staying_cids(econ_st):
    """Merchants, pilgrims, and commoner kin visitors now staying in a town (not on a road)."""
    return set(_stays(econ_st)) | set(_travel_stays(econ_st))


def stay_of(econ_st, cid):
    s = _stays(econ_st).get(str(cid or ""))
    return s if isinstance(s, dict) else None


def travel_stay_of(econ_st, cid):
    s = _travel_stays(econ_st).get(str(cid or ""))
    return s if isinstance(s, dict) else None


def stay_days(trip_id):
    """How long he stays, 1 or 2 days: a stable pick by the trip."""
    return 1 + zlib.crc32(f"stay|{trip_id}".encode()) % 2


def is_visiting(roles):
    return ROLE in (roles or ())


def stall_of(conn, cid, econ_st=None):
    """The Market keys a staying merchant keeps at his stall, else None. Loads the econ state only
    when asked about a soul who carries the role marker (callers check is_visiting first)."""
    from db import trade_catalog as tc
    st = econ_st
    if st is None:
        from db import econ
        st = econ.load(conn)
    stay = stay_of(st, cid)
    return tc.stall_for_cargo(stay.get("good")) if stay else None


def _node_type(conn, node_id):
    r = mt._one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.type", {"i": node_id}) if node_id else None
    return r[0] if r else None


def county_of(conn, node_id):
    """The County a node lies under (CONTAINS walked up), else ''."""
    cur = node_id
    for _hop in range(7):
        if not cur:
            return ""
        if _node_type(conn, cur) == "County":
            return cur
        up = mt._one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $i}) "
                           "RETURN p.id ORDER BY p.id", {"i": cur})
        cur = up[0] if up else ""
    return ""


def lord_counties(conn):
    """The counties the lord can hear news in: the one his seat stands in and the one he stands in."""
    out = set()
    try:
        from db import word
        pid = word._player(conn)
    except Exception:
        pid = None
    if not pid:
        return out
    try:
        from db import calendar_view
        seat = calendar_view._seat(conn, pid).get("county_id")
        if seat:
            out.add(seat)
    except Exception as exc:
        print(f"[merchant_stay] the lord's seat county unread: {exc}")
    here = None
    locs = mt._live_locations()
    if locs is not None:
        here = locs.get(pid)
    if not here:
        r = mt._one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                          "RETURN l.id ORDER BY l.id", {"c": pid})
        here = r[0] if r else None
    c = county_of(conn, here)
    if c:
        out.add(c)
    return out


def _inn_of(conn, dst_sid):
    """The best house of the town that keeps beds (lodging.venue_structures order), else ''."""
    from db import lodging
    for sid, _name in lodging.venue_structures(conn, dst_sid):
        if lodging.inn_facts(conn, sid):
            return sid
    return ""


def _free_to_travel(conn, cid):
    """(alive, free): a living merchant not gaoled, outlawed or held prisoner."""
    r = mt._one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false), "
                      "coalesce(c.gaoled_until_day, 0), coalesce(c.outlawed, false), c.roles",
                {"id": cid})
    if not r:
        return False, False, []
    alive = not bool(r[0])
    free = alive and int(r[1] or 0) <= mt._clock(conn)[0] and not bool(r[2]) and not mt._is_prisoner(conn, cid)
    return alive, free, list(r[3] or [])


def _set_roles(conn, cid, roles):
    conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r", {"id": cid, "r": list(roles)})


def _local_kin_in_place(conn, cid, place_id):
    """Return first living close kin dict {cid, name, rel, house_id} of `cid` in `place_id`, else None.
    Prefers db.kin_web.kin_in_place when available, with a Kuzu-safe direct fallback."""
    if not conn or not cid or not place_id:
        return None
    try:
        from db import kin_web as _kw
        rows = _kw.kin_in_place(conn, cid, place_id) or []
        for r in rows:
            if isinstance(r, dict) and r.get("cid") and r.get("house_id"):
                return r
        return rows[0] if rows and isinstance(rows[0], dict) else None
    except (ImportError, AttributeError):
        pass
    except Exception:
        return None
    try:
        cand = {}
        def _add(kcid, kname, rel, prio):
            if kcid and kcid != cid and (kcid not in cand or prio < cand[kcid][0]):
                cand[kcid] = (prio, str(kname or ""), rel)
        for kcid, kname in mt._rows(
                conn, "MATCH (:Character {id: $c})-[:MARRIED_TO]-(k:Character) "
                      "WHERE coalesce(k.is_dead, false) = false RETURN DISTINCT k.id, k.name ORDER BY k.id",
                {"c": cid}):
            _add(kcid, kname, "spouse", 0)
        for kcid, kname in mt._rows(
                conn, "MATCH (k:Character)-[:IS_PARENT_OF]->(:Character {id: $c}) "
                      "WHERE coalesce(k.is_dead, false) = false RETURN DISTINCT k.id, k.name ORDER BY k.id",
                {"c": cid}):
            _add(kcid, kname, "parent", 1)
        for kcid, kname in mt._rows(
                conn, "MATCH (:Character {id: $c})-[:IS_PARENT_OF]->(k:Character) "
                      "WHERE coalesce(k.is_dead, false) = false RETURN DISTINCT k.id, k.name ORDER BY k.id",
                {"c": cid}):
            _add(kcid, kname, "child", 2)
        pids = sorted({r[0] for r in mt._rows(
                conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(:Character {id: $c}) RETURN DISTINCT p.id ORDER BY p.id",
                {"c": cid}) if r and r[0]}
            | {r[0] for r in mt._rows(
                conn, "MATCH (:Character {id: $c})-[:IS_CHILD_OF]->(p:Character) RETURN DISTINCT p.id ORDER BY p.id",
                {"c": cid}) if r and r[0]})
        if pids:
            for kcid, kname in mt._rows(
                    conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(k:Character) "
                          "WHERE p.id IN $pids AND k.id <> $c AND coalesce(k.is_dead, false) = false "
                          "RETURN DISTINCT k.id, k.name ORDER BY k.id",
                    {"pids": pids, "c": cid}):
                _add(kcid, kname, "sibling", 3)
        if not cand:
            return None
        ids = sorted(cand)
        houses = {}
        for q in (
            "MATCH (:LocationNode {id: $p})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(k:Character) "
            "WHERE k.id IN $ids AND b.type = 'Structure' RETURN k.id, b.id ORDER BY k.id, b.id",
            "MATCH (:LocationNode {id: $p})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode)"
            "<-[:LOCATED_IN]-(k:Character) WHERE k.id IN $ids AND b.type = 'Structure' AND r.type = 'Room' "
            "RETURN k.id, b.id ORDER BY k.id, b.id",
        ):
            for kcid, bid in mt._rows(conn, q, {"p": place_id, "ids": ids}):
                if kcid and bid:
                    houses.setdefault(kcid, str(bid))
        hits = [(cand[k][0], k, cand[k][1], cand[k][2], houses[k]) for k in ids if k in houses]
        if not hits:
            return None
        hits.sort()
        _, kcid, kname, rel, bid = hits[0]
        return {"cid": kcid, "name": kname, "rel": rel, "house_id": bid}
    except Exception:
        return None


def evening_kin_house(conn, cid, hour_f, econ_st=None):
    """Return a staying merchant's local kin house `loc_id` during 18:00..21:30, else None."""
    if not conn or not cid or hour_f is None:
        return None
    try:
        h = float(hour_f) % 24.0
        if not (18.0 <= h < 21.5):
            return None
        st = econ_st if isinstance(econ_st, dict) else mt._active_econ(conn)[0]
        stay = stay_of(st, cid)
        kh = str(stay.get("kin_house") or "") if stay else ""
        return kh or None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# the stay begins (merchant_travel.on_arrival, merchant_run branch)
# ---------------------------------------------------------------------------
def begin(conn, j, econ_st, day_ord, unsold, minute=0):
    """Open a stay for the merchant of the arrived row `j`, or return False (he turns for home at
    once, as before). True also when he is ALREADY staying on this very trip (a replayed arrival).
    Never a steward's cart, a legacy 'train_' row, a merchant who is not free, or a town with no
    Market or Inn Structure standing (an unraised town has no stall and no bed to give)."""
    cargo = j.get("cargo") or {}
    cid = str(j.get("char_id") or "")
    if not cid or cid.startswith("train_") or cargo.get("cart_id") or j.get("cart_id"):
        return False
    old = stay_of(econ_st, cid)
    if old is not None:
        return str(old.get("trip_id") or "") == str(j.get("trip_id") or "")
    dst = str(j.get("to") or cargo.get("dest_settlement") or "")
    home = str(j.get("from") or "")
    if not dst or not home or dst == home or _node_type(conn, dst) not in SETTLEMENT_TYPES:
        return False
    alive, free, roles = _free_to_travel(conn, cid)
    if not (alive and free):
        return False
    inn = _inn_of(conn, dst)
    market = mt.market_structure_of(conn, dst) or ""
    if not inn and not market:
        return False
    base = inn or market
    trip_id = str(j.get("trip_id") or "")
    # arriving after the market has closed gives him no market that day: he stays the day after too
    depart = int(day_ord) + stay_days(trip_id) + (1 if int(minute) >= MARKET_CLOSE_MIN else 0)
    o_cid = str(cargo.get("origin_county") or "")
    d_cid = str(cargo.get("dest_county") or "")
    from db import workplace
    home_house = workplace.home_loc_of(conn, cid, fallback_sid=home)
    if home_house == home:
        picked, _ = workplace.pick_residential_house(conn, home, prefer_empty=False, seed_key=f"merch|{cid}")
        if picked:
            home_house = picked
    # Preserve c.home_id as the merchant's own home house/town — NEVER overwrite with foreign Inn/Market.
    conn.execute("MATCH (c:Character {id: $cid}) SET c.home_id = $hid", {"cid": cid, "hid": home_house})
    rec = {
        "trip_id": trip_id, "arrive_day": int(day_ord), "depart_day": int(depart),
        "dst_sid": dst, "home_sid": home, "home_house_id": home_house,
        "base_sid": base, "inn_sid": inn, "market_sid": market,
        "good": str(cargo.get("good") or ""), "unsold": unsold or None,
        "paid_to": int(day_ord) - 1, "booking_ids": [], "paid_d": 0,
        "run": {"char_id": cid, "char_name": str(j.get("char_name") or ""), "from": home, "to": dst,
                "trip_id": trip_id,
                "cargo": {"origin_county": o_cid, "dest_county": d_cid, "dest_settlement": dst}},
    }
    local_kin = _local_kin_in_place(conn, cid, dst)
    if local_kin and local_kin.get("house_id"):
        rec["kin_cid"] = str(local_kin["cid"])
        rec["kin_name"] = str(local_kin.get("name") or "")
        rec["kin_rel"] = str(local_kin.get("rel") or "kin")
        rec["kin_house"] = str(local_kin["house_id"])
    _stays(econ_st, make=True)[cid] = rec
    if ROLE not in roles:
        _set_roles(conn, cid, roles + [ROLE])
    mt._move_char_to(conn, cid, base)
    news(conn, cid, dst, o_cid)
    return True


def _valid_struct_in(conn, dst_sid, struct_id):
    if not dst_sid or not struct_id:
        return ""
    r = mt._one(conn, "MATCH (:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode {id: $s}) "
                      "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1",
                {"p": dst_sid, "s": struct_id})
    return str(r[0] or "") if r else ""


def _is_monastery_row(name, raw):
    b = mt._loads(raw)
    return (str(name or "") == "Isolated Monastery" or "monastery" in str(name or "").lower()
            or str(b.get("charter_subcategory") or b.get("kind") or "") in _MONASTERY_SUBS)

def _is_monastery(conn, sid):
    r = mt._one(conn, "MATCH (s:LocationNode {id: $s}) WHERE s.type = 'Structure' RETURN s.name, coalesce(s.blob, '')", {"s": str(sid)}) if sid else None
    return bool(r and _is_monastery_row(r[0], r[1]))

def _wild_monastery(conn, co_id, site_loc):
    if not co_id or not site_loc: return ""
    r = mt._one(conn, "MATCH (:LocationNode {id: $c})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $s}) "
                      "WHERE s.type = 'Structure' RETURN s.id, s.name, coalesce(s.blob, '') ORDER BY s.id LIMIT 1",
                {"c": str(co_id), "s": str(site_loc)})
    return str(r[0]) if (r and _is_monastery_row(r[1], r[2])) else ""

def _church_of(conn, dst_sid, site_loc=""):
    hit = _valid_struct_in(conn, dst_sid, site_loc) or _wild_monastery(conn, county_of(conn, dst_sid), site_loc)
    if hit or _is_monastery(conn, dst_sid): return hit or str(dst_sid)
    for sid, name, blob in mt._rows(
            conn, "MATCH (:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode) "
                  "WHERE s.type = 'Structure' RETURN s.id, s.name, coalesce(s.blob, '') ORDER BY s.id",
            {"p": dst_sid}):
        sub = str(mt._loads(blob).get("charter_subcategory") or "")
        nm = str(name or "").lower()
        if sub in _CHURCH_SUBS or any(k in nm for k in ("church", "chapel", "cathedral", "shrine", "monastery")):
            return str(sid)
    return ""


def begin_travel_stay(conn, j, econ_st, day_ord):
    """Open a 1-2 day stay in `econ_st['travel_stays']` for an arrived pilgrim or commoner kin visitor."""
    kind = str(j.get("kind") or "")
    cid = str(j.get("char_id") or "")
    if kind not in (mt.PILGRIM_KIND, mt.KIN_VISIT_KIND) or not cid:
        return False
    old = travel_stay_of(econ_st, cid)
    if old is not None:
        return str(old.get("trip_id") or "") == str(j.get("trip_id") or "")
    if stay_of(econ_st, cid) is not None:
        return False
    dst = str(j.get("to") or "")
    home = str(j.get("from") or "")
    dst_type = _node_type(conn, dst)
    if not dst or not home or dst == home or (
            dst_type not in TRAVEL_DEST_TYPES and not (kind == mt.PILGRIM_KIND and _is_monastery(conn, dst))):
        return False
    alive, free, roles = _free_to_travel(conn, cid)
    if not (alive and free):
        return False
    meta = dict(j.get("trip_meta") or {})
    trip_id = str(j.get("trip_id") or "")
    church = _church_of(conn, dst, meta.get("site_loc") or "") if kind == mt.PILGRIM_KIND else ""
    monastery = church if (kind == mt.PILGRIM_KIND and church and _is_monastery(conn, church)) else ""
    inn = "" if monastery else (_inn_of(conn, dst) if dst_type in SETTLEMENT_TYPES else "")
    if kind == mt.PILGRIM_KIND:
        stay_len = 1
        base = monastery or church or inn or dst
    else:
        stay_len = 1 + (zlib.crc32(f"kvstay|{trip_id}".encode()) % 2)
        host_h = _valid_struct_in(conn, dst, meta.get("host_house") or "")
        base = host_h or inn or dst
    home_loc = str(j.get("home_loc") or "")
    if home_loc:
        hrow = mt._one(conn, "MATCH (c:Character {id: $cid}) RETURN coalesce(c.home_id, '')", {"cid": cid})
        if hrow is not None and not str(hrow[0] or ""):
            conn.execute("MATCH (c:Character {id: $cid}) SET c.home_id = $hid", {"cid": cid, "hid": home_loc})
    _travel_stays(econ_st, make=True)[cid] = {
        "kind": kind, "trip_id": trip_id,
        "arrive_day": int(day_ord), "depart_day": int(day_ord) + stay_len,
        "dst_sid": dst, "home_sid": home, "home_loc": home_loc,
        "base_sid": base, "inn_sid": inn, "church_sid": church, "monastery_sid": monastery,
        "paid_to": int(day_ord) - 1, "paid_d": 0, "shrine_done": False, "meta": meta,
        "run": {"char_id": cid, "char_name": str(j.get("char_name") or ""), "kind": kind,
                "from": home, "to": dst, "trip_id": trip_id,
                "home_loc": home_loc, "trip_meta": meta},
    }
    if ROLE not in roles:
        _set_roles(conn, cid, roles + [ROLE])
    mt._move_char_to(conn, cid, base)
    news(conn, cid, dst, str(meta.get("origin_county") or ""))
    return True


def pay_travel_nights(conn, cid, stay, day_ord, econ_st):
    """Settle pilgrim lodging nights strictly from `(purse.CHAR, cid)` via `purse.transfer`."""
    if stay.get("kind") != mt.PILGRIM_KIND: return 0
    last = min(int(day_ord) - 1, int(stay.get("depart_day") or day_ord) - 1)
    budget, mon, inn, paid = (stay.get("meta") or {}).get("budget"), stay.get("monastery_sid") or "", stay.get("inn_sid") or "", 0
    for night in range(int(stay.get("paid_to", int(stay.get("arrive_day", day_ord)) - 1)) + 1, last + 1):
        stay["paid_to"] = night
        cap = int(budget.get("lodging_d") or 0) if isinstance(budget, dict) else None
        if cap is not None and cap <= 0: continue
        moved = 0
        if mon:
            co = str((stay.get("meta") or {}).get("site_county") or county_of(conn, mon) or county_of(conn, stay.get("dst_sid")))
            want = min(MONASTERY_LODGING_D, cap) if cap is not None else MONASTERY_LODGING_D
            if co and want > 0:
                moved = purse.transfer(conn, (purse.CHAR, cid), (purse.CHURCH, co), want, "Monastery hospitality", partial=True, econ_st=econ_st)
        elif inn:
            from db import lodging
            fmin, umin = int(night) * 1440 + NIGHT_FROM_MIN, (int(night) + 1) * 1440 + NIGHT_UNTIL_MIN
            price = int((lodging.price_quote(conn, inn, lodging.LOFT, 1, at_min=fmin) or {}).get("total") or 0)
            if cap is not None: price = min(price, cap) if price > 0 else cap
            if price > 0 and purse.balance(conn, (purse.CHAR, cid)) >= price:
                rec = lodging.book(inn, lodging.LOFT_NAME, cid, [cid], fmin, umin, price, lodging=lodging.LOFT, conn=conn)
                if rec is None: continue
                keeper = lodging.keeper_of(conn, inn)
                payee = (purse.CHAR, keeper) if (keeper and keeper != cid) else (purse.FOLK, county_of(conn, stay.get("dst_sid")))
                moved = purse.transfer(conn, (purse.CHAR, cid), payee, price, NEWS_WHY, econ_st=econ_st)
                if moved < price and rec is not None: lodging.cancel([rec["id"]], conn=conn); moved = 0
        if moved > 0:
            paid += int(moved)
            stay["paid_d"] = int(stay.get("paid_d") or 0) + int(moved)
            if isinstance(budget, dict): budget["lodging_d"] = max(0, int(budget.get("lodging_d") or 0) - int(moved))
    return paid

def complete_pilgrim_shrine(conn, cid, meta, econ_st, day_ord):
    budget = meta.get("budget") if isinstance(meta, dict) else None
    offer, co = (int(budget.get("shrine_offering_d") or 0) if isinstance(budget, dict) else 0), str((meta or {}).get("site_county") or "")
    moved = purse.transfer(conn, (purse.CHAR, cid), (purse.CHURCH, co), offer, "Pilgrimage shrine offering", partial=True, econ_st=econ_st) if (offer > 0 and co) else 0
    if moved > 0 and isinstance(budget, dict): budget["shrine_offering_d"] = max(0, offer - int(moved))
    try: from db import pilgrimage_vows as pv; pv.equip_pilgrim_badge(conn, cid, site_loc_id=str((meta or {}).get("site_loc") or ""))
    except Exception: pass
    return int(moved)


def leave_travel_stay(conn, econ_st, cid, stay, day_ord):
    """End a pilgrim / commoner kin-visit stay on depart_day and send them home."""
    if stay.get("kind") == mt.PILGRIM_KIND:
        pay_travel_nights(conn, cid, stay, day_ord, econ_st)
        if not stay.get("shrine_done"):
            complete_pilgrim_shrine(conn, cid, stay.get("meta") or {}, econ_st, day_ord)
            stay["shrine_done"] = True
        if isinstance(stay.get("run"), dict): stay["run"]["trip_meta"] = dict(stay.get("meta") or {})
    mt._move_char_to(conn, cid, stay["dst_sid"])
    _drop_role(conn, cid)
    ret = mt.build_trip_return_row(conn, stay["run"], day_ord, from_sid=stay["dst_sid"])
    if ret is None:
        mt._restore_trip_home(conn, cid, stay.get("home_loc") or "", fallback_sid=stay.get("home_sid") or "")
    else:
        js = mt._journeys(conn)
        js.append(ret)
        mt._save_journeys(conn, js)
    _travel_stays(econ_st).pop(cid, None)
    return ret


def news(conn, cid, dst, origin_county):
    """What he brings from where he came, told to the town's written souls - only where the lord can
    hear of it (the county he holds or stands in), at most MERCHANT_NEWS_MAX deeds. -> deeds told."""
    try:
        if not origin_county or county_of(conn, dst) not in lord_counties(conn):
            return 0
        from db import common_knowledge as ck, word_spread as ws
        ck.grant_county_knowledge(conn, cid, origin_county, max_deeds=ck.MERCHANT_NEWS_MAX)
        return ws.carry(conn, cid, dst)
    except Exception as exc:
        print(f"[merchant_stay] news of {cid} skipped: {exc}")
        return 0


# ---------------------------------------------------------------------------
# the nights
# ---------------------------------------------------------------------------
def _pay_night(conn, cid, stay, night, econ_st):
    """One night in the inn's loft, for the night of day `night`: booked, and paid from his purse to
    the living keeper else the county's folk. Nothing moves, nothing is booked, if the house or the
    purse cannot meet it (he beds down on the taproom floor). Returns the pence paid."""
    from db import lodging
    inn = stay.get("inn_sid")
    if not inn:
        return 0
    from_min = int(night) * 1440 + NIGHT_FROM_MIN
    until_min = (int(night) + 1) * 1440 + NIGHT_UNTIL_MIN
    quote = lodging.price_quote(conn, inn, lodging.LOFT, 1, at_min=from_min)
    price = int((quote or {}).get("total") or 0)
    if price <= 0 or purse.balance(conn, (purse.CHAR, cid)) < price:
        return 0
    rec = lodging.book(inn, lodging.LOFT_NAME, cid, [cid], from_min, until_min, price,
                       lodging=lodging.LOFT, conn=conn)
    if rec is None:
        return 0
    keeper = lodging.keeper_of(conn, inn)
    if keeper and keeper != cid:
        payee = (purse.CHAR, keeper)
    else:
        payee = (purse.FOLK, county_of(conn, stay.get("dst_sid")))
    moved = purse.transfer(conn, (purse.CHAR, cid), payee, price, NEWS_WHY, econ_st=econ_st)
    if moved < price:
        lodging.cancel([rec["id"]], conn=conn)
        return 0
    stay.setdefault("booking_ids", []).append(rec["id"])
    stay["booking_ids"] = stay["booking_ids"][-4:]
    stay["paid_d"] = int(stay.get("paid_d") or 0) + int(moved)
    return int(moved)


def pay_nights(conn, cid, stay, day_ord, econ_st):
    """Settle every night of the stay that is over (up to the night before `day_ord`). Idempotent."""
    last = min(int(day_ord) - 1, int(stay["depart_day"]) - 1)
    paid = 0
    for night in range(int(stay.get("paid_to", int(stay["arrive_day"]) - 1)) + 1, last + 1):
        paid += _pay_night(conn, cid, stay, night, econ_st)
        stay["paid_to"] = night
    return paid


# ---------------------------------------------------------------------------
# the stay ends
# ---------------------------------------------------------------------------
def _drop_role(conn, cid):
    r = mt._one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
    if r and ROLE in (r[0] or []):
        _set_roles(conn, cid, [x for x in (r[0] or []) if x != ROLE])


def leave(conn, state, econ_st, cid, stay, day_ord):
    """He rides home on the depart day: the return row he would have had at once, carrying whatever
    the town could not pay for. Returns the row (already saved into the journeys), or None."""
    unsold = stay.get("unsold")
    run = stay["run"]
    mt._move_char_to(conn, cid, stay["dst_sid"])      # out of the inn, back to the town's own node
    _drop_role(conn, cid)
    ret = mt._build_return_row(conn, run, day_ord, from_sid=stay["dst_sid"], unsold=unsold)
    if ret is None:
        if unsold:
            mt.return_unsold(conn, state, econ_st, unsold, day_ord, stay.get("trip_id"))
        from db import workplace
        home_dest = workplace.home_loc_of(conn, cid, fallback_sid=stay.get("home_sid") or "")
        mt._move_char_to(conn, cid, home_dest or stay["home_sid"])   # no road home to ride: back to real home house
    else:
        js = mt._journeys(conn)
        js.append(ret)
        mt._save_journeys(conn, js)
    _stays(econ_st).pop(cid, None)
    return ret


def settle_gone(conn, state, econ_st, cid, stay, day_ord):
    """He is dead, taken or gaoled in the town: what it could not pay for goes back to the origin
    store at once and the stay is struck. No return row."""
    unsold = stay.get("unsold")
    if unsold:
        mt.return_unsold(conn, state, econ_st, unsold, day_ord, stay.get("trip_id"))
    alive, _free, _roles = _free_to_travel(conn, cid)
    if alive:
        _drop_role(conn, cid)
    _stays(econ_st).pop(cid, None)


def daily(conn, state, day_ord, econ_st):
    """The day pass of the stays: settle the nights just gone, strike the dead and the taken, and
    send off whoever's depart day has come. Idempotent per day. -> (rows built, changed)."""
    stays = _stays(econ_st)
    rows, changed = [], False
    for cid in sorted(stays):
        stay = stays.get(cid)
        if not isinstance(stay, dict) or not isinstance(stay.get("run"), dict):
            stays.pop(cid, None)
            changed = True
            continue
        alive, free, _roles = _free_to_travel(conn, cid)
        if not (alive and free):
            settle_gone(conn, state, econ_st, cid, stay, day_ord)
            changed = True
            continue
        before = (stay.get("paid_to"), stay.get("paid_d"))
        pay_nights(conn, cid, stay, day_ord, econ_st)
        if (stay.get("paid_to"), stay.get("paid_d")) != before:
            changed = True
        if int(day_ord) >= int(stay["depart_day"]):
            row = leave(conn, state, econ_st, cid, stay, day_ord)
            if row is not None:
                rows.append(row)
            changed = True
    t_stays = _travel_stays(econ_st)
    for cid in sorted(t_stays):
        tstay = t_stays.get(cid)
        if not isinstance(tstay, dict) or not isinstance(tstay.get("run"), dict):
            t_stays.pop(cid, None)
            changed = True
            continue
        alive, free, _roles = _free_to_travel(conn, cid)
        if not alive:
            t_stays.pop(cid, None)
            changed = True
            continue
        if not free:
            outl = mt._one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.outlawed, false)", {"id": cid})
            if outl and bool(outl[0]):
                _drop_role(conn, cid)
                t_stays.pop(cid, None)
                changed = True
            continue
        if tstay.get("kind") == mt.PILGRIM_KIND:
            prev_p = (tstay.get("paid_to"), tstay.get("paid_d"))
            pay_travel_nights(conn, cid, tstay, day_ord, econ_st)
            if (tstay.get("paid_to"), tstay.get("paid_d")) != prev_p: changed = True
        if int(day_ord) >= int(tstay.get("depart_day") or 0):
            row = leave_travel_stay(conn, econ_st, cid, tstay, day_ord)
            if row is not None:
                rows.append(row)
            changed = True
    # An orphaned marker (a crash between the econ save and the roles write, OPEN_ITEMS L1454): a
    # "Visiting" soul with no stay in the one store loses the marker, or the schedule keeps him at
    # the market by day for ever. Roles only; the econ state is untouched.
    marked = []
    try:
        if isinstance(econ_st, dict):    # no store in hand: never read "no stays" as "all orphans"
            marked = mt._rows(conn, "MATCH (c:Character) WHERE list_contains(c.roles, $r) "
                                "RETURN c.id", {"r": ROLE})
    except Exception as exc:
        print(f"[merchant_stay] orphan sweep skipped: {exc}")
        marked = []
    for (cid,) in marked:
        if cid not in stays and cid not in t_stays:
            _drop_role(conn, cid)
    return rows, changed


def banner_for_county(conn, county_id, title_id=None):
    """Heraldic {field, charge} RGB3 (0..1) for a county, matching castle_style / heraldry."""
    from db import castle_style as cs, heraldry as H, heraldry_store as hs
    spec = hs.title_arms(conn, [title_id]).get(title_id) if title_id else None
    if isinstance(spec, dict):
        ft = (spec.get("field") or {}).get("t") or []
        f_rgb = H.TINCTURE_RGB.get(ft[0]) if ft else None
        ct = (spec.get("charge") or {}).get("t") or (spec.get("ordinary") or {}).get("t") or (ft[1] if len(ft) > 1 else None)
        c_rgb = H.TINCTURE_RGB.get(ct) if ct else None
        if f_rgb:
            if not c_rgb or cs._near(f_rgb, c_rgb, 0.25):
                c_rgb = cs.METALS["or" if cs.realm_hash(str(county_id or title_id)) & 1 else "argent"]
            return {"field": list(f_rgb), "charge": list(c_rgb)}
    if not county_id:
        return None
    field = cs.realm_colour(county_id)
    k_row = mt._one(conn, "MATCH (k:LocationNode {type: 'Kingdom'})-[:CONTAINS]->(:LocationNode)"
                          "-[:CONTAINS]->(c:LocationNode {id: $c}) RETURN k.id ORDER BY k.id LIMIT 1", {"c": county_id})
    charge = cs.realm_colour(k_row[0]) if k_row and k_row[0] != county_id else None
    if charge is None or cs._near(field, charge, 0.25):
        charge = list(cs.METALS["or" if cs.realm_hash(county_id) & 1 else "argent"])
    return {"field": field, "charge": charge}


def staying_merchants_detail(conn, settlement_id, g_date=None, econ_st=None):
    """Living visiting merchants staying at `settlement_id`, with origin county, title, cargo & banner."""
    if not conn or not settlement_id:
        return []
    st = econ_st if isinstance(econ_st, dict) else mt._active_econ(conn)[0]
    matches = [(cid, s) for cid, s in sorted(_stays(st).items())
               if isinstance(s, dict) and s.get("dst_sid") == settlement_id]
    if not matches:
        return []
    chars = {r[0]: (str(r[1] or ""), str(r[2] or "")) for r in mt._rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
              "RETURN c.id, c.name, coalesce(c.gender, '') ORDER BY c.id", {"ids": [c for c, _ in matches]})}
    if not chars:
        return []
    cty_titles = mt.county_titles(conn)
    parsed = [(cid, s, str(((s.get("run") or {}).get("cargo") or {}).get("origin_county") or "")
               or (county_of(conn, s.get("home_sid")) if s.get("home_sid") else ""))
              for cid, s in matches if cid in chars]
    oids = sorted({o for _, _, o in parsed if o})
    names = {r[0]: str(r[1] or "") for r in mt._rows(
        conn, "MATCH (l:LocationNode) WHERE l.id IN $ids RETURN l.id, l.name", {"ids": oids})} if oids else {}
    return [{"cid": cid, "name": chars[cid][0], "gender": chars[cid][1],
             "origin_county_id": o or None, "origin_county_name": names.get(o) or None,
             "origin_title_id": cty_titles.get(o) if o else None,
             "cargo_good": str(s.get("good") or ""), "banner": banner_for_county(conn, o, cty_titles.get(o) if o else None)}
            for cid, s, o in parsed]


def on_death(conn, cid):
    """death_engine.kill, POST-COMMIT, for a soul who carried the marker: strike his stay now."""
    econ_st, own_econ = mt._active_econ(conn)
    stay = stay_of(econ_st, cid)
    if stay is not None:
        state = mt._ensure(mt._load_state(conn))
        settle_gone(conn, state, econ_st, cid, stay, mt._clock(conn)[0])
        mt._save_state(conn, state)
        if own_econ:
            from db import econ
            econ.save(conn, econ_st)
        return True
    tstay = travel_stay_of(econ_st, cid)
    if tstay is not None:
        _travel_stays(econ_st).pop(str(cid or ""), None)
        if own_econ:
            from db import econ
            econ.save(conn, econ_st)
        return True
    return False
