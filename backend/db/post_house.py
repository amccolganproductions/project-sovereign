"""THE POST HOUSE AS A PLACE (Living Towns, town services II).

Every town keeps a Post House (settlement_charter: subcategory "Post House"; two Postmasters,
one keeps the counter and one rides; its ground room is the "Sorting Hall", role `post_hall`,
the town's mail nook, with a Counter and a Writing Desk). Until now a letter the lord wrote
left from his HOME SEAT's nook wherever he stood (post_engine.place_of_char) and mail to him
waited at that keep. This module gives the building its three uses, all gated on his LIVE
presence in the post house (the caller passes the live room; nothing here trusts the client):

  WRITE   A letter sealed while he stands in the post house departs from THAT TOWN: it is
          minted with `from_place` = the town and lies in the town's nook, so the ordinary
          dispatch (post_engine._dispatch_all, midnight, the town's postmaster's hand) rides it
          and a recipient near the town gets it sooner than from a far seat. Only when the town
          has a rider to send (post_engine._rider_for); an unmanned house leaves it as before.
  COLLECT The postmaster hands over the letters lying in THIS house: the mail in the town's nook
          (post_engine.post_nook(town), state queued) and what lies on his writing desk when that
          desk stands in this town (delivered_room). Mail in a nook elsewhere, or on a desk in a
          keep days away, is not handed over: the lord must be where it lies (review 2026-11-12).
          They go to his hand exactly as post_engine.gather_desk leaves
          them (OWNS_ITEM + delivered_hand), so the Letters window reads them as held.
  HIRE    A rider at once: a letter he left in this house's nook that has farther to go is
          dispatched NOW (post_engine._dispatch_rider), not at the midnight round. The fee is
          paid to the postmaster's own purse (purse.transfer, a real payee) before the rider
          leaves, and refunded if the road is shut.

No schema, no new state: a letter is the ItemNode it always was.
"""
import json
import math

from db import purse
try:
    from db import workplace as _wp
except ImportError:
    _wp = None

POST_HOUSE_SUBCAT = "Post House"
POSTMASTER_ROLE = "Postmaster"
RIDER_FEE_BASE = 6           # pence: the postmaster's rider, any road
RIDER_FEE_PER_DAY = 4        # pence more for each day the road takes


def _pe():
    from db import post_engine
    return post_engine


def _rows(conn, query, params=None):
    return _pe()._rows(conn, query, params)


def _one(conn, query, params=None):
    return _pe()._one(conn, query, params)


# ---------------------------------------------------------------------------
# Where is the post house, who keeps it
# ---------------------------------------------------------------------------

def house_at(conn, loc_id):
    """The post house the lord stands in: {structure_id, town_id, town_name, name} when `loc_id` is
    the Structure itself or a Room of a Structure whose charter subcategory is "Post House" and that
    stands in a Settlement or Village; else None. The Structure is found by CONTAINS (a Room's
    LOCATED_IN does not nest, Kuzu law 3)."""
    if not loc_id:
        return None
    from db import town_services as ts
    sid, blob, _ltype, _name = ts._structure_of(conn, loc_id)
    if not sid or blob.get("charter_subcategory") != POST_HOUSE_SUBCAT:
        return None
    up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $s}) "
                    "WHERE p.type IN ['Settlement', 'Village'] "
                    "RETURN p.id, coalesce(p.name, '') ORDER BY p.id LIMIT 1", {"s": sid})
    if not up:
        return None
    row = _one(conn, "MATCH (s:LocationNode {id: $s}) RETURN coalesce(s.name, '')", {"s": sid})
    return {"structure_id": sid, "town_id": up[0], "town_name": up[1],
            "name": (row[0] if row else "") or "the post house"}


