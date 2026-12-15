"""Player/NPC-set door state (The Stage M2), layered over door_locks'
computed truth.

door_locks stays the ORACLE — a door with no one's hand on it is still a
pure function of the clock and the household. This store holds only what a
hand truly did: a bolt thrown, a door drawn shut, a door held open. Kept in
GameState.door_state JSON (the pose_store pattern), keyed on DERIVED room
pairs — `structure_id|plan_key` — never raw loc_ uuids, because interior
resets DETACH-DELETE every Room and re-mint ids; the structure id and the
plan key survive the regeneration.

States and their lifetimes:
  bolted    — by the player: until drawn back (or anyone passes the door
              from its side — you cannot walk through wood without drawing
              the bolt on your side of it; move_engine clears it).
              by an NPC: lazily expires at the next 06:00 — the household
              unbolts at dawn. That single rule IS the servant autonomy.
  shut      — a rhythm-open door someone drew to; expires at next 06:00.
  held_open — expires after 45 minutes (the door_locks grant echo).

THE LOCK IS A SECOND, INDEPENDENT STATE on the same entry (the doors epic's
door law, 2026-09-28). A door that HAS an iron lock (CONNECTS_TO.locked,
door_locks.has_lock) is LOCKED by default; a key-holder's unlock writes
`entry["lock"] = {"state": "unlocked", ...}` (persistent, no `until`) and
locking it again removes that. A locked door can also be barred, so the two
never share a field: the leaf/bar keeps the old top-level `state`/`side`/
`until` fields — an entry written before the lock existed IS already a bar in
this shape, so there is nothing to migrate — and the lock rides beside it.
Clearing or expiring the leaf never touches the lock.

A bar thrown by an NPC also lapses when nobody is left on its side
(lift_orphan_bars, run by the castle pass): you cannot hold a bar from inside
a room you have walked out of.

Precedence when read (door_locks.door_status): iron > bolted > held_open >
night-bar > shut > the computed rhythm. (held_open over the INFERRED
night-bar since 2026-09-28: a hand that just opened a sleeper's chamber
opened it; a thrown bar still beats it.)
"""
import json

GRANT_MINUTES = 45

_KEY_CACHE = {}


def ensure_column(conn):
    if conn is not None and conn.__dict__.get("_sov_ddl_door_state"):
        return
    try:
        conn.execute("ALTER TABLE GameState ADD door_state STRING DEFAULT ''")
        print("Added GameState.door_state column.")
    except Exception:
        pass
    if conn is not None:
        conn.__dict__["_sov_ddl_door_state"] = True


def _room_key(conn, room_id):
    """`structure_id|plan_key` (or name+level when a house plan carries no
    key) — stable across interior regeneration. Cached per process."""
    hit = _KEY_CACHE.get(room_id)
    if hit:
        return hit
    try:
        res = conn.execute(
            "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $id}) "
            "WHERE s.type = 'Structure' "
            "RETURN s.id, r.blob, r.name, r.z_level LIMIT 1", {"id": room_id})
        if res.has_next():
            sid, blob, name, z = res.get_next()
            if isinstance(blob, str):
                try:
                    blob = json.loads(blob)
                except ValueError:
                    blob = {}
            pk = (blob or {}).get("plan_key") or f"{name}+{z}"
            key = f"{sid}|{pk}"
            if len(_KEY_CACHE) > 4096:
                _KEY_CACHE.clear()
            _KEY_CACHE[room_id] = key
            return key
    except Exception:
        pass
    return f"?|{room_id}"


def door_key(conn, room_a, room_b):
    ka, kb = sorted((_room_key(conn, room_a), _room_key(conn, room_b)))
    return f"{ka}||{kb}"


def _load(conn):
    try:
        res = conn.execute("MATCH (g:GameState) RETURN g.door_state")
        if res.has_next():
            raw = res.get_next()[0]
            return json.loads(raw) if raw else {}
    except Exception:
        pass
    return {}


def _save(conn, states):
    try:
        conn.execute("MATCH (g:GameState) SET g.door_state = $s",
                     {"s": json.dumps(states)})
    except Exception as exc:
        print(f"[door_state] save skipped: {exc}")


# The leaf/bar's own fields — everything on an entry except the lock.
# room_bar too (Carbon review 11-15): a lifted room bar must leave no
# {"room_bar": True} tombstone that _trim can never evict.
_LEAF_FIELDS = ("state", "by", "side", "side_id", "minute", "until",
                "room_bar")

