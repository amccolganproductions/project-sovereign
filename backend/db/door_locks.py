"""
Door locks as a pure function of the clock and the household's schedule.

Nobody is simulated while unobserved, so a door has no persistent "locked"
bit that drifts: a chamber is barred exactly when its owners are asleep
inside it (they lifted the bar at bedtime, as people did); the gaol gate is
locked by iron whatever the hour. Knocking resolves the way it would in
life — someone rises, or turns over and doesn't — and a lifted bar stays
lifted for a while (an in-memory grant; worst case after a restart you
knock again).

THE DOOR LAW (doors epic WP2, user decisions 2026-09-28):
  * Any door can be BARRED, but only from the INSIDE — bar_side() names the
    one room a door is barred from, and it is always the room whose own way
    out does not pass this door, so a bar can never shut anyone in.
  * A door with a real iron LOCK (has_lock) is locked until a key-holder
    (key_holders) unlocks it; only a key-holder may lock or unlock it, from
    either side, and a locked door can also be barred.
  * A soul in a room whose every way out is locked against them (shut_in)
    cannot leave or keep their schedule until someone opens it. That is what
    keeps people in gaols; the justice override is still the sentence.
  * door_verdict() says WHY a door refuses (privacy | night_bar | bar |
    lock). Privacy and the night-bar never shut anyone in.
  * KEYS ARE ITEMS TOO (inn-arrival W2a, db/keys.py): a key-holder is the
    role rule's OR a soul carrying a key item cut for that door (and, while
    no key to an inn chamber is out at all, its lease's party). An inn's
    guest chamber is locked only while a lease covers it, its lock (not the
    night-bar) governs it, and a guest chamber never shuts anyone in.
"""
import json
import time
try:
    from db import workplace as _wp
except ImportError:
    _wp = None

# (player_id, room_id) -> abs game-minute until which the door stands open
_door_grants = {}
GRANT_MINUTES = 45

# Rooms whose owners bar the door at night.
BARRED_KINDS = {"family_chamber", "officer_chamber", "lodging",
                "guest_chamber", "solar"}

# Door-state model (idle v2.1): Open = sight passes; Closed = hearing cues
# only; Locked = closed + barred to anyone without a key/grant.
NEVER_OPEN = BARRED_KINDS | {"gaol", "cell"}
# The lock-up's rooms: the gaol (since the cell block, the gaol PASSAGE, the
# gaoler's lodge) and every cell off it (castle_grammar/cells.py). A castle
# built before the cell block has only the one gaol room.
GAOL_ROLES = frozenset({"gaol", "cell"})
# Live beats of these templates pull the door to — a normally-open door
# found shut is itself a tell.
FURTIVE_TEMPLATES = {"tryst", "love_letter", "plot_brood", "plot_procure",
                     "plot_rehearse", "plot_attempt", "cook_books",
                     "secret_rite", "courtship_close"}


def _one(conn, q, params=None):
    res = conn.execute(q, params or {})
    return res.get_next() if res.has_next() else None


def _room_row(conn, room_id):
    row = _one(conn,
               "MATCH (r:LocationNode {id: $id}) RETURN r.blob, r.name, r.type",
               {"id": room_id})
    if not row:
        return None
    blob = row[0]
    if isinstance(blob, str):
        try:
            blob = json.loads(blob)
        except ValueError:
            blob = {}
    return {"blob": blob or {}, "name": row[1] or "the room", "type": row[2]}


# ---------------------------------------------------------------------------
# The iron lock — per DOOR, never per room
# ---------------------------------------------------------------------------
# `_static_locked(room)` used to answer "an iron lock on ANY door into this
# room", so a room with one locked door had EVERY door locked. The lock is a
# fact of one door: CONNECTS_TO.locked, stamped on ONE direction of the pair
# only (castle_plan's door writer, poi_generator's house door), so the read is
# undirected. It means "this door HAS an iron lock"; whether it is turned is
# door_state's lock field.

# Refusal kinds (door_verdict). Only PRIVACY will ever be trespassable (WP3);
# PRIVACY and NIGHT_BAR never shut anyone in (you may always leave).
PRIVACY, NIGHT_BAR, BAR, LOCK = "privacy", "night_bar", "bar", "lock"
# A council sitting's closed hall (council-absent D5): refuses everyone with no
# seat, answers no knock, and is never trespassable (not PRIVACY).
SITTING = "sitting"

_LOCK_MEMO = {}          # (a, b) sorted -> bool; the graph is static at runtime


def has_lock(conn, a, b):
    """True when the door between `a` and `b` carries an iron lock."""
    if not a or not b or a == b:
        return False
    key = (a, b) if a < b else (b, a)
    hit = _LOCK_MEMO.get(key)
    if hit is not None:
        return hit
    row = _one(conn,
               "MATCH (x:LocationNode {id: $a})-[e:CONNECTS_TO]-"
               "(y:LocationNode {id: $b}) WHERE e.locked = true "
               "RETURN count(e)", {"a": a, "b": b})
    val = bool(row and int(row[0] or 0) > 0)
    if len(_LOCK_MEMO) > 20000:
        _LOCK_MEMO.clear()
    _LOCK_MEMO[key] = val
    return val


# room_id -> (structure_id, room_name) for an INN's guest chamber, else False.
# Static at runtime like the lock itself (an interior reset re-mints ids).
_INN_ROOM_MEMO = {}


def _inn_chamber(conn, room_id):
    """(structure_id, room_name) when `room_id` is a guest chamber of an inn
    (keys.is_inn_structure — a castle's guest chamber is not), else None."""
    if not room_id:
        return None
    hit = _INN_ROOM_MEMO.get(room_id)
    if hit is not None:
        return hit or None
    val = False
    try:
        row = _room_row(conn, room_id)
        if row and row["type"] == "Room" \
                and row["blob"].get("room_role") == "guest_chamber":
            sid, ptype = _parent(conn, room_id)
            if sid and ptype == "Structure":
                from db import keys as _keys
                if _keys.is_inn_structure(conn, sid):
                    val = (sid, row["name"])
    except Exception as exc:
        print(f"[doors] inn chamber read skipped for {room_id}: {exc}")
        return None
    if len(_INN_ROOM_MEMO) > 20000:
        _INN_ROOM_MEMO.clear()
    _INN_ROOM_MEMO[room_id] = val
    return val or None


def _inn_door(conn, a, b):
    """(structure_id, room_name) of the inn guest chamber at either end of
    the door between `a` and `b`, else None."""
    return _inn_chamber(conn, a) or _inn_chamber(conn, b)


def keyed_inn_chamber(conn, room_id):
    """An inn guest chamber whose door carries an iron lock (inn-arrival W2a:
    poi_generator and the boot migration stamp one): the LOCK governs it, not
    the night-bar."""
    if not _inn_chamber(conn, room_id):
        return False
    return any(locked for _o, _r, locked in _room_exits(conn, room_id))


def _lease_covers(conn, inn, at_min=None):
    """Does a live lodging booking cover this inn chamber at `at_min` (default:
    now)? Fail-open (False: the door stands unlocked) on any trouble."""
    try:
        from db import lodging
        sid, name = inn
        at = lodging.now_abs(conn) if at_min is None else int(at_min)
        return any(bk.get("room_name") == name
                   for bk in lodging.bookings_for(sid, at, conn=conn))
    except Exception as exc:
        print(f"[doors] lease read skipped: {exc}")
        return False


def lock_engaged(conn, a, b, states=None, at_min=None):
    """This door has a lock AND it is turned (the default until a key-holder
    unlocks it). An unlocked lock behaves like an ordinary door.

    AN INN'S GUEST CHAMBER (inn-arrival W2a) is locked only while a live
    booking covers it: a chamber nobody has taken stands open to the keeper's
    people and the cleaning, and the lock turns with the lease (`at_min`, the
    absolute game minute; default now). A key-holder's hand-set unlock
    (door_state) still opens a covered one."""
    if not has_lock(conn, a, b):
        return False
    inn = _inn_door(conn, a, b)
    if inn is not None and not _lease_covers(conn, inn, at_min):
        return False
    try:
        from db import door_state as _overlay
        return not _overlay.lock_unlocked(conn, a, b, states=states)
    except Exception:
        return True


# ---------------------------------------------------------------------------
# Who holds the key
# ---------------------------------------------------------------------------

# The household offices that carry the keep's keys. role_key_of's catalog keys
# (household_generator.ROLE_SYNONYMS): the castellan maps to marshal, the
# captain of the guard to guard_sergeant, a gate guard to guard.
KEY_OFFICES = {"steward", "seneschal", "chamberlain", "marshal",
               "guard_sergeant", "guard", "porter", "gaoler"}
