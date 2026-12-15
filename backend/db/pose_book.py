"""The pose book — which body is on which furnishing, for EVERYONE.

Until this existed there were four separate answers to that question and no
authority among them:

  GameState.poses      the player only, persisted (db/pose_store.py)
  main.parley_poses    a process dict, cleared at every scene end
  NpcParley.poses      a SECOND process dict that furniture_payload never read
  the client           which invented a station for every NPC on every refresh

So an NPC who sat down during a conversation was standing again the moment it
closed, two souls could be booked onto one chair, and — the one that actually
shows — the dialogue could say "seated on the bench" while the screen showed
the dais, because the prompt resolved "the seat" by regex over a deduped list
of room objects while the client picked whatever station happened to be free.
This module is the single answer both of them read.

WHY A JSON STORE AND NOT A KUZU EDGE. `_castle_pass` runs on every schedule
pass over the whole fort roster; a POSED_AT relationship would mean a
DELETE+CREATE storm for ~90 souls per tick against a database this repo
repeatedly warns has heavy-write stalls (memory_hygiene, war_engine). And it
would buy nothing: there is no cross-world "who is posed at X" query — every
consumer already holds one room's asset list. So: a blob on GameState, keyed
by cid, expired lazily on read and bounded on write. The pattern, and most of
the code shape, is db/door_state.py.

SURVIVING REGENERATION. reset_interiors DETACH-DELETEs every Room and
AssetPoint and re-mints their ids, so a raw loc_ uuid is not a durable
handle. Every record therefore also carries a DERIVED key —
`structure|plan_key|Asset Name#ordinal` — exactly as door_state keys doors on
`structure_id|plan_key`. Reads resolve in three steps: the live id, else a
rebind by key, else the pose is dead and the soul simply stands. A bench that
no longer exists is not an error; standing is the honest answer.
"""
import json
import re
import time

from db import posture

# Bench slots ride the id as `<asset>:a`. The client fans them
# (SpotManager.addFromAssets) and act_engine strips them; the book is what
# finally OWNS them.
_SLOT_RE = re.compile(r":([a-c])$")

# Set on every successful claim/release, drained by the idle pulse so the
# client re-reads the room promptly instead of waiting out its backoff.
_DIRTY = {"n": 0}

_KEY_CACHE = {}

# A keep holds a few dozen occupied furnishings; a runaway map is a bug.
MAX_RECORDS = 256


def ensure_column(conn):
    if conn is not None and conn.__dict__.get("_sov_ddl_pose_book"):
        return
    try:
        conn.execute("ALTER TABLE GameState ADD pose_book STRING DEFAULT ''")
        print("Added GameState.pose_book column.")
    except Exception:
        pass
    if conn is not None:
        conn.__dict__["_sov_ddl_pose_book"] = True


def split_slot(station_id):
    """`loc_x:b` -> `("loc_x", "b")`; a bare id -> `(id, None)`."""
    if not station_id:
        return None, None
    m = _SLOT_RE.search(str(station_id))
    if m:
        return str(station_id)[: m.start()], m.group(1)
    return str(station_id), None


def _room_key(conn, room_id):
    """`structure_id|plan_key` — stable across interior regeneration.
    Same derivation as door_state._room_key, for the same reason."""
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


def asset_key(conn, room_id, name, assets):
    """`<room key>|<Name>#<ordinal>`, where the ordinal is this asset's index
    among the same-named assets of the room, sorted by position.

    The ordinal is what makes a hall with four benches survive a regen: the
    plan emits the same names at the same coordinates, so bench #2 is still
    bench #2 even though every id changed."""
    same = sorted(
        (a for a in (assets or []) if (a.get("name") or "") == (name or "")),
        key=lambda a: (round(a.get("x") or 0, 3), round(a.get("z") or 0, 3)))
    return same, f"{_room_key(conn, room_id)}|{name}"


def _key_for(conn, room_id, asset, assets):
    same, base = asset_key(conn, room_id, asset.get("name"), assets)
    try:
        idx = [a.get("id") for a in same].index(asset.get("id"))
    except ValueError:
        idx = 0
    return f"{base}#{idx}"


def _load(conn):
    try:
        res = conn.execute("MATCH (g:GameState) RETURN g.pose_book")
        if res.has_next():
            raw = res.get_next()[0]
            return json.loads(raw) if raw else {}
    except Exception:
        pass
    return {}


def _save(conn, book):
    try:
        conn.execute("MATCH (g:GameState) SET g.pose_book = $s",
                     {"s": json.dumps(book)})
    except Exception as exc:
        print(f"[pose_book] save skipped: {exc}")


def pop_dirty():
    """True once if anything has been claimed or released since the last ask."""
    n = _DIRTY["n"]
    _DIRTY["n"] = 0
    return n > 0


def _live(book, cid, now_min):
    rec = book.get(cid)
    if not rec:
        return None
    until = rec.get("until")
    if until is not None and until <= now_min:
        # A rise (RISE_HOLD_MIN) lives on while she is in the lord's talk:
        # rise_talk_closed starts its last minutes when the talk closes.
        if rec.get("src") == RISE_SRC and _in_lords_talk(cid):
            return rec
        return None
    return rec


def _in_lords_talk(cid):
    """True while `cid` is a member of the lord's open parley. Only asked of
    an EXPIRED rise record, so never on the hot path. Never raises."""
    try:
        import mainref
        M = mainref.live_main()
        return bool(M is not None
                    and cid in (getattr(M, "active_parley_members", None) or ()))
    except Exception:
        return False


