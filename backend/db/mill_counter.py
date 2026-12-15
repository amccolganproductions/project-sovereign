"""THE MILL COUNTER AND THE MEASURE (Living Towns M2, P1).

A town or village Watermill/Windmill keeps a retail counter (`trade_catalog`
`flour_peck` + `provisions_day`, backed by `flour_sack` in the county store;
bulk `flour_sack` never sits on a shelf). Open-country mills outside a town or
village keep no retail counter here.

At an open mill with its Miller present, the lord may watch the measure once
per mill per game day (`blob["mill_measure"] = {"day": day_ord}`, a sibling of
`blob["shop"]` so `blob["shop"]`'s four-key invariant is untouched):
  * Uses the SAME deterministic weekly roll and deed tag (`w{day_ord // 7}`) as
    `market_crimes.weekly()` — one store, never minted twice. If `weekly()`
    already recorded this miller's `false_measure` deed this week, watching
    finds THAT deed.
  * In the lord's OWN county: `market_crimes.record_crime("false_measure", ...)`
    opens (or finds) the hall case, `deeds.learn(conn, pid, deed, "saw", ...)`
    and `justice_engine.mark_lord_told(conn, case, ...)` put it straight on his
    docket (even when he stands in plain clothes unrecognised by the miller).
  * In a STRANGE county: he holds no court there; the deed is recorded and
    learned via `"saw"` (`case=None`), so he may report it through the existing
    parley tell-a-deed chip.
"""
import datetime
import json

import world_clock
from db import (
    deeds,
    drama_engine,
    econ,
    justice_engine as je,
    market_crimes as mc,
    name_knowledge,
    temperament,
    trade_catalog as tc,
    trade_engine as te,
)

MILL_SUBCATS = ("Watermill", "Windmill")
MILL_ROLE = "Miller"


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _blob_of(raw):
    try:
        b = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}
    return b if isinstance(b, dict) else {}


def _clock(conn):
    """Return (today_date, minute_of_day, now_abs_minute)."""
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    d = row[0] if row and row[0] is not None else datetime.date(1066, 1, 1)
    if hasattr(d, "date"):
        d = d.date()
    minute = 480 if (not row or row[1] is None) else int(row[1])
    now_min = int(drama_engine.now_abs(conn) or 0)
    return d, minute, now_min


def _lord_room(conn, pid, locations=None):
    if isinstance(locations, dict) and locations.get(pid):
        return locations[pid]
    row = _one(
        conn,
        "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id ORDER BY l.id LIMIT 1",
        {"id": pid},
    )
    return row[0] if row else None


def _mill_place(conn, structure_or_room_id):
    """Resolve a town or village mill Structure; None for non-mills or open-country mills."""
    if not structure_or_room_id:
        return None
    sid = te._structure_of_room(conn, structure_or_room_id)
    if not sid:
        return None
    row = _one(
        conn,
        "MATCH (n:LocationNode {id: $id}) WHERE n.type = 'Structure' "
        "RETURN coalesce(n.name, ''), n.blob",
        {"id": sid},
    )
    if not row:
        return None
    name, blob = row[0] or "Mill", _blob_of(row[1])
    subcat = str(blob.get("charter_subcategory") or "")
    if subcat not in MILL_SUBCATS:
        return None
    if blob.get("kind") and not blob.get("parent_settlement_id"):
        # COUNTY MILL (Q4, 11-14): an open-country Watermill/Windmill resolves its county BY THE
        # STRUCTURE (open_country._county_of) and keeps a counter on the county's wealth and a
        # village-size till; no settlement, no market invented. No county resolves -> still refused.
        cmill = te._county_mill_county(conn, blob, sid)
        if not cmill:
            return None
        crow = _one(conn, "MATCH (c:LocationNode {id: $c}) RETURN coalesce(c.name, '')", {"c": cmill})
        return {
            "sid": sid,
            "name": name,
            "subcat": subcat,
            "blob": blob,
            "settlement": None,
            "settlement_type": "Village",
            "town_name": (crow[0] if crow else "") or "",
            "county": cmill,
        }
    settlement, stype, county, _mult = te._settlement_of(conn, blob, sid)
    if not settlement:
        trow = _one(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $s}) "
            "WHERE p.type IN ['Settlement', 'Village'] "
            "RETURN p.id, p.type ORDER BY p.id LIMIT 1",
            {"s": sid},
        )
        if trow:
            settlement, stype = trow[0], trow[1]
            crow = _one(
                conn,
                "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->"
                "(p:LocationNode {id: $p}) RETURN c.id ORDER BY c.id LIMIT 1",
                {"p": settlement},
            )
            county = crow[0] if crow else None
    if not settlement:
        return None
    srow = _one(
        conn,
        "MATCH (p:LocationNode {id: $p}) WHERE p.type IN ['Settlement', 'Village'] "
        "RETURN coalesce(p.name, '')",
        {"p": settlement},
    )
    if not srow:
        return None
    if not county:
        crow = _one(
            conn,
            "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->"
            "(p:LocationNode {id: $p}) RETURN c.id ORDER BY c.id LIMIT 1",
            {"p": settlement},
        )
        county = crow[0] if crow else None
    return {
        "sid": sid,
        "name": name,
        "subcat": subcat,
        "blob": blob,
        "settlement": settlement,
        "settlement_type": stype,
        "town_name": srow[0] or "",
        "county": county or "",
    }


