"""
castle_keys.py - the keep's keys are ITEMS (inn-arrival W2b; plans/inn-arrival.md).

Until now a castle door opened to a ROLE RULE (door_locks.role_holders: the
solar's owners, the lord of the seat, the household officers). The inn put keys
in hands (db/keys.py); this lifts the castle onto the same store, so a key can
be stolen, given or cut and means the same thing everywhere.

THE RECONCILER, not a hook at every office change (there are ~54 of them):

    reconcile(conn, fort_id)   for every LOCKED door inside the keep
    (CONNECTS_TO.locked, both rooms in this fortification), each soul the role
    rule names carries ONE office key for it (issuer 'office', office = the
    rule that grants it, label "Key to <room>"); an office key held by a soul
    the rule no longer names - dismissed, dead, moved out, a lord whose seat
    passed - is TAKEN BACK ("the keys are handed over"). A key whose issuer is
    NOT 'office' (stolen, given, cut ...) is never touched here.

Idempotent and cheap when nothing changed: a per-fort signature of the holders
(castle set, rooms' owners, locked doors, lock epochs) rides the fort's blob
('office_keys_sig'); equal = nothing to do.

RUN: at world open (world_doctors 'castle-keys', revision 22), in the daily
pass (tick_engine._run_day_passes_impl), and lazily when a castle door refuses
a soul with no key (door_locks.holds_key, throttled to once per fort per 30 s).

door_locks.key_holders reads items only for a door inside one keep; town homes
and inns keep their law.
"""
import hashlib
import json

from db import keys as K

ISSUER_OFFICE = "office"
SIG_FIELD = "office_keys_sig"


def _rows(conn, q, params=None):
    return K._rows(conn, q, params)


def forts(conn):
    return [r[0] for r in _rows(
        conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
              "RETURN f.id ORDER BY f.id")]


def _keep(conn, fort_id):
    """({room_id: (name, blob)}, [(a, b)] locked doors with both sides in the
    keep, sorted pairs)."""
    from db import word
    _p, children_of, type_of = word.loc_tree(conn) or word._build_loc_tree(conn)
    rooms, rids, cur, seen = {}, set(), [fort_id], {fort_id}
    for _ in range(4):
        nxt = []
        for nid in cur:
            for ch in children_of.get(nid, ()):
                if type_of.get(ch) == "Room":
                    rids.add(ch)
                if ch not in seen:
                    seen.add(ch)
                    nxt.append(ch)
        cur = nxt
        if not cur:
            break
    if rids:
        for rid, name, raw in _rows(
                conn, "MATCH (r:LocationNode) WHERE r.id IN $ids RETURN r.id, r.name, r.blob",
                {"ids": sorted(rids)}):
            rooms[rid] = (name or "", K._blob(raw))
    doors = set()
    if rooms:
        ids = sorted(rooms)
        for x, y in _rows(
                conn, "MATCH (x:LocationNode)-[e:CONNECTS_TO]->(y:LocationNode) "
                      "WHERE e.locked = true AND x.id IN $ids AND y.id IN $ids "
                      "RETURN x.id, y.id", {"ids": ids}):
            if x and y and x != y:
                doors.add(tuple(sorted((x, y))))
    return rooms, sorted(doors)


_NO_PRIVATE = frozenset({"courtyard", "inner_court", "kitchen_court", "pleasance",
                         "battlements", "stairs", "gate_passage", "mural_passage"})


def _lock_room(rooms, a, b):
    """Which of the door's two rooms the lock belongs to (the one the key is
    cut for and named after): the owned room, else the one that is no
    circulation space, else the second."""
    for r in (a, b):
        if rooms[r][1].get("owner_cids"):
            return r
    for r in (b, a):
        if rooms[r][1].get("room_role") not in _NO_PRIVATE:
            return r
    return b


def _alive(conn, cids):
    cids = sorted(c for c in cids if c)
    if not cids:
        return set()
    return {r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids "
              "AND coalesce(c.is_dead, false) = false RETURN c.id", {"ids": cids})}