def get(conn, cid, now_min, assets=None, room_id=None):
    """This soul's binding, or None. Resolves in three steps: the live asset
    id; else a rebind by the derived key (writing the new id back, once, on
    the read that noticed); else the pose is dead and the record is dropped."""
    book = _load(conn)
    rec = _live(book, cid, now_min)
    if rec is None:
        if cid in book:
            book.pop(cid, None)
            _save(conn, book)
        return None
    if assets is None:
        return rec
    ids = {a.get("id") for a in assets}
    base, _slot = split_slot(rec.get("station"))
    if base is None and rec.get("verb") in FLOOR_VERBS:
        # A FLOOR HOLD (hold_floor) names no furnishing, so there is no id to
        # lose to a regen — and dropping it here would hand the soul straight
        # back to the schedule's chair.
        return rec
    if base in ids:
        return rec
    # The id died. Try the durable key against what is in the room now.
    want = rec.get("key")
    if want and room_id:
        for a in assets:
            if _key_for(conn, room_id, a, assets) == want:
                slot = rec.get("slot")
                rec["station"] = f"{a['id']}:{slot}" if slot else a["id"]
                rec["name"] = a.get("name")
                book[cid] = rec
                _save(conn, book)
                return rec
    book.pop(cid, None)
    _save(conn, book)
    return None


def peek(conn, cid, now_min, assets=None, room_id=None, book=None):
    """get(), PURE: the same three-step resolution, but it never writes the
    book back and never marks it dirty. An expired record, or one whose
    furnishing is gone, simply reads as None; a rebind by key is applied to
    a COPY. For reads that must not mutate the world — a prompt build, and
    the room-entry preload, which reads the book of a room the player is
    only looking into (`book` lets one load serve a whole room)."""
    book = _load(conn) if book is None else book
    rec = _live(book, cid, now_min)
    if rec is None:
        return None
    if assets is None:
        return rec
    ids = {a.get("id") for a in assets}
    base, _slot = split_slot(rec.get("station"))
    if base is None and rec.get("verb") in FLOOR_VERBS:
        return rec
    if base in ids:
        return rec
    want = rec.get("key")
    if want and room_id:
        for a in assets:
            if _key_for(conn, room_id, a, assets) == want:
                slot = rec.get("slot")
                out = dict(rec)
                out["station"] = f"{a['id']}:{slot}" if slot else a["id"]
                out["name"] = a.get("name")
                return out
    return None


def _live_locations():
    """The game's live soul->room map, or None when no game is wired (a
    probe). Lazy: move_engine is main's, not ours to import at load."""
    try:
        import move_engine
        return move_engine._get_locations()
    except Exception:
        return None


def occupants(conn, room_id, now_min, book=None, locations=None):
    """`{bare asset id: [(cid, slot), ...]}` for one room. A booking whose
    soul is KNOWN to stand in another room holds nothing here (bookings
    follow rooms); a soul the map does not know keeps hers."""
    book = _load(conn) if book is None else book
    locations = _live_locations() if locations is None else locations
    out = {}
    for cid, rec in book.items():
        if rec.get("room") != room_id:
            continue
        if locations and locations.get(cid) not in (None, room_id):
            continue
        if _live(book, cid, now_min) is None:
            continue
        base, slot = split_slot(rec.get("station"))
        if base:
            out.setdefault(base, []).append((cid, slot or rec.get("slot")))
    return out


def claim(conn, cid, room_id, asset, verb, now_min, *, minutes=None,
          slot=None, src="act", assets=None, manner=None):
    """Book `cid` onto `asset`. The ONE writer.

    -> {"ok", "slot", "reason", "occupant"} — `reason` is a key the caller
    turns into an in-fiction refusal, never an HTTP error.
    """
    if not asset or not asset.get("id"):
        return {"ok": False, "slot": None, "reason": "no_asset", "occupant": None}
    name = asset.get("name") or ""
    book = _load(conn)
    taken = occupants(conn, room_id, now_min, book).get(asset["id"], [])
    taken = [(c, s) for c, s in taken if c != cid]
    places = posture.slots_for(name)
    babe = next((c for c, _s in taken
                 if (book.get(c) or {}).get("src") == INFANT_SRC), None)
    if babe:
        # A babe laid here holds the WHOLE furnishing (body_truth.
        # infant_places): nobody lies down beside or on top of her.
        return {"ok": False, "slot": None, "reason": "taken",
                "occupant": babe}
    free = [s for s in places if s not in {s2 for _c, s2 in taken}]
    if slot is not None and slot in free:
        chosen = slot
    elif free:
        chosen = free[0]
    else:
        return {"ok": False, "slot": None,
                "reason": "full" if len(places) > 1 else "taken",
                "occupant": taken[0][0] if taken else None}

    book = _bounded(book, now_min)
    # ONE RECORD PER SOUL: writing this one IS the release of whatever she
    # held before. Reported, so a caller can tell a deliberate move off one
    # furnishing onto another from a first sitting.
    _prev = _live(book, cid, now_min)
    moved_from = (_prev or {}).get("station")

    book[cid] = {
        "station": f"{asset['id']}:{chosen}" if chosen else asset["id"],
        "key": _key_for(conn, room_id, asset, assets or [asset]),
        "slot": chosen,
        "name": name,
        "room": room_id,
        "verb": verb,
        "since": now_min,
        "until": None if minutes is None else now_min + int(minutes),
        "src": src,
    }
    _set_manner(book[cid], verb, manner)
    # A fresh record is a fresh posture: anyone placed in relation to this
    # body (set_place) was placed against where it WAS.
    _drop_pointing(book, cid)
    _save(conn, book)
    _DIRTY["n"] += 1
    return {"ok": True, "slot": chosen, "reason": None, "occupant": None,
            "station": book[cid]["station"], "moved_from": moved_from}