def _find_miller(conn, sid):
    """Living Miller anchored on `sid` or in a room of `sid` (explicit CONTAINS hops, Kuzu law 2/3)."""
    je.configure(conn)
    queries = (
        "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, coalesce(c.name, ''), c.roles, "
        "coalesce(c.gaoled_until_day, 0), coalesce(c.outlawed, false) "
        "ORDER BY c.id",
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, coalesce(c.name, ''), c.roles, "
        "coalesce(c.gaoled_until_day, 0), coalesce(c.outlawed, false) "
        "ORDER BY c.id",
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, coalesce(c.name, ''), c.roles, "
        "coalesce(c.gaoled_until_day, 0), coalesce(c.outlawed, false) "
        "ORDER BY c.id",
    )
    want = MILL_ROLE.lower()
    for q in queries:
        for cid, cname, roles, gaoled_until, outlawed in _rows(conn, q, {"s": sid}):
            role_set = {str(x).strip().lower() for x in (roles or [])}
            if want in role_set:
                return {
                    "cid": str(cid),
                    "name": str(cname or ""),
                    "title": want,
                    "gaoled_until_day": int(gaoled_until or 0),
                    "outlawed": bool(outlawed),
                }
    return None


def _miller_and_open_check(conn, place, today_date, minute, day_ord, locations=None):
    """Return (miller_dict_or_None, refusal_reason_or_empty)."""
    miller = _find_miller(conn, place["sid"])
    if not miller:
        return None, "No miller keeps this mill."
    if miller["gaoled_until_day"] > int(day_ord):
        return miller, "The miller is in gaol; no one stands at the measure."
    if miller["outlawed"]:
        return miller, "The miller has fled; no one stands at the measure."
    frozen = tc.trade_frozen(conn, place["settlement"])
    if frozen:
        return miller, frozen
    if world_clock.household_night(today_date, minute):
        return miller, "The mill is shut for the night."
    shut = te._holy_shut(
        conn,
        {
            "subcat": place["subcat"],
            "master": {"cid": miller["cid"], "name": miller["name"], "title": miller["title"]},
            "structure_id": place["sid"],
            "name": place["name"],
        },
    )
    if shut:
        return miller, shut
    if isinstance(locations, dict):
        live_room = locations.get(miller["cid"])
        if live_room and place["sid"] not in te._ancestry(conn, live_room):
            return miller, "The miller is away from the mill just now."
    return miller, ""


def _is_own_county(conn, pid, county_id) -> bool:
    """True when `pid` holds the county court soke of `county_id`."""
    if not pid or not county_id:
        return False
    lord_cid, _fort_id = mc._county_soke(conn, county_id)
    if lord_cid:
        return lord_cid == pid
    lord2, _tid, _is_pl, _liege = je._county_lord(conn, county_id)
    return bool(lord2 and lord2 == pid)


def _watched_today(blob: dict, day_ord: int) -> bool:
    mm = (blob or {}).get("mill_measure")
    return isinstance(mm, dict) and int(mm.get("day", -1)) == int(day_ord)


