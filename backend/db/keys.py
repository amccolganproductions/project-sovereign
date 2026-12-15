"""
keys.py — the ONE store for keys (inn-arrival epic, W2a; plans/inn-arrival.md).

A KEY IS AN ITEM. Until now a key was only a role rule (door_locks.key_holders:
room owners, castle officers, a town building's residents) and the satchel's
"Ring of Household Keys" was flavour. A key is now an ItemNode the holder OWNS
(OWNS_ITEM), minted with value 0 and bonus 'key' and every STRING column — id,
name, bonus, blob — written non-null (Kuzu law #10; null_insert_probe), with

    blob {kind: 'key', unsellable: true, door: [a, b] (sorted room ids),
          room_id, lock_epoch, label, issuer ('inn' | 'office' | 'cut' | ...),
          office?, until_min?, structure_id?, room_name?, booking_id?}

`unsellable` keeps it off every counter (trade_engine._offer_for) and out of
the gift picker (dialogue_actions.giftable_item) until W2c gives keys their own
chips. A key moves by its OWNS_ITEM edge (give) and goes by DETACH DELETE (take).

door_locks.holds_key reads `holders_of_door` beside the role rule: a soul who
carries a key cut for that door at the room's CURRENT lock_epoch holds it.
`lock_epoch` lives in the room LocationNode's blob (default 0; CONNECTS_TO has
no column for it): bump_lock_epoch is a changed lock, and every key cut for an
older epoch opens nothing.

Every mint, move and delete clears the door law's memos (forget_memos): the
key-holder memo (door_locks._KEYS_MEMO, 30 s) and main's floor-doors memo
(main._FLOOR_DOORS_MEMO, ten game minutes) — read through sys.modules, never by
importing main (main imports half the backend; this module must not).

THE INN HOOKS (the orchestrator wires them into lodging.rent_at_counter):
  issue_for_bookings(conn, sid, recs)  one key per booked guest chamber
  return_keys(conn, sid, cid=None)     the house takes its keys back
  expire_due(conn, now_min)            noon: a key still in the inn or its
                                       settlement is returned quietly; one
                                       carried OUTSIDE it is left for the theft
                                       lane (W2c), never deleted here
"""
import json
import sys
import uuid

from db import pass_memo

KEY_BONUS = "key"
KEY_KIND = "key"
ISSUER_INN = "inn"
INN_LOCK_DC = 12
GUEST_ROLE = "guest_chamber"


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, params=None):
    r = _rows(conn, q, params)
    return r[0] if r else None


def _blob(raw):
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        b = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return b if isinstance(b, dict) else {}


def _door(a, b):
    return sorted([str(a), str(b)])


def is_key(item):
    """True for a key: an item dict (bonus 'key', or a key blob) or a blob
    (dict or JSON string)."""
    if isinstance(item, dict) and ("bonus" in item or "blob" in item) \
            and item.get("kind") != KEY_KIND:
        return item.get("bonus") == KEY_BONUS \
            or _blob(item.get("blob")).get("kind") == KEY_KIND
    return _blob(item).get("kind") == KEY_KIND


# The earliest minute at which an inn key's lease can next run out (noon), so
# world_clock.advance asks expire_due only when one can: None = not known
# (scan on the next ask). Every key change drops it (forget_memos).
_LEASE_MEMO = {"next": None, "at": 0}
LEASE_RECHECK_MIN = 60     # a lapsed key left out of town is looked at again hourly
GEN = [0]                  # bumped by every forget_memos: the store changed


def forget_memos():
    """Drop every memo a key change makes stale: door_locks' key-holder memo,
    main's floor-doors memo (if main is loaded — never imported here) and the
    next lease end (expire_due's gate). GEN counts the changes, for readers
    that memoise on the store (key_deeds' unnoticed-ring peek)."""
    _LEASE_MEMO["next"] = None
    GEN[0] += 1
    try:
        from db import door_locks
        door_locks.forget_keys()
    except Exception as exc:
        print(f"[keys] key memo not cleared: {exc}")
    for name in ("main", "__main__"):
        mod = sys.modules.get(name)
        memo = getattr(mod, "_FLOOR_DOORS_MEMO", None) if mod is not None else None
        if isinstance(memo, dict):
            memo.clear()