# ...plus anyone whose RAW role names the cells' own keeper: the sheriff's
# lockup mints "Gaoler" (placeholder_generator) and the town Prison "Jailer",
# neither of which has a catalog key — so they are matched by word.
KEY_ROLE_WORDS = ("gaoler", "turnkey", "jailer")

# (a, b) sorted -> (monotonic stamp, frozenset). Households do not change
# within a pulse; half a minute of wall clock is plenty and bounds staleness
# after a hire or a death. forget_keys() drops it (probes, tests).
_KEYS_MEMO = {}
_KEYS_TTL_S = 30.0


def forget_keys():
    _KEYS_MEMO.clear()


def reset_memos():
    """A NEW WORLD or a save restored (FX-A; idle_engine.reset_town_memos, from
    tick_engine.configure): every per-process memo of the door law is one
    world's - who holds which key, which doors carry locks, the floors' geometry,
    the inn chambers, the keeps above rooms, the lazy heal's throttle and the
    open door grants. A room id of the old world asked in the new one must be
    read afresh."""
    from db import door_state as _ds
    _KEYS_MEMO.clear()
    _LOCK_MEMO.clear()
    _GEO.clear()
    _INN_ROOM_MEMO.clear()
    _FORT_OF_MEMO.clear()
    _HEAL_AT.clear()
    _door_grants.clear()
    _ds._KEY_CACHE.clear()


def forget_player(old_pid=None):
    """Drop the key-holder memo and any open door grants held by the dead lord."""
    forget_keys()
    if old_pid:
        for k in [k for k in list(_door_grants) if k[0] == old_pid]:
            _door_grants.pop(k, None)
    else:
        _door_grants.clear()


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _parent(conn, node_id):
    row = _one(conn,
               "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
               "RETURN p.id, p.type ORDER BY p.id LIMIT 1", {"id": node_id})
    return (row[0], row[1]) if row else (None, None)


def _seat_of(conn, room_id):
    """(structure_id, fortification_id or None) above a room — CONTAINS walked
    up (LOCATED_IN does not nest; CONTAINS does)."""
    struct, fort = None, None
    cur = room_id
    for _hop in range(8):
        pid, ptype = _parent(conn, cur)
        if not pid:
            break
        if ptype == "Structure" and struct is None:
            struct = pid
        if ptype == "Fortification":
            fort = pid
            break
        cur = pid
    return struct, fort


def _is_key_office(roles):
    try:
        from db.household_generator import role_key_of
        if role_key_of(list(roles or [])) in KEY_OFFICES:
            return True
    except Exception:
        pass
    for r in roles or []:
        low = str(r).lower()
        if any(w in low for w in KEY_ROLE_WORDS):
            return True
    return False


