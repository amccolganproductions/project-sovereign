"""Take ship - the lord's passage from one active port to another (towns M2/P4, 2026-11-13).

The lord stands INSIDE the Docks of an active port (sea_lanes.ports(): a City, or a county with a
built harbour, on true sea) with the dockmaster there. He chooses another port in the same waters
(sea_lanes.same_waters); the fare is paid, per head per sailing day, by the lord to the dockmaster's
purse (the dockmaster stands in for the shipmaster until shipmasters are souls: who pays whom,
purse.transfer, never coin vanishing); and the voyage is an ordinary v2 party journey row
(mode "ship", by_sea True) cut by sea_lanes.itinerary, ticking through journey_runtime.advance_party
exactly like a merchant cog does. Port to port only: no land+sea stitching, no horses aboard (a lord
who lands rides out again as any lord can).

What this module owns:
  options(conn, pid, ...)   - the panel's facts: the gate (inside the Docks, an active port, the
                              dockmaster present, not already afloat) and the destinations with
                              sailing days and the fare for his party; a refusal carries a plain
                              reason, never a silent empty list.
  embark(conn, pid, dest)   - re-checks the gate, moves the fare, registers the journey row.
  roll_sea_risk(conn, j,..) - a PASSENGER ship's storm and pirates, on the neighbours' odds
                              (cogs._storm_prob, PIRATE_PROB, sea_lanes.cove_seas) but never the
                              cog's death of its master and never a coin that vanishes into nothing
                              but the road's own sink (travel_events._spend).

No LLM text lives here. Anything the dockmaster must SAY is the caller's: options() hands back the
plain facts (port, fare, destinations, the reason a passage is refused) for a prompt or a panel.
"""
import json
import math
import zlib

from db import econ_catalog as ec
from db import purse, sea_lanes

MODE = "ship"
# One shilling a head for every sailing day (board aboard is in it: the ship's sacks are laid in
# at the quay, so the party never forages at sea). Silver pence.
FARE_PER_HEAD_DAY = 12
DECK_STRUCT_ID = "loc_travel_deck"        # travel_api.ensure_deck makes them, as ensure_camp does
DECK_ROOM_ID = "loc_travel_deck_room"
SUBCATEGORY = "Docks"
# A ship does not leave the quay in the dark: boarded after DUSK or before WAKE it sails at first light.
WAKE_MINUTE = 6 * 60
DUSK_MINUTE = 20 * 60

class SeaLine(str):
    """A line of the sea's own news (a storm, a wreck, pirates): an ordinary string to every reader
    that prints it, with the KIND the client reads (`storm` | `ashore` | `pirates`) instead of
    guessing it from the sentence. tick_engine and travel_api lift the kinds out of a tick's event
    list into a `sea_news` field."""
    kind = ""

    def __new__(cls, text, kind):
        o = super().__new__(cls, text)
        o.kind = kind
        return o


def sea_news(events):
    """[{"kind", "text"}] for every SeaLine in an event list (the client's flags for the sea's news)."""
    return [{"kind": e.kind, "text": str(e)} for e in (events or ()) if isinstance(e, SeaLine)]


STORM_DELAY_MIN = 1440      # a storm that only holds the ship: a day lost
STORM_ASHORE_SHARE = 0.25   # of storms, this share is the worse roll: cast ashore
PIRATE_TAKES = 3            # pirates take a third of the coin the lord carries (cogs._pirate_cog's share)


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, params=None):
    res = conn.execute(q, params or {})
    return res.get_next() if res.has_next() else None


def _loads(raw):
    if not raw:
        return {}
    try:
        v = json.loads(raw) if isinstance(raw, str) else raw
        return v if isinstance(v, dict) else {}
    except (TypeError, ValueError):
        return {}


def refusal(reason, message, **extra):
    out = {"ok": False, "reason": reason, "message": message}
    out.update(extra)
    return out