# ---------------------------------------------------------------------------
# the lock's epoch (a changed lock kills every older key)
# ---------------------------------------------------------------------------

def lock_epoch(conn, room_id):
    """The current lock epoch of a room (its LocationNode blob; default 0). A LOCKED THING
    (cases C2: a treasury chest or a strongbox, an ItemNode whose keys carry room_id = the
    item's id) keeps its OWN epoch on its blob, so every key reader (is_live, _valid,
    holders_of_door) judges a re-keyed chest's keys the same way the chest does."""
    if not room_id:
        return 0
    row = _one(conn, "MATCH (r:LocationNode {id: $id}) RETURN r.blob", {"id": room_id})
    if not row:
        row = _one(conn, "MATCH (i:ItemNode {id: $id}) RETURN i.blob", {"id": room_id})
    try:
        return int(_blob(row[0] if row else None).get("lock_epoch") or 0)
    except (TypeError, ValueError):
        return 0


def bump_lock_epoch(conn, room_id):
    """The lock is changed: the room's epoch goes up by one and every key cut
    for an older epoch opens nothing. The blob is read FRESH immediately before
    the write and only `lock_epoch` is set. -> the new epoch (None: no room)."""
    row = _one(conn, "MATCH (r:LocationNode {id: $id}) RETURN r.blob", {"id": room_id})
    if not row:
        return None
    blob = _blob(row[0])
    try:
        cur = int(blob.get("lock_epoch") or 0)
    except (TypeError, ValueError):
        cur = 0
    blob["lock_epoch"] = cur + 1
    conn.execute("MATCH (r:LocationNode {id: $id}) SET r.blob = $b",
                 {"id": room_id, "b": json.dumps(blob)})
    forget_memos()
    return cur + 1


# ---------------------------------------------------------------------------
# the store
# ---------------------------------------------------------------------------

def mint_key(conn, holder_cid, a, b, *, room_id, label, issuer, **extra):
    """Cut a key for the door between rooms `a` and `b` (the lock of `room_id`,
    at its current epoch) and put it in `holder_cid`'s hands. `extra` keys
    (office, until_min, structure_id, room_name, booking_id, issued_min ...)
    ride in the blob; a None is left out. -> the key's item id, or None when
    the holder does not exist (no orphan item is ever made)."""
    if not holder_cid or not a or not b or not room_id:
        return None
    if not _one(conn, "MATCH (c:Character {id: $c}) RETURN c.id", {"c": holder_cid}):
        return None
    name = str(label or "A key")
    blob = {"kind": KEY_KIND, "unsellable": True, "door": _door(a, b),
            "room_id": str(room_id), "lock_epoch": lock_epoch(conn, room_id),
            "label": name, "issuer": str(issuer or "")}
    for k, v in extra.items():
        if v is not None:
            blob[k] = v
    kid = f"key_{uuid.uuid4().hex[:12]}"
    # Every STRING column non-null (Kuzu law #10): id, name, bonus, blob.
    conn.execute("CREATE (i:ItemNode {id: $id, name: $name, value: 0, bonus: 'key', blob: $blob})",
                 {"id": kid, "name": name, "blob": json.dumps(blob)})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"c": holder_cid, "i": kid})
    forget_memos()
    return kid


@pass_memo.memo("keys.all", r"ItemNode|OWNS_ITEM|\.blob\b")
def _all_keys_memo(conn, needle):
    q = ("MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode) WHERE i.bonus = 'key' "
         + ("AND i.blob CONTAINS $n " if needle else "")
         + "RETURN c.id, i.id, i.name, i.blob ORDER BY i.id, c.id")
    out = []
    for cid, kid, name, raw in _rows(conn, q, {"n": needle} if needle else None):
        if _blob(raw).get("kind") == KEY_KIND:
            out.append((cid, kid, name or "", raw))
    return out