def _castle_keys(conn, fort_id):
    """The seat's keys: its lord, and the household officers who keep them."""
    out = set()
    for (cid,) in _rows(
            conn,
            "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode), "
            "(t)-[:CAPITAL_LOCATION]->(cap:LocationNode)-[:CONTAINS]->"
            "(f:LocationNode {id: $fid}) RETURN DISTINCT c.id",
            {"fid": fort_id}):
        if cid:
            out.add(cid)
    if not out:
        # No title names this seat its capital: the solar's owners are the
        # house's master and mistress.
        for (blob,) in _rows(
                conn,
                "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(s:LocationNode)"
                "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                "RETURN r.blob", {"fid": fort_id}):
            b = blob
            if isinstance(b, str):
                try:
                    b = json.loads(b)
                except ValueError:
                    b = {}
            b = b or {}
            if b.get("plan_key") == "solar" or b.get("room_role") == "solar":
                out.update(c for c in (b.get("owner_cids") or []) if c)
    # The household: anchored at the fort, in a structure of it, or (the
    # player, anyone placed room-level) in a room of one of those.
    for q in (
            "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $fid}) "
            "RETURN c.id, c.roles",
            "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode)"
            "<-[:CONTAINS]-(f:LocationNode {id: $fid}) RETURN c.id, c.roles",
            "MATCH (c:Character)-[:LOCATED_IN]->(r:LocationNode)"
            "<-[:CONTAINS]-(s:LocationNode)<-[:CONTAINS]-"
            "(f:LocationNode {id: $fid}) RETURN c.id, c.roles"):
        for cid, roles in _rows(conn, q, {"fid": fort_id}):
            if cid and _is_key_office(roles):
                out.add(cid)
    return out


def _town_keys(conn, struct_id):
    """A town building's keys are its household's: whoever sleeps in one of
    its rooms or is anchored at (or in a room of) the building.

    AN INN IS NO HOUSEHOLD (inn-arrival W2a, Argon R1): the LOCATED_IN rows
    below hand a building's keys to every soul standing in it, so the lord who
    stepped into a taproom held the key to every guest chamber upstairs. In a
    drinking house only its STAFF (venue_facts._works_here: the keeper, his
    cook, the serving folk) keep its keys; a guest's is the key item he was
    handed (keys.py). A HOME's residents keep theirs exactly as before."""
    inn = False
    try:
        from db import keys as _keys
        inn = _keys.is_inn_structure(conn, struct_id)
    except Exception:
        inn = False
    out = set()
    if _wp is not None:
        for w in _wp.workers_at(conn, struct_id):
            if w.get("id"):
                out.add(w["id"])
    for q in (
            "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode)"
            "<-[:CONTAINS]-(s:LocationNode {id: $sid}) RETURN c.id",
            "MATCH (c:Character)-[:SLEEPS_AT]->(s:LocationNode {id: $sid}) "
            "RETURN c.id",
            "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $sid}) "
            "RETURN c.id",
            "MATCH (c:Character)-[:LOCATED_IN]->(r:LocationNode)"
            "<-[:CONTAINS]-(s:LocationNode {id: $sid}) RETURN c.id"):
        for (cid,) in _rows(conn, q, {"sid": struct_id}):
            if cid:
                out.add(cid)
    if inn and out:
        from db import venue_facts as _vf
        out = {c for c in out if _vf._works_here(conn, c, struct_id)}
    return out


def role_holders(conn, a, b):
    """THE ROLE RULE alone (castle-keys W2b split this out of key_holders;
    nothing about it changed): the owners of either room; in a castle, the lord
    of the seat (the solar's owners when no title names it) and KEY_OFFICES /
    KEY_ROLE_WORDS officers; in a town building, its residents. Not memoised.
    castle_keys.reconcile reads it to know who is owed an office key."""
    out = set()
    seats = set()
    for rid in (a, b):
        row = _room_row(conn, rid)
        if row is None:
            continue
        out.update(c for c in (row["blob"].get("owner_cids") or []) if c)
        if row["type"] != "Room":
            continue
        struct, fort = _seat_of(conn, rid)
        if fort:
            seats.add(("fort", fort))
        elif struct:
            seats.add(("town", struct))
    for kind, sid in sorted(seats):
        try:
            out |= (_castle_keys(conn, sid) if kind == "fort"
                    else _town_keys(conn, sid))
        except Exception as exc:
            print(f"[doors] key holders skipped for {sid}: {exc}")
    return out


# room_id -> fortification id ('' = not in a keep). The graph is static at
# runtime (an interior reset re-mints ids, so a stale entry is never asked).
_FORT_OF_MEMO = {}


def fort_of(conn, room_id):
    """The Fortification above a Room ('' when none), memoised."""
    if not room_id:
        return ""
    hit = _FORT_OF_MEMO.get(room_id)
    if hit is not None:
        return hit
    fort = ""
    try:
        row = _room_row(conn, room_id)
        if row is not None and row["type"] == "Room":
            fort = _seat_of(conn, room_id)[1] or ""
    except Exception:
        fort = ""
    if len(_FORT_OF_MEMO) > 20000:
        _FORT_OF_MEMO.clear()
    _FORT_OF_MEMO[room_id] = fort
    return fort


def castle_door_fort(conn, a, b):
    """The Fortification when the door between `a` and `b` lies INSIDE one keep
    (both rooms in the same one) - its keys are items (db/castle_keys.py) - else ''."""
    fa = fort_of(conn, a)
    return fa if fa and fa == fort_of(conn, b) else ""


# (fort_id, cid) -> monotonic stamp of the last lazy heal (castle_keys.reconcile)
_HEAL_AT = {}
_HEAL_TTL_S = 30.0


def key_holders(conn, a, b):
    """Everyone who holds the key to the door between `a` and `b`: the role
    rule (role_holders) plus whoever CARRIES a key to it - except inside a
    keep (castle-keys W2b), where the keys are items only: castle_keys.reconcile
    hands the role rule's holders their office keys, and a key stolen or given
    is the same item. A town building and an inn keep the role rule."""
    key = (a, b) if a < b else (b, a)
    hit = _KEYS_MEMO.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < _KEYS_TTL_S:
        return set(hit[1])
    fort = castle_door_fort(conn, a, b)
    out = set() if fort else role_holders(conn, a, b)
    # A CARRIED KEY (inn-arrival W2a, db/keys.py): whoever holds a key item
    # cut for this door at its room's current lock epoch.
    try:
        from db import keys as _keys
        out |= _keys.holders_of_door(conn, a, b)
    except Exception as exc:
        print(f"[doors] carried keys skipped for {a}|{b}: {exc}")
    if len(_KEYS_MEMO) > 2048:
        _KEYS_MEMO.clear()
    _KEYS_MEMO[key] = (now, frozenset(out))
    return out


def holds_key(conn, cid, a, b):
    # (Signature kept: probes stand in a 4-argument fake for it. The lease's
    # booked-guest pass rides beside it — holds_key_at.)
    if not cid:
        return False
    if cid in key_holders(conn, a, b):
        return True
    # LAZY HEAL (castle-keys W2b): inside a keep the role rule no longer opens
    # doors, so a soul it would admit (a new steward, an heir) who has no key
    # yet - or lost his - is handed his office keys now. Throttled to once per
    # (fort, soul) per 30 s so a refusal storm costs nothing.
    fort = castle_door_fort(conn, a, b)
    if not fort:
        return False
    now = time.monotonic()
    if now - _HEAL_AT.get((fort, cid), -1e9) < _HEAL_TTL_S:
        return False
    if len(_HEAL_AT) > 4096:
        _HEAL_AT.clear()
    _HEAL_AT[(fort, cid)] = now
    try:
        if cid not in role_holders(conn, a, b):
            return False
        from db import castle_keys
        castle_keys.reconcile(conn, fort, force=True)
        return cid in key_holders(conn, a, b)
    except Exception as exc:
        print(f"[doors] castle key heal skipped for {fort}: {exc}")
    return False


def booked_guest_pass(conn, cid, a, b, at_min=None):
    """At an INN'S guest chamber with NO key to it out at all, the lease's own
    party passes: the house lets in the guest it has booked when it has handed
    nobody a key (a booking made on a path that does not yet cut one — the
    halt's arrival booking — must never lock the lord out of his own bed).
    Once any key to that door is out (keys.holders_of_door), the key alone
    opens it. `at_min`: the lease's minute (default now). Not memoised: a
    booking shows at once."""
    if not cid:
        return False
    try:
        inn = _inn_door(conn, a, b)
        if inn is None:
            return False
        from db import keys as _keys
        if _keys.holders_of_door(conn, a, b):
            return False
        from db import lodging
        return cid in lodging.occupants_of(inn[0], inn[1], at_min, conn=conn)
    except Exception as exc:
        print(f"[doors] booked-guest key read skipped: {exc}")
        return False


def holds_key_at(conn, cid, a, b, at_min=None):
    """holds_key, or the booked guest's pass at `at_min` (the door law's own
    question at every lock it asks about)."""
    return holds_key(conn, cid, a, b) or booked_guest_pass(conn, cid, a, b, at_min)


# ---------------------------------------------------------------------------
# Which side a door is barred from
# ---------------------------------------------------------------------------

# Open-air and circulation rooms never hold a bar: nobody bars a door from a
# courtyard, a wall walk, a stair or the gate passage — they are how everyone
# else gets about. Courts: castle_plan.COURT_ROLES plus the pleasance
# (light_state.OUTDOOR_ROLES); wall walks are role "battlements"
# (castle_grammar.arch_enclosure); stairs are "stairs"; the entrance is
# "gate_passage" (the grammar's front door). A screens passage / inner gate is
# "mural_passage" — a corridor like any other, left to the depth rule.
NO_BAR_ROLES = frozenset({"courtyard", "inner_court", "kitchen_court",
                          "pleasance", "battlements", "stairs",
                          "gate_passage", "loft"})

# room_id -> {"role", "z", "depth" (None = no way out), "nbrs": {other:
# {"room": bool, "kind": str, "locked": bool}}}. One flood per building's
# Room graph, memoised: doors do not move at runtime (an interior reset
# re-mints every id, so a stale entry is simply never asked again).
_GEO = {}
_GEO_FLOOD_CAP = 4000


def _blob_of(blob):
    if isinstance(blob, str):
        try:
            blob = json.loads(blob)
        except ValueError:
            blob = {}
    return blob if isinstance(blob, dict) else {}


def _finish_geo(conn, info, edge_rows, frontier=()):
    """Merge edges into `info`, flood external Rooms, compute exit depths, store into `_GEO`."""
    from collections import deque
    fr = list(frontier)

    def _add(nbrs, oid, otype, kind, locked):
        if not oid:
            return
        cur, k = nbrs.get(oid), kind or "normal"
        if cur is None:
            nbrs[oid] = {"room": otype == "Room", "kind": k, "locked": bool(locked)}
        else:
            cur["locked"] = cur["locked"] or bool(locked)
            if cur["kind"] == "normal":
                cur["kind"] = k
        if otype == "Room" and oid not in info:
            fr.append(oid)

    for rid, oid, otype, kind, locked in edge_rows:
        g = info.get(rid)
        if g is not None and oid != rid:
            _add(g["nbrs"], oid, otype, kind, locked)
    while fr and len(info) < _GEO_FLOOD_CAP:
        rid = fr.pop()
        if rid in info:
            continue
        row = _one(conn, "MATCH (r:LocationNode {id: $id}) RETURN r.type, r.z_level, r.blob", {"id": rid})
        if not row or row[0] != "Room":
            continue
        nbrs = {}
        for oid, otype, kind, locked in _rows(conn, "MATCH (r:LocationNode {id: $id})-[e:CONNECTS_TO]-(o:LocationNode) "
                                              "RETURN o.id, o.type, e.kind, e.locked", {"id": rid}):
            if oid != rid:
                _add(nbrs, oid, otype, kind, locked)
        info[rid] = {"role": _blob_of(row[2]).get("room_role") or "", "z": row[1] if row[1] is not None else 0, "depth": None, "nbrs": nbrs}
    q = deque(rid for rid, g in info.items() if any(not n["room"] for n in g["nbrs"].values()))
    for rid in q:
        info[rid]["depth"] = 0
    while q:
        rid = q.popleft()
        d = info[rid]["depth"]
        for oid, n in info[rid]["nbrs"].items():
            if n["room"] and oid in info and info[oid]["depth"] is None:
                info[oid]["depth"] = d + 1
                q.append(oid)
    if len(_GEO) > 40000:
        _GEO.clear()
    _GEO.update(info)


def _geo(conn, room_id):
    """Memoised door geometry around a Room (batch-seeds its Structure in 2 flat queries)."""
    hit = _GEO.get(room_id) if room_id else None
    if not room_id or hit is not None:
        return hit
    sid, ptype = _parent(conn, room_id)
    if sid and ptype == "Structure":
        rrows = _rows(conn, "MATCH (bl:LocationNode {id: $bid})-[:CONTAINS]->(r:LocationNode) "
                            "WHERE r.type = 'Room' RETURN r.id, r.z_level, r.blob", {"bid": sid})
        if rrows and len(rrows) <= _GEO_FLOOD_CAP:
            info = {rid: {"role": _blob_of(bl).get("room_role") or "", "z": z if z is not None else 0,
                          "depth": None, "nbrs": {}} for rid, z, bl in rrows}
            if room_id not in info:
                return None
            erows = _rows(conn, "MATCH (bl:LocationNode {id: $bid})-[:CONTAINS]->(r:LocationNode)"
                                "-[e:CONNECTS_TO]-(o:LocationNode) WHERE r.type = 'Room' "
                                "RETURN r.id, o.id, o.type, e.kind, e.locked", {"bid": sid})
            _finish_geo(conn, info, erows)
            return info.get(room_id)
    info = {}
    _finish_geo(conn, info, (), frontier=(room_id,))
    return info.get(room_id)


def bar_side(conn, a, b):
    """The one room from whose inside the door between `a` and `b` can be
    barred, or None when it carries no bar at all.

      * no bar on a stair (the rooms are on different levels), a gate (the
        gaol's iron gate, a cellar grille) or any door of the gaol itself —
        a prisoner does not bar his own cell;
      * open-air and circulation rooms (NO_BAR_ROLES) never hold one: the
        other side does, if it is at least as deep, else nobody;
      * otherwise the DEEPER room, by hops from the building's exits; a tie
        goes to the lower room id.

    Why deeper: the shallower room always has its own shortest way out that
    does not pass this door, so a bar thrown from the deeper side can never
    shut anyone in — and every step of any room's shortest way out crosses a
    door barred, if at all, from the walker's own side. door_law_probe checks
    it for every building with every bar thrown at once."""
    ga, gb = _geo(conn, a), _geo(conn, b)
    if not ga or not gb or b not in ga["nbrs"]:
        return None
    edge = ga["nbrs"][b]
    if (ga["z"] or 0) != (gb["z"] or 0):
        return None
    if edge["kind"] == "gate" or ga["role"] in GAOL_ROLES or gb["role"] in GAOL_ROLES:
        return None
    da, db = ga["depth"], gb["depth"]
    if da is None or db is None:
        return None      # no way out to reason from: no bar at all
    na, nb = ga["role"] in NO_BAR_ROLES, gb["role"] in NO_BAR_ROLES
    if na and nb:
        return None
    if na or nb:
        holder, other = (b, a) if na else (a, b)
        # The holder must be at least as deep as the open room, or the bar
        # could stand across the open room's only way out.
        dh = db if na else da
        do = da if na else db
        return holder if dh >= do else None
    if da != db:
        return a if da > db else b
    return a if a < b else b


def _room_exits(conn, room_id):
    """[(other_id, other_is_room, has_lock)] — every door out of a Room."""
    g = _geo(conn, room_id)
    if not g:
        return []
    return [(oid, n["room"], n["locked"]) for oid, n in sorted(g["nbrs"].items())]


BEDTIME_RUNUP_MIN = 32   # = 30 (household_night_hour rounds to the half hour) + tick_engine.LEAVE_EARLY_MIN (2); bf1107 D-SERV-1: the run-up in which the bed companion already passes the door


def attendant_held_out(conn, room_id, now_minute, locations=None):
    """Why the lord's bound attendant may NOT walk into `room_id` now - "barred"
    or "private" - or None. User 12-02 (bed-council BC, after the page walked
    in on him as a fade ended): "just have him wait outside." Two things shut
    the attendant's door on him:
      * a BAR STANDS: any door of the room bolted from its own inside (the
        lord's bar, a room bar included) - he barred the room, so nobody's
        bond walks in by another door;
      * THE LORD'S HOUR IS PRIVATE: he stands in this room and his talk has
        turned intimate (idle_engine.lord_hour_private).
    The serves_cid bypass in door_verdict and the valet shadow both ask this;
    by day, with neither, the page attends as before (and his once-ever
    introduction still passes). W4.7 adds a third check for an NPC owner
    standing in `room_id` during her own private hour (an intimate/coupling
    hold or W4.2's private `venue_hold` before `next_after`)."""
    try:
        from db import door_state as _ds
        states = _ds._load(conn)
        mine = _ds._room_key(conn, room_id)
        for other, _is_room, _lk in _room_exits(conn, room_id):
            e = _ds.peek(conn, room_id, other, now_minute, states=states)
            if e and e.get("state") == "bolted" and e.get("side") == mine:
                return "barred"
    except Exception as exc:
        print(f"[doors] attendant bar check skipped: {exc}")
    try:
        from db import idle_engine as _ie
        from db import valet_engine as _ve
        pid = _ve._player_cid(conn)
        m = _ie._main_live()
        if locations is None and m is not None:
            locations = getattr(m, "character_locations", None)
        if pid and (locations or {}).get(pid) == room_id \
                and _ie.lord_hour_private(m, pid):
            return "private"
    except Exception as exc:
        print(f"[doors] attendant privacy check skipped: {exc}")
    try:
        from db import idle_engine as _ie
        if locations is None:
            m = _ie._main_live()
            if m is not None:
                locations = getattr(m, "character_locations", None)
        row = _room_row(conn, room_id)
        owners = [c for c in (((row or {}).get("blob") or {})
                              .get("owner_cids") or []) if c]
        for owner in owners:
            if (locations or {}).get(owner) != room_id:
                continue
            pose = _ie._held_poses.get(owner)
            if pose and pose.get("nature") in ("intimate", "coupling"):
                return "private"
            note = _ie._notes.get(owner) or {}
            vh = note.get("venue_hold") or {}
            if (vh.get("private") and vh.get("room") == room_id
                    and int(note.get("next_after") or 0) > int(now_minute)):
                return "private"
    except Exception as exc:
        print(f"[doors] attendant owner-privacy check skipped: {exc}")
    return None


def _sleep_hours(now_minute):
    """The household is abed: bedtime to rising for THIS date (room lighting
    epic) — barred from ~20:05 in midwinter, from 22:00 in summer. A bare
    minute-of-day keeps the old 21-06."""
    import world_clock
    return world_clock.household_night_at(now_minute)


def _owners_inside(conn, owners, room_id, locations=None):
    """Room-level truth lives in the tick's locations map (NPC LOCATED_IN
    edges anchor at the STRUCTURE); the edge query is only a fallback."""
    if locations:
        n = sum(1 for cid in owners if locations.get(cid) == room_id)
        if n:
            return n
    row = _one(conn,
               "MATCH (c:Character)-[:LOCATED_IN]->(r:LocationNode {id: $rid}) "
               "WHERE c.id IN $ids RETURN count(c)",
               {"rid": room_id, "ids": list(owners)})
    return int(row[0]) if row else 0


def _with_renters(conn, room_id, name, role, owners, now_minute):
    """`owners` plus the lodging ledger's CURRENT renter and party of this room,
    for an inn's guest chamber (the one room a lease can name). The ledger is
    keyed on the structure id and the room's NAME (db/lodging.py), so the
    structure is found by walking up from the room. Cheap by design — a
    non-guest room is returned at once, and a world with no live lease costs one
    GameState read — and fail-open: any trouble leaves the owners as they were."""
    if role != "guest_chamber":
        return owners
    try:
        from db import lodging
        if not lodging.any_live(conn, now_minute):
            return owners
        sid, ptype = _parent(conn, room_id)
        if not sid or ptype != "Structure":
            return owners
        extra = lodging.occupants_of(sid, name, now_minute, conn=conn)
    except Exception:
        return owners
    return list(owners) + [c for c in extra if c not in owners]


def _lock_refuses(conn, cid, from_room, room_id, now_minute, locations=None):
    """Does an iron lock stand between this soul and room_id? The door is the
    pair (from_room, room_id). When the walker's room is unknown, or is not
    next door (a far step, a teleporting lane), the question becomes the two
    ends of it: a soul shut in where they stand goes nowhere, and a room
    whose EVERY door is locked against them cannot be walked into."""
    if from_room == room_id:
        return False     # already inside: no door is crossed
    if from_room:
        g = _geo(conn, from_room)
        gt = _geo(conn, room_id)
        # Next door, asked from either end (the street side of a house door
        # is not a Room, so only the house's own geometry knows the door).
        if (g is not None and room_id in g["nbrs"]) \
                or (gt is not None and from_room in gt["nbrs"]):
            # LEAVING A GUEST CHAMBER is always allowed (inn-arrival W2a,
            # Argon R1): the bedfellow who shares a room with one key, or the
            # guest who slept past noon, turns the lock from inside — nobody
            # is ever locked INTO a bedroom. The way IN is the lock's business.
            # (Asked only once the lock would refuse: the common door pays
            # nothing for it.)
            if not (lock_engaged(conn, from_room, room_id, at_min=now_minute)
                    and not holds_key_at(conn, cid, from_room, room_id,
                                         at_min=now_minute)):
                return False
            return not (_role_of(conn, from_room) == "guest_chamber"
                        and _role_of(conn, room_id) != "guest_chamber")
        if shut_in(conn, cid, from_room, now_minute, locations):
            return True
    doors = _room_exits(conn, room_id)
    if not doors:
        return False
    for other, _is_room, locked in doors:
        if not (locked and lock_engaged(conn, room_id, other, at_min=now_minute)
                and not holds_key_at(conn, cid, room_id, other,
                                     at_min=now_minute)):
            return False
    return True


def sitting_hall(room_id):
    """True when `room_id` is the hall of a LIVE council sitting (the moot /
    court is another register and is left exactly as it was)."""
    try:
        import parley_session as _ps
        return bool(room_id and _ps.formal_is_council()
                    and _ps.formal_room() == room_id)
    except Exception:
        return False


def _sitting_refuses(conn, cid, room_id):
    """The closed hall of a sitting (council-absent D5): open to the LORD and
    to every SEATED councillor (the register seats the whole table at convene,
    so a councillor still walking in takes her seat), shut to everyone else."""
    if not sitting_hall(room_id):
        return False
    try:
        import parley_session as _ps
        if cid in (_ps.formal_seated() or ()):
            return False
        row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles",
                   {"id": cid})
        if row and "Player" in (row[0] or []):
            return False
    except Exception:
        return False        # fail open, like the rest of the door law
    return True