def postmaster_of(conn, structure_id):
    """The living Postmaster of the house, lowest id: WORKS_AT first, else LOCATED_IN on
    the Structure or in a room of it (Kuzu law 3). None when nobody keeps it."""
    if _wp is not None:
        for w in _wp.workers_at(conn, structure_id):
            if POSTMASTER_ROLE in (w.get("roles") or ()):
                return w["id"]
    row = _one(conn, "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) "
                     "WHERE coalesce(c.is_dead, false) = false AND $r IN c.roles "
                     "RETURN c.id ORDER BY c.id LIMIT 1",
               {"s": structure_id, "r": POSTMASTER_ROLE})
    if row:
        return row[0]
    for pattern in ("(s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode)",
                    "(s:LocationNode {id: $s})-[:CONTAINS]->(:LocationNode)"
                    "-[:CONTAINS]->(r:LocationNode)"):
        row = _one(conn, f"MATCH {pattern}<-[:LOCATED_IN]-(c:Character) "
                         "WHERE coalesce(c.is_dead, false) = false AND $r IN c.roles "
                         "RETURN c.id ORDER BY c.id LIMIT 1",
                   {"s": structure_id, "r": POSTMASTER_ROLE})
        if row:
            return row[0]
    return None


def closed_word(conn, structure_id, keeper):
    """A sentence when the counter is shut (the household abed, or the faith's holy day), else ''."""
    import world_clock
    from db import trade_engine
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if row and row[0] is not None:
        d = row[0].date() if hasattr(row[0], "date") else row[0]
        minute = 480 if row[1] is None else int(row[1])
        if world_clock.household_night(d, minute):
            return "The post house is shut for the night."
    shut = trade_engine._holy_shut(conn, {"subcat": POST_HOUSE_SUBCAT, "master": {"cid": keeper},
                                          "structure_id": structure_id,
                                          "name": POST_HOUSE_SUBCAT})
    return shut or ""


def counter_of(conn, loc_id):
    """(house dict, postmaster cid) when the post house at `loc_id` has a postmaster at its counter
    and the counter is open, else (None, reason)."""
    house = house_at(conn, loc_id)
    if not house:
        return None, "You are not at a post house."
    keeper = postmaster_of(conn, house["structure_id"])
    if not keeper:
        return None, "No postmaster keeps the counter."
    shut = closed_word(conn, house["structure_id"], keeper)
    if shut:
        return None, shut
    return {**house, "keeper": keeper}, ""


# ---------------------------------------------------------------------------
# WRITE: where a letter written here departs from
# ---------------------------------------------------------------------------

def pen_town(conn, pid, room_id):
    """The town id a letter the lord seals in `room_id` departs from, or None (it departs from his
    seat, as ever). Only inside a post house whose town has a rider to send; the lord himself must
    be the one standing there (the caller passes his live room)."""
    house = house_at(conn, room_id)
    if not house:
        return None
    pe = _pe()
    try:
        if pe._rider_for(conn, house["town_id"], pe._travelling(conn)) is None:
            return None
    except Exception as exc:
        print(f"[post-house] rider check skipped: {exc}")
        return None
    return house["town_id"]


# ---------------------------------------------------------------------------
# COLLECT
# ---------------------------------------------------------------------------

def waiting_for(conn, pid, town_id):
    """The letters addressed to the lord that lie in THIS town's post house: [letter dicts], oldest
    first. (a) queued mail lying in the town's nook (post_engine.post_nook(town_id)) - whether it
    was written here for his seat or arrived for him; not held, not an unwritten draft; (b)
    delivered_room mail on his writing desk when that desk stands in this town. Mail lying in a
    nook elsewhere, or on a desk in a keep days away (or shut up in a siege), is not the
    postmaster's to hand over: the lord must be where it lies (review 2026-11-12). A returned
    letter is left to post_engine._collect (it settles blackmail and escrow)."""
    pe = _pe()
    now = pe._now_abs(conn)
    nook = pe.post_nook(conn, town_id) if town_id else None
    desk = None
    try:
        desk = pe.desk_room_of(conn, pid)
    except Exception:
        desk = None
    if desk and town_id and not _one(
            conn, "MATCH (p:LocationNode {id: $t})-[:CONTAINS]->(:LocationNode)"
                  "-[:CONTAINS]->(r:LocationNode {id: $r}) RETURN r.id",
            {"t": town_id, "r": desk}):
        desk = None                           # his desk is in some other place
    out = []
    for l in sorted(pe.all_letters(conn), key=lambda x: (x.get("sent_minute", 0), x["id"])):
        if pe._delivery_target(l) != pid or l.get("returned"):
            continue      # a returned letter has its own settling (post_engine._collect)
        st = l.get("state")
        if st == "queued":
            if pe._held(l, now) or pe.unwritten(conn, l):
                continue
            at = _one(conn, "MATCH (i:ItemNode {id: $i})-[:ITEM_AT]->(r:LocationNode) RETURN r.id",
                      {"i": l["id"]})
            if not nook or not at or at[0] != nook:
                continue                      # not lying in THIS house's nook
            out.append(l)
        elif st == "delivered_room" and desk and l.get("drop_room") == desk:
            at = _one(conn, "MATCH (i:ItemNode {id: $i})-[:ITEM_AT]->(r:LocationNode) RETURN r.id",
                      {"i": l["id"]})
            if at and at[0] == desk:
                out.append(l)
    return out