def _all_keys(conn, needle=None):
    """[(holder_cid, key_id, name, blob)] of every key in the world (optionally
    only those whose blob contains `needle`), by key id."""
    return [(cid, kid, name, _blob(raw)) for cid, kid, name, raw in _all_keys_memo(conn, needle or "")]


def keys_of(conn, cid):
    """[{id, name, blob}] — the keys this soul carries, by id."""
    if not cid:
        return []
    out = []
    for kid, name, raw in _rows(
            conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
                  "WHERE i.bonus = 'key' RETURN i.id, i.name, i.blob ORDER BY i.id",
            {"c": cid}):
        b = _blob(raw)
        if b.get("kind") == KEY_KIND:
            out.append({"id": kid, "name": name or "", "blob": b})
    return out


def _valid(conn, blob, epochs):
    rid = blob.get("room_id")
    if rid not in epochs:
        epochs[rid] = lock_epoch(conn, rid)
    try:
        return int(blob.get("lock_epoch") or 0) == epochs[rid]
    except (TypeError, ValueError):
        return False


def holders_of_door(conn, a, b):
    """The cids who CARRY a key to the door between `a` and `b`, cut for the
    room's current lock epoch (an older key opens nothing)."""
    if not a or not b or a == b:
        return set()
    door = _door(a, b)
    out, epochs = set(), {}
    for cid, _kid, _name, blob in _all_keys(conn, needle=door[0]):
        if blob.get("door") == door and _valid(conn, blob, epochs):
            out.add(cid)
    return out


def holder_of(conn, key_id):
    row = _one(conn, "MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
                     "RETURN c.id ORDER BY c.id", {"i": key_id})
    return row[0] if row else None


def give(conn, key_id, to_cid):
    """Move a key into `to_cid`'s hands (its OWNS_ITEM edge, directed deletes).
    -> True when it moved."""
    if not key_id or not to_cid:
        return False
    if not _one(conn, "MATCH (i:ItemNode {id: $i}) WHERE i.bonus = 'key' RETURN i.id",
                {"i": key_id}):
        return False
    if not _one(conn, "MATCH (c:Character {id: $c}) RETURN c.id", {"c": to_cid}):
        return False
    conn.execute("MATCH (c:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r",
                 {"i": key_id})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"c": to_cid, "i": key_id})
    forget_memos()
    return True


def take(conn, key_id):
    """The key is gone (handed back, broken): DETACH DELETE, so no OWNS_ITEM or
    ITEM_AT edge is left to refuse the delete. -> True when one went."""
    if not key_id:
        return False
    if not _one(conn, "MATCH (i:ItemNode {id: $i}) WHERE i.bonus = 'key' RETURN i.id",
                {"i": key_id}):
        return False
    conn.execute("MATCH (i:ItemNode {id: $i}) WHERE i.bonus = 'key' DETACH DELETE i",
                 {"i": key_id})
    forget_memos()
    return True


def _set_blob(conn, key_id, blob):
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                 {"i": key_id, "b": json.dumps(blob)})


# ---------------------------------------------------------------------------
# the inn
# ---------------------------------------------------------------------------

def is_inn_blob(blob):
    """Is a Structure blob a drinking house's (alehouse, inn, coaching inn,
    great tavern)? Pure — venues.venue_of would WRITE an old inn's keys."""
    from db import venues
    b = _blob(blob)
    return b.get("venue_kind") in venues.PROFILES \
        or venues.kind_for_subcategory(b.get("charter_subcategory")) is not None


def is_inn_structure(conn, structure_id):
    if not structure_id:
        return False
    row = _one(conn, "MATCH (s:LocationNode {id: $s}) RETURN s.type, s.blob",
               {"s": structure_id})
    return bool(row and row[0] == "Structure" and is_inn_blob(row[1]))