# Bounded: a keep holds a few dozen doors, a town a few more; a runaway map is
# a bug. Only lapsed and short-lived states are ever dropped to make room —
# a persistent bar or a lock state is a hand's real work and is never lost
# (the old cap of 64 threw away EVERYTHING past it that had an `until`).
CAP = 256


def _leaf_live(entry, now_min):
    """True when the entry carries a leaf/bar state that has not lapsed."""
    if not entry or not entry.get("state"):
        return False
    until = entry.get("until")
    return until is None or until > now_min


def _strip_leaf(entry):
    """The entry with its leaf/bar removed — the lock (if any) survives."""
    return {k: v for k, v in (entry or {}).items() if k not in _LEAF_FIELDS}


def peek(conn, room_a, room_b, now_min, states=None):
    """The live leaf/bar entry for this door, or None — a PURE read (no lazy
    expiry write), for door_locks' perceptual and passage reads. `states`
    lets a caller that reads many doors load the overlay once."""
    if states is None:
        states = _load(conn)
    entry = states.get(door_key(conn, room_a, room_b))
    return entry if _leaf_live(entry, now_min) else None


def get(conn, room_a, room_b, now_min):
    """The live overlay entry for this door, or None. Lazily expires the
    leaf/bar (the lock state, if any, is kept). An entry holding only a lock
    state has no leaf and reads None here — see lock_unlocked."""
    states = _load(conn)
    key = door_key(conn, room_a, room_b)
    entry = states.get(key)
    if not entry:
        return None
    if entry.get("state") and not _leaf_live(entry, now_min):
        rest = _strip_leaf(entry)
        if rest:
            states[key] = rest
        else:
            states.pop(key, None)
        _save(conn, states)
        return None
    if not entry.get("state"):
        return None
    return entry


def _trim(states, now_min):
    """Keep the store under CAP: lapsed leaves first, then the oldest
    short-lived ones (a drawn door, a held door, an NPC's bar). A persistent
    bar and every lock state are never dropped."""
    if len(states) <= CAP:
        return states
    out = {}
    for k, v in states.items():
        if v.get("state") and not _leaf_live(v, now_min):
            v = _strip_leaf(v)
        if v:
            out[k] = v
    if len(out) <= CAP:
        return out
    doomed = sorted((v.get("minute") or 0, k) for k, v in out.items()
                    if v.get("state") and v.get("until") is not None)
    for _m, k in doomed:
        if len(out) <= CAP:
            break
        rest = _strip_leaf(out[k])
        if rest:
            out[k] = rest
        else:
            out.pop(k, None)
    return out


def set_state(conn, room_a, room_b, state, by_cid, side_room, now_min,
              until=None, room_bar=False):
    states = _trim(_load(conn), now_min)
    key = door_key(conn, room_a, room_b)
    entry = _strip_leaf(states.get(key))   # the lock state rides along
    entry.update({
        "state": state, "by": by_cid,
        "side": _room_key(conn, side_room) if side_room else None,
        # The room id the hand stood in — lift_orphan_bars' only way back
        # from a key to a room (a regenerated interior re-mints ids, and then
        # an NPC's bar simply lapses, which is right for a rebuilt keep).
        "side_id": side_room or None,
        "minute": now_min, "until": until})
    # A ROOM BAR (the player's bar-all, thrown from his side even at a door
    # whose own bar_side is the far room): lifted when he leaves the room.
    if room_bar:
        entry["room_bar"] = True
    else:
        entry.pop("room_bar", None)
    states[key] = entry
    _save(conn, states)


def clear(conn, room_a, room_b):
    """Lift the leaf/bar on this door. Its lock state is untouched."""
    states = _load(conn)
    key = door_key(conn, room_a, room_b)
    entry = states.get(key)
    if entry is None:
        return
    rest = _strip_leaf(entry)
    if rest:
        states[key] = rest
    else:
        states.pop(key, None)
    _save(conn, states)


def clear_into(conn, room_id):
    """Lift every bolt/shut whose HOME SIDE is this room — the sleeper who
    rises to a knock draws their own bar. Locks stay as they are."""
    states = _load(conn)
    rk = _room_key(conn, room_id)
    doomed = [k for k, v in states.items()
              if v.get("side") == rk and v.get("state") in ("bolted", "shut")]
    for k in doomed:
        rest = _strip_leaf(states[k])
        if rest:
            states[k] = rest
        else:
            states.pop(k, None)
    if doomed:
        _save(conn, states)


# --- the iron lock's state (door law, 2026-09-28) --------------------------

