"""
errand_journey.py - send a servant to collect an order (towns services batch, plan Q1).

TODAY every delayed shop order (clothes, arms, jewellery, copied books, key copies) is ONE store: an
EventNode of type 'commission' (db/commissions.py). The lord collects it at the counter. This module
lets him send a household servant instead, on the ONE journey spine (noble_travel's v2 rows,
tick_engine.register_journey / _advance_journeys, persisted in GameState.journeys), as a journey of
kind 'servant_errand' - never a second store, never errand_engine (process memory, fort-local).

THE ROW carries `errand` = {order_id, shop_sid, owner, origin_fort, town, leg: out | wait | back,
coin, item_id, waits}:
  coin     pence the servant carries FOR THE LORD (the owed balance, plus any refund he brings back);
           the servant's own savings are never counted in it.
  item_id  the collected piece, while he carries it home.
The destination of a row is the shop's parent SETTLEMENT (the shop id rides in `shop_sid`).

THE STEPS (tick_engine._advance_journeys -> on_arrival, which RETURNS the next row):
  dispatch   order_errand_accepted: the owed coin goes lord -> servant (purse.transfer), the servant
             leaves the live scene, the 'out' row is registered. A road the travel code calls too
             short to plan (none, or an hour or under) is a timed 60-minute hop, never instant.
  out        arrives in the town (he never steps into the live town scene). The shop gone, the
             order collected by the lord meanwhile or lapsed: home with the coin. The shop SHUT (a
             holy day, an office hour, a siege) or the piece not ready: he WAITS (leg 'wait', a
             standing row, no road events) until the hour, then looks again. Ready: commissions.collect
             with by=servant - the lord's order and rate, the servant pays and holds the item.
  back       arrives at the origin castle (his home placed as ride_home does). The lord there: the
             item and the unspent coin pass to him. The lord elsewhere: the servant HOLDS them at the
             castle (the order's detail: errand.held_at) and on_tick hands them over when the lord is
             next at that castle - nothing chases him across the map, nothing teleports.
  the road   a robbed or killed servant LOSES the errand coin and the item TO THE ROAD (coin leaves
             the world, the item is deleted - there is no stolen-goods store to put it in); they never
             pass to his kin as an inheritance. Robbed going out he turns home empty-handed and the
             order stands; robbed coming back the order was collected and the piece is lost (the
             order's detail says so); dead, the row is dissolved and the order stands unless it was
             already collected.

NEWS: no toast. The lord sees the servant at the castle with his own eyes, and the item is in his
keeping; the order's detail (errand.*) is the steward's account.

Kuzu law: no correlated EXISTS, no variable-length paths, every LIMIT 1 has an ORDER BY, no node CREATE
with a NULL string (this module creates no node).
"""
import json
import zlib

from db import commissions as cm
from db import purse as coin
from db import trade_engine as te

KIND = "servant_errand"
SERVANT_ROLE_KEYS = frozenset({"page", "squire", "groom", "courier", "hall_servant",
                               "steward", "butler"})
# never a servant of the errand, whatever his catalogue role says: the lord's blood and bed, his
# knights and his council
_BARRED_ROLES = frozenset({"player", "ruler", "consort", "heir", "king", "duke", "count", "emperor",
                           "household knight", "knight", "chancellor", "spymaster", "seneschal",
                           "marshal", "castellan", "advisor", "adviser"})
MIN_ROAD_MIN = 60          # a road the travel code cannot plan is a timed hour, never instant
OPEN_MIN = 540             # a shop opens at nine
MAX_SHUT_WAITS = 14        # a shop that stays shut this many waits: he gives up and comes home
ROBBED_P = 70              # percent, when a bandit event meets a servant who carries something


def _crc(s):
    return zlib.crc32(s.encode("utf-8")) & 0xFFFFFFFF


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _now(conn):
    from db import drama_engine as de
    return int(de.now_abs(conn))


def _bal(conn, cid):
    return int(coin.balance(conn, (coin.CHAR, cid)))