def door_state(conn, player, room_id, now_minute, locations=None,
               from_room=None):
    """(allowed, narration, can_knock) for the player stepping INTO room_id.
    Pure read — no writes, no time cost. `from_room` (the walker's own
    room) lets a thrown bolt (The Stage M2) refuse the one door it bars.
    door_verdict() is the same answer with the refusal's kind."""
    return door_verdict(conn, player, room_id, now_minute,
                        locations=locations, from_room=from_room)[:3]


def door_verdict(conn, player, room_id, now_minute, locations=None,
                 from_room=None):
    """(allowed, narration, can_knock, kind) — door_state's answer plus WHY
    it refused: PRIVACY | NIGHT_BAR | BAR | LOCK (None when allowed). Every
    caller that only needs the three-tuple goes through door_state."""
    row = _room_row(conn, room_id)
    if row is None or row["type"] != "Room":
        return True, None, False, None
    _from = from_room or (locations.get(player["id"])
                          if locations else None)

    # Wood before favor: a bolt thrown from the far side bars EVERYONE —
    # owners, lovers and stale grants included. Checked before the grant so
    # a fresh bolt beats an old knock.
    try:
        from db import door_state as _overlay
        if _from and _overlay.bolted_against(conn, _from, room_id,
                                             now_minute):
            return (False,
                    f"{row['name']} is bolted from within.",
                    True, BAR)
    except Exception:
        pass

    # THE SITTING'S HALL beats a stale grant too (council-absent D5): a knock
    # granted before the table convened must not walk a servant into it. It
    # answers no knock - the seeker is left unanswered (idle_engine._begin_knock).
    if _sitting_refuses(conn, player["id"], room_id):
        return (False,
                f"{row['name']} is closed: the council is sitting.",
                True, SITTING)

    if _door_grants.get((player["id"], room_id), -1) >= now_minute:
        return True, None, False, None

    # Iron: this door's own lock, turned, and not your key. A key-holder
    # passes it (turning the key as they go — the lock stays as it was).
    if _lock_refuses(conn, player["id"], _from, room_id, now_minute,
                     locations):
        return (False,
                "The door is locked fast — iron, not habit. "
                "Whoever keeps the key is not you.",
                True, LOCK)

    blob = row["blob"]
    role = blob.get("room_role", "")
    # A KEY-LOCKED INN CHAMBER: the lock governs (inn-arrival W2a, Argon R1).
    # Its iron was asked above — rented, it refused a stranger and let the key
    # through; unrented, it stands open — so the renters-as-owners night-bar
    # below is skipped: it barred any key-holder outside the lease's party
    # (the lord with a key to his sister's solo chamber, the keeper). An inn
    # chamber from a world the migration has not reached has no lock and
    # keeps the night-bar below, unchanged.
    if role == "guest_chamber" and keyed_inn_chamber(conn, room_id):
        return True, None, False, None
    owners = [c for c in (blob.get("owner_cids") or []) if c]
    # A RENTED ROOM COUNTS FOR ITS RENTER (Living Inn epic, phase G): the
    # lodging ledger's CURRENT renter and party are owners of an inn's guest
    # chamber for exactly the span of the lease. Everything below is the
    # ordinary owner law, unchanged — including the owners-INSIDE requirement
    # (an EMPTY rented room is not barred) — and an NPC's own chamber, which
    # the ledger never names, reads exactly as it did.
    owners = _with_renters(conn, room_id, row["name"], role, owners, now_minute)
    if role not in BARRED_KINDS or not owners:
        return True, None, False, None
    if player["id"] in owners:
        return True, None, False, None  # your own chamber opens to your hand
    # PRIVACY, BY DAY AS WELL AS BY NIGHT. `blob['privacy']` (0-3) is written on
    # every room the castle generator builds and, until now, was read by
    # NOTHING — the whole permission model was "barred while the owner sleeps
    # inside", so a lord's solar stood open to the entire household from six in
    # the morning until nine at night. Privacy 3 is the innermost grade (the
    # solar and the family's canopy chambers carry it; officer chambers and
    # lodgings carry 2), and a room of that grade is shut to anyone who is not
    # an owner whenever an owner is in it. Knock, and someone rises.
    _privacy = int(blob.get("privacy") or 0)
    if _owners_inside(conn, owners, room_id, locations) == 0:
        return True, None, False, None
    # THE BOND OPENS THE DOOR IT EXISTS TO SERVE. A page or handmaid is
    # bound to one soul by `serves_cid`, and attending them in their own
    # chamber is the entire post — dressing them, carrying their words,
    # sleeping on the straw at the foot of their bed. Barring them from
    # their lord's room barred the page from his own once-ever
    # introduction: the hello staged, hit this gate, and came back
    # 'seek:knocked_bar' with the lord standing ten feet away.
    if _privacy >= 3:
        try:
            _serves = _one(conn,
                           "MATCH (c:Character {id: $id}) RETURN c.serves_cid",
                           {"id": player["id"]})
            # ...but not while a bar stands on the room or the lord's hour
            # is private (BC B4.1, user 12-02: "just have him wait
            # outside"): then he knocks like anyone, and the gate below
            # refuses him.
            if _serves and _serves[0] and _serves[0] in owners \
                    and not attendant_held_out(conn, room_id, now_minute,
                                               locations):
                return True, None, False, None
        except Exception:
            pass
    # NIGHT BEFORE PRIVACY (doors WP3 review, 2026-09-28): with the household
    # abed and an owner inside, the chamber is BARRED, not merely private —
    # checked first so the trespass chip (which passes privacy only) cannot
    # slip a sleeper's barred door. By day a privacy-3 room is only shut.
    def _bed_pass():
        """The paramour's arrangement below (a lover / concubine / spouse of an owner within),
        and bf1107 D-SERV-1: the lord's BED FAVOURITE (bed_favourite) is of them too."""
        try:
            for owner in owners:
                if _one(conn,
                        "MATCH (a:Character {id: $a})-[r:IS_LOVER|CONCUBINE_OF|MARRIED_TO]-(b:Character {id: $b}) "
                        "RETURN r LIMIT 1", {"a": player["id"], "b": owner}):
                    if locations is None or locations.get(owner) == room_id:
                        return True
                try:
                    from db import bed_favourite as _bf
                    if _bf.current(conn, owner) == player["id"] \
                            and (locations is None or locations.get(owner) == room_id):
                        return True
                except Exception:
                    pass
        except Exception:
            pass
        return False

    if not _sleep_hours(now_minute):
        # bf1107 D-SERV-1 (user 11-06: the night companion was refused at the solar door 19:58-20:04,
        # aborted her walk and sat out a 30-minute cooldown): the castle pass sets her walking to the
        # lord's bed LEAVE_EARLY_MIN (2) minutes before the household's bedtime, while the door still
        # counts the hour as day. The bed favourite / spouse / lover going to his bed passes his door
        # in that run-up too (the quarter hour before bedtime) - NOT at other hours of the day, when
        # she knocks like anyone.
        if _privacy >= 3 and _sleep_hours(now_minute + BEDTIME_RUNUP_MIN) and _bed_pass():
            return True, None, False, None
        if _privacy >= 3:
            if role == "solar":
                owner_phrase = "the lord's own room"
            else:
                owner_nm = ""
                if owners:
                    try:
                        owner_nm = _shown_name(conn, player["id"], owners[0]) or ""
                    except Exception:
                        owner_nm = ""
                rn_low = str(row["name"] or "").strip().lower()
                first_tok = owner_nm.lower().split()[0] if owner_nm else ""
                if (owner_nm and owner_nm.lower() not in ("someone", "a stranger")
                        and first_tok and not rn_low.startswith(first_tok)):
                    owner_phrase = f"{owner_nm}'s private chamber"
                else:
                    owner_phrase = "a private chamber"
            return (False,
                    f"{row['name']} is {owner_phrase}, and it is not "
                    "empty. You would have to knock.",
                    True, PRIVACY)
        return True, None, False, None
    # The paramour's arrangement: a lover (or a concubine's patron —
    # religion M7) within leaves the bar for you — no knock, no noise.
    # Getting HERE unseen is your own problem.
    # MARRIED_TO joined them (2026-09-03): the chamber names ONE consort as an
    # owner, so a lord's second wife stood outside her own husband's door all
    # night. Everyone else still knocks.
    if _bed_pass():
        return True, None, False, None
    return (False,
            f"{row['name']} is barred from within for the night.",
            True, NIGHT_BAR)