def _bounded(book, now_min):
    """Bounded, expired first then oldest."""
    if len(book) > MAX_RECORDS:
        book = {c: r for c, r in book.items() if _live(book, c, now_min)}
        if len(book) > MAX_RECORDS:
            for c in sorted(book, key=lambda c: book[c].get("since") or 0)[
                    :len(book) - MAX_RECORDS]:
                book.pop(c, None)
    return book


# A body on its own two feet (or knees) by her OWN choice. Without a record
# the next resolve_room saw an unbound soul and sat her straight back down by
# her schedule — so a soul who wrote [stand] mid-parley was re-seated on the
# very next roster refresh and her next prompt said "seated on the bench"
# while she had just risen (playtest 2026-09-26). The hold is bounded: it is
# a choice made in a moment, and the day may call her to a bench or a bed
# again later.
# THE GROUND (street-bodies, 2026-09-28): a soul may also SIT or LIE on the
# bare floor or ground (db/deed_menu's virtual station) — the same hold, no
# furnishing, with `ground` naming what she is on ("ground" | "floor") so
# body_truth can say it.
FLOOR_VERBS = ("stand", "kneel", "sit", "lie")
FLOOR_HOLD_MIN = 120
GROUND_NOUNS = ("ground", "floor")
# THE MANNER OF A KNEEL (user 11-24): one verb, one stance, three bodies -
# None (plain, hands in the lap), "pray" (hands together) or "homage" (one
# knee, hand on the heart). It rides the kneel's own record, so a stand or any
# fresh posture drops it; everything that asks "is she kneeling" still reads
# verb "kneel" and never sees it.
KNEEL_MANNERS = ("pray", "homage")


def _set_manner(rec, verb, manner):
    if verb == "kneel" and manner in KNEEL_MANNERS:
        rec["manner"] = manner


def hold_floor(conn, cid, room_id, verb, now_min, minutes=FLOOR_HOLD_MIN,
               src="act", ground=None, manner=None, x=None, z=None):
    """Book `cid` as deliberately on the floor (standing, kneeling, sitting
    or lying) in `room_id`: no furnishing, and resolve_room will not assign
    her one while the hold lives. Replaces any furniture binding she had.
    `ground`: "ground" | "floor" when she took the posture ON it (the deed
    menu's ground station), else None."""
    if verb not in FLOOR_VERBS or not room_id:
        return False
    if verb != "stand" and (x is None or z is None) and conn is not None:
        try:
            from db import earshot as _ear
            scene = _ear.scene_of(conn, str(room_id))
            if scene:
                sp = _ear.last_spot(scene, cid) or _ear.last_spot(str(room_id), cid)
                if sp is not None:
                    x, z = float(sp[0]), float(sp[1])
        except Exception:
            pass
    book = _bounded(_load(conn), now_min)
    book[cid] = {
        "station": None, "key": None, "slot": None, "name": None,
        "room": room_id, "verb": verb, "since": now_min,
        "until": now_min + int(minutes), "src": src,
    }
    if x is not None and z is not None:
        book[cid]["x"] = float(x)
        book[cid]["z"] = float(z)
    if ground in GROUND_NOUNS:
        book[cid]["ground"] = ground
    _set_manner(book[cid], verb, manner)
    _drop_pointing(book, cid)
    _save(conn, book)
    _DIRTY["n"] += 1
    return True


# A RISE FOR A BEAT (body authority P4): /api/pose/rise stands a soul up so
# the client may walk her - to greet the lord, to a knock, into a bout. She
# chose no stand of her own, so she is not held for FLOOR_HOLD_MIN (two hours
# on her feet before her hour could seat her again): the hold lasts while she
# is in the lord's talk (_live), then RISE_HOLD_MIN from its close, or from
# the rise itself when no talk follows - whichever is later.
RISE_HOLD_MIN = 15
RISE_SRC = "rise"
# A babe laid on a cradle or a bed (body_truth.infant_places, /api/room): the
# whole furnishing is hers - claim refuses it, resolve_room assigns it nobody.
INFANT_SRC = "infant"


def hold_rise(conn, cid, room_id, now_min):
    """A floor stand for a client-staged beat (see RISE_HOLD_MIN)."""
    return hold_floor(conn, cid, room_id, "stand", now_min,
                      minutes=RISE_HOLD_MIN, src=RISE_SRC)


def rise_talk_closed(conn, cids, now_min):
    """The lord's talk closed: each member's rise now runs its last
    RISE_HOLD_MIN from this minute (never shortened). One load, one save."""
    if not cids:
        return 0
    book = _load(conn)
    n = 0
    for cid in cids:
        rec = book.get(cid)
        if rec and rec.get("src") == RISE_SRC \
                and int(rec.get("until") or 0) < now_min + RISE_HOLD_MIN:
            rec["until"] = now_min + RISE_HOLD_MIN
            n += 1
    if n:
        _save(conn, book)
    return n


def drop_parley_pose(cid, sess=None):
    """A soul who stood (a floor hold) keeps no acted pose or stance from the
    talk: body_truth reads those maps when the book is silent or a stance
    is set, and would seat her back on the chair she walked off. Fail-soft."""
    try:
        import mainref
        M = mainref.live_main()
        for mp in (M.parley_poses, M.parley_stances,
                   getattr(sess, "poses", None), getattr(sess, "stances", None)):
            if mp is not None:
                mp.pop(cid, None)
    except Exception:
        pass