def _alive(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": cid})
    return bool(r) and not bool(r[0])


def _name_of(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    return (r[0] if r and r[0] else None) or "A servant"


def _player_id(conn):
    r = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")
    return r[0] if r else None


def _journeys(conn):
    """The raw journey rows (GameState.journeys)."""
    r = _one(conn, "MATCH (g:GameState) RETURN g.journeys")
    try:
        rows = json.loads(r[0]) if r and r[0] else []
    except (TypeError, ValueError):
        return []
    return rows if isinstance(rows, list) else []


def _load_journeys_conn(conn):
    """Hydrated journey rows from `conn` (matching tick_engine._load_journeys)."""
    rows = _journeys(conn)
    try:
        from db import merchant_travel
        return merchant_travel.hydrate_rows(conn, rows)
    except Exception:
        return rows


def _save_journeys_conn(conn, journeys):
    """Persist `journeys` to `conn` (matching tick_engine._save_journeys's lean train format)."""
    out = list(journeys or [])
    try:
        from db import merchant_travel
        out = merchant_travel.lean_rows(out)
    except Exception:
        pass
    conn.execute("MATCH (g:GameState) SET g.journeys = $j", {"j": json.dumps(out)})


def is_waiting_leg(j):
    """True while a `servant_errand` stands waiting in the shop's town (`leg == 'wait'`)."""
    return bool(isinstance(j, dict) and j.get("kind") == KIND
                and (j.get("errand") or {}).get("leg") == "wait")


def _errand_rows(conn):
    return [j for j in _journeys(conn) if isinstance(j, dict) and j.get("kind") == KIND]


def _anchor_of(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                   "RETURN l.id ORDER BY l.id LIMIT 1", {"c": cid})
    return r[0] if r else None


def _fort_of_char(conn, cid):
    from db.journey_runtime import _fort_above
    a = _anchor_of(conn, cid)
    return _fort_above(conn, a) if a else None


def _settlement_of_shop(conn, sid, det=None):
    """The shop's parent settlement id (the structure blob's parent_settlement_id, as trade_engine
    reads it), else the id the order recorded."""
    r = _one(conn, "MATCH (n:LocationNode {id: $i}) RETURN n.blob", {"i": sid})
    try:
        blob = json.loads(r[0]) if r and r[0] else {}
    except (TypeError, ValueError):
        blob = {}
    return str((blob or {}).get("parent_settlement_id") or (det or {}).get("settlement") or "")


def _place_name(conn, nid):
    r = _one(conn, "MATCH (n:LocationNode {id: $i}) RETURN n.name", {"i": nid})
    return (r[0] if r and r[0] else "") or ""


def _order_row(conn, order_id):
    """(state, subject_id, det) of a commission, or None."""
    r = _one(conn, "MATCH (e:EventNode {id: $i}) WHERE e.type = 'commission' "
                   "RETURN e.state, e.subject_id, e.detail", {"i": str(order_id or "")})
    if not r:
        return None
    return r[0], r[1], cm._load(r[2])


# ---------------------------------------------------------------------------
# What the lord may ask for
# ---------------------------------------------------------------------------

def _ready_now(conn, state, det, day):
    if state == "ready":
        return True
    if det.get("kind") == cm.KEY_COPY:
        return cm._key_copy_ready(conn, det)
    return day >= int(det.get("due_day") or 0)


def open_orders_for_errand(conn, pid):
    """The lord's open orders, soonest first, for the order picker: [{order_id, what, shop,
    settlement_id, settlement_name, owed, due_day, ready, being_fetched, affordable}]. `being_fetched`
    is true while a servant's journey for that order is on the road (derived from the journeys, so a
    restart or a dissolved row can never leave a stale mark)."""
    fetched = {str((j.get("errand") or {}).get("order_id") or "") for j in _errand_rows(conn)}
    day = _now(conn) // 1440
    purse = cm._purse(conn, pid)
    out = []
    for o in cm._orders(conn, pid):
        d = o["det"]
        sid = str(d.get("shop_sid") or "")
        sett = _settlement_of_shop(conn, sid, d) if sid else ""
        if not sid or not sett or not te.shop_of(conn, sid, lord_cid=pid):
            continue
        owed = max(0, int(d.get("price") or 0) - int(d.get("paid") or 0))
        out.append({
            "order_id": o["id"],
            "what": str(d.get("phrase") or "order"),
            "shop": str(d.get("shop_title") or "the shop"),
            "shop_sid": sid,
            "settlement_id": sett,
            "settlement_name": _place_name(conn, sett),
            "owed": owed,
            "due_day": int(d.get("due_day") or 0),
            "ready": _ready_now(conn, o["state"], d, day),
            "being_fetched": o["id"] in fetched,
            "affordable": purse >= owed,
        })
    return out


def _travelling(conn):
    from db.journey_runtime import travelling_cids
    return travelling_cids(_journeys(conn))


def eligible_servants(conn, pid, fort_id):
    """The household staff the lord may send, in a castle: living souls under `fort_id`'s roof of
    SERVANT rank (page, squire, groom, courier, hall servant, steward, butler) - never a noble, the
    lord's spouse, a knight or a councillor - who are not already away on a road. The caller (the
    talk) adds "is in the talk". -> [{cid, name, role}], by name then id."""
    if not fort_id:
        return []
    from db import household_generator as hg
    from db import roster
    from db.journey_runtime import company_at_liberty
    cands = {}
    for rec in roster.fort_roster(conn, fort_id, deep=True, exclude_player=True):
        roles = [str(x) for x in (rec.get("roles") or [])]
        low = {r.strip().lower() for r in roles}
        key = hg.role_key_of(roles)
        if key not in SERVANT_ROLE_KEYS or (low & _BARRED_ROLES):
            continue
        cands[rec["id"]] = (rec.get("name") or "", key)
    if not cands:
        return []
    ids = sorted(cands)
    bar = set()
    for cid, noble, council, dead in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids "
                  "RETURN c.id, coalesce(c.is_noble, false), coalesce(c.council_of, ''), "
                  "coalesce(c.is_dead, false)", {"ids": ids}):
        if noble or council or dead:
            bar.add(cid)
    for (spouse,) in _rows(conn, "MATCH (a:Character {id: $p})-[:MARRIED_TO]->(b:Character) "
                                 "RETURN b.id", {"p": pid}):
        bar.add(spouse)
    away = _travelling(conn)
    free = company_at_liberty(conn, [c for c in ids if c not in bar])
    out = []
    for cid in ids:
        if cid in bar or cid in away or cid not in free:
            continue
        name, key = cands[cid]
        out.append({"cid": cid, "name": name,
                    "role": hg.ROLE_CATALOG.get(key, {}).get("title") or key})
    out.sort(key=lambda r: (r["name"], r["cid"]))
    return out


# ---------------------------------------------------------------------------
# Rows
# ---------------------------------------------------------------------------

def _xy(conn, nid):
    r = _one(conn, "MATCH (n:LocationNode {id: $i}) RETURN n.x, n.y", {"i": nid})
    if not r or r[0] is None or r[1] is None:
        return [0.0, 0.0]
    return [float(r[0]), float(r[1])]


def _timed_row(conn, cid, name, src, dst, trip_id, minutes, tier=2):
    """A v2 row with ONE leg of `minutes` and no road events of its own to speak of: the hop the
    travel code will not plan (no route, or an hour or under), or the way home after a robbery."""
    minutes = max(MIN_ROAD_MIN, int(minutes))
    return {
        "char_id": cid, "char_name": name, "from": src, "to": dst,
        "path": [_xy(conn, src), _xy(conn, dst)],
        "minutes_total": minutes, "minutes_done": 0, "is_player": False, "v": 2, "kind": KIND,
        "public": False, "trip_id": trip_id, "mode": "horse", "tier": tier,
        "party": {"leader": cid, "companions": [], "guards": [], "knights": [], "wounded": [],
                  "carriage": False},
        "provisions": 1, "provision_cap": 6,
        "itinerary": [{"leg": 1, "m0": 0, "m1": minutes, "f0": 0.0, "f1": 1.0,
                       "stop": {"type": "arrive"}, "road": "local"}],
        "borders": [], "tolls": [], "leg_index": 0, "state": "riding", "auto": True,
        "pending_event": None, "delay_min": 0, "resolved": [], "visit": None,
    }


def _leg_row(conn, er, cid, src, dst, leg, now):
    """The road row for one leg of the errand: the travel code's own trip when it plans one
    (noble_travel._build_trip), else the timed hour."""
    from db import noble_travel
    name = _name_of(conn, cid)
    trip_id = f"errand|{er['order_id']}|{leg}|{now}"
    row = None
    try:
        from db import guests
        guests._ensure_noble_travel(conn)
        row = noble_travel._build_trip(
            cid, name, noble_travel._tier_of(cid), src, dst, KIND, trip_id,
            {"leader": cid, "companions": [], "guards": []}, None)
    except Exception as exc:
        print(f"[errand] road {src} -> {dst} not built, a timed hour instead: {exc}")
        row = None
    if row is None:
        row = _timed_row(conn, cid, name, src, dst, trip_id, MIN_ROAD_MIN)
    row["public"] = False
    row["errand"] = dict(er, leg=leg)
    return row


def timed_hop_row(conn, cid, name, src, dst, trip_id, minutes=MIN_ROAD_MIN, *, kind="npc_visit", visit=None, mission_id="", public=False, county_id=""):
    """Timed-hop v2 journey row reusing `_timed_row` for short/seat-county officer rides."""
    row = _timed_row(conn, cid, name, src, dst, trip_id, minutes, tier=1)
    row.update({"kind": str(kind or "npc_visit"), "public": bool(public), "visit": visit,
                **({"mission_id": str(mission_id)} if mission_id else {}), **({"county_id": str(county_id)} if county_id else {})})
    return row


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

def order_errand_accepted(conn, pid, servant_cid, order_id):
    """The lord's order to `servant_cid`: "fetch my order" (a household servant obeys; the talk
    settles it like 'go home'). Validates, moves the owed coin lord -> servant, withdraws him from the
    live scene and registers the 'out' journey. -> {ok, reason, ...}. Nothing moves on a refusal."""
    def no(why):
        return {"ok": False, "reason": why}
    try:
        o = _order_row(conn, order_id)
        if not o or o[1] != pid:
            return no("you have no such order")
        state, _subject, det = o
        if state not in ("ordered", "ready"):
            return no("that order is no longer waiting at the shop")
        if str(order_id) in {str((j.get("errand") or {}).get("order_id") or "")
                             for j in _errand_rows(conn)}:
            return no("a servant is already fetching that order")
        origin = _fort_of_char(conn, servant_cid)
        if not origin:
            return no("he is not at the castle")
        if servant_cid not in {s["cid"] for s in eligible_servants(conn, pid, origin)}:
            return no("he cannot be sent")
        sid = str(det.get("shop_sid") or "")
        town = _settlement_of_shop(conn, sid, det)
        if not sid or not town:
            return no("no counter there")
        ctxt = te.shop_of(conn, sid, lord_cid=pid)
        if not ctxt:
            return no("the shop is gone")
        owed = max(0, int(det.get("price") or 0) - int(det.get("paid") or 0))
        if cm._purse(conn, pid) < owed:
            return no("your purse cannot meet it")
        import tick_engine
        if tick_engine._conn is None:
            tick_engine._conn = conn
        now = _now(conn)
        origin_anchor = _anchor_of(conn, servant_cid) or origin
        er = {"order_id": str(order_id), "errand_id": f"{order_id}|{now}|{servant_cid}",
              "shop_sid": sid, "owner": pid, "origin_fort": origin,
              "origin_anchor": origin_anchor, "town": town, "leg": "out", "coin": 0, "item_id": "",
              "waits": 0, "day0": now // 1440}
        row = _leg_row(conn, er, servant_cid, origin, town, "out", now)
        moved = coin.transfer(conn, (coin.CHAR, pid), (coin.CHAR, servant_cid), owed,
                              "coin for the lord's errand") if owed > 0 else 0
        if moved != owed:
            return no("your purse cannot meet it")
        if "errand" in det:
            det = dict(det)
            det.pop("errand", None)
            cm._set(conn, str(order_id), det=det)
        row["errand"]["coin"] = int(owed)
        tick_engine.register_journey(row)
        _leave_scene(conn, servant_cid, now)
        print(f"[errand] {servant_cid} sent {origin} -> {town} for {order_id} (owed {owed})")
        return {"ok": True, "reason": "", "servant": servant_cid, "order_id": str(order_id),
                "coin": int(owed), "to": town, "origin": origin}
    except Exception as exc:
        print(f"[errand] dispatch failed: {exc}")
        return no("error")


def _leave_scene(conn, cid, now_min):
    """He is on the road: LOCATED_IN severed while away (SLEEPS_AT untouched, as knight_patrol does, so
    castle rosters and the Span's _fort_souls do not count him at home), out of the live map, his tail
    on the lord ended, his bars banked."""
    try:
        conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                     {"id": cid})
    except Exception as exc:
        print(f"[errand] anchor of {cid} not severed: {exc}")
    from db import noble_travel
    noble_travel._pop_live_locs([cid])
    try:
        from db import idle_engine
        _n = idle_engine._note(cid)
        if (_n.get("follow") or None) is not None or (_n.get("town_tail") or None) is not None:
            idle_engine._end_follow(conn, cid, now_min)
        _n.pop("town_tail", None)
        _n.pop("town_tail_goto", None)
        idle_engine._note(cid).pop("goto", None)
    except Exception as exc:
        print(f"[errand] tail of {cid} not ended: {exc}")
    try:
        from db import needs
        needs.deactivate(conn, cid, now_min)
    except Exception as exc:
        print(f"[errand] bars of {cid} not banked: {exc}")
    try:
        from db import idle_engine as _ie
        _ie._league_prev.discard(cid)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# The arrivals
# ---------------------------------------------------------------------------

def _live_owner(conn, owner, fort=""):
    """Resolve `owner` to a living lord when succession has moved the seat (heir_seat.rekey /
    on_owner_death handle the normal path; this guards same-stride arrivals)."""
    if owner and _alive(conn, owner):
        return owner
    pid = _player_id(conn)
    if pid and pid != owner and _alive(conn, pid):
        return pid
    if fort:
        try:
            from db import household_roles
            lk = household_roles.lord_of_keep(conn, fort)
            if lk and lk != owner and _alive(conn, lk):
                return lk
        except Exception:
            pass
    return ""


def on_arrival(conn, j, events=None, day_ord=None, now_abs=None):
    """A servant_errand row has landed (tick_engine, after the road). Returns the NEXT row (to keep in
    the ledger) or None when the errand is over. Never raises."""
    er = j.get("errand") or {}
    cid = j.get("char_id")
    if not isinstance(er, dict) or not er or not cid:
        return None
    now = int(now_abs) if now_abs is not None else _now(conn)
    try:
        if not _alive(conn, cid):
            print(f"[errand] {cid} is dead; the errand ends (order {er.get('order_id')} stands)")
            return None
        if er.get("leg") in ("out", "wait"):
            return _at_the_shop(conn, j, er, now_abs=now)
        if er.get("leg") == "back":
            _home(conn, j, er, now_abs=now)
            return None
    except Exception as exc:
        import traceback
        traceback.print_exc()
        print(f"[errand] arrival hook failed for {cid}: {exc}")
        try:                                  # a fault must not strand the coin out in the town
            if er.get("leg") in ("out", "wait"):
                return _go_back(conn, j, er, now)
            _home(conn, j, er, now_abs=now)
        except Exception as exc2:
            print(f"[errand] fallback failed: {exc2}")
    return None


def _wait(conn, j, er, minutes, now, shut=False):
    """Stand in the town `minutes` more, then look again: the same dict becomes a standing row."""
    minutes = max(10, int(minutes))
    town = er["town"]
    if shut:
        er["waits"] = int(er.get("waits") or 0) + 1
    er["leg"] = "wait"
    j.update({"errand": er, "from": town, "to": town, "path": [_xy(conn, town)] * 2,
              "minutes_total": minutes, "minutes_done": 0, "state": "riding", "delay_min": 0,
              "pending_event": None, "resolved": [], "borders": [], "tolls": [], "leg_index": 0,
              "trip_id": f"errand|{er['order_id']}|wait|{now}",
              "itinerary": [{"leg": 1, "m0": 0, "m1": minutes, "f0": 0.0, "f1": 1.0,
                             "stop": {"type": "arrive"}, "road": "local"}]})
    j.pop("noon_rest_leg", None)
    return j


def _go_back(conn, j, er, now):
    cid = j["char_id"]
    return _leg_row(conn, er, cid, er["town"], er["origin_fort"], "back", now)


def _until(now, target_min):
    return max(10, int(target_min) - int(now))


def _at_the_shop(conn, j, er, now_abs=None):
    cid, owner, sid, oid = j["char_id"], er.get("owner") or "", er["shop_sid"], er["order_id"]
    now = int(now_abs) if now_abs is not None else _now(conn)
    if owner and not _alive(conn, owner):
        live = _live_owner(conn, owner, er.get("origin_fort") or "")
        if live:
            rekey_owner(conn, owner, live)
            owner = live
            er["owner"] = live
        else:
            er["owner"] = ""
            er["note"] = "owner dead"
            return _go_back(conn, j, er, now)
    if not owner:
        er["note"] = "owner dead"
        return _go_back(conn, j, er, now)
    o = _order_row(conn, oid)
    if not o or o[1] != owner or o[0] in ("collected", "lapsed"):
        er["note"] = "gone"           # the lord took it himself, or it lapsed: home with the coin
        return _go_back(conn, j, er, now)
    ctxt = te.shop_of(conn, sid, lord_cid=owner)
    if not ctxt:
        er["note"] = "shop gone"
        return _go_back(conn, j, er, now)
    if now_abs is not None:
        ctxt["day_ord"] = now // 1440
    day = int(ctxt["day_ord"])
    if ctxt.get("frozen") or te._holy_shut(conn, ctxt):
        if int(er.get("waits") or 0) >= MAX_SHUT_WAITS:
            er["note"] = "shut"
            return _go_back(conn, j, er, now)
        shut = te._holy_shut(conn, ctxt) or ""
        if ctxt.get("frozen") or "holy day" in shut:
            return _wait(conn, j, er, _until(now, (day + 1) * 1440 + OPEN_MIN), now, shut=True)
        return _wait(conn, j, er, 60, now, shut=True)         # the holy office: an hour
    bal0 = _bal(conn, cid)
    cm.settle(conn, ctxt, owner, by=cid, order_id=oid, now_min=now)   # only THIS order's refund to his hand
    er["coin"] = int(er.get("coin") or 0) + (_bal(conn, cid) - bal0)
    o = _order_row(conn, oid)
    if not o or o[0] in ("collected", "lapsed"):
        er["note"] = "lapsed"
        return _go_back(conn, j, er, now)
    state, _s, det = o
    if state != "ready":
        if det.get("kind") == cm.KEY_COPY:
            target = int(det.get("due_min") or 0)
        else:
            target = int(det.get("due_day") or 0) * 1440 + OPEN_MIN
        from db import station_jobs as _sj_ej
        _, _job = _sj_ej.find_job(conn, comm_id=oid)
        if _job and _job.get("state") == "stalled":
            if int(er.get("waits") or 0) >= MAX_SHUT_WAITS:
                er["note"] = "stalled"
                return _go_back(conn, j, er, now)
            return _wait(conn, j, er, max(60, _until(now, (day + 1) * 1440 + OPEN_MIN)), now, shut=True)
        if now >= target:
            if int(er.get("waits") or 0) >= MAX_SHUT_WAITS:
                er["note"] = "stalled"
                return _go_back(conn, j, er, now)
            if _job:
                need = max(10, int(_job.get("work_min") or 0) - int(_job.get("done_min") or 0))
                sh = tuple((_sj_ej.STATION_REGISTRY.get("commission") or {}).get("shift") or (8, 16))
                eta = (now + need) if det.get("kind") == cm.KEY_COPY else _sj_ej._shift_end(now, need, sh)
                return _wait(conn, j, er, _until(now, eta), now, shut=True)
            return _wait(conn, j, er, max(60, _until(now, (day + 1) * 1440 + OPEN_MIN)), now, shut=True)
        return _wait(conn, j, er, _until(now, target), now)
    res = cm.collect(conn, owner, sid, oid, by=cid, now_min=now)
    if not res.get("ok"):
        er["note"] = str(res.get("reason") or "refused")
        return _go_back(conn, j, er, now)
    er["coin"] = max(0, int(er.get("coin") or 0) - int(res.get("paid") or 0))
    er["item_id"] = str(res.get("item_id") or "")
    er["note"] = "collected"
    return _go_back(conn, j, er, now)


def _lord_at(conn, pid, fort):
    """Is the lord under `fort`'s roof now (not on the road, not in a town)?"""
    if not pid or not fort:
        return False
    from db.journey_runtime import is_player_journey
    for j in _journeys(conn):
        if isinstance(j, dict) and is_player_journey(j, player_cid=pid):
            return False
    return _fort_of_char(conn, pid) == fort


def _restore_castle_presence(conn, cid, origin, origin_anchor=""):
    """Place `cid` back at `origin`: live scene + LOCATED_IN via ride_home.settle_home when the live
    map is wired, or direct LOCATED_IN anchor in headless probes."""
    placed = False
    try:
        import move_engine
        import tick_engine
        from db import ride_home
        if move_engine._get_locations is not None or tick_engine._get_locations is not None:
            move_engine._conn = conn
            if move_engine._get_locations is None:
                move_engine._get_locations = tick_engine._get_locations
            ride_home.settle_home(conn, cid, origin)
            placed = bool(_anchor_of(conn, cid))
    except Exception as exc:
        print(f"[errand] {cid} live settle_home skipped: {exc}")
    if not placed:
        from db.journey_runtime import home_anchor_at
        anchor = home_anchor_at(conn, cid, origin) or origin_anchor or origin
        conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                     {"id": cid})
        conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "lid": anchor})