def player_id(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1")
    return row[0] if row else None


def lord_spot(conn, pid):
    """The node the lord stands at: the live room map first (what the tiers move him on), else his
    LOCATED_IN edge - the rule the shop gate reads (trade_api._lord_spot)."""
    try:
        import tick_engine
        loc = (tick_engine._get_locations() or {}).get(pid) if tick_engine._get_locations else None
        if loc:
            return loc
    except Exception:
        pass
    row = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                     "RETURN l.id ORDER BY l.id LIMIT 1", {"id": pid})
    return row[0] if row else None


def _ancestry(conn, node_id, max_hops=8):
    chain, cur = [], node_id
    while cur and cur not in chain and len(chain) < max_hops:
        chain.append(cur)
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
                        "RETURN p.id ORDER BY p.id LIMIT 1", {"id": cur})
        cur = up[0] if up else None
    return chain


def docks_at(conn, spot):
    """The Docks structure the lord stands in at `spot` (the Structure itself or a room it contains)
    as {"structure_id", "name", "settlement_id"}, else None."""
    if not spot:
        return None
    for node in _ancestry(conn, spot):
        row = _one(conn, "MATCH (n:LocationNode {id: $id}) WHERE n.type = 'Structure' "
                         "RETURN n.name, n.blob", {"id": node})
        if not row:
            continue
        blob = _loads(row[1])
        if (blob.get("charter_subcategory") or "") != SUBCATEGORY:
            continue
        sid = blob.get("parent_settlement_id")
        if not sid:
            up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(n:LocationNode {id: $id}) "
                            "RETURN p.id ORDER BY p.id LIMIT 1", {"id": node})
            sid = up[0] if up else None
        return {"structure_id": node, "name": row[0], "settlement_id": sid}
    return None


def _structure_docks(conn, structure_id):
    row = _one(conn, "MATCH (n:LocationNode {id: $id}) WHERE n.type = 'Structure' "
                     "RETURN n.name, n.blob", {"id": structure_id})
    if not row:
        return None
    blob = _loads(row[1])
    if (blob.get("charter_subcategory") or "") != SUBCATEGORY:
        return None
    sid = blob.get("parent_settlement_id")
    if not sid:
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(n:LocationNode {id: $id}) "
                        "RETURN p.id ORDER BY p.id LIMIT 1", {"id": structure_id})
        sid = up[0] if up else None
    return {"structure_id": structure_id, "name": row[0], "settlement_id": sid}


def why_not_a_port(conn, sid):
    """The plain reason a settlement offers no passage: its own words, for the panel."""
    if sid in sea_lanes.potential_ports(conn):
        return ("No ship calls here yet: the county has no harbour built, and only a City or a "
                "harbour town is a port.")
    return ("These are river or lake docks, not a seaport: no ship that crosses the sea ever "
            "ties up here.")


def _name_of(conn, node_id):
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": node_id})
    return (row[0] if row else None) or node_id


def _char_name(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})
    return (row[0] if row else None) or cid


def _game_clock(conn):
    """(date, minute-of-day) from GameState."""
    import datetime
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    d, t = (row[0], row[1]) if row else (None, None)
    return (d or datetime.date(1066, 1, 1)), (480 if t is None else int(t) % 1440)