def migrate_legacy_station(conn, cid, room_id, now_min):
    """Pre-P1c saves kept the player's clicked chair/bed in pose_store only.
    One-time: book it (lie for a bed, sit otherwise) and strip it from
    pose_store, so resolve_room cannot seat another soul in it. -> True when
    a station was migrated. Fail-soft."""
    try:
        from db import pose_store
        fp = pose_store.get_pose(conn, cid) or {}
        st = fp.get("station")
        if not st:
            return False
        migrated = False
        if peek(conn, cid, now_min) is None and fp.get("ref") == room_id:
            import act_engine
            base, slot = split_slot(st)
            assets = act_engine.affordances_for(conn, room_id)["assets"]
            asset = next((a for a in assets if a.get("id") == base), None)
            if asset:
                verb = fp.get("verb") or ("lie" if asset.get("kind") == "rest"
                                          else "sit")
                migrated = bool(claim(conn, cid, room_id, asset, verb, now_min,
                                      slot=slot, assets=assets,
                                      src="act").get("ok"))
        fp = dict(fp)
        fp.pop("station", None)
        fp.pop("verb", None)
        pose_store.set_pose(conn, cid, fp)
        return migrated
    except Exception as exc:
        print(f"[pose_book] legacy station migration skipped: {exc}")
        return False


def is_floor_hold(rec):
    """A hold_floor record: no furnishing, a floor verb."""
    return bool(rec) and not rec.get("station") \
        and rec.get("verb") in FLOOR_VERBS


def drop_moved_bookings(conn, locations):
    """BOOKINGS FOLLOW ROOMS. Drop every booking (station claim, floor hold)
    whose soul stands somewhere else now (`locations`: main.character_locations)
    and every placement aimed at a soul who is no longer in the placed
    body's room - in ONE load/save, so a batch pass never writes per soul.
    A soul the map does not know is left alone. -> the cids dropped. Called
    once per batch (tick passes, the idle pump and pulse, resolve_room); no
    save when nothing moved."""
    if not locations:
        return []
    book = _load(conn)
    gone = [cid for cid, rec in book.items()
            if locations.get(cid) is not None
            and locations.get(cid) != rec.get("room")]
    for cid in gone:
        book.pop(cid, None)
    hit = bool(gone)
    for cid, rec in book.items():
        to = rec.get("place_to")
        if to and locations.get(to) not in (None, rec.get("room")):
            for k in _PLACE_KEYS:
                rec.pop(k, None)
            hit = True
    if not hit:
        return []
    _save(conn, book)
    _DIRTY["n"] += 1
    return gone


def drop_moved_floor_holds(conn, locations):
    """Old name, kept for its callers: the general sweep covers floor holds."""
    return drop_moved_bookings(conn, locations)


# FACING (db/bind_rules' `face` act). Which way a body is turned rides the
# body's OWN record, so it lives exactly as long as the posture it was turned
# in: every claim() and hold_floor() writes a fresh record, and a fresh
# posture faces the room again. A body with no record (free, or seated by its
# schedule and never written) gets a floor hold to carry it — the one honest
# record for a body standing where it stands.
FACINGS = ("away", "toward")


def set_facing(conn, cid, facing, room_id, now_min, to=None, src="act"):
    """Turn `cid` `facing` ("away" | "toward"; None clears) relative to `to`
    (a cid or None). -> True when written."""
    if facing is not None and facing not in FACINGS:
        return False
    book = _load(conn)
    rec = _live(book, cid, now_min)
    if rec is None or rec.get("room") != room_id:
        if not room_id:
            return False
        if facing is None:
            return False
        hold_floor(conn, cid, room_id, "stand", now_min, src=src)
        book = _load(conn)
        rec = book.get(cid)
        if rec is None:
            return False
    rec["facing"] = facing
    rec["facing_to"] = to if facing else None
    book[cid] = rec
    _save(conn, book)
    _DIRTY["n"] += 1
    return True


def facing_of(rec):
    """(facing, facing_to) off a book record — (None, None) when unturned."""
    if not rec:
        return None, None
    return rec.get("facing"), rec.get("facing_to")


# PLACEMENT (db/bind_gate.place, the wheel's Pose tab). Where a body stands or
# lies in relation to ANOTHER body: `place` (front | behind | beside),
# `place_to` (the cid it is placed against) and `place_lying` (the pair lie
# together on one bed or the bare floor). It rides the body's OWN record, like
# `facing`, and for the same reason: every claim() and hold_floor() writes a
# fresh record, so a placement lives exactly as long as the posture it was
# taken in. The mirror law is THE TARGET'S: when the soul a placement points AT
# gets a fresh record, releases, or leaves the room, every placement aimed at
# it is dropped (_drop_pointing) - a body cannot stand "behind" someone who has
# since sat down or walked off. The writers of the other lanes that end a
# placement (a walk, a follow, a blow, a station) call clear_placement.
PLACES = ("front", "behind", "beside")
_PLACE_KEYS = ("place", "place_to", "place_lying", "place_at")


def _drop_pointing(book, cid, keep_room=None):
    """Strip the placement off every record that points AT `cid` (in `book`,
    in place). `keep_room`: spare the ones whose own room IS that room (the
    target is still with them). -> True when any was dropped. No save."""
    hit = False
    for other, rec in book.items():
        if other == cid or not isinstance(rec, dict):
            continue
        if rec.get("place_to") != cid:
            continue
        if keep_room is not None and rec.get("room") == keep_room:
            continue
        for k in _PLACE_KEYS:
            rec.pop(k, None)
        hit = True
    return hit