def _home(conn, j, er, now_abs=None):
    """He is back at the castle: placed in his home, his needs activated when the castle is live, then
    the hand-over (or the hold)."""
    cid, origin = j["char_id"], er["origin_fort"]
    try:
        _restore_castle_presence(conn, cid, origin, er.get("origin_anchor") or "")
    except Exception as exc:
        print(f"[errand] {cid} not placed at home: {exc}")
    owner = er.get("owner") or ""
    if owner and not _alive(conn, owner):
        live = _live_owner(conn, owner, origin)
        if live:
            rekey_owner(conn, owner, live)
            owner = live
            er["owner"] = live
        else:
            owner = ""
            er["owner"] = ""
    lord_here = bool(owner) and _lord_at(conn, owner, origin)
    if lord_here or _lord_at(conn, _player_id(conn) or "", origin):
        try:
            from db import needs
            needs.activate(conn, cid, _now(conn))
        except Exception as exc:
            print(f"[errand] bars of {cid} not activated: {exc}")
    carrying = int(er.get("coin") or 0) > 0 or bool(er.get("item_id"))
    if not carrying or not owner:
        if er.get("item_id") and not owner:
            _stamp_held_for(conn, er.get("item_id") or "", None)
        _note_order(conn, er, stage="done")
        return
    if lord_here:
        _deliver(conn, er, cid, now_abs=now_abs)
    else:
        _hold(conn, er, cid)