def chamber_door(conn, structure_id, room_name):
    """(room_id, other_room_id) — a guest chamber of this inn by NAME and the
    door its key turns (its locked door, else its first door to a Room), or
    None (no such chamber, the Common Loft, no door)."""
    row = _one(conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
                     "WHERE r.type = 'Room' AND r.name = $n RETURN r.id, r.blob ORDER BY r.id",
               {"s": structure_id, "n": room_name})
    if not row or _blob(row[1]).get("room_role") != GUEST_ROLE:
        return None
    rid = row[0]
    best = None
    for oid, locked in _rows(
            conn, "MATCH (r:LocationNode {id: $r})-[e:CONNECTS_TO]-(o:LocationNode) "
                  "WHERE o.type = 'Room' RETURN o.id, e.locked ORDER BY o.id",
            {"r": rid}):
        if not oid or oid == rid:
            continue
        if locked:
            return rid, oid
        if best is None:
            best = oid
    return (rid, best) if best else None


def _label_for(room_name):
    nm = str(room_name or "the chamber")
    return f"Key to {nm}" if nm.lower().startswith("the ") else f"Key to the {nm}"


def _anchor_of(conn, structure_id):
    """The place an inn's key may be carried in without being carried OFF:
    the Settlement / Village that holds the inn; for an inn standing alone (a
    Traveler's Inn on the road) its own POI; else the structure itself."""
    cur, first_parent = structure_id, None
    for _ in range(6):
        row = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(n:LocationNode {id: $id}) "
                         "RETURN p.id, p.type ORDER BY p.id LIMIT 1", {"id": cur})
        if not row:
            break
        pid, ptype = row
        if ptype in ("Settlement", "Village"):
            return pid
        if ptype in ("County", "Region", "Fortification"):
            break
        if first_parent is None:
            first_parent = pid
        cur = pid
    return first_parent or structure_id


def _where_is(conn, cid, locations=None):
    """The soul's live node: the locations map given, main's live map if it is
    loaded, else the LOCATED_IN edge."""
    if locations and locations.get(cid):
        return locations.get(cid)
    mod = sys.modules.get("main")
    live = getattr(mod, "character_locations", None) if mod is not None else None
    if isinstance(live, dict) and live.get(cid):
        return live.get(cid)
    row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                     "RETURN l.id ORDER BY l.id", {"c": cid})
    return row[0] if row else None


def _within(conn, node_id, anchor):
    """Is `node_id` the anchor or somewhere inside it (CONTAINS walked up)?"""
    cur = node_id
    for _ in range(10):
        if not cur:
            return False
        if cur == anchor:
            return True
        row = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(n:LocationNode {id: $id}) "
                         "RETURN p.id ORDER BY p.id LIMIT 1", {"id": cur})
        cur = row[0] if row else None
    return False


def _inn_keys(conn, structure_id, cid=None):
    """[(holder, key_id, name, blob)] — the keys this inn issued."""
    out = []
    for holder, kid, name, blob in _all_keys(conn, needle=structure_id):
        if blob.get("issuer") == ISSUER_INN and blob.get("structure_id") == structure_id \
                and (cid is None or holder == cid):
            out.append((holder, kid, name, blob))
    return out