def shut_in(conn, cid, room_id, now_minute, locations=None):
    """True when every way out of room_id refuses this soul for a LOCK they
    hold no key to (or a bar thrown from the far side — impossible under
    bar_side, defended anyway). Privacy and the night-bar never shut anyone
    in: they bar the way INTO a room, and you may always leave. A door to a
    node that is not a Room (the fort, the street) always lets you out, and
    a knock's or a picked lock's grant opens the door it was for.

    Cheap on the common path: an unlocked, unbarred exit answers at once.

    A GUEST CHAMBER never shuts anyone in (inn-arrival W2a, Argon R1): its
    lock keeps strangers OUT; a bedfellow with no key of her own, or a guest
    whose lease ran out while he slept, turns it from inside and goes. (Asked
    last, once every exit has refused: the common room pays nothing for it.)"""
    exits = _room_exits(conn, room_id)
    if not exits:
        return False
    try:
        from db import door_state as _overlay
        states = _overlay._load(conn)
    except Exception:
        _overlay, states = None, None
    for other, is_room, locked in exits:
        if not is_room:
            return False
        if _door_grants.get((cid, other), -1) >= now_minute:
            return False
        if _overlay is not None:
            try:
                if _overlay.bolted_against(conn, room_id, other, now_minute,
                                           states=states):
                    continue
            except Exception:
                pass
        if locked and lock_engaged(conn, room_id, other, states=states,
                                   at_min=now_minute) \
                and not holds_key_at(conn, cid, room_id, other, at_min=now_minute):
            continue
        return False
    return _role_of(conn, room_id) != "guest_chamber"