def _note_order(conn, er, **kw):
    """The order's detail is the steward's account of the errand (errand.*)."""
    o = _order_row(conn, er["order_id"])
    if not o:
        return
    det = o[2]
    rec = dict(det.get("errand") or {})
    if rec.get("stage") == "lost":          # a robbery's record is never written over
        return
    rec.update(kw)
    det["errand"] = rec
    cm._set(conn, er["order_id"], det=det)


def _stamp_held_for(conn, iid, lord):
    """Merge `held_for: <lord>` into the item's blob while a servant holds it FOR the lord (a book so
    held is readable by him at his castle); lord None removes the key. Other keys are kept."""
    if not iid:
        return
    r = _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN coalesce(i.blob, '')", {"i": iid})
    if not r:
        return
    try:
        blob = json.loads(r[0]) if r[0] else {}
    except (TypeError, ValueError):
        blob = {}
    if not isinstance(blob, dict):
        return
    if lord:
        blob["held_for"] = lord
    else:
        blob.pop("held_for", None)
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": iid, "b": json.dumps(blob)})


_holds_possible = True        # a process memo: False once a scan found nothing to hand over
_memo_conn_id = None          # connection identity: world switches / reloads auto-reset the memos


def reset_memo():
    """Reset per-process hand-over memos on world switch or save reload (tick_engine.configure)."""
    global _holds_possible, _memo_conn_id
    _holds_possible = True
    _memo_conn_id = None
    on_tick._last = None