def party_of(conn, pid, settlement_id):
    """Who sails with him: the escort he arrived with that still stands at his side
    (travel_api._return_escort, the one store of 'who is travelling with the lord') PLUS any soul
    following him now who stands in the port (below), as
    {"companions": [cid], "knights": [cid], "guards": [cid]}. Empty when he has none - the
    muster law (`not_at_seat`) belongs to the land planner, never to a quay."""
    out = {"companions": [], "knights": [], "guards": []}
    try:
        import travel_api
        esc = travel_api._return_escort(pid, settlement_id)
    except Exception as exc:
        print(f"[passage] escort unread ({exc})")
        esc = None
    for key in out:
        out[key] = [r[0] for r in ((esc or {}).get(key) or [])]
    # THOSE WHO TRAVEL WITH HIM NOW, not only those of his last trip (F16): a soul who joined him in
    # the port - asked to follow, no last_trip behind her - and stands in the town with him is his
    # company on the quay as surely as one who rode in. idle_engine.player_tails is the one store of
    # "who is on the lord's heels" (town_services.company_of reads it the same way); the live map
    # says who actually STANDS in the port; the law's hold (gaol, stocks), the dead and any soul
    # already on a road of her own are not his to take aboard.
    try:
        import tick_engine
        import travel_api
        from db import idle_engine, journey_runtime
        have = {c for key in out for c in out[key]}
        tails = {c for c in (idle_engine.player_company_cids(pid) or ())
                 if c and c != pid and c not in have}
        if tails:
            tree = travel_api._tree_ids(settlement_id)
            locs = (tick_engine._get_locations() or {}) if tick_engine._get_locations else {}
            away = journey_runtime.travelling_cids(tick_engine._load_journeys())
            free = journey_runtime.company_at_liberty(conn, tails)
            for cid in sorted(tails):
                if cid in away or cid not in free or locs.get(cid) not in tree:
                    continue
                row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
                roles = list(row[0] or []) if row else []
                out["knights" if "Household Knight" in roles else "companions"].append(cid)
    except Exception as exc:
        print(f"[passage] followers unread ({exc})")
    return out


def sailing_wait_minutes(clock_min):
    """Minutes the ship waits at the quay before she sails: none by day, first light after dusk."""
    t = int(clock_min) % 1440
    if WAKE_MINUTE <= t < DUSK_MINUTE:
        return 0
    return (WAKE_MINUTE - t) % 1440


def eta_wall_minutes(legs, depart_clock_min, wait=0):
    """Wall minutes from `depart_clock_min` to the quay at the far end: the sailing minutes, the
    wait for first light, and at each night's halt the hours to the 06:00 wake (the sails go
    up at once - no tents, no horses: travel_model.eta_wall_minutes' rhythm without them)."""
    t = int(depart_clock_min) + int(wait)
    for i, leg in enumerate(legs or []):
        t += int(round(float(leg["m1"]) - float(leg["m0"])))
        if i < len(legs) - 1:
            t += (WAKE_MINUTE - t) % 1440 or 1440
    return t - int(depart_clock_min)


def quote(conn, src_sid, dst_sid, heads):
    """The sailing to `dst_sid`: {"itinerary", "days", "minutes", "fare"} or None."""
    itin = sea_lanes.itinerary(conn, src_sid, dst_sid)
    if not itin:
        return None
    days = max(1, len(itin.get("legs") or []))
    return {"itinerary": itin, "days": days, "minutes": int(itin["riding_minutes"]),
            "fare": FARE_PER_HEAD_DAY * days * max(1, int(heads))}


def _journey_afloat(conn, pid):
    from db.schedule_model import _journey_of
    return _journey_of(conn, pid)