def sealed_against(conn, cid, room_id, now_minute, locations=None):
    """True when there is NO door into room_id this soul could pass from
    outside: every neighbour's door is either bolted from room_id's side or
    an iron lock the soul holds no key to. The mirror of shut_in (which asks
    about the room being LEFT); this asks about the room being ENTERED, for
    the placements that used to put a page behind the lord's bolt (walk-only
    epic, 2026-10-07: the castle pass ended in `locations[cid] = target` and
    tested only the room being left).

    Answers ONLY wood and iron — never privacy or the night-bar: those are
    permissions a walker negotiates door by door, and a settle placement is
    the household's own rhythm, not a trespass. Pure read. False when
    room_id is not a Room, when the soul already stands in it, when it has
    no door at all, and on ANY exception (fail OPEN, logged — the walking
    lanes' own checks remain the real barrier)."""
    try:
        if not room_id:
            return False
        if locations and locations.get(cid) == room_id:
            return False
        # A council sitting's hall is shut to all but the lord and the table
        # for placements too, not only for walkers (Argon 10-21: a schedule's
        # settle put a servant in the closed hall).
        if _sitting_refuses(conn, cid, room_id):
            return True
        exits = _room_exits(conn, room_id)
        if not exits:
            return False
        try:
            from db import door_state as _overlay
            states = _overlay._load(conn)
        except Exception:
            _overlay, states = None, None
        for other, _is_room, locked in exits:
            if _door_grants.get((cid, room_id), -1) >= now_minute:
                return False       # a knock's grant opened this door
            if _overlay is not None:
                try:
                    if _overlay.bolted_against(conn, other, room_id,
                                               now_minute, states=states):
                        continue
                except Exception:
                    pass
            if locked and lock_engaged(conn, other, room_id, states=states,
                                       at_min=now_minute) \
                    and not holds_key_at(conn, cid, other, room_id,
                                         at_min=now_minute):
                continue
            return False
        return True
    except Exception as exc:
        print(f"[door] sealed_against failed open for {cid} -> {room_id}: {exc}")
        return False


def _secret_business(conn, room_id, now_minute, locations=None):
    """Is something furtive alive in this room right now? Secret beats and
    hiding sneakers shut the door behind themselves."""
    try:
        res = conn.execute(
            "MATCH (e:EventNode) WHERE e.room_id = $r AND e.type = 'drama_beat' "
            "AND e.state = 'scheduled' "
            "RETURN e.template_key, e.abs_minute, e.duration_min", {"r": room_id})
        while res.has_next():
            tmpl, abs_m, dur = res.get_next()
            if tmpl in FURTIVE_TEMPLATES and abs_m is not None \
                    and abs_m <= now_minute < abs_m + (dur or 30):
                return True
    except Exception:
        pass
    if locations:
        try:
            from db import sneak_state
            for cid in sneak_state._load(conn):
                if locations.get(cid) == room_id:
                    return True
        except Exception:
            pass
    return False


def door_status(conn, room_a, room_b, now_minute, locations=None):
    """'open' | 'closed' | 'barred' | 'locked' — the perceptual state of the
    door between two adjoining rooms (a STATE, not a permission: door_state()
    answers "may this soul pass"). Deterministic in the clock and the
    household: no persistent bit to drift. Open means sight passes. Pure: it
    never writes (the overlay is peeked, not lazily expired).

    `locked` is ONLY this door's own iron lock, turned; `barred` is a thrown
    bar or the household's night-bar. The word `closed` stays — the client
    types it."""
    rows = {rid: _room_row(conn, rid) for rid in (room_a, room_b)}
    if any(r is None or r["type"] != "Room" for r in rows.values()):
        return "closed"

    # The hand-set overlay (The Stage M2): a thrown bolt reads as barred, a
    # drawn door as closed, a held door as open — precedence iron > bolted >
    # held_open > night-bar > shut > the computed rhythm below.
    _entry = None
    _states = None
    try:
        from db import door_state as _overlay
        _states = _overlay._load(conn)
        _entry = _overlay.peek(conn, room_a, room_b, now_minute,
                               states=_states)
    except Exception:
        _entry = None

    # LOCKED: this door's own iron, turned.
    if lock_engaged(conn, room_a, room_b, states=_states, at_min=now_minute):
        return "locked"
    # BARRED: a thrown bolt, or an active night-bar.
    if _entry and _entry.get("state") == "bolted":
        return "barred"
    # HELD OPEN beats the INFERRED night-bar (doors review 2026-09-28). The
    # night-bar below is a guess — "an owner is asleep inside, so the bar is
    # down" — while a held_open entry is a hand that has just opened this very
    # door (the answerer of a knock opening her own chamber). Read the other
    # way round, a knock at night could never be answered by opening: the
    # answerer's own open_door still read 'barred'. A THROWN bar (bolted,
    # above) and an engaged iron lock still come first. A held door also defies
    # the night's shutting, the private kinds and live secret business below.
    if _entry and _entry.get("state") == "held_open":
        return "open"
    for rid, row in rows.items():
        blob = row["blob"]
        # a key-locked inn chamber is governed by its lock (read above), never
        # the night-bar (door_verdict's twin rule, inn-arrival W2a)
        if blob.get("room_role", "") == "guest_chamber" \
                and keyed_inn_chamber(conn, rid):
            continue
        owners = [c for c in (blob.get("owner_cids") or []) if c]
        owners = _with_renters(conn, rid, row["name"], blob.get("room_role", ""),
                               owners, now_minute)
        if blob.get("room_role", "") in BARRED_KINDS and owners \
                and _sleep_hours(now_minute) \
                and _owners_inside(conn, owners, rid, locations) > 0:
            return "barred"

    if _entry and _entry.get("state") == "shut":
        return "closed"

    # CLOSED: private kinds never stand open; night shuts the household;
    # live secret business pulls the door to. (A held-open door, which defies
    # all three, has already answered 'open' above.)
    if _sleep_hours(now_minute):
        return "closed"
    for rid, row in rows.items():
        if row["blob"].get("room_role", "") in NEVER_OPEN:
            return "closed"
        if _secret_business(conn, rid, now_minute, locations):
            return "closed"

    # OPEN by household rhythm, with a per-day salt so some doors vary.
    import zlib
    a, b = sorted((room_a, room_b))
    day = now_minute // 1440
    if zlib.crc32(f"{a}|{b}|{day}|leaf".encode()) % 100 < 25:
        return "closed"
    return "open"