def _signature(rooms, doors, castle, epochs, alive=None):
    parts = []
    for a, b in doors:
        owners = set(rooms[a][1].get("owner_cids") or []) \
            | set(rooms[b][1].get("owner_cids") or [])
        parts.append([a, b, epochs.get(_lock_room(rooms, a, b), 0), sorted(owners)])
    # the DEAD are out of it: a death changes who is owed a key
    everyone = set(castle)
    for _a, _b, _e, owners in parts:
        everyone.update(owners)
    living = alive if alive is not None else everyone
    raw = json.dumps([sorted(set(castle) & living),
                      [[a, b, e, sorted(set(o) & living)] for a, b, e, o in parts]],
                     sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _stored_sig(conn, fort_id):
    row = K._one(conn, "MATCH (f:LocationNode {id: $f}) RETURN f.blob", {"f": fort_id})
    return str(K._blob(row[0] if row else None).get(SIG_FIELD) or "")


def _store_sig(conn, fort_id, sig):
    row = K._one(conn, "MATCH (f:LocationNode {id: $f}) RETURN f.blob", {"f": fort_id})
    if not row:
        return
    blob = K._blob(row[0])          # read FRESH, set one field
    blob[SIG_FIELD] = sig
    conn.execute("MATCH (f:LocationNode {id: $f}) SET f.blob = $b",
                 {"f": fort_id, "b": json.dumps(blob)})


def reconcile(conn, fort_id, now_min=None, force=False):
    """Hand each current role-rule holder the office keys he lacks and take
    back office keys from those who no longer hold the office, for every locked
    door inside `fort_id`. -> {"minted": n, "taken": n} when it changed
    anything (truthy), else {} (a falsy: nothing to do, or signature equal).
    `force` skips the signature compare (probes)."""
    from db import door_locks as dl
    if not fort_id:
        return {}
    rooms, doors = _keep(conn, fort_id)
    castle = dl._castle_keys(conn, fort_id) if rooms else set()
    epochs = {}
    for a, b in doors:
        rid = _lock_room(rooms, a, b)
        try:
            epochs[rid] = int(rooms[rid][1].get("lock_epoch") or 0)
        except (TypeError, ValueError):
            epochs[rid] = 0
    everyone = set(castle)
    for r in rooms.values():
        everyone.update(r[1].get("owner_cids") or [])
    sig = _signature(rooms, doors, castle, epochs, alive=_alive(conn, everyone))
    if not force and sig == _stored_sig(conn, fort_id):
        return {}

    # every office key of this keep, by (door tuple) -> [(holder, key id, blob)]
    have = {}
    for holder, kid, _name, blob in K._all_keys(conn, needle='"issuer": "office"'):
        if blob.get("issuer") == ISSUER_OFFICE and blob.get("fort_id") == fort_id:
            have.setdefault(tuple(blob.get("door") or ()), []).append((holder, kid, blob))

    minted = taken = 0
    live_doors = set()
    for a, b in doors:
        door = tuple(K._door(a, b))
        live_doors.add(door)
        lock_room = _lock_room(rooms, a, b)
        epoch = epochs[lock_room]
        owners = set(rooms[a][1].get("owner_cids") or []) \
            | set(rooms[b][1].get("owner_cids") or [])
        want = dl.role_holders(conn, a, b)
        want = _alive(conn, want)
        covered = set()
        for holder, kid, blob in have.get(door, []):
            oh = blob.get("office_holder") or holder
            if int(blob.get("lock_epoch") or 0) != epoch:
                # the lock was changed: a dead key - taken back from its OWN
                # office holder only. One in another's hand (stolen, given)
                # stays there, dead (FX-A: deleting it erased stolen_from before
                # key_deeds.notice_ring_gone could find it)
                if holder == oh and K.take(conn, kid):
                    taken += 1
            elif oh in want and oh not in covered:
                covered.add(oh)                # his key, wherever it now is
            elif holder == oh:
                if K.take(conn, kid):          # no longer his office: handed over
                    taken += 1
            # else: the office key of a soul now carried by ANOTHER (stolen,
            # given) - it is the thief's now, never taken here
        for cid in sorted(want - covered):
            label = K._label_for(rooms[lock_room][0])
            sid = dl._parent(conn, lock_room)[0]
            if K.mint_key(conn, cid, a, b, room_id=lock_room, label=label,
                          issuer=ISSUER_OFFICE,
                          office="owner" if cid in owners else "castle",
                          office_holder=cid, fort_id=fort_id,
                          structure_id=sid, room_name=rooms[lock_room][0]):
                minted += 1
    # an office key of this keep for a door no longer locked / no longer there
    for door, rows in have.items():
        if door in live_doors:
            continue
        for _holder, kid, _blob in rows:
            # never from another's hand (a stolen / given key is that soul's)
            if _holder != (_blob.get("office_holder") or _holder):
                continue
            if K.take(conn, kid):
                taken += 1
    _store_sig(conn, fort_id, sig)
    if minted or taken:
        K.forget_memos()
        return {"minted": minted, "taken": taken}
    return {}


def _candidate_forts(conn):
    """Forts that have at least one locked room door OR currently carry office keys."""
    locked_rooms = set()
    for x, y in _rows(
            conn, "MATCH (x:LocationNode)-[e:CONNECTS_TO]->(y:LocationNode) "
                  "WHERE e.locked = true AND x.type = 'Room' AND y.type = 'Room' "
                  "RETURN DISTINCT x.id, y.id"):
        if x and y and x != y:
            locked_rooms.add(x)
            locked_rooms.add(y)
    from db import word
    parents_of, _c, type_of = word.loc_tree(conn) or word._build_loc_tree(conn)
    out, cur = set(), locked_rooms
    for _ in range(4):
        if not cur:
            break
        nxt = set()
        for nid in cur:
            for pid in parents_of.get(nid, ()):
                (out if type_of.get(pid) == "Fortification" else nxt).add(pid)
        cur = nxt
    for _h, _kid, _n, blob in K._all_keys(conn, needle='"issuer": "office"'):
        if blob.get("issuer") == ISSUER_OFFICE and blob.get("fort_id"):
            out.add(str(blob["fort_id"]))
    return sorted(out)


def reconcile_all(conn, force=False):
    """Every keep in the world (world open, the daily pass). -> {fort: result}
    of those that changed. One fort's failure never stops the rest."""
    out = {}
    target_forts = forts(conn) if force else _candidate_forts(conn)
    for fid in target_forts:
        try:
            r = reconcile(conn, fid, force=force)
        except Exception as exc:
            print(f"[castle-keys] {fid} skipped: {exc}")
            continue
        if r:
            out[fid] = r
    return out


def ring_of(conn, cid):
    """The soul's keys as a ring (GET /api/keys): [{id, name, label, room,
    structure, issuer}], by label."""
    out = []
    for k in K.keys_of(conn, cid):
        b = k["blob"]
        out.append({"id": k["id"], "name": k["name"], "label": b.get("label") or k["name"],
                    "room": b.get("room_name") or "", "structure": b.get("structure_id") or "",
                    "issuer": b.get("issuer") or ""})
    out.sort(key=lambda r: (r["label"], r["id"]))
    return out