def _gate(conn, pid, structure_id=None, spot=None):
    """The gate every passage passes: (None, ctx) when open, else (refusal, ctx). ctx carries what
    was learned on the way (the docks, the port, the master) so a panel can show the facts of a
    refusal."""
    ctx = {"docks": None, "port": None, "master": None}
    if not pid:
        return refusal("no_player", "There is no lord to take ship."), ctx
    docks = _structure_docks(conn, structure_id) if structure_id else docks_at(conn, spot or lord_spot(conn, pid))
    if docks is None:
        return refusal("not_in_docks", "You must be inside the Docks to take ship."), ctx
    ctx["docks"] = docks
    # He must STAND in it, whatever building the client names (the shop gate's rule: the server
    # never takes the client's word for where he is).
    here = docks_at(conn, spot or lord_spot(conn, pid))
    if here is None or here["structure_id"] != docks["structure_id"]:
        return refusal("not_in_docks", "You must be inside the Docks to take ship."), ctx
    sid = docks["settlement_id"]
    ctx["port"] = {"id": sid, "name": _name_of(conn, sid)}
    try:
        from db import war_field, war_leaguer
        if war_field.travel_refused(conn):
            return refusal("captive", "You are held for ransom. No ship is yours until it is paid."), ctx
        # PLAN_SALLY S1e: shut BY PLACE - the port inside a besieged enclosure (the town stage; never the castle
        # stage's open town), not by county; the besieger's own lord is never shut in. A fortless siege: open.
        if war_leaguer.siege_exit(conn, docks["structure_id"], None):   # the Docks, not the town node (no bailey false-shut)
            return refusal("besieged", "The harbour is shut and the gates are barred."), ctx
    except Exception:
        pass
    if sid not in sea_lanes.ports(conn):
        return refusal("not_a_port", why_not_a_port(conn, sid)), ctx
    from db import trade_engine
    master = trade_engine._master_of(conn, docks["structure_id"], SUBCATEGORY)
    if not master:
        return refusal("no_dockmaster", "The dockmaster is not here to take your fare."), ctx
    ctx["master"] = master
    if _journey_afloat(conn, pid) is not None:
        return refusal("on_the_road", "You are already on a journey."), ctx
    try:
        import travel_api
        if travel_api._load_pending() is not None:
            return refusal("pending_exists", "A journey already stands planned - cancel it first."), ctx
    except Exception:
        pass
    try:
        if trade_engine.carried_lots(conn, pid):
            return refusal("carrying_lots", "There is no room aboard for the lots you carry - sell them "
                                            "first."), ctx
    except Exception:
        pass
    return None, ctx


def _besieged_port(conn, sid):
    """(PLAN_SALLY D8 by sea) Does a live siege hold port `sid` inside its lines against him (not the besieger)?"""
    try:
        from db import war_leaguer as wl
        live = wl._live_sieges(conn)
        st = wl.we._load_state(conn) if live else None
        return any(wl.in_enclosure(conn, w, sg, sid, st) and wl.siege_side(conn, w, det, sg, fort) != "attacker"
                   for w, det, sg, fort in live)
    except Exception:
        return False


def _master_view(conn, pid, master):
    """The dockmaster as `pid` may name him: his own name only once `pid` knows
    it (`name_knowledge.knows_name`), else 'the dockmaster'."""
    if not master:
        return None
    known = False
    if pid:
        try:
            from db import name_knowledge
            known = bool(name_knowledge.knows_name(conn, pid, master["cid"]))
        except Exception:
            known = False
    return {
        "id": master["cid"],
        "name": master["name"] if known else "the dockmaster",
        "known": known,
    }


def options(conn, pid=None, structure_id=None, spot=None):
    """The Take-ship panel's facts. Always a dict: {"ok": bool, "reason", "message", "port",
    "master", "party", "gold", "fare_per_head_day", "destinations": [...]}. `ok` False carries the
    plain reason and no destinations."""
    pid = pid or player_id(conn)
    refused, ctx = _gate(conn, pid, structure_id, spot)
    out = {"ok": refused is None, "reason": None, "message": None,
           "structure_id": (ctx["docks"] or {}).get("structure_id"),
           "port": ctx["port"], "fare_per_head_day": FARE_PER_HEAD_DAY,
           "master": _master_view(conn, pid, ctx["master"]),
           "party": {"companions": [], "knights": [], "guards": [], "size": 1},
           "gold": 0, "destinations": []}
    if refused:
        out.update(reason=refused["reason"], message=refused["message"])
        return out
    sid = ctx["port"]["id"]
    party = party_of(conn, pid, sid)
    size = 1 + len(party["companions"]) + len(party["knights"]) + len(party["guards"])
    gold = purse.balance(conn, ("char", pid))
    out["party"] = dict(party, size=size)
    out["gold"] = gold
    ports = sea_lanes.ports(conn)
    for dst in sorted(ports):
        if dst == sid or not sea_lanes.same_waters(conn, sid, dst) or _besieged_port(conn, dst):
            continue
        q = quote(conn, sid, dst, size)
        if q is None:
            continue
        out["destinations"].append({
            "id": dst, "name": _name_of(conn, dst), "rank": ports[dst].get("rank"),
            "county": ports[dst].get("county"), "days": q["days"], "minutes": q["minutes"],
            "fare": q["fare"], "can_afford": gold >= q["fare"]})
    out["destinations"].sort(key=lambda d: (d["days"], d["minutes"], d["id"]))
    if not out["destinations"]:
        out.update(ok=False, reason="no_destinations",
                   message="No other port lies on these waters.")
    return out