def set_place(conn, cid, do, room_id, now_min, to, lying=False, src="act"):
    """Place `cid` `do` ("front" | "behind" | "beside") the body `to`; `lying`
    when the pair lie together. A body with no live record in `room_id` gets a
    standing floor hold to carry it (as set_facing does) - a STANDING caller
    has already called hold_floor. -> True when written."""
    if do not in PLACES or not to or not room_id:
        return False
    book = _load(conn)
    rec = _live(book, cid, now_min)
    if rec is None or rec.get("room") != room_id:
        hold_floor(conn, cid, room_id, "stand", now_min, src=src)
        book = _load(conn)
        rec = book.get(cid)
        if rec is None:
            return False
    rec["place"] = do
    rec["place_to"] = to
    rec["place_lying"] = bool(lying)
    # Real-clock stamp (placed_ago). The player's own staging walk posts with
    # `keep_place`, so player_api.set_player_pose leaves the placement alone.
    rec["place_at"] = time.time()
    book[cid] = rec
    _save(conn, book)
    _DIRTY["n"] += 1
    return True


def clear_placement(conn, cid):
    """Drop `cid`'s own placement, leaving the posture. -> True when there
    was one."""
    book = _load(conn)
    rec = book.get(cid)
    if not isinstance(rec, dict) or not any(k in rec for k in _PLACE_KEYS):
        return False
    for k in _PLACE_KEYS:
        rec.pop(k, None)
    book[cid] = rec
    _save(conn, book)
    _DIRTY["n"] += 1
    return True


def clear_placements_to(conn, cid):
    """Drop every placement aimed AT `cid` (the target moved or changed).
    -> True when any was dropped."""
    book = _load(conn)
    if _drop_pointing(book, cid):
        _save(conn, book)
        _DIRTY["n"] += 1
        return True
    return False


def clear_pair_placements(conn, cids):
    """THE HOLD LIFECYCLE'S DOOR (plans/intimate-poses.md, review decision 1):
    drop the placement of EVERY body in `cids` (whomever it was aimed at) and
    every placement aimed AT any of them, leaving the postures. A hold begins
    and ends through this, so a held pair is steered by the hold alone and a
    hold's end leaves no placement behind. One load, one save. -> True when
    anything was dropped."""
    ids = [c for c in dict.fromkeys(cids or ()) if c]
    if not ids:
        return False
    book = _load(conn)
    hit = False
    for c in ids:
        rec = book.get(c)
        if isinstance(rec, dict) and any(k in rec for k in _PLACE_KEYS):
            for k in _PLACE_KEYS:
                rec.pop(k, None)
            hit = True
        if _drop_pointing(book, c):
            hit = True
    if hit:
        _save(conn, book)
        _DIRTY["n"] += 1
    return hit


def close_to(conn, cid, room_id, now_min, locations=None, book=None):
    """THE CLOSENESS, BOTH WAYS (grounding, 2026-11-10): the cids `cid` is
    already placed against (before, behind or beside, standing or lying), and
    the cids placed against `cid` - live records in `room_id` only, and, where
    `locations` (main.character_locations) knows a soul, only while that soul
    stands in `room_id` (body_truth._place_fields' own reading). PURE: reads,
    never writes. The deed menu stops offering `approach` at these; a soul
    already at one's elbow does not walk over again."""
    out = set()
    if not cid or not room_id:
        return out
    book = _load(conn) if book is None else book

    def _here(c):
        if locations and locations.get(c) is not None:
            return locations.get(c) == room_id
        return True
    if not _here(cid):
        return out
    mine = _live(book, cid, now_min)
    if isinstance(mine, dict) and mine.get("room") == room_id:
        _pl, to, _ly = place_of(mine)
        if to and to != cid and _here(to):
            out.add(to)
    for other, rec in book.items():
        if other == cid or not isinstance(rec, dict):
            continue
        if rec.get("place_to") != cid or not rec.get("place"):
            continue
        if _live(book, other, now_min) is None or rec.get("room") != room_id:
            continue
        if _here(other):
            out.add(other)
    return out


def ride_of(conn, cid, now_min):
    """The furnishing `cid` is booked on right now, as {station, slot, verb},
    or None (a free body, a floor hold, an expired record). PURE: nothing is
    written back (peek's rule) - the hold snapshot's read of what it rides."""
    rec = peek(conn, cid, now_min)
    if not rec or not rec.get("station"):
        return None
    return {"station": rec.get("station"), "slot": rec.get("slot"),
            "verb": rec.get("verb")}


def placed_ago(conn, cid):
    """Real seconds since `cid`'s placement was made, or None when `cid` has
    none."""
    rec = _load(conn).get(cid)
    if not isinstance(rec, dict) or not rec.get("place"):
        return None
    at = rec.get("place_at")
    return (time.time() - float(at)) if at else 1e9


def place_of(rec):
    """(place, place_to, place_lying) off a book record - (None, None, False)
    when unplaced."""
    if not rec or not rec.get("place") or not rec.get("place_to"):
        return None, None, False
    return rec.get("place"), rec.get("place_to"), bool(rec.get("place_lying"))


def release(conn, cid):
    book = _load(conn)
    had = book.pop(cid, None) is not None
    # Whoever was placed against this body (set_place) is placed against
    # no one - even when the body itself held no record.
    pointed = _drop_pointing(book, cid)
    if had or pointed:
        _save(conn, book)
        _DIRTY["n"] += 1
    return had