reset_memos = reset_memo


def escrowed_coin(conn):
    """{servant_cid: pence} of the lord's errand coin currently carried on the road/in town or held at
    the castle waiting for hand-over. Read by soul_spend and subsidy so the servant never spends or pays
    tax out of his master's money (and settled by before_death before any estate is divided)."""
    out = {}
    if conn is None:
        return out
    seen_orders = set()
    try:
        for j in _journeys(conn):
            if not isinstance(j, dict) or j.get("kind") != KIND or j.get("dissolved"):
                continue
            cid = str(j.get("char_id") or "")
            er = j.get("errand") or {}
            oid = str(er.get("order_id") or "")
            amt = max(0, int(er.get("coin") or 0))
            if oid:
                seen_orders.add(oid)
            if cid and amt > 0:
                out[cid] = out.get(cid, 0) + amt
        for eid, det_raw in _rows(
                conn, "MATCH (e:EventNode) WHERE e.type = 'commission' "
                      "AND e.detail CONTAINS '\"held_at\"' RETURN e.id, e.detail ORDER BY e.id"):
            if str(eid) in seen_orders:
                continue
            rec = (cm._load(det_raw).get("errand") or {})
            if rec.get("stage") != "held":
                continue
            cid = str(rec.get("servant") or "")
            amt = max(0, int(rec.get("coin") or 0))
            if cid and amt > 0:
                out[cid] = out.get(cid, 0) + amt
    except Exception as exc:
        print(f"[errand] escrowed_coin read skipped: {exc}")
    return out


def held_for_other(raw_blob, keeper_cid):
    """True when an ItemNode blob carries `held_for` naming someone other than `keeper_cid` (so a dying
    servant's estate never bequeaths the lord's commissioned piece to the servant's kin)."""
    if not raw_blob or "held_for" not in str(raw_blob):
        return False
    try:
        blob = json.loads(raw_blob) if isinstance(raw_blob, str) else raw_blob
    except (TypeError, ValueError):
        return False
    if not isinstance(blob, dict):
        return False
    lord = str(blob.get("held_for") or "")
    return bool(lord and lord != str(keeper_cid or ""))


def _hold(conn, er, cid):
    """The lord is elsewhere: the servant keeps the piece and the change at the castle."""
    global _holds_possible
    o = _order_row(conn, er["order_id"])
    if not o:
        return
    det = o[2]
    rec = {"servant": cid, "item_id": er.get("item_id") or "", "coin": int(er.get("coin") or 0),
           "held_at": er["origin_fort"], "stage": "held"}
    if er.get("note"):
        rec["note"] = str(er["note"])
    det["errand"] = rec
    cm._set(conn, er["order_id"], det=det)
    _stamp_held_for(conn, er.get("item_id") or "", er["owner"])
    _holds_possible = True
    print(f"[errand] {cid} holds order {er['order_id']} at {er['origin_fort']} for the lord")


def _deliver(conn, er, cid, now_abs=None):
    """The piece and the unspent coin into the lord's keeping."""
    owner, iid = er["owner"], er.get("item_id") or ""
    if iid and _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id", {"i": iid}):
        _stamp_held_for(conn, iid, None)
        cm._hand_to(conn, iid, owner)
    change = int(er.get("coin") or 0)
    if change > 0:
        coin.transfer(conn, (coin.CHAR, cid), (coin.CHAR, owner), change,
                      "errand change returned", partial=True)
    o = _order_row(conn, er["order_id"])
    if o:
        det = o[2]
        prev_note = er.get("note") or (det.get("errand") or {}).get("note") or ""
        rec = {"servant": cid, "stage": "delivered", "item_id": iid, "change": change,
               "delivered_min": int(now_abs) if now_abs is not None else _now(conn)}
        if prev_note:
            rec["note"] = str(prev_note)
        det["errand"] = rec
        cm._set(conn, er["order_id"], det=det)
    print(f"[errand] {cid} handed {iid or 'no piece'} and {change}d to {owner}")