def embark(conn, pid, dest_sid, structure_id=None, spot=None, ride_with=None, now_min=None):
    """Take ship from the Docks he stands in to `dest_sid`. Returns {"ok": True, ...} or a refusal
    dict (nothing moved). Everything is checked BEFORE a penny moves; the fare moves lord ->
    dockmaster in ONE purse.transfer, and a registration that fails after it hands it back."""
    pid = pid or player_id(conn)
    refused, ctx = _gate(conn, pid, structure_id, spot)
    if refused:
        return refused
    src = ctx["port"]["id"]
    ports = sea_lanes.ports(conn)
    if not dest_sid or dest_sid == src:
        return refusal("no_destination", "Choose a port to sail for.")
    if dest_sid not in ports:
        return refusal("dest_not_a_port", f"{_name_of(conn, dest_sid)} is not a port any ship calls at.")
    if not sea_lanes.same_waters(conn, src, dest_sid):
        return refusal("other_waters", "No ship from here sails to those waters.")
    if _besieged_port(conn, dest_sid):
        return refusal("besieged_in", "The leaguer's lines lie closed round that harbour.")

    avail = party_of(conn, pid, src)
    if ride_with is None:
        party = avail
    else:
        want = set(ride_with)
        party = {k: [c for c in avail[k] if c in want] for k in avail}
        if want - {c for k in avail for c in avail[k]}:
            return refusal("not_in_party", "Only those who stand with you may take ship with you.")
    heads = 1 + sum(len(v) for v in party.values())
    q = quote(conn, src, dest_sid, heads)
    if q is None:
        return refusal("no_passage", "No ship can make that passage.")
    fare = q["fare"]
    gold = purse.balance(conn, ("char", pid))
    if gold < fare:
        return refusal("no_coin", f"The fare is {fare} pence; your purse holds {gold}.",
                       fare=fare, gold=gold)

    master = ctx["master"]
    date, clock = _game_clock(conn)
    if now_min is not None:
        clock = int(now_min) % 1440
    day_ord = date.toordinal()
    itin = q["itinerary"]
    legs = itin["legs"]
    wait = sailing_wait_minutes(clock)
    trip_id = (f"trip_{pid[:8]}_{day_ord}_"
               f"{zlib.crc32(f'{src}|{dest_sid}|{clock}'.encode()) & 0xFFFFFFFF:08x}")
    try:
        from db.travel_model import title_tier
        tier = title_tier(conn, pid)
    except Exception:
        tier = 1
    name_row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": pid})
    stores = heads * len(legs)        # the ship's sacks, laid in at the quay and in the fare
    row = {
        "char_id": pid, "char_name": (name_row[0] if name_row else None) or "The lord",
        "from": src, "to": dest_sid,
        "path": itin["path"],
        "node_path": list(itin.get("node_path") or []),
        "sea_nodes": list(itin.get("sea_nodes") or []),
        "leg_counties": list(itin.get("leg_counties") or []),
        "minutes_total": int(itin["minutes_total"]), "minutes_done": 0,
        "is_player": True, "v": 2, "kind": "party", "by_sea": True,
        "trip_id": trip_id, "mode": MODE, "tier": tier, "via": None,
        "route_pref": "fastest", "depart_day": day_ord,
        "tolls": [], "borders": [],
        # The wall minute she casts off (boarding + the wait for first light): what a wreck's
        # "time at sea" is measured from (tick_engine._player_arrival).
        "sails_abs": day_ord * 1440 + clock + wait,
        "party": {"leader": pid, "companions": list(party["companions"]),
                  "knights": list(party["knights"]), "guards": list(party["guards"]),
                  "wounded": [], "carriage": False},
        "provisions": stores, "provision_cap": stores,
        "itinerary": legs, "leg_index": 0, "state": "riding", "auto": False,
        "pending_event": None, "delay_min": wait, "resolved": [],
        # The voyage row is SELF-SUFFICIENT (a save mid-voyage reloads it whole): where he boarded,
        # what he paid and to whom, so nothing is read back from a place that may have changed.
        "passage": {"docks": ctx["docks"]["structure_id"], "port": src,
                    "master": master["cid"], "fare": fare, "heads": heads,
                    "per_head_day": FARE_PER_HEAD_DAY, "days": q["days"]},
    }

    moved = purse.transfer(conn, (purse.CHAR, pid), (purse.CHAR, master["cid"]), fare,
                           "passage by sea")
    if moved != fare:
        return refusal("no_coin", "The dockmaster could not take your fare.", fare=fare, gold=gold)

    import tick_engine
    _parley_closed = False
    try:
        _depart_effects(conn, pid, row, now_min=day_ord * 1440 + clock,
                        left_out=sorted({c for v in avail.values() for c in v}
                                        - {c for v in party.values() for c in v}))
        from db import departure as _dep_em
        _boarding = [c for v in party.values() for c in v]
        _td_em = _dep_em.teardown_player_scene(
            conn, pid, note=_dep_em.DEPART_NOTE_EMBARK,
            bank=False, party=_boarding)
        _parley_closed = bool(_td_em.get("parley_closed"))
        tick_engine.register_journey(row)
    except Exception as exc:
        # Nothing may be left paid and unsailed.
        purse.transfer(conn, (purse.CHAR, master["cid"]), (purse.CHAR, pid), fare, "passage refunded",
                       partial=True)
        print(f"[passage] embark failed after the fare moved, refunded: {exc}")
        return refusal("embark_failed", "The ship could not sail; your fare is returned.")

    horses_left, is_own_county = [], False
    try:
        from db import sites as _sites_p, stables as _st_p
        _held = set(_sites_p.counties_held(conn, pid) or ())
        _p_county, _p_anc = _st_p._county_and_ancestors(conn, src)
        is_own_county = bool((_p_county and _p_county in _held) or (_p_anc & _held))
        horses_left = _st_p.leave_at_port(
            conn, pid, src, today_ord=day_ord, free_home_return=is_own_county)
    except Exception as exc:
        print(f"[passage] leave_at_port skipped: {exc}")

    to_name = _name_of(conn, dest_sid)
    try:
        import player_api
        player_api._write_player_memory(
            pid, f"Took ship at {ctx['port']['name']} for {to_name} with "
                 f"{heads - 1} in company.", loc_id=src, dedup_key=f"{trip_id}_depart")
    except Exception as exc:
        print(f"[passage] departure journal skipped: {exc}")
    mview = _master_view(conn, pid, master)
    return {"ok": True, "trip_id": trip_id, "fare": fare, "paid_to": master["cid"],
            "paid_to_name": mview["name"] if mview else "the dockmaster", "heads": heads,
            "horses_left": horses_left, "free_home_return": is_own_county,
            "journey": {"to": dest_sid, "to_name": to_name, "days": q["days"],
                        "minutes_total": row["minutes_total"], "mode": MODE,
                        "party_size": heads, "provisions": stores,
                        "sails_in_minutes": wait},
            "wall_minutes": eta_wall_minutes(legs, clock, wait),
            "parley_closed": _parley_closed}