def collect(conn, pid, room_id):
    """The postmaster hands the lord his waiting letters. -> {"ok", "reason", "ids", "count"}.
    Refused (nothing moved) outside a post house, with no postmaster at an open counter, or with
    nothing waiting."""
    house, why = counter_of(conn, room_id)
    if not house:
        return {"ok": False, "reason": why, "ids": [], "count": 0}
    pe = _pe()
    mine = waiting_for(conn, pid, house["town_id"])
    if not mine:
        return {"ok": False, "reason": "There is nothing waiting for you.", "ids": [], "count": 0}
    slots = max(0, pe.CARRIED_LETTER_CAP - len(pe.carried_letters(conn, pid)))
    if slots <= 0:
        return {"ok": False, "reason": f"Your satchel already holds {pe.CARRIED_LETTER_CAP} letters — store some at your desk first.", "ids": [], "count": 0}
    ids = []
    for l in mine[:slots]:
        pe._give_item(conn, l["id"], pid)
        pe.set_state(conn, l, "delivered_hand", drop_room="")
        ids.append(l["id"])
    return {"ok": True, "reason": "", "ids": ids, "count": len(ids), "town": house["town_name"]}


# ---------------------------------------------------------------------------
# HIRE A RIDER
# ---------------------------------------------------------------------------

def outbox(conn, pid, town_id):
    """The lord's letters lying in this town's nook that have farther to go:
    [{"letter_id", "to_cid", "to_name", "to_place", "sent_minute"}], oldest first."""
    pe = _pe()
    now = pe._now_abs(conn)
    nook = pe.post_nook(conn, town_id)
    out = []
    if not nook:
        return out
    for l in sorted(pe.all_letters(conn), key=lambda x: (x.get("sent_minute", 0), x["id"])):
        if l.get("sender_cid") != pid or l.get("state") != "queued" or l.get("returned"):
            continue
        if l.get("from_place") != town_id:
            continue
        tp = l.get("to_place") or ""
        if not tp or tp == town_id:
            continue
        if pe._held(l, now) or pe.unwritten(conn, l):
            continue
        at = _one(conn, "MATCH (i:ItemNode {id: $i})-[:ITEM_AT]->(r:LocationNode) RETURN r.id",
                  {"i": l["id"]})
        if not at or at[0] != nook:
            continue
        out.append({"letter_id": l["id"], "to_cid": l.get("recipient_cid", ""),
                    "to_name": pe._name_of(conn, l.get("recipient_cid", "")),
                    "to_place": tp, "sent_minute": int(l.get("sent_minute") or 0)})
    return out


def rider_fee(town_id, to_place):
    """(pence, whole days on the road) for a rider from `town_id` to `to_place`. No mounted route
    known = next door: the base fee, no days."""
    wall = _pe()._road_wall_minutes(town_id, to_place)
    days = int(math.ceil((wall or 0) / 1440.0))
    return RIDER_FEE_BASE + RIDER_FEE_PER_DAY * days, days