def on_tick(conn, journeys=None):
    """Hand over what a servant is holding, when the lord is next at the castle it waits in. Cheap:
    a process memo says when no hand-over can be waiting, and the scan is at most once per 10 game
    minutes. Never raises."""
    global _holds_possible, _memo_conn_id
    if conn is not None and id(conn) != _memo_conn_id:
        _holds_possible = True
        on_tick._last = None
        _memo_conn_id = id(conn)
    if not _holds_possible:
        return 0
    try:
        now = _now(conn)
        if now // 10 == getattr(on_tick, "_last", None):
            return 0
        on_tick._last = now // 10
        return flush_holds(conn)
    except Exception as exc:
        print(f"[errand] hand-over check skipped: {exc}")
        return 0


def flush_holds(conn, pid=None):
    """Every held hand-over whose castle the lord is in — collected pieces, unspent coin, dead-maker
    refunds and empty-handed returns alike (across all order states). -> how many were settled."""
    global _holds_possible
    pid = pid or _player_id(conn)
    if not pid:
        return 0
    n, waiting = 0, False
    for eid, det_raw in _rows(
            conn, "MATCH (e:EventNode) WHERE e.type = 'commission' AND e.subject_id = $p "
                  "AND e.detail CONTAINS '\"held_at\"' "
                  "RETURN e.id, e.detail ORDER BY e.id", {"p": pid}):
        det = cm._load(det_raw)
        rec = det.get("errand") or {}
        if rec.get("stage") != "held":
            continue
        fort, cid = rec.get("held_at"), rec.get("servant")
        if not fort or not cid:
            continue
        er = {"order_id": eid, "owner": pid, "origin_fort": fort,
              "item_id": rec.get("item_id") or "", "coin": int(rec.get("coin") or 0),
              "note": rec.get("note") or ""}
        if _lord_at(conn, pid, fort):
            _deliver(conn, er, cid)
            n += 1
        else:
            waiting = True
    _holds_possible = waiting
    return n


def _next_custodian(conn, owner, fort, exclude_cid):
    """Another living household soul at `fort` to hold the lord's item/coin when the holding servant
    dies while the lord is away. Prefers an eligible servant, else any living non-placeholder resident."""
    if not fort:
        return ""
    for s in eligible_servants(conn, owner or "", fort):
        if s["cid"] and s["cid"] != exclude_cid and s["cid"] != owner:
            return s["cid"]
    try:
        from db import roster
        away = _travelling(conn)
        rids = sorted({str(r.get("id") or "")
                       for r in roster.fort_roster(conn, fort, deep=True, exclude_player=True)
                       if r.get("id") and r.get("id") not in (exclude_cid, owner)
                       and r.get("id") not in away})
        if rids:
            live = _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids "
                               "AND coalesce(c.is_dead, false) = false "
                               "AND coalesce(c.is_placeholder, false) = false "
                               "RETURN c.id ORDER BY c.id", {"ids": rids})
            if live:
                return str(live[0][0])
    except Exception as exc:
        print(f"[errand] custodian lookup at {fort} skipped: {exc}")
    return ""


def before_death(conn, cid):
    """Settle `cid`'s active or castle-held errands BEFORE `death_engine.kill` divides `cid`'s purse or
    items among heirs. On the road: coin and item are lost to the road (uncollected orders stand). At
    the castle: returned to the lord if he stands there, else kept at the castle under another living
    household soul (falling back to direct delivery to the lord if the castle is otherwise empty)."""
    global _holds_possible
    if not conn or not cid:
        return
    # 1. Active road / town-wait errands for `cid`.
    js = _load_journeys_conn(conn)
    kept = []
    dirty_j = False
    for j in js:
        if isinstance(j, dict) and j.get("kind") == KIND and j.get("char_id") == cid:
            er = j.setdefault("errand", {})
            _lose_to_the_road(conn, j, er, "the servant died on the road")
            j["dissolved"] = True
            dirty_j = True
            continue
        kept.append(j)
    if dirty_j:
        _save_journeys_conn(conn, kept)

    # 2. Castle holds where `cid` was holding an item or coin for the lord.
    for eid, subj, det_raw in _rows(
            conn, "MATCH (e:EventNode) WHERE e.type = 'commission' "
                  "AND e.detail CONTAINS '\"held_at\"' "
                  "RETURN e.id, e.subject_id, e.detail ORDER BY e.id"):
        det = cm._load(det_raw)
        rec = det.get("errand") or {}
        if rec.get("stage") != "held" or rec.get("servant") != cid:
            continue
        fort = str(rec.get("held_at") or "")
        owner = _live_owner(conn, str(subj or ""), fort)
        if owner and owner != subj:
            rekey_owner(conn, str(subj or ""), owner)
        iid = str(rec.get("item_id") or "")
        coin_amt = max(0, int(rec.get("coin") or 0))
        er = {"order_id": eid, "owner": owner, "origin_fort": fort,
              "item_id": iid, "coin": coin_amt, "note": rec.get("note") or ""}
        if owner and _lord_at(conn, owner, fort):
            _deliver(conn, er, cid)
            continue
        cust = _next_custodian(conn, owner, fort, exclude_cid=cid)
        if cust and owner:
            if iid and _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id", {"i": iid}):
                cm._hand_to(conn, iid, cust)
            moved = (coin.transfer(conn, (coin.CHAR, cid), (coin.CHAR, cust), coin_amt,
                                   "errand coin kept at the castle", partial=True)
                     if coin_amt > 0 else 0)
            det["errand"] = dict(rec, servant=cust, coin=int(moved), item_id=iid,
                                 held_at=fort, stage="held")
            cm._set(conn, eid, det=det)
            _holds_possible = True
        elif owner:
            # No other living soul in the castle: deliver straight to the lord so the dying servant's
            # estate never inherits or burns the lord's property.
            _deliver(conn, er, cid)
        else:
            if iid:
                _stamp_held_for(conn, iid, None)
            det["errand"] = dict(rec, stage="lapsed_no_heir", coin=0)
            cm._set(conn, eid, det=det)