def _depart_effects(conn, pid, row, now_min, left_out=()):
    """What set-out does when the lord leaves a place with his company (travel_api.travel_set_out),
    for a party that leaves by the quay. Each best-effort: a quay is no reason to refuse a sailing.

    LOCATIONS: the land set-out writes NOTHING to anyone's LOCATED_IN or to the live room map (it
    only registers the row; the party's places are the tick's and the arrival's), so the quay does
    the same: the company's anchors stay where they were until arrive_party moves them whole.
    `left_out` are the company who stand with him but did not take ship (the lord's own choice,
    ride_with): like a set-out's left-behind they hand back any inn's key they carry
    (key_deeds.return_left_behind) rather than keep it in a town with nobody to answer for it."""
    try:
        import travel_api as ta
    except Exception:
        return
    if left_out:
        try:
            from db import key_deeds as _kd_lb
            _kd_lb.return_left_behind(conn, list(left_out))
        except Exception as exc:
            print(f"[passage] left-behind inn keys not returned: {exc}")
    company = []
    try:
        company = list(ta._trip_company(row))
    except Exception as exc:
        print(f"[passage] company unread: {exc}")
    try:
        ta._send_left_behind_home(row, pid)
    except Exception as exc:
        print(f"[passage] left-behind company not sent home: {exc}")
    try:
        from db import key_deeds
        key_deeds.ride_off(conn, pid, company, row.get("to"), now_min)
    except Exception as exc:
        print(f"[passage] carried-off keys skipped: {exc}")
    try:
        from db import drama_engine, idle_engine
        idle_engine.bank_all_live(conn, drama_engine.now_abs(conn))
    except Exception as exc:
        print(f"[passage] bars not banked on leaving: {exc}")
    try:
        ta._prestaff_destination(row.get("to"), "setting out by sea")
    except Exception as exc:
        print(f"[passage] destination not prestaffed: {exc}")