def floor_door_statuses(conn, building_id, z_level, now_minute,
                        locations=None, overlay_raw=None, sneaks_raw=None):
    """Batched equivalent of [(a, b, door_status(conn, a, b, now_minute, locations)) ...]
    for Room-Room doors on `z_level` of `building_id` (4 flat queries; also warms caches)."""
    import zlib
    from db import door_state as _ds
    z_target = z_level or 0
    rrows = _rows(conn, "MATCH (bl:LocationNode {id: $bid})-[:CONTAINS]->(r:LocationNode) "
                        "WHERE r.type = 'Room' RETURN bl.type, r.id, r.name, r.z_level, r.blob", {"bid": building_id})
    if not rrows:
        return []
    is_struct, rows_by_id, need_geo = (rrows[0][0] == "Structure"), {}, False
    if is_struct and len(_ds._KEY_CACHE) > 4096:
        _ds._KEY_CACHE.clear()
    if len(_INN_ROOM_MEMO) > 20000:
        _INN_ROOM_MEMO.clear()
    for _bt, rid, name, z, raw_blob in rrows:
        blob = _blob_of(raw_blob)
        rows_by_id[rid] = {"blob": blob, "name": name or "the room", "type": "Room", "z": z if z is not None else 0}
        if is_struct:
            _ds._KEY_CACHE[rid] = f"{building_id}|{blob.get('plan_key') or f'{name}+{z}'}"
        if (blob.get("room_role") or "") != "guest_chamber":
            _INN_ROOM_MEMO[rid] = False
        need_geo = need_geo or (rid not in _GEO)
    erows = _rows(conn, "MATCH (bl:LocationNode {id: $bid})-[:CONTAINS]->(r1:LocationNode)"
                        "-[e:CONNECTS_TO]-(o:LocationNode) WHERE r1.type = 'Room' "
                        "RETURN r1.id, o.id, o.type, o.z_level, e.kind, e.locked ORDER BY r1.id, o.id", {"bid": building_id})
    pairs, seen, pair_locked = [], set(), {}
    for r1, oid, otype, oz, _kind, locked in erows:
        if otype != "Room" or not oid or r1 == oid:
            continue
        key = (r1, oid) if r1 < oid else (oid, r1)
        pair_locked[key] = pair_locked.get(key, False) or bool(locked)
        z1, z2 = rows_by_id[r1]["z"] or 0, (rows_by_id[oid]["z"] if oid in rows_by_id else (oz or 0)) or 0
        if z1 == z_target and z2 == z_target and key not in seen:
            seen.add(key)
            pairs.append(key)
    if pair_locked:
        if len(_LOCK_MEMO) > 20000:
            _LOCK_MEMO.clear()
        _LOCK_MEMO.update(pair_locked)
    if is_struct and need_geo and len(rows_by_id) <= _GEO_FLOOD_CAP:
        info = {rid: {"role": r["blob"].get("room_role") or "", "z": r["z"], "depth": None, "nbrs": {}} for rid, r in rows_by_id.items()}
        _finish_geo(conn, info, ((r1, oid, ot, k, lk) for r1, oid, ot, _oz, k, lk in erows))
    if not pairs:
        return []
    floor_rids = {r for pair in pairs for r in pair}
    for rid in floor_rids:
        if rid not in rows_by_id:
            rows_by_id[rid] = _room_row(conn, rid)
    is_night = _sleep_hours(now_minute)
    need_sneaks = bool(locations and not is_night)
    if overlay_raw is None or (need_sneaks and sneaks_raw is None):
        try:
            gs = _one(conn, "MATCH (g:GameState) RETURN g.door_state, g.sneaks")
            if gs:
                overlay_raw = gs[0] or "" if overlay_raw is None else overlay_raw
                sneaks_raw = gs[1] or "" if sneaks_raw is None else sneaks_raw
        except Exception:
            overlay_raw = _ds._load(conn) if overlay_raw is None else overlay_raw
            if need_sneaks and sneaks_raw is None:
                from db import sneak_state as _ss
                sneaks_raw = _ss._load(conn) if hasattr(_ss, "_load") else {}
    states, night_barred, secret_rooms = _blob_of(overlay_raw), set(), set()
    if is_night:
        need_loc = {}
        for rid in floor_rids:
            row = rows_by_id.get(rid)
            blob = row["blob"] if (row and row["type"] == "Room") else {}
            role = blob.get("room_role", "")
            if role not in BARRED_KINDS or (role == "guest_chamber" and keyed_inn_chamber(conn, rid)):
                continue
            owners = _with_renters(conn, rid, row["name"], role, [c for c in (blob.get("owner_cids") or []) if c], now_minute)
            if owners and locations and any(locations.get(c) == rid for c in owners):
                night_barred.add(rid)
            elif owners:
                need_loc[rid] = set(owners)
        q4_rids, q4_oids = sorted(need_loc), sorted({c for os in need_loc.values() for c in os})
        if q4_rids and q4_oids:
            for rid, cid in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(r:LocationNode) "
                                        "WHERE r.id IN $rids AND c.id IN $oids RETURN r.id, c.id",
                                  {"rids": q4_rids, "oids": q4_oids}):
                if cid in need_loc.get(rid, ()):
                    night_barred.add(rid)
    else:
        open_rids = [rid for rid in floor_rids if rows_by_id.get(rid) and rows_by_id[rid]["type"] == "Room"
                     and rows_by_id[rid]["blob"].get("room_role", "") not in NEVER_OPEN]
        if open_rids:
            open_set = set(open_rids)
            try:
                for rid, tmpl, abs_m, dur in _rows(
                        conn, "MATCH (e:EventNode) WHERE e.room_id IN $rids AND e.type = 'drama_beat' "
                              "AND e.state = 'scheduled' RETURN e.room_id, e.template_key, e.abs_minute, e.duration_min",
                        {"rids": open_rids}):
                    if tmpl in FURTIVE_TEMPLATES and abs_m is not None and abs_m <= now_minute < abs_m + (dur or 30):
                        secret_rooms.add(rid)
            except Exception:
                pass
            if locations:
                secret_rooms.update(locations.get(c) for c in _blob_of(sneaks_raw) if locations.get(c) in open_set)
    day, out = now_minute // 1440, []
    for a, b in pairs:
        ra, rb = rows_by_id.get(a), rows_by_id.get(b)
        if ra is None or ra["type"] != "Room" or rb is None or rb["type"] != "Room":
            out.append((a, b, "closed"))
            continue
        try:
            entry = _ds.peek(conn, a, b, now_minute, states=states)
        except Exception:
            entry = None
        es = entry.get("state") if entry else None
        if lock_engaged(conn, a, b, states=states, at_min=now_minute): st = "locked"
        elif es == "bolted": st = "barred"
        elif es == "held_open": st = "open"
        elif is_night and (a in night_barred or b in night_barred): st = "barred"
        elif es == "shut" or is_night or a in secret_rooms or b in secret_rooms                 or ra["blob"].get("room_role", "") in NEVER_OPEN or rb["blob"].get("room_role", "") in NEVER_OPEN                 or zlib.crc32(f"{a}|{b}|{day}|leaf".encode()) % 100 < 25: st = "closed"
        else: st = "open"
        out.append((a, b, st))
    return out


def door_facts(conn, a, b, now, locations, viewer_cid, viewer_room,
               status=None):
    """What a viewer standing in `viewer_room` can know and do about the door
    between `a` and `b` — the payload's and the deed menu's one read:
      door       door_status's word (or `status`, when the caller has it)
      bar_side   the room it is barred from, or None (no bar hangs on it)
      has_lock   it carries an iron lock
      holds_key  the viewer holds that lock's key
      can_bar    the viewer stands on the bar's side (may bar / unbar it)
      ring_gone  (FX-A) the narration line when the viewer, at this LOCKED door
                 he holds no key to, would reach for a key that was on his
                 stolen, not-yet-missed ring (key_deeds.ring_gone_at) - else
                 None. A PEEK: the client blocks a locked door locally, so it
                 shows this when he tries the door and POSTs
                 /api/keys/try_door, which marks the theft noticed.
    """
    side = bar_side(conn, a, b)
    lock = has_lock(conn, a, b)
    door = (status if status is not None
            else door_status(conn, a, b, now, locations=locations))
    holds = bool(lock and viewer_cid
                 and holds_key_at(conn, viewer_cid, a, b, at_min=now))
    ring_gone = None
    if lock and viewer_cid and not holds and door == "locked" \
            and viewer_room in (a, b):
        try:
            from db import key_deeds as _kd
            if _kd.ring_gone_at(conn, viewer_cid, a, b):
                ring_gone = _kd.RING_GONE_LINE
        except Exception as exc:
            print(f"[doors] ring peek skipped for {a}|{b}: {exc}")
    return {"door": door,
            "bar_side": side,
            "has_lock": lock,
            "holds_key": holds,
            "can_bar": bool(side and viewer_room and side == viewer_room),
            "ring_gone": ring_gone}


_LET_OUT_HOPS = 4        # a cell inside a locked gaol inside a locked ward


def _role_of(conn, room_id):
    row = _room_row(conn, room_id)
    return ((row or {}).get("blob") or {}).get("room_role") or ""