def revoke_unbooked(conn, structure_id, booking_recs, now_min=None, *, locations=None):
    """The house takes back each LIVE key it issued for a chamber that no
    booking holds now — neither one of `booking_recs` nor one live in the
    house's ledger at `now_min` (a room given up at the counter or the dusk
    change, a party moved to the Common Loft, every booking gone) — from a
    holder still in the inn's place (its settlement / village / POI). A key
    carried out of it is left (the theft lane, key_deeds.ride_off); a stolen
    key (stolen_from) is never taken (notice_ring_gone must still find it).
    -> [{key_id, cid, room_name, label}] of the keys taken."""
    from db import lodging
    recs = list(booking_recs or ())
    try:
        recs += lodging.bookings_for(structure_id, now_min, conn=conn)
    except Exception as exc:
        print(f"[keys] ledger read for stale keys skipped: {exc}")
        return []
    booked = {r.get("room_name") for r in recs
              if isinstance(r, dict) and r.get("room_name")
              and r.get("structure_id") in (None, structure_id)}
    out = []
    anchor = None
    epochs = {}
    for holder, kid, name, blob in _inn_keys(conn, structure_id):
        if blob.get("stolen_from") or blob.get("carried_off"):
            continue
        if blob.get("room_name") in booked:
            continue            # issue_for_bookings' own loop judges its holders
        if not _valid(conn, blob, epochs):
            continue            # dead already: it opens nothing
        if anchor is None:
            anchor = _anchor_of(conn, structure_id)
        if not _within(conn, _where_is(conn, holder, locations), anchor):
            continue
        if take(conn, kid):
            out.append({"key_id": kid, "cid": holder,
                        "room_name": blob.get("room_name") or "", "label": name})
    return out


def issue_for_bookings(conn, structure_id, booking_recs, now_min=None, *, locations=None):
    """One key per booked guest chamber (never the Common Loft, a commons with
    no lock): to the booking's renter when he sleeps in it (he is in its
    party), else to its first party member (a companion in her own chamber
    carries hers). Idempotent: a holder who already carries a live key to that
    door has it re-dated to this booking instead of a second one. A key to the
    same door still held by someone OUTSIDE this booking's party (a guest of an
    earlier night) is returned if he is still in the inn's place, and if it has
    left it the keeper changes the lock (bump_lock_epoch) so it opens nothing.
    The keeper locks the door as he hands the key over (a lock a previous guest
    left turned open is turned back). Not an inn: nothing.

    STALE KEYS (FX-A, review RV_A): before any key is cut, a live key of this
    house for a chamber NO booking holds any more (a room switched, a party
    moved to the Common Loft, the last booking cancelled — `booking_recs`
    empty) is taken back from a holder still in the inn's place
    (revoke_unbooked). A key the lord's ring lost to a thief (stolen_from) is
    never the house's to take: it stays in the thief's pocket for
    key_deeds.notice_ring_gone. A key the lord GAVE (given_by) counts as held
    by its giver's party.

    -> [{key_id, cid, room_name, room_id, label, minted}]"""
    from db import lodging
    if not is_inn_structure(conn, structure_id):
        return []
    now = int(now_min) if now_min is not None else lodging.now_abs(conn)
    revoke_unbooked(conn, structure_id, booking_recs, now, locations=locations)
    out = []
    for rec in booking_recs or ():
        if not isinstance(rec, dict):
            continue
        if rec.get("structure_id") not in (None, structure_id):
            continue
        rname = rec.get("room_name")
        if not rname or rname == lodging.LOFT_NAME:
            continue
        found = chamber_door(conn, structure_id, rname)
        if not found:
            continue
        room_id, other = found
        party = [c for c in (rec.get("party") or []) if c]
        renter = rec.get("renter_cid")
        if not party and renter:
            party = [renter]
        if not party:
            continue
        holder = renter if renter in party else party[0]
        door = _door(room_id, other)
        epoch = lock_epoch(conn, room_id)
        # the door's keys as they stand
        bumped = False
        for kh, kid, _nm, kb in _all_keys(conn, needle=door[0]):
            if kb.get("door") != door:
                continue
            if int(kb.get("lock_epoch") or 0) != epoch:
                continue            # dead already
            if kh in party or (kb.get("given_by") and kb.get("given_by") in party):
                continue            # this booking's own (a shared room; one he handed on)
            if kb.get("stolen_from"):
                continue            # a thief's: the house never knew it went (notice_ring_gone)
            if kb.get("issuer") != ISSUER_INN:
                continue            # not the house's to take back (W2b/W2c)
            if _within(conn, _where_is(conn, kh, locations), _anchor_of(conn, structure_id)):
                take(conn, kid)     # an earlier guest's key, handed back
            elif not bumped:
                # ridden off with: the keeper has the lock changed
                epoch = bump_lock_epoch(conn, room_id) or epoch
                bumped = True
        mine = None
        for k in keys_of(conn, holder):
            kb = k["blob"]
            if kb.get("door") == door and int(kb.get("lock_epoch") or 0) == epoch:
                mine = k
                break
        label = _label_for(rname)
        if mine is not None:
            kb = dict(mine["blob"])
            kb.update({"booking_id": rec.get("id") or kb.get("booking_id") or "",
                       "until_min": int(rec.get("until_min") or now),
                       "structure_id": structure_id, "room_name": rname})
            _set_blob(conn, mine["id"], kb)
            forget_memos()
            out.append({"key_id": mine["id"], "cid": holder, "room_name": rname,
                        "room_id": room_id, "label": mine["name"] or label, "minted": False})
        else:
            kid = mint_key(conn, holder, room_id, other, room_id=room_id, label=label,
                           issuer=ISSUER_INN, structure_id=structure_id, room_name=rname,
                           booking_id=rec.get("id") or "",
                           until_min=int(rec.get("until_min") or now), issued_min=now)
            if not kid:
                continue
            out.append({"key_id": kid, "cid": holder, "room_name": rname,
                        "room_id": room_id, "label": label, "minted": True})
        # the keeper turns the lock as he hands the key over
        try:
            from db import door_state as _ds
            if _ds.lock_unlocked(conn, room_id, other):
                _ds.set_lock(conn, room_id, other, False, holder, now)
                forget_memos()
        except Exception as exc:
            print(f"[keys] lock not turned for {rname}: {exc}")
    return out