# ---------------------------------------------------------------------------
# Risk at sea, for a passenger
# ---------------------------------------------------------------------------

def _leg_seas(j):
    legs = j.get("itinerary") or []
    idx = max(0, min(len(legs) - 1, int(j.get("leg_index", 0) or 0))) if legs else 0
    leg = legs[idx] if legs else {}
    sea_node = leg.get("sea_node") or ((j.get("sea_nodes") or [None])[0])
    return list(leg.get("sea_nodes") or ([sea_node] if sea_node else [])), sea_node


def _nearest_coast(conn, j, sea_node):
    """The coastal Town/City nearest the ship's position, on the ship's own waters."""
    from db.journey_runtime import party_frac
    from position_model import road_point_at
    try:
        x, y = road_point_at(j.get("path") or [], party_frac(j))
    except Exception:
        x, y = None, None
    comp = sea_lanes.component_of(conn, sea_node) if sea_node else None
    best = None
    for sid, info in sorted(sea_lanes.potential_ports(conn).items()):
        if comp is not None and info.get("component") != comp:
            continue
        d = math.hypot(float(info["x"]) - x, float(info["y"]) - y) if x is not None else 0.0
        if best is None or d < best[0]:
            best = (d, sid)
    return best[1] if best else None


def roll_on_sailing(conn, j, events, clock_end_min, remaining):
    """THE ONE DOOR of the lord's sea risk: journey_runtime.advance_party calls it at the moment a
    ship is about to consume sailing minutes (a wall minute actually spent under way), so EVERY path
    that advances a voyage - the tick, skip and autopilot, the talk on deck - is covered, and no roll
    is ever made while she is tied up at the quay before first sailing, halted for the night
    (advance_party returns before it), or still serving a delay (it comes AFTER the delay is eaten).
    One roll per calendar day, marked on the row (`sea_risk_day`, which saves with the voyage); a
    probe's `force_*` flags roll at once. The calendar day is the one the sailing minute falls on:
    the clock's date at the stride's end, less a day when the stride began before midnight.

    Returns what roll_sea_risk returns ('ashore' | 'delayed' | 'pirated' | None). A delay it adds
    lands in `delay_min` and is eaten by the loop that called it, so no later write overwrites it."""
    forced = bool(j.get("force_storm") or j.get("force_pirates") or j.get("force_ashore"))
    try:
        date, _m = _game_clock(conn)
        day = date.toordinal() + math.floor((float(clock_end_min) - float(remaining)) / 1440.0)
    except Exception:
        return None
    if j.get("sea_risk_day") == day and not forced:
        return None
    j["sea_risk_day"] = day
    risk = roll_sea_risk(conn, j, day, events)
    for f in ("force_storm", "force_pirates", "force_ashore"):
        j.pop(f, None)
    return risk