def lock_unlocked(conn, room_a, room_b, states=None):
    """True when a key-holder has turned this door's lock open. A lock is
    LOCKED unless this says otherwise (door_locks.lock_engaged). Pure."""
    if states is None:
        states = _load(conn)
    entry = states.get(door_key(conn, room_a, room_b)) or {}
    return (entry.get("lock") or {}).get("state") == "unlocked"


def set_lock(conn, room_a, room_b, unlocked, by_cid, now_min):
    """Turn the key. `unlocked=True` leaves the lock open until someone locks
    it again (persistent — a lock does not relock itself at dawn);
    `unlocked=False` returns it to its default, locked. Any bar on the door
    is untouched."""
    states = _trim(_load(conn), now_min)
    key = door_key(conn, room_a, room_b)
    entry = dict(states.get(key) or {})
    if unlocked:
        entry["lock"] = {"state": "unlocked", "by": by_cid, "minute": now_min}
    else:
        entry.pop("lock", None)
    if entry:
        states[key] = entry
    else:
        states.pop(key, None)
    _save(conn, states)


def next_dawn(now_min):
    """The absolute minute of the household's next RISING — NPC bolts and
    drawn doors lapse there (the household wakes and the keep breathes
    again). The rising follows the season (room lighting epic): 07:00 at
    midwinter, 05:00 at midsummer; a bare minute-of-day keeps 06:00."""
    import world_clock
    day_start = (now_min // 1440) * 1440
    if now_min < 1440:
        dawn = day_start + 6 * 60
        return dawn if now_min < dawn else dawn + 1440

    def _rise(day):
        return day * 1440 + world_clock.rising(
            world_clock.split_tick(day * 1440)[0])

    day = now_min // 1440
    dawn = _rise(day)
    return dawn if now_min < dawn else _rise(day + 1)


def bolted_against(conn, from_room, to_room, now_min, states=None):
    """True when the door between the rooms is bolted from the FAR side
    (relative to from_room) — wood the walker cannot argue with. A pure read:
    door_locks' passage oracle and door_status must never write."""
    entry = peek(conn, from_room, to_room, now_min, states=states)
    if not entry or entry.get("state") != "bolted":
        return False
    return entry.get("side") != _room_key(conn, from_room)


def lift_room_bars(conn, room_id):
    """Draw every room-bar thrown from `room_id` (the player has left it)."""
    states = _load(conn)
    n = 0
    for k, v in list(states.items()):
        if v.get("room_bar") and v.get("side_id") == room_id:
            rest = _strip_leaf(v)
            if rest:
                states[k] = rest
            else:
                states.pop(k, None)
            n += 1
    if n:
        _save(conn, states)
    return n


def _holder_room(conn, locations, cid):
    """Where the hand that threw a room bar stands: the live map, else (a
    boot's castle pass runs before the lord's own entry is seeded - BC: a
    reload must not unbar his room) his LOCATED_IN edge."""
    room = locations.get(cid)
    if room is None and cid:
        try:
            res = conn.execute(
                "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                "RETURN l.id ORDER BY l.id LIMIT 1", {"id": cid})
            room = res.get_next()[0] if res.has_next() else None
        except Exception:
            room = None
    return room


def lift_orphan_bars(conn, locations, now_min):
    """Draw every NPC bar whose room has emptied. A bar is thrown from INSIDE
    (door_locks.bar_side) and held from inside: whoever walks out of the room
    draws it as they go, whichever of the tick's many movers carried them.
    Only an NPC's bar (it carries a dawn `until`) — the player's own persists
    until drawn, and move_engine draws it as he passes it. An entry written
    before `side_id` existed is left to its dawn."""
    if not locations:
        return 0
    states = _load(conn)
    occupied = set(locations.values())
    lifted = 0
    for k, v in list(states.items()):
        if v.get("state") == "bolted" and v.get("room_bar"):
            # the player's room bar: held while HE stands in that room, by
            # any way he leaves it (travel, teleport, road, a walk)
            if _holder_room(conn, locations, v.get("by")) == v.get("side_id"):
                continue
            rest = _strip_leaf(v)
            if rest:
                states[k] = rest
            else:
                states.pop(k, None)
            lifted += 1
            continue
        if v.get("state") != "bolted" or v.get("until") is None:
            continue
        sid = v.get("side_id")
        if not sid or sid in occupied:
            continue
        rest = _strip_leaf(v)
        if rest:
            states[k] = rest
        else:
            states.pop(k, None)
        lifted += 1
    if lifted:
        _save(conn, states)
    return lifted