def return_keys(conn, structure_id, cid=None):
    """The house takes back the keys it issued (all, or `cid`'s only): each is
    deleted. -> [{key_id, cid, room_name, label}]"""
    out = []
    for holder, kid, name, blob in _inn_keys(conn, structure_id, cid):
        if take(conn, kid):
            out.append({"key_id": kid, "cid": holder,
                        "room_name": blob.get("room_name") or "", "label": name})
    return out


def expire_due(conn, now_min, *, locations=None):
    """Noon: every inn key whose lease has run out (until_min <= now_min).
    A key re-dated by a live booking that still houses its holder in that room
    is moved to that booking's end instead. A key still held inside the inn's
    place (its settlement / village, or its own POI) is returned QUIETLY
    (deleted) and listed for the caller to narrate; one carried OUTSIDE it is
    left where it is, for the theft lane (W2c) — never deleted here.

    A STOLEN key (stolen_from: the lord's ring, cut in a crowd) is never
    deleted here (FX-A): notice_ring_gone must still find it in the thief's
    pocket; the lease simply lapses on it.

    -> [{key_id, cid, room_name, structure_id, label}] of the keys returned."""
    from db import lodging
    now = int(now_min)
    out = []
    anchors = {}
    ends = []               # the lease ends still ahead (the next ask's gate)
    lingering = False       # a lapsed key left where it is (out of town)
    for holder, kid, name, blob in _all_keys(conn, needle=ISSUER_INN):
        if blob.get("issuer") != ISSUER_INN:
            continue
        if blob.get("stolen_from"):
            continue
        try:
            until = int(blob.get("until_min"))
        except (TypeError, ValueError):
            continue
        if until > now:
            ends.append(until)
            continue
        sid = blob.get("structure_id")
        rname = blob.get("room_name")
        live = [b for b in lodging.bookings_for(sid, now, conn=conn)
                if b.get("room_name") == rname
                and holder in (b.get("party") or [b.get("renter_cid")])] if sid else []
        if live:
            nb = dict(blob)
            nb["until_min"] = max(int(b.get("until_min") or now) for b in live)
            nb["booking_id"] = live[-1].get("id") or nb.get("booking_id") or ""
            _set_blob(conn, kid, nb)
            ends.append(int(nb["until_min"]))
            continue
        if sid not in anchors:
            anchors[sid] = _anchor_of(conn, sid) if sid else None
        if anchors[sid] and _within(conn, _where_is(conn, holder, locations), anchors[sid]):
            if take(conn, kid):
                out.append({"key_id": kid, "cid": holder, "room_name": rname or "",
                            "structure_id": sid, "label": name})
                continue
        lingering = True
    if out:
        forget_memos()
    # the gate for the next ask (lease_due): the nearest lease end ahead, and
    # within the hour again while a lapsed key is still out
    if lingering:
        ends.append(now + LEASE_RECHECK_MIN)
    # (a day at most: a store swapped under the memo is looked at again by then)
    _LEASE_MEMO["next"] = min(ends + [now + 1440])
    _LEASE_MEMO["at"] = now
    return out