def forget_player(conn, old_pid=None, new_pid=None):
    """Release the dead lord's seat/bed/floor claims, any placements or facings
    relative to him, and his persisted sub-room pose."""
    if conn is None or not old_pid:
        return
    book = _load(conn)
    dirty = book.pop(old_pid, None) is not None
    if _drop_pointing(book, old_pid):
        dirty = True
    for rec in book.values():
        if isinstance(rec, dict) and rec.get("facing_to") == old_pid:
            rec.pop("facing", None)
            rec.pop("facing_to", None)
            dirty = True
    if dirty:
        _save(conn, book)
        _DIRTY["n"] += 1
    try:
        from db import pose_store
        pose_store.clear_pose(conn, old_pid)
    except Exception:
        pass


def _pref_rank(stance, name, proud=False):
    """Humbler furniture first within a stance, so a steward still dines on
    the bench rather than the throne (posture.FURNITURE_PREFERENCE) — and the
    PROUD order (posture.FURNITURE_PRECEDENCE) for a soul whose rank earns
    it, which is what puts the lord on his throne while the hall keeps to
    its benches."""
    prefs = (posture.FURNITURE_PRECEDENCE if proud
             else posture.FURNITURE_PREFERENCE).get(stance)
    if not prefs:
        return 0
    return next((i for i, p in enumerate(prefs) if p.search(name or "")),
                len(prefs))


def _is_valet_attendant(conn, cid):
    """bf1107 D-SERV-3: a page / handmaid / valet bound to a living master (the soul whose pallet
    valet_engine.ensure_pallets lays). Never raises."""
    try:
        from db import noble_lodging
        return bool(noble_lodging._is_bedside_attendant(conn, cid))
    except Exception:
        return False


def _is_valet_pallet(asset):
    """An asset laid by valet_engine (blob {"valet": true}) - as against a kitchen boy's own straw."""
    blob = (asset or {}).get("blob")
    if not blob:
        return False
    if isinstance(blob, dict):
        return bool(blob.get("valet"))
    try:
        import json as _json
        b = _json.loads(blob)
        return bool(isinstance(b, dict) and b.get("valet"))
    except Exception:
        return False


def _beds_of_others(conn, cid, room_id):
    """True when `room_id` is not `cid`'s own bed room, not a common room of
    bunks (noble_lodging._COMMON_BED_ROLES, where a free place is anyone's),
    and another living soul sleeps there: its beds are someone's own. Never
    raises (False)."""
    try:
        own = conn.execute("MATCH (c:Character {id: $c})-[:SLEEPS_AT]->"
                           "(r:LocationNode) RETURN r.id", {"c": cid})
        if own.has_next() and own.get_next()[0] == room_id:
            return False
        from db.noble_lodging import _COMMON_BED_ROLES
        res = conn.execute("MATCH (r:LocationNode {id: $r}) RETURN r.blob",
                           {"r": room_id})
        blob = res.get_next()[0] if res.has_next() else None
        import json as _json
        role = str((_json.loads(blob or "{}") or {}).get("room_role")
                   or "").lower()
        if role in _COMMON_BED_ROLES:
            return False
        res = conn.execute(
            "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode {id: $r}) "
            "WHERE c.id <> $c AND coalesce(c.is_dead, false) = false "
            "RETURN count(c)", {"r": room_id, "c": cid})
        return bool(res.has_next() and res.get_next()[0])
    except Exception:
        return False


def _throne_barred(name, rank):
    """THE THRONE IS ONE SEAT AND IT HAS ONE OWNER.

    `proud` is STATION_RANK >= 4, which is NOBLE — so the lord's brother, his
    sister, a visiting baron and anyone else the roster called noble read the
    proud end of the vocabulary and the proud end opens with `throne`.
    They were not stealing it; they were told it was the best seat and they
    outranked the bench. Asked for plainly: "can we make sure no-one sits on
    the throne apart from the ruler?"

    Only STATION_RANK 'ruler' (5) may take it. (The dais it stands on is no
    seat at all since 10-31 — posture.FURNITURE_KINDS — so the lord's kin
    take the proudest CHAIR the hall has.)
    """
    return posture.THRONE_RE.search(name or "") is not None and int(rank or 0) < 5


def _on_the_move(cids):
    """Souls whose feet a walking lane owns right now: a tail (follow, the
    player's or anyone's), a lead (walking, or waiting at the destination for
    the one she leads), or a walking hold (arm / hand). The idle engine's
    notes are the one record of all three. Never raises; an engine that will
    not import has nobody on the move.

    Why it matters (bug inbox 20261115-121655): Halla followed the lord into
    the Great Parlour at the meal hour and the room read sat her on a chair
    by her schedule - persisted - while she stood at his side. Her prompt
    said she was seated mid-meal, the client held the chair for her, a [sit]
    there read as already done, and the embrace treated her as seated."""
    try:
        from db import idle_engine as _ie
    except Exception:
        return set()
    out = set()
    for c in cids:
        try:
            # Only an arm-in-arm WALK counts (Carbon review 11-15): a hand
            # held on a bench is a _held_poses hold_hands too, and counting
            # it evicted a seated woman from her chair on the server.
            if (_ie.following_target(c) or _ie.leading_target(c)
                    or "arm" in (_ie.walking_holds_of(c) or {}).values()):
                out.add(c)
        except Exception:
            continue
    return out