def let_out(conn, cid, now_minute, locations=None, by=None):
    """A term served: whoever keeps the cells lets this ONE soul out. It is
    an ESCORT, not an unlock (doors review 2026-09-28): the keeper opens the
    locked door, walks them through into the room beyond, and turns the key
    behind them — so the lock stays turned for the next prisoner, and a
    sentenced cellmate stays in. (It used to unlock every lock on the room's
    doors, for good: one release freed the cell for everyone, for ever.)

    The escort goes out through an engaged iron lock of the room they stand
    in, preferring a door whose far side is not another cell, and keeps going
    while the room reached still shuts them in (a cell within a locked gaol),
    up to _LET_OUT_HOPS doors. A soul who is not in a locked room is simply
    left alone. Their LIVE location is written the way the tick's movers
    write it (the locations dict — room-level truth; NPC LOCATED_IN edges
    anchor at the structure), and a LOCATED_IN edge that names the cell room
    itself is moved with them so a restart does not put them back.

    -> the room they were escorted to, or None when nobody was moved."""
    if locations is None:
        try:
            import tick_engine
            locations = tick_engine._get_locations() or {}
        except Exception:
            locations = {}
    start = locations.get(cid)
    if not start or not shut_in(conn, cid, start, now_minute, locations):
        # Not locked in (no turned lock, another way out, or a key of their
        # own): nothing to escort them through — and never back INTO a cell
        # from the guardroom beside it.
        return None
    room = start
    came_from = None
    for _hop in range(_LET_OUT_HOPS):
        doors = [other for other, _is_room, locked in _room_exits(conn, room)
                 if other != came_from and locked
                 and lock_engaged(conn, room, other)]
        if not doors:
            break
        # Out, never deeper: a door whose far side is another cell (or, from
        # a cell, the gaol passage only when nothing else offers) sorts last.
        # Testing "gaol" alone let a passage's escort pick the lowest-id CELL
        # beside it over the guard room's gate (the cell block, 10-14).
        doors.sort(key=lambda o: (_role_of(conn, o) in GAOL_ROLES, o))
        came_from, room = room, doors[0]
        if not shut_in(conn, cid, room, now_minute, locations):
            break
    if room == start:
        return None
    try:
        # set_npc_live writes the map AND reads the old room for the
        # booking release: assigning first made old == new, a no-op.
        import move_engine
        move_engine.set_npc_live(cid, room)
    except Exception:
        pass
    # The dict we were handed may not be the live one (a probe's, a caller's
    # copy): both must agree, so write it too � AFTER set_npc_live read the
    # old room from the live map for the booking release.
    locations[cid] = room
    try:
        row = _one(conn,
                   "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                   "(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
                   {"id": cid})
        if row and row[0] == start:
            conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->"
                         "(:LocationNode) DELETE r", {"id": cid})
            conn.execute("MATCH (c:Character {id: $id}), "
                         "(l:LocationNode {id: $lid}) "
                         "CREATE (c)-[:LOCATED_IN]->(l)",
                         {"id": cid, "lid": room})
    except Exception as exc:
        print(f"[doors] let_out edge left for {cid}: {exc}")
    print(f"[doors] {cid} let out of {start} into {room}"
          + (f" by {by}" if by else "") + "; the lock turned behind them")
    return room


def can_bar_any(conn, room_id):
    """True when at least one door of this room is barred from inside it —
    anyone standing here may throw that bar (the client's can_bolt_here)."""
    for other, is_room, _locked in _room_exits(conn, room_id):
        if is_room and bar_side(conn, room_id, other) == room_id:
            return True
    return False


def _exit_barred(conn, a, b, locked, now_m, states, ov) -> bool:
    e = ov.peek(conn, a, b, now_m, states=states)
    if e and e.get("state") == "bolted":
        return True
    if not locked:
        return False
    inn = _inn_door(conn, a, b)
    return (inn is None or _lease_covers(conn, inn, now_m)) and not ov.lock_unlocked(conn, a, b, states=states)


def is_door_barred(conn, room_a, room_b, now_minute=None, states=None) -> bool:
    if not room_a or not room_b or room_a == room_b or conn is None:
        return False
    try:
        from db import door_state as _ov, drama_engine as _de
        now_m = int(now_minute) if now_minute is not None else int(_de.now_abs(conn))
        row = _one(conn, "MATCH (x:LocationNode {id:$a})-[e:CONNECTS_TO]-(y:LocationNode {id:$b}) WHERE e.locked = true RETURN count(e)", {"a": room_a, "b": room_b})
        return _exit_barred(conn, room_a, room_b, bool(row and int(row[0] or 0) > 0), now_m, _ov._load(conn) if states is None else states, _ov)
    except Exception:
        return False


def all_exits_barred(conn, room_id, states=None, now_minute=None) -> bool:
    """True when every exit from `room_id` is barred/locked (False outdoors/empty)."""
    row = _room_row(conn, room_id) if (room_id and conn is not None) else None
    if row is None or row["type"] != "Room":
        return False
    exits = {}
    for oid, lk in _rows(conn, "MATCH (a:LocationNode {id:$id})-[e:CONNECTS_TO]-(b:LocationNode) WHERE b.id <> $id RETURN b.id, coalesce(e.locked, false)", {"id": room_id}):
        if oid:
            exits[oid] = exits.get(oid, False) or bool(lk)
    if not exits:
        return False
    try:
        from db import door_state as _ov, drama_engine as _de
        now_m = int(now_minute) if now_minute is not None else int(_de.now_abs(conn))
        st = _ov._load(conn) if states is None else states
        return all(_exit_barred(conn, room_id, o, lk, now_m, st, _ov) for o, lk in exits.items())
    except Exception:
        return False


def force_barred_door(conn, room_a, room_b, breaker_cid, now_min, *, progress=0, rng=None) -> dict:
    """Check (`d20 + martial//2 + (3 if Strong) + progress*3 >= 18`) to break a barred door."""
    import random as _rnd
    now_i, prog, name, strong, martial = int(now_min or 0), max(0, int(progress or 0)), "Someone", False, 8
    if conn is not None and breaker_cid:
        try:
            crow = _one(conn, "MATCH (c:Character {id:$id}) RETURN c.name, c.visible_traits, c.hidden_traits, c.physical_traits", {"id": breaker_cid})
            if crow:
                name, strong = (crow[0] or breaker_cid), ("Strong" in (list(crow[1] or []) + list(crow[2] or []) + list(crow[3] or [])))
            from db import skills as _skills
            mv = _skills.skill_of(conn, breaker_cid, "martial")
            if mv is not None:
                martial = max(0, int(mv))
        except Exception:
            pass
    roll = (rng or _rnd.Random(f"force_door|{room_a}|{room_b}|{breaker_cid}|{now_i}|{prog}")).randint(1, 20)
    total = roll + (martial // 2) + (3 if strong else 0) + prog * 3
    if total < 18:
        txt = ("Another crash against the door — the wooden bar groans and cracks." if prog >= 1
               else "Heavy shoulders slam against the barred door — the oak shudders.")
        return {"broken": False, "progress": prog + 1, "roll": roll, "total": total, "dc": 18, "text": txt}
    if conn is not None:
        try:
            from db import door_state as _ov
            _ov.clear(conn, room_a, room_b)
            if door_status(conn, room_a, room_b, now_i) == "barred":
                _ov.set_state(conn, room_a, room_b, "held_open", breaker_cid, room_a, now_i, until=now_i + _ov.GRANT_MINUTES)
            if is_door_barred(conn, room_a, room_b, now_i):
                _ov.set_lock(conn, room_a, room_b, True, breaker_cid, now_i)
            _grant(breaker_cid, room_b, now_i)
        except Exception as exc:
            print(f"[doors] force_barred_door unbar skipped: {exc}")
    return {"broken": True, "progress": prog + 1, "roll": roll, "total": total, "dc": 18,
            "text": f"The bar splinters — {name} bursts through the door!"}


def _grant(player_id, room_id, now_minute):
    if len(_door_grants) > 256:
        stale = [k for k, v in _door_grants.items() if v < now_minute]
        for k in stale:
            _door_grants.pop(k, None)
    _door_grants[(player_id, room_id)] = now_minute + GRANT_MINUTES


def _shown_name(conn, player_id, cid):
    """Names are knowledge — an unnamed sleeper answers as their office."""
    row = _one(conn,
               "MATCH (c:Character {id: $id}) RETURN c.name, c.roles, c.is_noble",
               {"id": cid})
    if not row:
        return "someone"
    name, roles, noble = row
    try:
        from db.name_knowledge import perceived_npc
        return perceived_npc(conn, player_id, cid, name or "someone",
                             roles=roles)["name"]
    except Exception:
        return name or "someone"


def knock(conn, player, room_id, now_minute, locations=None, client=None):
    """Rap on the door (doors epic WP5). Who answers, and how, is
    db/door_answer's question: exactly one soul inside decides, told nothing
    of who knocks: open, answer through the wood, or keep silent. This is
    the door law's thin door onto it; /api/door/knock enacts the answer
    (the door act, the grant, the parley).

    -> door_answer.knock's dict: {"answer", "cid", "name", "woken",
    "situation"}. An empty room and a silence come back alike."""
    from db import door_answer
    player_room = (locations or {}).get(player["id"])
    return door_answer.knock(conn, client, player["id"], room_id,
                             player_room, now_minute, locations or {})