def state_for(conn, pid, structure_id=None, *, locations=None) -> dict:
    """Read-only state for the mill-measure chip: can the lord watch right now, and why not."""
    target = (structure_id or "").strip() or _lord_room(conn, pid, locations=locations)
    place = _mill_place(conn, target)
    if not place:
        return {
            "ok": False,
            "here": False,
            "open": False,
            "can_watch": False,
            "watched_today": False,
            "own_county": False,
            "reason": "There is no mill counter here.",
        }
    today_date, minute, _now_min = _clock(conn)
    day_ord = today_date.toordinal()
    own = _is_own_county(conn, pid, place["county"])
    watched = _watched_today(place["blob"], day_ord)
    miller, shut_reason = _miller_and_open_check(
        conn, place, today_date, minute, day_ord, locations=locations
    )
    miller_out = None
    if miller:
        shown = name_knowledge.perceived_npc(
            conn, pid, miller["cid"], miller["name"], roles=[MILL_ROLE]
        )
        # perceived_npc returns {"known", "name"}: the client wants the NAME string (F22)
        miller_out = {"id": miller["cid"], "cid": miller["cid"],
                      "name": str((shown or {}).get("name") or ""),
                      "known": bool((shown or {}).get("known"))}
    if shut_reason:
        can_watch = False
        open_now = False
        reason = shut_reason
    elif watched:
        can_watch = False
        open_now = True
        reason = "You have already watched the measure here today."
    else:
        can_watch = True
        open_now = True
        reason = ""
    return {
        "ok": True,
        "here": True,
        "open": open_now,
        "can_watch": can_watch,
        "watched_today": watched,
        "own_county": own,
        "structure_id": place["sid"],
        "name": place["name"],
        "subcat": place["subcat"],
        "town": place["town_name"],
        "county_id": place["county"],
        "miller": miller_out,
        "reason": reason,
    }