def _abed_by_leader(conn, room_id, cids, now_min, activity_of=None):
    """Tails ASLEEP BESIDE THE ONE THEY FOLLOW (G#22): at the household's
    night, a soul on a tail whose leader is in this very room with her, and
    who is abed herself (a rest booking here, or an hour that has her abed),
    is not on the move - the follow lane owns her feet when he walks, not her
    sleep while he does not. A companion sharing the lord's inn chamber was
    stood up at 03:00 by the walking-lane rule. -> a set; never raises."""
    try:
        import world_clock
        _d, _mm = world_clock.split_tick(now_min)
        if not world_clock.household_night_hour(_d, _mm // 60):
            return set()
        from db import idle_engine as _ie
        locs = _live_locations() or {}
        book = _load(conn)
        out = set()
        for c in cids:
            lead = _ie.following_target(c)
            if not lead or locs.get(lead) != room_id \
                    or locs.get(c) not in (None, room_id):
                continue
            rec = _live(book, c, now_min) or {}
            if ((rec.get("room") == room_id
                 and posture.furniture_kind(rec.get("name")) == "rest")
                    or posture.stance_for_activity(
                        (activity_of or {}).get(c)) == "rest"):
                out.add(c)
        return out
    except Exception:
        return set()


def resolve_room(conn, room_id, cids, now_min, *, assets=None,
                 activity_of=None, write=True, moving=None):
    """Bind everyone in one room to a real furnishing, and say which.

    Lazy and room-scoped ON PURPOSE. Only the player's room and its neighbours
    are ever looked at, and _castle_pass is "positions only" by its own
    docstring and runs the whole fort roster every tick — so assignment
    belongs here, at the moment someone actually looks, not in the tick.

    -> {cid: {station_id, asset_id, slot, kind, verb, furniture_name, source}}
       source: "bound"    they chose it, or it was persisted
               "assigned" the server sat them here just now
               "free"     nothing in the room serves; the client's own
                          free-floor spiral takes over

    `moving` (default: _on_the_move over `cids`) - souls on a walking lane.
    The schedule never seats one (pass 2 leaves her free, on her feet), and a
    seat the SERVER gave her before she set off is stale and dropped; only a
    posture she took herself in this room (an act / bracket / floor hold)
    still binds her.
    """
    if moving is None:
        moving = _on_the_move(cids)
    moving = set(moving or ())
    if moving:
        moving -= _abed_by_leader(conn, room_id, moving, now_min, activity_of)
    if write:   # a read-only look never writes the book
        drop_moved_bookings(conn, _live_locations())
    if assets is None:
        # Lazy: act_engine imports the posture vocabulary, so a module-level
        # import here would close the circle.
        import act_engine
        assets = act_engine.affordances_for(conn, room_id)["assets"]
    out = {}
    taken = {}   # bare asset id -> set of slots
    book = _load(conn)
    # A babe laid here (INFANT_SRC) holds her whole furnishing: the hour
    # never sits or lays a grown body over her (bookings follow rooms, as
    # occupants reads them).
    _locs = _live_locations() or {}
    for _bc, _br in book.items():
        if _br.get("src") == INFANT_SRC and _br.get("room") == room_id \
                and _bc not in cids and _live(book, _bc, now_min) \
                and _locs.get(_bc) in (None, room_id):
            _bb, _bs = split_slot(_br.get("station"))
            if _bb:
                taken.setdefault(_bb, set()).update(
                    posture.slots_for(_br.get("name")) or [_bs])

    # Pass 1: everyone already bound holds their ground. Sorted so a refresh
    # is deterministic whatever order the roster arrived in.
    # A READ-ONLY resolve (write=False: a prompt build, the room-entry
    # preload of a neighbouring room) PEEKS: get() evicts and rebinds by
    # writing the book back, which a look must never do.
    for cid in sorted(cids):
        rec = (get(conn, cid, now_min, assets=assets, room_id=room_id)
               if write else
               peek(conn, cid, now_min, assets=assets, room_id=room_id,
                    book=book))
        if not rec or rec.get("room") != room_id:
            continue
        if cid in moving and rec.get("src") == "assigned":
            # The schedule's seat, given before she fell in behind someone:
            # she is on her feet now. Dropped from the book on a writing read
            # so the next read and the client agree.
            if write:
                release(conn, cid)
            continue
        _act = (activity_of or {}).get(cid)
        if (rec.get("src") == "assigned" and _act
                and posture.furniture_kind(rec.get("name")) == "rest"
                and posture.stance_for_activity(_act) != "rest"):
            # MORNING LEAVES THE BED (BC B4.6): the hour's bed (an assigned
            # sleeper, no verb of her own) is kept only while her hour still
            # has her abed. Up and about in the same chamber at dawn, she was
            # left lying there all day; pass 2 places her by her day.
            if write:
                release(conn, cid)
            continue
        base, slot = split_slot(rec.get("station"))
        if base:
            taken.setdefault(base, set()).add(slot)
        # A DELIBERATE VERB BEATS THE FURNITURE'S OWN KIND. Sitting on a bed
        # is a place you can take now, and the furniture kind alone would
        # narrate her lying down. Only a chosen act ('act'/'bracket') counts:
        # a server-assigned pose carries no verb and keeps the furniture kind.
        chosen = (posture.ACT_STANCES.get(rec.get("verb"))
                  if rec.get("src") in ("act", "bracket") else None)
        out[cid] = {
            "station_id": rec.get("station"), "asset_id": base,
            "slot": slot,
            "kind": chosen or posture.furniture_kind(rec.get("name")) or "stand",
            "verb": rec.get("verb"), "furniture_name": rec.get("name"),
            "source": "bound",
            # A posture taken on the bare ground or floor (hold_floor).
            "ground": rec.get("ground") if not base else None,
            "manner": rec.get("manner"),
        }

    # Pass 2: the rest are seated by what their day has them doing.
    # PRECEDENCE: the higher station picks FIRST, and picks from the proud
    # end of the vocabulary — the lord takes the throne while the hall keeps
    # to its benches. Rank comes off the DB and ties break on cid, so the
    # idempotency law holds unchanged.
    unbound = [c for c in sorted(cids) if c not in out]
    ranks = {}
    if unbound:
        try:
            from db import eyeshot
            ranks = eyeshot._station_ranks(conn, unbound)
        except Exception:
            ranks = {}
    for cid in sorted(unbound, key=lambda c: (-ranks.get(c, 0), c)):
        if cid in out:
            continue
        activity = (activity_of or {}).get(cid)
        want = posture.stance_for_activity(activity)
        placed = None
        if cid in moving:
            # On a walking lane: on her feet, whatever the hour says.
            out[cid] = {"station_id": None, "asset_id": None, "slot": None,
                        "kind": "stand", "verb": None,
                        "furniture_name": None, "source": "free"}
            continue
        if want:
            proud = ranks.get(cid, 0) >= 4
            cands = [a for a in assets
                     if posture.furniture_kind(a.get("name")) == want
                     and not _throne_barred(a.get("name"), ranks.get(cid, 0))
                     # a mat rolled up by day is no bed (act_engine's lie and
                     # body_truth.infant_places refuse it too)
                     and not (want == "rest" and a.get("rolled") is True)]
            # bf1107 D-SERV-3: a BEDSIDE ATTENDANT (the page, the handmaid) lying down in the
            # master's chamber takes the pallet laid for the valet (valet_engine._mint_pallet marks
            # it {"valet": true}) before anything else, whatever the name sort says.
            valet_first = (want == "rest" and _is_valet_attendant(conn, cid))
            if valet_first and _beds_of_others(conn, cid, room_id):
                # HELD OUTSIDE HIS LORD'S BARRED DOOR (BC night, user 12-02):
                # he lies on the floor of the room he waits in, never in a
                # bed of another soul's own chamber.
                cands = []
            # The ROW decides (one furniture word per row, posture.py); the
            # name and id only order two pieces of the SAME word, for the
            # idempotency law. An alphabetical tie between two different
            # words is how "Dais" beat "Throne" (bug inbox 10-31).
            cands.sort(key=lambda a: (0 if (valet_first and _is_valet_pallet(a)) else 1,
                                      _pref_rank(want, a.get("name"), proud),
                                      str(a.get("name")), str(a.get("id"))))
            for a in cands:
                places = posture.slots_for(a.get("name"))
                used = taken.get(a.get("id"), set())
                free = [s for s in places if s not in used]
                if free:
                    placed = (a, free[0])
                    break
        if not placed:
            # No free seat: she stands - "seated" with no seat under her was
            # a body the client stood up and the rail still called seated
            # (bug inbox 10-29; posture.physical_state does the same).
            out[cid] = {"station_id": None, "asset_id": None, "slot": None,
                        "kind": "stand" if want == "seat" else (want or "stand"),
                        "verb": None, "furniture_name": None, "source": "free"}
            continue
        a, slot = placed
        taken.setdefault(a["id"], set()).add(slot)
        sid = f"{a['id']}:{slot}" if slot else a["id"]
        out[cid] = {
            "station_id": sid, "asset_id": a["id"], "slot": slot,
            # `verb` stays None: the server sat them here, nobody CHOSE it, and
            # rule 1c says a posture nobody took must never be narrated as a
            # deliberate act.
            "kind": want, "verb": None, "furniture_name": a.get("name"),
            "source": "assigned",
        }
        # Persist only a SETTLING stance, and only the first time. An assigned
        # "stand" is not worth a row, and writing on every pulse would turn a
        # look into a write storm for no gain — the assignment is deterministic
        # (sorted cids, ranked furniture) so it comes out the same either way.
        if write and want in ("seat", "rest", "warm", "work"):
            claim(conn, cid, room_id, a, None, now_min, slot=slot,
                  src="assigned", assets=assets)
    return out


def on_room_change(conn, cid, old_room, new_room):
    """The single-move writers' hook: `cid` went `old_room` -> `new_room`.
    Fires only on a real change. Stepping out and straight back in is two
    changes, so she loses the chair - she stood up to leave. -> True when a
    booking was dropped. Never raises into a mover."""
    if not cid or old_room == new_room:
        return False
    try:
        if not new_room:                       # off the map: nothing to hold
            return bool(old_room) and release(conn, cid)
        return release_on_move(conn, cid, new_room)
    except Exception as exc:
        print(f"[pose_book] on_room_change skipped for {cid}: {exc}")
        return False


def release_on_move(conn, cid, new_room):
    """Drop the binding when a soul leaves the room it was bound in. Without
    this a body stays 'seated on the bench' in a hall it walked out of —
    the same class of staleness door_state.clear_into exists to prevent."""
    book = _load(conn)
    rec = book.get(cid)
    # Whoever was placed against this body in the room it left is placed
    # against nobody now (set_place).
    dropped = _drop_pointing(book, cid, keep_room=new_room)
    if rec and rec.get("room") != new_room:
        book.pop(cid, None)
        _save(conn, book)
        _DIRTY["n"] += 1
        return True
    if dropped:
        _save(conn, book)
        _DIRTY["n"] += 1
    return False