def rekey_owner(conn, old_pid, new_pid, dead_pids=()):
    """Pass open commissions, active `servant_errand` journeys, and castle-held items/coin from
    `old_pid` (and any `dead_pids`) to `new_pid` on death, heir choice, or deposition."""
    global _holds_possible
    if not conn or not new_pid:
        return 0
    targets = sorted({str(x) for x in ([old_pid] + list(dead_pids or ()))
                      if x and str(x) != str(new_pid)})
    if not targets:
        return 0
    changed = 0
    js = _load_journeys_conn(conn)
    active_oids = set()
    dirty_j = False
    for j in js:
        if not isinstance(j, dict) or j.get("kind") != KIND:
            continue
        er = j.get("errand") or {}
        oid = str(er.get("order_id") or "")
        if oid:
            active_oids.add(oid)
        if str(er.get("owner") or "") in targets:
            er["owner"] = str(new_pid)
            j["errand"] = er
            dirty_j = True
            changed += 1
    if dirty_j:
        _save_journeys_conn(conn, js)

    for eid, state, det_raw in _rows(
            conn, "MATCH (e:EventNode) WHERE e.type = 'commission' AND e.subject_id IN $old "
                  "RETURN e.id, e.state, e.detail ORDER BY e.id", {"old": targets}):
        det = cm._load(det_raw)
        rec = det.get("errand") or {}
        if state in ("ordered", "ready") or rec.get("stage") == "held" or str(eid) in active_oids:
            conn.execute("MATCH (e:EventNode {id: $i}) SET e.subject_id = $new",
                         {"i": eid, "new": str(new_pid)})
            changed += 1

    for iid, raw in _rows(
            conn, "MATCH (i:ItemNode) WHERE i.blob CONTAINS 'held_for' "
                  "RETURN i.id, i.blob ORDER BY i.id"):
        try:
            blob = json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            blob = {}
        if isinstance(blob, dict) and str(blob.get("held_for") or "") in targets:
            blob["held_for"] = str(new_pid)
            conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                         {"i": iid, "b": json.dumps(blob)})
            changed += 1

    _holds_possible = True
    on_tick._last = None
    return changed


def on_owner_death(conn, dead_cid, heir_cid=None):
    """Post-commit hook on a lord's death (`death_engine.kill`): re-points his open commissions, active
    errands and held items/coin to `heir_cid` (or, with none, to the keep's new lord via escheat; if
    neither exists, strikes `held_for` and closes open orders so nothing stays bound to a corpse)."""
    if not conn or not dead_cid:
        return 0
    if heir_cid and heir_cid != dead_cid and _alive(conn, heir_cid):
        return rekey_owner(conn, dead_cid, heir_cid)
    # Try the keep's current living ruler (escheat / liege reversion) if any errand names a fort.
    fort = ""
    for j in _errand_rows(conn):
        er = j.get("errand") or {}
        if er.get("owner") == dead_cid and er.get("origin_fort"):
            fort = str(er["origin_fort"])
            break
    if not fort:
        for _eid, det_raw in _rows(
                conn, "MATCH (e:EventNode) WHERE e.type = 'commission' AND e.subject_id = $p "
                      "RETURN e.id, e.detail ORDER BY e.id", {"p": dead_cid}):
            rec = (cm._load(det_raw).get("errand") or {})
            if rec.get("held_at"):
                fort = str(rec["held_at"])
                break
    live = _live_owner(conn, dead_cid, fort)
    if live:
        return rekey_owner(conn, dead_cid, live)
    # Extinct house with no successor and no castle ruler: strike `held_for`, lapse open orders, and
    # release any held record so nothing points at the dead forever.
    n = 0
    for iid, raw in _rows(
            conn, "MATCH (i:ItemNode) WHERE i.blob CONTAINS 'held_for' "
                  "RETURN i.id, i.blob ORDER BY i.id"):
        try:
            blob = json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            blob = {}
        if isinstance(blob, dict) and blob.get("held_for") == dead_cid:
            blob.pop("held_for", None)
            conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                         {"i": iid, "b": json.dumps(blob)})
            n += 1
    for eid, state, det_raw in _rows(
            conn, "MATCH (e:EventNode) WHERE e.type = 'commission' AND e.subject_id = $p "
                  "RETURN e.id, e.state, e.detail ORDER BY e.id", {"p": dead_cid}):
        det = cm._load(det_raw)
        rec = det.get("errand") or {}
        if rec.get("stage") == "held":
            det["errand"] = dict(rec, stage="lapsed_no_heir", coin=0)
            cm._set(conn, eid, state="lapsed" if state in ("ordered", "ready") else state, det=det)
            n += 1
        elif state in ("ordered", "ready"):
            cm._set(conn, eid, state="lapsed")
            n += 1
    js = _load_journeys_conn(conn)
    dirty_j = False
    for j in js:
        if isinstance(j, dict) and j.get("kind") == KIND:
            er = j.get("errand") or {}
            if er.get("owner") == dead_cid:
                er["owner"] = ""
                er["coin"] = 0
                j["errand"] = er
                if er.get("leg") == "out":
                    _turn_home(conn, j, er)
                dirty_j = True
                n += 1
    if dirty_j:
        _save_journeys_conn(conn, js)
    return n


# ---------------------------------------------------------------------------
# Clock stepping (tick_engine, world_clock.advance, world_clock.jump_to)
# ---------------------------------------------------------------------------