def hire_rider(conn, pid, room_id, letter_id):
    """A rider for one letter, at once. -> {"ok", "reason", "paid", "days", "rider"}. Refused with
    nothing paid and nothing moved: outside a post house, counter shut or unkept, not his letter /
    not lying in this house's nook / nowhere farther to go, a leaguer on either road, no rider at
    home or all MAX_RIDERS_WORLD in the saddle, a post_run already out of this town (its rider is
    on the road), or a purse that cannot meet the fee."""
    house, why = counter_of(conn, room_id)
    if not house:
        return {"ok": False, "reason": why}
    pe = _pe()
    town = house["town_id"]
    mine = {o["letter_id"]: o for o in outbox(conn, pid, town)}
    if letter_id not in mine:
        return {"ok": False, "reason": "That letter is not lying here, or has nowhere to ride."}
    letter = pe.load_letter(conn, letter_id)
    if letter is None:
        return {"ok": False, "reason": "That letter is gone."}
    to_place = letter.get("to_place") or ""
    try:
        from db import war_leaguer
        if war_leaguer.place_locked(conn, town) or war_leaguer.place_locked(conn, to_place):
            return {"ok": False, "reason": "The roads are closed to the walls; no rider will go."}
    except Exception:
        pass
    runs = pe._post_runs(conn)
    if any(j.get("post_home") == town for j in runs):
        return {"ok": False, "reason": "The postmaster's rider is out on the road already."}
    if len([j for j in runs if j.get("kind") == "post_run"]) >= pe.MAX_RIDERS_WORLD:
        return {"ok": False, "reason": "Every rider of the post is in the saddle."}
    rider = pe._rider_for(conn, town, pe._travelling(conn))
    if rider is None:
        return {"ok": False, "reason": "There is no rider at home to send."}
    fee, days = rider_fee(town, to_place)
    if purse.balance(conn, (purse.CHAR, pid)) < fee:
        return {"ok": False, "reason": f"A rider costs {fee}d, and your purse is short."}
    keeper = house["keeper"]
    moved = purse.transfer(conn, (purse.CHAR, pid), (purse.CHAR, keeper), fee, "a rider hired at the post house")
    if moved != fee:
        return {"ok": False, "reason": "The postmaster could not take your coin."}
    now = pe._now_abs(conn)
    events = []
    pe._dispatch_rider(conn, town, to_place, rider, [letter], now, events, trip_tag=f"h{now % 1440}")
    after = pe.load_letter(conn, letter_id) or {}
    st_after = after.get("state")
    rode = st_after == "in_transit"
    # The rider NEVER SET OUT only when the letter still lies queued where it began: the one case
    # the fee goes back. A letter the road has taken in any way - lost or purloined on a plot
    # hazard, slipped or returned at a closed border, gone on in transit, hopped to its
    # neighbour - is a rider who rode: the coin is the postmaster's, and the counter says nothing
    # of what became of the letter (review 2026-11-12: a refund and "could not set out" told the
    # lord of a secret interception at the counter).
    never_set_out = st_after == "queued" and after.get("from_place") != to_place
    if never_set_out:
        # the road would not take it (a closed leaguer, no trip): the fee goes back
        purse.transfer(conn, (purse.CHAR, keeper), (purse.CHAR, pid), fee, "a rider's fee returned")
        return {"ok": False, "reason": "The rider could not set out; your coin is returned."}
    return {"ok": True, "reason": "", "paid": fee, "days": days, "rider": rider,
            "to_name": mine[letter_id]["to_name"], "rode": bool(rode)}


def state_for(conn, pid, room_id):
    """What the post house offers the lord now, for the client's panel: {"here", "open", "reason",
    "town", "waiting": n, "outbox": [{letter_id, to_name, fee, days}], "purse"}. here=False outside
    a post house (nothing else is read)."""
    house = house_at(conn, room_id)
    if not house:
        return {"here": False}
    pe = _pe()
    keeper = postmaster_of(conn, house["structure_id"])
    shut = closed_word(conn, house["structure_id"], keeper) if keeper else ""
    out = {"here": True, "town": house["town_name"], "open": bool(keeper) and not shut,
           "reason": ("No postmaster keeps the counter." if not keeper else shut),
           "waiting": len(waiting_for(conn, pid, house["town_id"])), "outbox": [],
           "purse": int(purse.balance(conn, (purse.CHAR, pid)))}
    for o in outbox(conn, pid, house["town_id"]):
        fee, days = rider_fee(house["town_id"], o["to_place"])
        out["outbox"].append({"letter_id": o["letter_id"], "to_name": o["to_name"],
                              "fee": fee, "days": days})
    return out