def watch_measure(conn, pid, structure_id, *, locations=None) -> dict:
    """Watch the miller's measure once per mill per game day.

    Returns plain facts:
      {ok: bool, found: bool, deed: str|None, case: str|None, own_county: bool, reason: str, ...}
    """
    place = _mill_place(conn, structure_id)
    if not place:
        return {
            "ok": False,
            "found": False,
            "deed": None,
            "case": None,
            "own_county": False,
            "reason": "There is no mill counter here.",
        }
    sid = place["sid"]
    county_id = place["county"]
    own = _is_own_county(conn, pid, county_id)
    today_date, minute, now_min = _clock(conn)
    day_ord = today_date.toordinal()

    miller, shut_reason = _miller_and_open_check(
        conn, place, today_date, minute, day_ord, locations=locations
    )
    if shut_reason:
        return {
            "ok": False,
            "found": False,
            "deed": None,
            "case": None,
            "own_county": own,
            "reason": shut_reason,
        }

    # Lazily seed the mill's trade counter first if untouched, then reload the
    # structure blob so `mill_measure` is written beside `shop` without touching
    # `shop`'s four keys (till/stock/week/haggle).
    te.shop_of(conn, sid, lord_cid=pid)
    blob = te._load_blob(conn, sid)
    if _watched_today(blob, day_ord):
        return {
            "ok": False,
            "found": False,
            "deed": None,
            "case": None,
            "own_county": own,
            "reason": "You have already watched the measure here today.",
        }
    blob["mill_measure"] = {"day": int(day_ord)}
    te._save_blob(conn, sid, blob)

    if not county_id:
        return {
            "ok": True,
            "found": False,
            "deed": None,
            "case": None,
            "own_county": own,
            "structure_id": sid,
            "miller_cid": miller["cid"],
            "reason": "The measure is full and honest.",
        }

    deeds.configure(conn)
    je.configure(conn)
    miller_cid = miller["cid"]
    d_int = max(1, int(day_ord))
    week_idx = d_int // 7
    tag = f"w{week_idx}"
    ev_key = f"false_measure_{county_id}_{miller_cid}_{tag}"
    deed_id = f"deed_{ev_key}"
    mark_key = f"market_crime:false_measure:{county_id}:{miller_cid}:w{week_idx}"

    econ_st = te._load_econ(conn)
    marks = econ_st.setdefault("deed_marks", {})

    # One store: if market_crimes.weekly() already minted this miller's
    # false-measure deed for the week, watching finds THAT deed.
    existing_deed = deeds.get(conn, deed_id)
    if existing_deed is not None:
        # The weekly deed outlives the daily latch (towns-m2m6 F2): a lord who already SAW this
        # very deed (his own watch earlier in the week) finds nothing new on a later day; the
        # case is his to settle, and the cooldown mark is not re-stamped. A deed he only HEARD
        # of (or that weekly() minted unseen) is still found, and learned as "saw".
        if deeds.via_of(conn, pid, deed_id) == "saw":
            return {
                "ok": True,
                "found": False,
                "deed": None,
                "case": None,
                "own_county": own,
                "structure_id": sid,
                "miller_cid": miller_cid,
                "already_caught": True,
                "reason": "You have already caught him at his short measure this week.",
            }
        short_weight = True
    elif (
        miller_cid not in mc._filter_alive_non_player(conn, [miller_cid], d_int)
        or mc._is_on_cooldown(marks, miller_cid, d_int)
    ):
        short_weight = False
    else:
        temperament.roll_for(conn, miller_cid, temperament.age_of(conn, miller_cid))
        greed = int((temperament.values_of(conn, miller_cid) or {}).get("greed") or 0)
        chance = mc.false_measure_chance(greed)
        short_weight = (
            chance > 0.0
            and mc.h01("false_measure", county_id, miller_cid, week_idx) < chance
        )

    if not short_weight:
        return {
            "ok": True,
            "found": False,
            "deed": None,
            "case": None,
            "own_county": own,
            "structure_id": sid,
            "miller_cid": miller_cid,
            "reason": "The measure is full and honest.",
        }

    if own:
        res = mc.record_crime(
            conn,
            "false_measure",
            miller_cid,
            county_id,
            d_int,
            tag=tag,
            extra_detail={"structure_id": sid},
        )
        did = res["deed"] if res else None
        case_id = res["case"] if res else None
        if did:
            deeds.record(
                conn,
                "false_measure",
                miller_cid,
                place_id=sid,
                county_id=county_id,
                deed_id=did,
                crime_key="false_measure",
                origin="market",
            )
            deeds.learn(conn, pid, did, "saw", now_min, queue=False)
        if case_id:
            je.mark_lord_told(conn, case_id, now_min)
        marks[mark_key] = d_int
        if did:
            marks[mc._cooldown_mark_key(miller_cid)] = d_int
        econ.save(conn, econ_st)
        return {
            "ok": True,
            "found": True,
            "deed": did,
            "case": case_id,
            "own_county": True,
            "structure_id": sid,
            "miller_cid": miller_cid,
            "reason": "The measure is short; the case is entered on your hall roll.",
        }

    soke_lord, fort_id = mc._county_soke(conn, county_id)
    did = deeds.record(
        conn,
        "false_measure",
        miller_cid,
        victim_id=soke_lord,
        place_id=sid,
        fort_id=fort_id,
        county_id=county_id,
        minute=now_min,
        crime_key="false_measure",
        origin="market",
        deed_id=deed_id,
    )
    if did:
        deeds.learn(conn, pid, did, "saw", now_min, queue=False)
    marks[mark_key] = d_int
    if did:
        marks[mc._cooldown_mark_key(miller_cid)] = d_int
    econ.save(conn, econ_st)
    return {
        "ok": True,
        "found": True,
        "deed": did,
        "case": None,
        "own_county": False,
        "structure_id": sid,
        "miller_cid": miller_cid,
        "reason": "The measure is short; you hold no court in this county.",
    }


def measure_facts(conn, npc_cid, npc_room) -> dict | None:
    """Plain data hook for a miller standing in his own mill (no prompt text)."""
    place = _mill_place(conn, npc_room)
    if not place:
        return None
    miller = _find_miller(conn, place["sid"])
    if not miller or miller["cid"] != npc_cid:
        return None
    today_date, _minute, _now_min = _clock(conn)
    day_ord = today_date.toordinal()
    d_int = max(1, int(day_ord))
    week_idx = d_int // 7
    ev_key = f"false_measure_{place['county']}_{npc_cid}_w{week_idx}"
    deed_id = f"deed_{ev_key}"
    case_id = f"case_{ev_key}"
    deeds.configure(conn)
    je.configure(conn)
    has_deed = deeds.get(conn, deed_id) is not None
    has_case = bool(
        _one(conn, "MATCH (k:CaseNode {id: $id}) RETURN k.id", {"id": case_id})
    )
    return {
        "structure_id": place["sid"],
        "name": place["name"],
        "watched_today": _watched_today(place["blob"], day_ord),
        "deed_id": deed_id if has_deed else None,
        "case_id": case_id if has_case else None,
    }