def step_errand_row(conn, j, minutes, clock_end_abs, events=None):
    """Advance one `servant_errand` row across `(clock_end_abs - minutes, clock_end_abs]`, stepping
    through `out -> wait -> back -> _home` when a stride or clock jump spans multiple legs.
    Returns the row still active at `clock_end_abs`, or None when the errand ended."""
    from db import journey_runtime
    rem = float(max(0, minutes))
    end_abs = int(clock_end_abs) if clock_end_abs else _now(conn)
    cur_j = j
    road_ev = []
    for _ in range(64):
        if cur_j is None or cur_j.get("dissolved"):
            return None
        if rem <= 0.5:
            return cur_j
        er = cur_j.get("errand") or {}
        if er.get("leg") == "wait":
            total_m = float(cur_j.get("minutes_total", 0) or 0)
            done_m = float(cur_j.get("minutes_done", 0) or 0)
            need = max(0.0, total_m - done_m)
            take = min(rem, need)
            cur_j["minutes_done"] = round(done_m + take, 1)
            rem -= take
            if cur_j["minutes_done"] + 1e-6 < total_m:
                return cur_j
            arr_abs = int(round(end_abs - rem))
            cur_j = on_arrival(conn, cur_j, events=events, day_ord=arr_abs // 1440, now_abs=arr_abs)
            continue
        rem_out = []
        status = journey_runtime.advance_party(
            cur_j, rem, road_ev, end_abs % 1440, conn=conn, rem_out=rem_out)
        if status == "dissolved" or cur_j.get("dissolved"):
            return None
        if status != "arrived":
            return cur_j
        rem = float(rem_out[0]) if rem_out else 0.0
        arr_abs = int(round(end_abs - rem))
        cur_j = on_arrival(conn, cur_j, events=events, day_ord=arr_abs // 1440, now_abs=arr_abs)
    return cur_j


def step_clock(conn, t0_abs, t1_abs, events=None):
    """Step all active `servant_errand` journeys across `(t0_abs, t1_abs]` and run the castle
    hand-over check (`on_tick`). Called by `world_clock.advance` (non-`/api/tick` advances: walks,
    talks, reading, pulses) and `world_clock.jump_to` (sleep, clock jumps)."""
    if conn is None:
        return
    t0 = int(t0_abs or 0)
    t1 = int(t1_abs or 0)
    elapsed = max(0, t1 - t0)
    raw = _journeys(conn)
    has_errand = any(isinstance(j, dict) and j.get("kind") == KIND for j in raw)
    if elapsed > 0 and has_errand:
        js = _load_journeys_conn(conn)
        keep = []
        for j in js:
            if isinstance(j, dict) and j.get("kind") == KIND:
                nxt = step_errand_row(conn, j, elapsed, t1, events=events)
                if nxt is not None:
                    keep.append(nxt)
            else:
                keep.append(j)
        _save_journeys_conn(conn, keep)
        on_tick(conn, keep)
        return
    on_tick(conn, raw)


# ---------------------------------------------------------------------------
# The road
# ---------------------------------------------------------------------------

def _lose_to_the_road(conn, j, er, why):
    """The errand coin leaves the world (a robber or the road has it) and the item is gone with the
    road: neither ever passes to the servant's kin. Idempotent per errand: if this errand was already
    stamped 'lost' (e.g. robbed just before dying of the wound), nothing is burned twice, while a new
    servant later sent for the same standing order settles his own loss. -> (coin_lost, item_lost)."""
    o = _order_row(conn, er.get("order_id"))
    prev = (o[2].get("errand") or {}) if o else {}
    eid_cur = str(er.get("errand_id") or "")
    if (prev.get("stage") == "lost"
            and ((eid_cur and prev.get("errand_id") == eid_cur)
                 or (not eid_cur and prev.get("servant") == j.get("char_id")
                     and int(er.get("coin") or 0) <= 0 and not er.get("item_id")))):
        er["coin"], er["item_id"] = 0, ""
        return 0, False
    cid = j["char_id"]
    lost_coin = coin.transfer(conn, (coin.CHAR, cid), None, int(er.get("coin") or 0),
                              why or "lost on the road", partial=True) if int(er.get("coin") or 0) > 0 else 0
    iid = str(er.get("item_id") or "")
    lost_item = False
    if iid:
        te.delete_lot_items(conn, cid, [iid])
        try:
            from db import keys as _K
            _K.forget_memos()
        except Exception:
            pass
        lost_item = True
    er["coin"], er["item_id"] = 0, ""
    if o:
        det = o[2]
        rec_lost = {"servant": cid, "stage": "lost", "why": why, "coin_lost": int(lost_coin),
                    "item_lost": bool(lost_item)}
        if eid_cur:
            rec_lost["errand_id"] = eid_cur
        det["errand"] = rec_lost
        cm._set(conn, er["order_id"], det=det)
    return lost_coin, lost_item


def _turn_home(conn, j, er):
    """Robbed on the way out: he rides back the way he came, empty-handed (the order stands)."""
    done = float(j.get("minutes_done", 0) or 0)
    src, dst = j.get("to"), er["origin_fort"]
    cur_xy = None
    try:
        from db.journey_runtime import party_frac
        from db.travel_model import _cum_distances, _point_at_fraction
        old_path = [[float(p[0]), float(p[1])] for p in (j.get("path") or [])]
        if len(old_path) >= 2:
            cur_xy = list(_point_at_fraction(old_path, _cum_distances(old_path), party_frac(j)))
    except Exception:
        cur_xy = None
    er["leg"] = "back"
    row = _timed_row(conn, j["char_id"], j.get("char_name") or "A servant", src, dst,
                     f"errand|{er['order_id']}|home|{int(done)}", done)
    if cur_xy is not None:
        row["path"] = [cur_xy, _xy(conn, dst)]
    for k in ("path", "minutes_total", "minutes_done", "itinerary", "borders", "tolls", "leg_index",
              "state", "delay_min", "pending_event", "resolved", "trip_id"):
        j[k] = row[k]
    j["from"], j["to"], j["errand"] = src, dst, er
    j.pop("noon_rest_leg", None)


def on_bandits(conn, j, ev):
    """Bandits meet a lone servant (travel_events.resolve). Carrying nothing, he is let go. Carrying
    the lord's coin or the piece, he is ROBBED (ROBBED_P%, or the event's own `force`: 'pass' |
    'robbed' | 'killed'): coin and item are lost to the road, he is hurt and may die of it (then the row
    is dissolved). Robbed going out he turns for home empty-handed. -> {narration, effects, journal}."""
    er = j.setdefault("errand", {})
    key = str(ev.get("key") or "")
    forced = str(ev.get("outcome") or ev.get("force") or "").lower().strip()
    carrying = int(er.get("coin") or 0) > 0 or bool(er.get("item_id"))
    if forced == "pass":
        robbed = False
    elif forced in ("robbed", "killed"):
        robbed = True
    else:
        robbed = carrying and _crc(f"{key}|errand_rob") % 100 < ROBBED_P
    if not robbed:
        return {"narration": "Shapes in the trees look him over, find nothing worth the bother, and let him pass.",
                "effects": [], "journal": None}
    from db import travel_events as tev
    name = _name_of(conn, j["char_id"])
    lost_coin, lost_item = _lose_to_the_road(conn, j, er, "robbed on the road")
    try:
        tev._note_lot_robbery(conn, j, ev)
    except Exception:
        pass
    effects = [f"{name} was set upon on the road and robbed."]
    cid = j["char_id"]
    dead = []
    if forced == "killed":
        tev._road_death(conn, j, cid, effects)
        dead = [cid]
    else:
        dead = tev._maybe_road_deaths(conn, j, [cid], key, effects)
    if dead:
        j["dissolved"] = True
    elif er.get("leg") == "out":
        _turn_home(conn, j, er)
    return {"narration": "It is over before he has drawn breath: the bag is gone from his belt.",
            "effects": effects, "journal": None}