def roll_sea_risk(conn, j, day_ord, events=None):
    """Roll one sailing day's storm and pirates for a PASSENGER ship (the lord's own `mode ship`
    journey row). Returns 'ashore' | 'delayed' | 'pirated' | None. Keyed-hash dice (ec.h01), never
    `random`; the same storm odds and cove seas the cogs read, but not cogs._roll_sea_risk, which
    drowns the shipmaster and robs a cargo, never a purse.

      * storm, the mild roll: a day's delay where the ship lies;
      * storm, the worse roll: cast ashore at the nearest coastal town of these waters, the whole
        party wounded (journey_runtime.arrive_party's wound path, on landing - non-lethal by
        construction: health never falls below 15), the voyage ended there. NEVER a death;
      * pirates, in a sea the cove touches (sea_lanes.cove_seas): a third of the coin the lord
        carries is taken, and it goes where the road's robbers' takings go (travel_events._spend).

    MUTATES `j`; the caller persists. `j['force_storm']`, `j['force_ashore']`, `j['force_pirates']`
    force the roll for a probe, as the cogs' own flags do."""
    from db import cogs
    ev = events if events is not None else []
    trip_id = str(j.get("trip_id") or "")
    seas, sea_node = _leg_seas(j)
    day_ord = int(day_ord)

    if j.get("force_storm") or ec.h01(f"pax_storm|{trip_id}|{day_ord}") < cogs._storm_prob(day_ord):
        worse = bool(j.get("force_ashore")) or \
            ec.h01(f"pax_storm_worse|{trip_id}|{day_ord}") < STORM_ASHORE_SHARE
        if worse:
            shore = _nearest_coast(conn, j, sea_node)
            if shore:
                party = j.setdefault("party", {})
                from db.journey_runtime import party_cids
                party["wounded"] = list(dict.fromkeys(list(party.get("wounded") or []) + party_cids(j)))
                j["cast_ashore"] = True
                j["wrecked_bound_for"] = j.get("to")
                j["to"] = shore
                ev.append(SeaLine("A storm drives the ship onto the coast near "
                                  f"{_name_of(conn, shore)}. Everyone aboard is hurt, but alive.", "ashore"))
                return "ashore"
        j["delay_min"] = round(float(j.get("delay_min", 0) or 0) + STORM_DELAY_MIN, 1)
        ev.append(SeaLine("A storm catches the ship and she runs before it; a day is lost.", "storm"))
        return "delayed"

    coves = sea_lanes.cove_seas(conn)
    in_cove = bool(j.get("force_pirates")) or any(s in coves for s in seas if s)
    if in_cove and (bool(j.get("force_pirates"))
                    or ec.h01(f"pax_pirate|{trip_id}|{day_ord}") < float(cogs.PIRATE_PROB)):
        leader = (j.get("party") or {}).get("leader") or j.get("char_id")
        carried = purse.balance(conn, (purse.CHAR, leader))
        take = carried // PIRATE_TAKES
        if take > 0:
            from db import finance_model, travel_events
            travel_events._spend(conn, leader, take)     # the road's own sink for a robber's takings
            j["pirated_day"] = day_ord
            j["pirated_take"] = int(j.get("pirated_take", 0) or 0) + take
            ev.append(SeaLine(f"Pirates out of a hidden cove board the ship and take "
                              f"{finance_model.fmt_lsd(take)} from your purse.", "pirates"))
            return "pirated"
    return None