def lease_due(now_min):
    """May an inn key's lease have run out by `now_min`? False only while the
    memo (set by expire_due, dropped by every key change) says the nearest
    lease end is still ahead — world_clock then skips the world-wide key scan.
    A clock that went BACK (a save restored) always asks again."""
    nxt = _LEASE_MEMO.get("next")
    if nxt is None:
        return True
    now = int(now_min)
    return now >= nxt or now < int(_LEASE_MEMO.get("at") or 0)


# ---------------------------------------------------------------------------
# the boot migration: inn guest chambers get their locks
# ---------------------------------------------------------------------------

def ensure_inn_chamber_locks(conn):
    """Every inn guest chamber's door carries an iron lock (locked=true,
    lock_dc=12), as poi_generator now writes them. Idempotent: a chamber whose
    door already carries a lock is left alone. The lock is stamped on ONE
    direction, the edge INTO the chamber (the castle and gaol convention);
    door_locks reads it undirected. -> how many doors were stamped."""
    n = 0
    inn_of = {}
    for sid, sraw, rid, rraw in _rows(
            conn,
            "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
            "WHERE s.type = 'Structure' AND r.type = 'Room' AND r.blob CONTAINS $role "
            "RETURN s.id, s.blob, r.id, r.blob ORDER BY s.id, r.id", {"role": GUEST_ROLE}):
        if _blob(rraw).get("room_role") != GUEST_ROLE:
            continue
        if sid not in inn_of:
            inn_of[sid] = is_inn_blob(sraw)
        if not inn_of[sid]:
            continue
        nbrs = {}
        for oid, oraw, locked in _rows(
                conn,
                "MATCH (o:LocationNode)-[e:CONNECTS_TO]-(r:LocationNode {id: $r}) "
                "WHERE o.type = 'Room' RETURN o.id, o.blob, e.locked ORDER BY o.id",
                {"r": rid}):
            if not oid or oid == rid:
                continue
            cur = nbrs.setdefault(oid, {"locked": False,
                                        "role": _blob(oraw).get("room_role") or ""})
            cur["locked"] = cur["locked"] or bool(locked)
        for oid, info in sorted(nbrs.items()):
            if info["locked"] or info["role"] == GUEST_ROLE:
                continue
            into = _one(conn, "MATCH (o:LocationNode {id: $o})-[e:CONNECTS_TO]->"
                              "(r:LocationNode {id: $r}) RETURN count(e)", {"o": oid, "r": rid})
            a, b = (oid, rid) if into and int(into[0] or 0) > 0 else (rid, oid)
            conn.execute("MATCH (a:LocationNode {id: $a})-[e:CONNECTS_TO]->"
                         "(b:LocationNode {id: $b}) SET e.locked = true, e.lock_dc = $dc",
                         {"a": a, "b": b, "dc": INN_LOCK_DC})
            n += 1
    if n:
        try:
            from db import door_locks
            door_locks._LOCK_MEMO.clear()
            door_locks._GEO.clear()
            door_locks._INN_ROOM_MEMO.clear()
        except Exception:
            pass
        forget_memos()
    return n
