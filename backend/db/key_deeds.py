"""
key_deeds.py — what a key can become (inn-arrival W2c; plans/inn-arrival.md "2c").

A key is an ItemNode in db/keys.py (the ONE store). This module owns the deeds
done WITH keys; it never keeps a store of its own (every fact rides the key's
blob, a Deed, or the world's own edges):

  STOLEN   ring_cut: in a market/fair crowd a cutpurse may take the LORD's
           whole ring (cutpurse.step calls it, once a half-hour slot, its own
           keyed die). Every key goes to the thief by keys.give (one each) and
           is stamped {stolen_from, stolen_deed, noticed: false}. The deed is
           the existing `theft` (facts key_ring), the lord NOT taught: he
           learns it by noticing (notice_ring_gone) the next time he reaches
           for a key at a locked door the ring would have opened
           (move_engine) or opens his satchel (inventory_api) — never at the
           moment of the theft, never a toast.
  GIVEN    give_key: a key he carries to a soul standing in his room. To one
           who is not his servant it is the `gift` deed (supports.note_gift,
           item_name: the item lane since FX4).
  CUT      the `key_copy` commission (db/commissions.py) calls cut_copy at
           collection: a key of the same door and lock_epoch, issuer 'cut'.
  CHANGED  change_lock: the lock room's lock_epoch goes up (every older key
           dead, copies too). The lord may order it for a door of his own
           keep, standing at it (a smith's fee, at once: the county's smith's
           till, else the county title's chest); castle_keys.reconcile re-cuts
           the office keys (FX-A). Offered with or without a key on him
           (change_lock_view, try_door). The keeper of an inn does it when a
           key is ridden off with (ride_off).
  HOUSEBREAK stolen_key_entry: a locked door passed on a stolen key alone.
  DEMANDED demand_key: a holder who is his SERVANT hands it over at once;
           anyone else answers in the talk — the reach `demand_key`, settled
           by handshake.settle on the soul's own reply_to_offer (settle_demand:
           accept moves it, a refusal is a `slight`).
  CARRIED  carried_inn_keys (the muster panel lists them), return_inn_key (in
           its town only), ride_off (set-out with an inn key: the `theft` deed,
           facts inn_key, known to the keeper, the lock changed, the key dead),
           halt_ride_on (a night's halt: the house takes its keys as the party
           rides on in the morning).
"""
import zlib

from db import keys as K

ISSUER_CUT = "cut"
ISSUER_LOCK = "lock"
P_RING_SLOT = 0.04           # a half-hour slot in a crowd with the lord in it: rare
COPY_FEE = 6                 # pence, the common price of a key cut from another
COPY_MIN = 60                # minutes the smith takes
LOCK_FEE = 12                # pence, a smith refits a lock (at once)
ARMS_SHOPS = ("Blacksmith", "Smithy")

RING_GONE_LINE = ("You reach for your keys: the ring is gone from your belt, "
                  "cut away somewhere in a crowd.")


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, params=None):
    r = _rows(conn, q, params)
    return r[0] if r else None


def _h01(key):
    return (zlib.crc32(str(key).encode("utf-8")) % 100_000) / 100_000.0


def _now(conn):
    from db import lodging
    return lodging.now_abs(conn)


def _alive(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": cid})
    return bool(row) and not bool(row[0])


def _name(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    return str((row or [""])[0] or "")


def _key(conn, key_id):
    """(holder, name, blob) of a key, or None."""
    row = _one(conn, "MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
                     "WHERE i.bonus = 'key' RETURN c.id, i.name, i.blob ORDER BY c.id",
               {"i": key_id or ""})
    if not row:
        return None
    b = K._blob(row[2])
    if b.get("kind") != K.KEY_KIND:
        return None
    return row[0], row[1] or "", b


def _set_blob(conn, key_id, blob):
    K._set_blob(conn, key_id, blob)
    K.forget_memos()


def is_live(conn, blob):
    """A key cut for its room's CURRENT lock (an older one opens nothing)."""
    try:
        return int(blob.get("lock_epoch") or 0) == K.lock_epoch(conn, blob.get("room_id"))
    except (TypeError, ValueError):
        return False


def _same_room(conn, a, b, locations=None):
    ra, rb = K._where_is(conn, a, locations), K._where_is(conn, b, locations)
    if bool(ra) and ra == rb:
        return True
    # THE STREET (diff review 11-12): in a street talk the lord stands on the
    # town node while a townsman's live place is often still his own house or
    # shop (the street draws him outside it). Out in the town, a soul of that
    # town is within reach — the chips only ever offer souls in the talk.
    try:
        import move_engine
        for street, other in ((ra, rb), (rb, ra)):
            if street and other and _type_of_node(conn, street) in ("Settlement", "Village") \
                    and move_engine.outdoor_of(other) == street:
                return True
    except Exception:
        pass
    return False


def _type_of_node(conn, node_id):
    r = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.type", {"i": node_id})
    return (r[0] if r else "") or ""


# ---------------------------------------------------------------------------
# whose a door is, who serves whom
# ---------------------------------------------------------------------------

def _fort_of_room(conn, room_id):
    """The Fortification (or 'Fort') at or above this node, else None - the
    one location-chain resolver (db/location_chain), the climb this copy made."""
    if not room_id:
        return None
    from db import location_chain
    return location_chain.fort_of_location(conn, room_id)


def keep_lord_of_room(conn, room_id):
    """The living ruler of the keep this room stands in, or None."""
    fort = _fort_of_room(conn, room_id)
    if not fort:
        return None
    from db import household_roles
    return household_roles.lord_of_keep(conn, fort)


def is_his_door(conn, lord, blob, now_min=None):
    """Is this key cut for one of the lord's doors? A door of his own keep; a
    room he rents tonight (the inn key of his live booking); or a key that is
    his by its own record (one he gave, had cut, or was handed for a lock he
    changed: blob lord_cid)."""
    if not lord or not isinstance(blob, dict):
        return False
    if blob.get("lord_cid") == lord:
        return True
    if keep_lord_of_room(conn, blob.get("room_id")) == lord:
        return True
    if blob.get("issuer") == K.ISSUER_INN and blob.get("structure_id"):
        from db import lodging
        for b in lodging.bookings_for(blob["structure_id"], now_min, conn=conn):
            if b.get("renter_cid") == lord and (not blob.get("booking_id")
                                                or b.get("id") == blob.get("booking_id")
                                                or b.get("room_name") == blob.get("room_name")):
                return True
    return False


_UNKNOWN_VIAS = ("", "saw_unknown", "told_unknown", "pieced_unknown")


def knows_thief(conn, lord, deed_id, cid):
    """Does the lord know `cid` did this theft? He knows the deed by a way that
    names its doer (never saw_unknown: he found the ring gone, not the hand),
    and `cid` is its actor."""
    if not (lord and deed_id and cid):
        return False
    from db import deeds
    if deeds.via_of(conn, lord, deed_id) in _UNKNOWN_VIAS:
        return False
    try:
        return any(c == cid and r == "actor" for c, r in deeds.cast_of(conn, deed_id))
    except Exception:
        return False


def claimable(conn, lord, holder, blob):
    """May the lord ask `holder` for this key back (GET /api/keys/held, demand_key)?
    FX-A (review RV_A): only what he can know is his to ask for —
      * a key HE GAVE (given_by == lord: he handed it over himself), or
      * a key stolen from him (stolen_from == lord) whose theft he KNOWS and whose
        thief, as he knows it, is this very soul.
    Never an officer's own office key (the reconciler's, his steward's by office),
    never a companion's own inn chamber key (her booking's), never a stolen key in
    a stranger's pocket before he knows whose hand took it."""
    if not lord or not holder or holder == lord or not isinstance(blob, dict):
        return False
    if blob.get("stolen_from"):
        # stolen first: a key he once gave, had back and then lost to a cutpurse
        # still reads given_by - the thief's hand is what he must know
        return blob.get("stolen_from") == lord \
            and knows_thief(conn, lord, blob.get("stolen_deed"), holder)
    return blob.get("given_by") == lord


def _home_again(conn, key_id):
    """A key back in the lord's own hand: the marks of where it went (given_by,
    stolen_from / stolen_deed / noticed) come off it, so a later theft or gift
    is read afresh (claimable)."""
    k = _key(conn, key_id)
    if not k:
        return
    nb = dict(k[2])
    gone = [f for f in ("given_by", "stolen_from", "stolen_deed", "noticed") if f in nb]
    if gone:
        for f in gone:
            nb.pop(f, None)
        _set_blob(conn, key_id, nb)


def is_servant(conn, lord, cid):
    """Does `cid` serve the lord — his bound page or valet (serves_cid), or a
    commoner of his own household (the 'Household' staff of his seat)? A
    noble (his wife, a knight, a companion of rank) is not his servant: she
    answers for herself."""
    if not lord or not cid or lord == cid:
        return False
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.serves_cid, ''), "
                     "coalesce(c.is_noble, false), coalesce(c.is_dead, false)", {"c": cid})
    if not row or row[2]:
        return False
    if row[0] == lord:
        return True
    if row[1]:
        return False
    try:
        from db import name_knowledge as nk
        return bool(nk._serves_this_lord(conn, cid, lord))
    except Exception:
        return False


# ---------------------------------------------------------------------------
# 1. STOLEN — the ring cut in the market crowd
# ---------------------------------------------------------------------------

def ring_deed_id(sid, ord_, slot):
    return f"deed_ring_{sid}_{int(ord_)}_{int(slot)}"


def ring_cut(conn, sid, locations, player_id, now_min, ord_, slot):
    """The lord's ring, cut in the crowd (cutpurse.step: once a half-hour slot,
    on a market or fair day, in the busy hours — its own keyed die). Only when
    he stands in the street with the crowd about him (cutpurse.CROWD_MIN), no
    retinue of his at his side (recognition.retinue: a follower, a page, his
    household in the street), and a key on him. The thief is a stranger of the
    crowd (cutpurse._is_stranger). -> {deed, thief, keys, seen_by} or None."""
    from db import cutpurse as cp
    from db import deeds
    locations = locations or {}
    if not player_id or locations.get(player_id) != sid:
        return None
    did = ring_deed_id(sid, ord_, slot)
    if deeds.get(conn, did):
        return None
    if _h01(f"ring|{sid}|{int(ord_)}|{int(slot)}") >= P_RING_SLOT:
        return None
    if cp._wet(conn, sid, int(now_min) % 1440) >= 2:
        return None
    ring = K.keys_of(conn, player_id)
    if not ring:
        return None
    crowd = sorted(c for c, r in locations.items() if r == sid and c != player_id)
    if len(crowd) < cp.CROWD_MIN:
        return None
    try:
        from db import recognition
        if recognition.retinue(conn, player_id, room_id=sid, locations=locations):
            return None
    except Exception:
        return None
    key = f"ring|{sid}|{int(ord_)}|{int(slot)}"
    thief = None
    for c in sorted(crowd, key=lambda c: _h01(f"{key}|who|{c}"))[:cp.SCAN_MAX]:
        s = cp._soul(conn, c)
        if s and not s[3] and cp._is_stranger(conn, c, sid, s[0], s[1]):
            thief = c
            break
    if not thief:
        return None
    return take_ring(conn, player_id, thief, sid, int(now_min), did, crowd=crowd)


def take_ring(conn, lord, thief, place_id, minute, deed_id, crowd=()):
    """The ring goes: the `theft` deed first (no keys without their deed),
    then every key the lord carries to the thief (keys.give, one each), each
    stamped stolen_from / stolen_deed / noticed false. The crowd's eyes may see
    the hand (a keyed die each, cutpurse.MAX_EYES); the LORD is not taught."""
    from db import cutpurse as cp
    from db import deeds
    ring = K.keys_of(conn, lord)
    if not ring:
        return None
    rec = deeds.record(conn, "theft", thief, victim_id=lord, place_id=place_id,
                       fort_id=place_id, minute=minute, origin="market", deed_id=deed_id,
                       facts=("key_ring",), text="a ring of keys cut from a belt in the market crowd")
    if not rec:
        return None
    moved = []
    for k in ring:
        if K.give(conn, k["id"], thief):
            b = dict(k["blob"])
            b.update({"stolen_from": lord, "stolen_deed": deed_id, "noticed": False})
            K._set_blob(conn, k["id"], b)
            moved.append(k["id"])
    K.forget_memos()
    # the eyes are rolled by a keyed die alone (deterministic: the trail's roster must not depend on
    # what deeds.learn returned), then taught
    eyes = []
    for c in crowd:
        if len(eyes) >= cp.MAX_EYES:
            break
        if c in (thief, lord):
            continue
        if _h01(f"{deed_id}|eye|{c}") < cp.P_EYE:
            eyes.append(c)
    seen = [c for c in eyes if deeds.learn(conn, c, deed_id, "saw", minute, queue=False)]
    try:
        from db import case_trail
        here = set(crowd or ()) | {thief, lord}
        case_trail.lay(conn, deed_id, "ring_cut", place=place_id, minute=minute,
                       present=sorted(here), keep=[thief, lord, *eyes], items=moved)
    except Exception as exc:
        print(f"[key_deeds] trail skipped: {exc}")
    return {"deed": deed_id, "thief": thief, "keys": moved, "seen_by": seen}


def _unnoticed(conn, lord):
    """[(holder, key_id, blob)] of the lord's stolen keys he has not missed yet
    (and does not hold again)."""
    out = []
    for holder, kid, _nm, blob in K._all_keys(conn, needle=lord):
        if blob.get("stolen_from") == lord and not blob.get("noticed") and holder != lord:
            out.append((holder, kid, blob))
    return out


def notice_ring_gone(conn, lord, now_min=None, *, door=None):
    """He reaches for his keys and finds the ring gone. With `door` (a, b) only
    when one of the stolen keys was cut for that door (the locked door he no
    longer opens); without it (the satchel opened) whenever a theft of his ring
    is unnoticed. Marks every key of that theft noticed and teaches him the deed
    (saw_unknown: he did not see the hand). -> the narration line, or None."""
    if not lord:
        return None
    gone = _unnoticed(conn, lord)
    if not gone:
        return None
    if door:
        want = K._door(door[0], door[1])
        if not any(b.get("door") == want for _h, _k, b in gone):
            return None
    from db import deeds
    minute = int(now_min) if now_min is not None else _now(conn)
    deeds_seen = set()
    for _h, kid, b in gone:
        nb = dict(b)
        nb["noticed"] = True
        K._set_blob(conn, kid, nb)
        if b.get("stolen_deed"):
            deeds_seen.add(b["stolen_deed"])
    for did in sorted(deeds_seen):
        try:
            deeds.learn(conn, lord, did, "saw_unknown", minute, queue=False)
        except Exception as exc:
            print(f"[key_deeds] {did} not learned: {exc}")
    K.forget_memos()
    return RING_GONE_LINE


# {"gen": keys.GEN at the read, "by": {victim: frozenset of door "a|b"}} - every
# unnoticed stolen key in the world, read ONCE per change of the key store (one
# scan serves every door of every viewer: door_facts asks per door per poll).
_UNNOTICED_MEMO = {"gen": None, "by": {}}


def reset_memos():
    _UNNOTICED_MEMO["gen"] = None
    _UNNOTICED_MEMO["by"] = {}


def _unnoticed_doors(conn, lord):
    if _UNNOTICED_MEMO["gen"] != K.GEN[0]:
        by = {}
        for holder, _kid, _nm, b in K._all_keys(conn, needle='"stolen_from"'):
            v = b.get("stolen_from")
            if v and not b.get("noticed") and holder != v:
                by.setdefault(v, set()).add("|".join(b.get("door") or []))
        _UNNOTICED_MEMO["by"] = {v: frozenset(d) for v, d in by.items()}
        _UNNOTICED_MEMO["gen"] = K.GEN[0]
    return _UNNOTICED_MEMO["by"].get(lord, frozenset())


def ring_gone_at(conn, lord, a, b):
    """PEEK (never marks anything): was the key to the door between `a` and `b`
    on the lord's stolen ring, and has he not missed it yet? The door facts
    carry it (door_locks.door_facts `ring_gone`) because the client refuses a
    locked door locally and the move lane never hears of it; the client shows
    the line when he TRIES the door and POSTs /api/keys/try_door, which is the
    noticing (notice_ring_gone). Memoised on the key store's generation."""
    if not (lord and a and b) or a == b:
        return False
    return "|".join(K._door(a, b)) in _unnoticed_doors(conn, lord)


def try_door(conn, lord, a, b, now_min=None, *, locations=None):
    """He reaches for the key at the locked door between `a` and `b` (the
    client's locked-door click, POST /api/keys/try_door): -> {ring_gone: the
    narration line when this is how he finds his ring gone (and it is now
    NOTICED), else None; holds_key: fresh, never a stale client cache;
    can_change_lock, lock_room_id: may he have the smith change it (a locked
    door of his keep, he stands at it)}."""
    out = {"ring_gone": None, "holds_key": False, "can_change_lock": False,
           "lock_room_id": None}
    if not (lord and a and b) or a == b:
        return out
    try:
        from db import door_locks as dl
        out["holds_key"] = bool(dl.holds_key_at(conn, lord, a, b, at_min=now_min))
    except Exception as exc:
        print(f"[key_deeds] key read at the door skipped: {exc}")
    if not out["holds_key"]:
        out["ring_gone"] = notice_ring_gone(conn, lord, now_min, door=(a, b))
    for rid in (a, b):
        v = change_lock_view(conn, lord, rid, locations=locations)
        want = K._door(a, b)
        hit = [d for d in v["doors"] if d["door"] == want]
        if v["can_change"] and hit:
            out["can_change_lock"] = True
            out["lock_room_id"] = rid
            break
    return out


STOLEN_KEY_FACT = "stolen_key"


def is_sneaking_now(conn, cid):
    """True when `cid` is in a toggled skulk (a sneaker's catch is the sneak engine's own roll)."""
    try:
        from db import sneak_state
        return bool(sneak_state.is_sneaking(conn, cid))
    except Exception:
        return False


def trail_eye_chance(conn, room_id, now_min):
    """cases C3: the chance an awake bystander in `room_id` notices a crime done in the open - the
    sneak engine's entry-grade sight chance for that room's light (a dark corridor is a poor
    place to be seen), 0.5 when the light cannot be told."""
    try:
        from db import sneak_state
        level = sneak_state.room_level_for(conn, room_id, int(now_min))
        if level is None:
            return 0.5
        return float(sneak_state.sight_chance({}, (), (int(now_min) % 1440) // 60, entry=True,
                                              room_level=level))
    except Exception:
        return 0.5


def stolen_key_entry(conn, cid, a, b, now_min, *, locations=None):
    """A soul walks through the LOCKED door between `a` and `b` (into `b`) on a
    key that was STOLEN (stolen_from: not hers) and no lawful title of her own:
    the `housebreak` deed (facts stolen_key; the key's owner its victim), once
    per soul, door and day (the deed id). A key of her own, the house's role
    rule (an officer, a keeper's people) or a booked guest of an inn chamber is
    lawful and records nothing. -> the deed id, or None."""
    if not (cid and a and b) or a == b:
        return None
    from db import door_locks as dl
    if not dl.lock_engaged(conn, a, b, at_min=now_min):
        return None
    door = K._door(a, b)
    mine, stolen = False, []
    for k in K.keys_of(conn, cid):
        bl = k["blob"]
        if bl.get("door") != door or not is_live(conn, bl):
            continue
        if bl.get("stolen_from") and bl.get("stolen_from") != cid:
            stolen.append((k["id"], bl))
        else:
            mine = True
    if mine or not stolen:
        return None
    try:
        if cid in dl.role_holders(conn, a, b):
            return None
        inn = dl._inn_door(conn, a, b)
        if inn is not None:
            from db import lodging
            if cid in lodging.occupants_of(inn[0], inn[1], now_min, conn=conn):
                return None
    except Exception as exc:
        print(f"[key_deeds] lawful key read skipped: {exc}")
        return None
    from db import deeds
    minute = int(now_min) if now_min is not None else _now(conn)
    key_id, bl0 = stolen[0]
    victim = bl0.get("stolen_from") or ""
    did = f"deed_keyhb_{cid}_{door[0]}_{door[1]}_{minute // 1440}"
    fort = _fort_of_room(conn, b) or ""
    rec = deeds.record(conn, "housebreak", cid, victim_id=victim, place_id=b,
                       fort_id=fort, minute=minute,
                       facts=(STOLEN_KEY_FACT,), deed_id=did,
                       text="let in by a key stolen from its owner")
    if rec:
        try:
            from db import case_trail, eyeshot
            if case_trail.trail_of(conn, did):
                return rec          # a door crossed twice: the trail stands, no second roster
            by = {}
            for _room in (a, b):    # the souls at the lock and the souls inside
                for w in eyeshot.who_sees(conn, _room, cid, locations or {}, minute,
                                          include_player=True):
                    if w["cid"] != cid and not w.get("asleep"):
                        by.setdefault(w["cid"], w)
            wit = []
            sneaking = is_sneaking_now(conn, cid)
            if not sneaking:
                _p = trail_eye_chance(conn, b, minute)
                wit = [(c, "saw" if by[c].get("identifies") else "saw_unknown")
                       for c in case_trail.pick(did, list(by), _p, cap=2)]
            # a SNEAKER is never on the roster (the roster would name exactly him: the whodunnit
            # spoiled); the souls who stood there still are
            case_trail.lay(conn, did, "stolen_key", place=fort, room=b, minute=minute,
                           present=list(by) + ([] if sneaking else [cid]),
                           keep=[] if sneaking else [cid],
                           means={"kind": "door", "id": "|".join(door), "key": key_id,
                                  "stolen_from": victim}, witnesses=wit)
        except Exception as exc:
            print(f"[key_deeds] trail skipped: {exc}")
    return rec


# ---------------------------------------------------------------------------
# 2. GIVEN
# ---------------------------------------------------------------------------

def give_key(conn, lord, key_id, to_cid, *, locations=None, now_min=None):
    """The lord hands a key he carries to a soul standing in his room. To one
    who is not his servant it is a gift (the `gift` deed through the item lane,
    supports.note_gift). The key keeps a record that it was his to give
    (lord_cid), so he may demand it back. -> {ok, key_id, to, gift} |
    {ok: False, reason}."""
    k = _key(conn, key_id)
    if not k or k[0] != lord:
        return {"ok": False, "reason": "you do not carry that key"}
    if not to_cid or to_cid == lord or not _alive(conn, to_cid):
        return {"ok": False, "reason": "there is no one to give it to"}
    if not _same_room(conn, lord, to_cid, locations):
        return {"ok": False, "reason": "they are not here"}
    _h, name, blob = k
    if not K.give(conn, key_id, to_cid):
        return {"ok": False, "reason": "the key cannot be given"}
    nb = dict(blob)
    nb.setdefault("lord_cid", lord)
    nb["given_by"] = lord
    _set_blob(conn, key_id, nb)
    gift = None
    if not is_servant(conn, lord, to_cid):
        try:
            from db import supports
            gift = supports.note_gift(conn, lord, to_cid, 0, minute=now_min,
                                      item_name=name or "a key", item_id=key_id).get("gift")
        except Exception as exc:
            print(f"[key_deeds] key gift unnoted: {exc}")
    return {"ok": True, "key_id": key_id, "to": to_cid, "label": name, "gift": gift}


# ---------------------------------------------------------------------------
# 3. CUT A NEW ONE (the commission's collect calls this)
# ---------------------------------------------------------------------------

def copy_spec(conn, pid, key_id):
    """What the smith takes the impression of: -> ({key_id, label, door, room_id,
    lock_epoch, room_name?}, None) | (None, reason). Only a key he CARRIES."""
    k = _key(conn, key_id)
    if not k or k[0] != pid:
        return None, "you carry no such key"
    _h, name, b = k
    door = b.get("door")
    if not (isinstance(door, list) and len(door) == 2 and b.get("room_id")):
        return None, "that key cannot be copied"
    spec = {"key_id": key_id, "label": name or b.get("label") or "A key", "door": list(door),
            "room_id": b["room_id"], "lock_epoch": int(b.get("lock_epoch") or 0)}
    if b.get("room_name"):
        spec["room_name"] = b["room_name"]
    return spec, None


def cut_copy(conn, pid, spec, now_min=None):
    """Mint the copy: the same door, the SAME lock_epoch as the key it was cut
    from (a copy of a dead key is dead; a lock changed after the order makes the
    copy dead too), issuer 'cut', his to demand back. -> key id or None."""
    if not isinstance(spec, dict):
        return None
    door = spec.get("door") or []
    if len(door) != 2 or not spec.get("room_id"):
        return None
    return K.mint_key(conn, pid, door[0], door[1], room_id=spec["room_id"],
                      label=spec.get("label") or "A key", issuer=ISSUER_CUT,
                      lock_epoch=int(spec.get("lock_epoch") or 0), cut_from=spec.get("key_id"),
                      lord_cid=pid, room_name=spec.get("room_name"),
                      issued_min=int(now_min) if now_min is not None else _now(conn))


# ---------------------------------------------------------------------------
# 4. CHANGE THE LOCK
# ---------------------------------------------------------------------------

def _locked_doors(conn, room_id):
    out = set()
    for oid, locked in _rows(conn, "MATCH (r:LocationNode {id: $r})-[e:CONNECTS_TO]-(o:LocationNode) "
                                   "WHERE o.type = 'Room' RETURN o.id, e.locked", {"r": room_id}):
        if oid and oid != room_id and locked:
            out.add(oid)
    return sorted(out)


def _smith_till(conn, county):
    """The county's smith (lowest id) as a till endpoint, or None."""
    if not county:
        return None
    from db import deeds
    for sid, raw in _rows(conn, "MATCH (s:LocationNode) WHERE s.type = 'Structure' "
                                "AND (s.blob CONTAINS 'Blacksmith' OR s.blob CONTAINS 'Smithy') "
                                "RETURN s.id, s.blob ORDER BY s.id"):
        if K._blob(raw).get("charter_subcategory") not in ARMS_SHOPS:
            continue
        if deeds.county_of_place(conn, sid) == county:
            return ("till", sid)
    return None


def _lock_rooms(conn, fort, room_id, doors):
    """{door tuple: the room its lock belongs to} for `room_id`'s locked doors -
    castle_keys._lock_room's choice (the office keys are cut for THAT room's
    epoch, so bumping only `room_id` missed a door whose lock is the other
    side's). A door not wholly inside the keep keeps `room_id`."""
    from db import castle_keys as CK
    rooms, _doors = CK._keep(conn, fort) if fort else ({}, [])
    out = {}
    for other in doors:
        door = tuple(K._door(room_id, other))
        if room_id in rooms and other in rooms:
            out[door] = CK._lock_room(rooms, door[0], door[1])
        else:
            out[door] = room_id
    return out


def change_lock_view(conn, lord, room_id, *, locations=None):
    """The locks of `room_id` the lord may have changed, for the client to offer
    "Have the lock changed" at a locked door of his keep EVEN WITH NO KEY ON HIM
    (FX-A: the button lived on a carried office key only, so a cut ring left him
    no way to it). -> {room_id, can_change, reason, fee, doors: [{door, lock_room,
    label}]}."""
    out = {"room_id": room_id or "", "can_change": False, "reason": "", "fee": LOCK_FEE,
           "doors": []}
    why = _change_refusal(conn, lord, room_id, locations=locations)
    if why is None:
        doors = _locked_doors(conn, room_id)
        fort = _fort_of_room(conn, room_id)
        names = {}
        for door, lr in sorted(_lock_rooms(conn, fort, room_id, doors).items()):
            if lr not in names:
                row = _one(conn, "MATCH (r:LocationNode {id: $r}) RETURN r.name", {"r": lr})
                names[lr] = str((row or [""])[0] or "the chamber")
            out["doors"].append({"door": list(door), "lock_room": lr,
                                 "label": K._label_for(names[lr])})
        out["can_change"] = bool(out["doors"])
        if not out["doors"]:
            why = "that door has no lock to change"
    out["reason"] = why or ""
    return out


def _change_refusal(conn, lord, room_id, *, locations=None):
    """Why the lord may NOT have this room's lock changed now, or None: a door
    of his OWN keep, and he stands AT that keep (a smith is not sent for by
    letter from another county - FX-A)."""
    if not room_id or not lord:
        return "no such door"
    if keep_lord_of_room(conn, room_id) != lord:
        return "that is not a door of your keep"
    fort = _fort_of_room(conn, room_id)
    if not fort or not K._within(conn, K._where_is(conn, lord, locations), fort):
        return "you must be at your keep to have its lock changed"
    if not _locked_doors(conn, room_id):
        return "that door has no lock to change"
    return None


def change_lock(conn, room_id, by_cid, *, fee=LOCK_FEE, now_min=None, locations=None):
    """The lord has a smith refit the lock of a room of his OWN keep, at once,
    standing AT that keep: for each of the room's locked doors the epoch of the
    room its lock belongs to (castle_keys._lock_room) goes up - every older key
    to it opens nothing, copies and stolen keys alike (a stolen one stays in the
    thief's pocket, dead) - the lord's own now-dead keys to those doors are taken
    from him, and castle_keys.reconcile (forced) re-cuts the office keys: his,
    and every officer's the role rule names. The fee goes to the county's
    smith's till, else the county title's chest.
    -> {ok, epoch, keys, paid} | {ok: False, reason}."""
    from db import purse
    why = _change_refusal(conn, by_cid, room_id, locations=locations)
    if why:
        return {"ok": False, "reason": why}
    doors = _locked_doors(conn, room_id)
    if purse.balance(conn, ("char", by_cid)) < int(fee):
        return {"ok": False, "reason": "your purse cannot meet the smith's fee"}
    from db import deeds
    from db import trade_engine as te
    county = deeds.county_of_place(conn, room_id)
    payees = []
    smith = _smith_till(conn, county)
    if smith is not None:
        try:
            te.shop_of(conn, smith[1])     # a till is opened only by shop_of (purse's till law)
        except Exception as exc:
            print(f"[key_deeds] the smith's counter not opened: {exc}")
        payees.append(smith)
    t = te._county_title_of(conn, county)
    if t:
        payees.append(("title", t))
    paid = 0
    for payee in payees:
        paid = purse.transfer(conn, ("char", by_cid), payee, int(fee), "a lock refitted")
        if paid >= int(fee):
            break
    if paid < int(fee):
        return {"ok": False, "reason": "there is no smith to fit the lock"}
    fort = _fort_of_room(conn, room_id)
    lock_rooms = _lock_rooms(conn, fort, room_id, doors)
    # the epoch a key reads is its OWN room_id's: the lock's room, and any side of the door a key
    # in the world was cut against (a copy, an older key) - each bumped once
    bump = set(lock_rooms.values())
    for door in lock_rooms:
        for _h, _kid, _nm, kb in K._all_keys(conn, needle=door[0]):
            if tuple(kb.get("door") or ()) == door and kb.get("room_id") in door:
                bump.add(kb["room_id"])
    epochs = {}
    for lr in sorted(bump):
        epochs[lr] = K.bump_lock_epoch(conn, lr)
    changed = {list(d)[0] + "|" + list(d)[1] for d in lock_rooms}
    # his own keys to those doors are dead now: the smith takes them (no dead
    # twin beside the new key on his ring)
    for k in K.keys_of(conn, by_cid):
        b = k["blob"]
        d = b.get("door") or []
        if len(d) == 2 and f"{d[0]}|{d[1]}" in changed and not is_live(conn, b):
            K.take(conn, k["id"])
    # the office keys, re-cut for the new lock (his among them; no 'lock' key
    # beside them): the reconciler is the one hand that cuts a keep's keys
    try:
        from db import castle_keys
        castle_keys.reconcile(conn, fort, now_min=now_min, force=True)
    except Exception as exc:
        print(f"[key_deeds] office keys not re-cut after a lock change: {exc}")
    minted = []
    for k in K.keys_of(conn, by_cid):
        b = k["blob"]
        d = b.get("door") or []
        if len(d) == 2 and f"{d[0]}|{d[1]}" in changed and is_live(conn, b):
            minted.append(k["id"])
    epoch = epochs.get(room_id) if room_id in epochs else (max(epochs.values()) if epochs else None)
    return {"ok": True, "epoch": epoch, "keys": minted, "paid": paid,
            "lock_rooms": sorted(bump)}


def keeper_rekey(conn, room_id):
    """The keeper has the lock changed (a key ridden off with): no fee, no new
    key in anyone's hand — the house cuts the next guest's at the counter."""
    return K.bump_lock_epoch(conn, room_id)


# ---------------------------------------------------------------------------
# 5. DEMANDED BACK
# ---------------------------------------------------------------------------

DEMAND_VERB = "demand_key"


def demand_key(conn, lord, holder_cid, key_id, *, locations=None):
    """The lord demands back a key cut for one of HIS doors from the soul who
    holds it, standing in his room. His SERVANT hands it over at once. Anyone
    else answers in the talk: -> {ok, offer: True, reach} — the reach the
    parley arms (verb demand_key), settled on her own reply_to_offer
    (handshake.settle -> settle_demand). -> {ok, handed: True, key_id} at once;
    {ok: False, reason} when it cannot be asked."""
    k = _key(conn, key_id)
    if not k or k[0] != holder_cid or holder_cid == lord:
        return {"ok": False, "reason": "they do not hold that key"}
    _h, name, blob = k
    # FX-A: only a key he gave, or one he knows this soul stole from him (claimable) -
    # never an officer's office key, never a companion's own inn chamber key
    if not claimable(conn, lord, holder_cid, blob):
        return {"ok": False, "reason": "that key is not yours to ask back"}
    if not _same_room(conn, lord, holder_cid, locations):
        return {"ok": False, "reason": "they are not here"}
    if is_servant(conn, lord, holder_cid):
        if K.give(conn, key_id, lord):
            _home_again(conn, key_id)
        return {"ok": True, "handed": True, "key_id": key_id, "label": name}
    return {"ok": True, "offer": True,
            "reach": {"verb": DEMAND_VERB, "target_cid": holder_cid, "key_id": key_id,
                      "key_label": name}}


def demand_line(kind, a_nm, b_nm, label):
    """The third-person line of a demand (UI and the shared record: narration,
    never a spoken line). kind: offered | accepted | declined | no_key."""
    a, b = a_nm or "Someone", b_nm or "someone"
    label = str(label or "")
    what = ("the " + label[0].lower() + label[1:]) if label.startswith("Key ") else "the key"
    if kind == "offered":
        return f"*{a} holds out a hand to {b} for {what}.*"
    if kind == "accepted":
        return f"*{b} gives {what} back to {a}.*"
    if kind == "declined":
        return f"*{b} keeps {what}.*"
    return f"*{a} asks {b} for {what}, but it is no longer in {b}'s keeping.*"


def settle_demand(conn, lord, holder_cid, key_id, accept, now_min, *, lord_name="",
                  holder_name="", place_id=""):
    """Her answer, given in her own turn. ACCEPT: the key is looked at AGAIN
    (she may have passed it on) and moves to him. DECLINE: nothing moves, and
    keeping it from him is a `slight` (the refuser the offender, the lord the
    offended). -> {done, line, slight}."""
    k = _key(conn, key_id)
    label = (k[1] if k else "") or "the key"
    out = {"done": False, "line": None, "slight": None}
    if not accept:
        out["line"] = demand_line("declined", lord_name, holder_name, label)
        if k and k[0] == holder_cid:
            from db import deeds
            out["slight"] = deeds.record(
                conn, "slight", holder_cid, roles={lord: "offended"}, place_id=place_id or "",
                minute=int(now_min), facts=["what:a key he demanded back, kept from him"],
                deed_id=f"deed_keykept_{key_id}_{int(now_min)}")
        return out
    if not k or k[0] != holder_cid:
        out["line"] = demand_line("no_key", lord_name, holder_name, label)
        return out
    if K.give(conn, key_id, lord):
        _home_again(conn, key_id)
        out.update(done=True, line=demand_line("accepted", lord_name, holder_name, label))
    else:
        out["line"] = demand_line("no_key", lord_name, holder_name, label)
    return out


# ---------------------------------------------------------------------------
# 6. LEAVING WITH AN INN KEY
# ---------------------------------------------------------------------------

def _inn_title(conn, sid):
    row = _one(conn, "MATCH (s:LocationNode {id: $s}) RETURN s.title, s.name, s.blob", {"s": sid})
    if not row:
        return "the inn"
    sign = K._blob(row[2]).get("sign_name")
    return str(sign or row[0] or row[1] or "the inn")


def _shown_name(conn, lord, cid):
    """A soul's name AS THE LORD KNOWS HER (door_locks._shown_name: an unnamed
    one by what he can see of her) - never a raw id on a panel."""
    try:
        from db import door_locks
        return door_locks._shown_name(conn, lord, cid) or "One of your party"
    except Exception:
        return "One of your party"


def carried_inn_keys(conn, lord, company=(), *, locations=None):
    """The LIVE inn keys the lord and his company still carry: [{key_id, label,
    room_name, structure_id, inn, holder, holder_name, holder_is_lord,
    can_return}] — can_return when the holder stands in the inn's own town (its
    anchor); holder_name as the lord knows her (FX-A: the panel showed the id).
    `company`: the caller passes only those standing at the muster with him."""
    out = []
    anchors = {}
    for cid in [lord] + [c for c in company or () if c and c != lord]:
        for k in K.keys_of(conn, cid):
            b = k["blob"]
            if b.get("issuer") != K.ISSUER_INN or not b.get("structure_id") or not is_live(conn, b):
                continue
            sid = b["structure_id"]
            if sid not in anchors:
                anchors[sid] = K._anchor_of(conn, sid)
            shown = "You" if cid == lord else _shown_name(conn, lord, cid)
            out.append({"key_id": k["id"], "label": k["name"], "room_name": b.get("room_name") or "",
                        "structure_id": sid, "inn": _inn_title(conn, sid),
                        # `holder` is what MusterPanel prints: the name, never the id
                        "holder": shown, "holder_name": shown, "holder_id": cid,
                        "holder_is_lord": cid == lord,
                        "can_return": K._within(conn, K._where_is(conn, cid, locations), anchors[sid])})
    return out


def return_inn_key(conn, lord, key_id, company=(), *, locations=None):
    """He (or one of his company, at his word) gives an inn's key back to the
    house: only an inn key, only in that inn's town. -> {ok, label} |
    {ok: False, reason}."""
    k = _key(conn, key_id)
    if not k:
        return {"ok": False, "reason": "there is no such key"}
    holder, name, b = k
    if holder != lord and holder not in set(company or ()):
        return {"ok": False, "reason": "that key is not in your company's keeping"}
    if b.get("issuer") != K.ISSUER_INN or not b.get("structure_id"):
        return {"ok": False, "reason": "that key belongs to no inn"}
    anchor = K._anchor_of(conn, b["structure_id"])
    if not K._within(conn, K._where_is(conn, holder, locations), anchor):
        return {"ok": False, "reason": f"you must be in the town of {_inn_title(conn, b['structure_id'])}"}
    K.take(conn, key_id)
    return {"ok": True, "key_id": key_id, "label": name}


def ride_off(conn, lord, company, dest_id, now_min=None, *, locations=None):
    """The party takes the road (travel set-out) with an inn's key still on it:
    for every LIVE inn key the lord or his company carries whose town the
    destination is not in, the `theft` deed (facts inn_key; the LORD the thief
    whoever's hand holds it - his company rides at his order; the keeper its
    victim and its knower: he knew the guest), the
    keeper has the lock changed (keeper_rekey) and the key goes dead in the
    holder's hand. Idempotent by key (deed id). -> [{key_id, deed, holder,
    structure_id, label}]"""
    from db import deeds, lodging
    minute = int(now_min) if now_min is not None else _now(conn)
    out = []
    for cid in [lord] + [c for c in company or () if c and c != lord]:
        for k in K.keys_of(conn, cid):
            b = k["blob"]
            if b.get("issuer") != K.ISSUER_INN or not b.get("structure_id") or not is_live(conn, b):
                continue
            sid = b["structure_id"]
            if dest_id and K._within(conn, dest_id, K._anchor_of(conn, sid)):
                continue          # riding to the inn's own town
            keeper = lodging.keeper_of(conn, sid) or ""
            did = f"deed_innkey_{k['id']}"
            # THE LORD IS THE THIEF (FX-A): his company rides at his word, so a key on a
            # companion who sets out with him is his taking, never hers
            rec = deeds.record(conn, "theft", lord, victim_id=keeper, place_id=sid, minute=minute,
                               origin="play", deed_id=did, facts=("inn_key",),
                               text=f"rode off with the {(k['name'] or 'key')[0].lower()}"
                                    f"{(k['name'] or 'key')[1:]} of {_inn_title(conn, sid)}")
            if keeper and rec:
                try:
                    deeds.learn(conn, keeper, did, "saw", minute, queue=False)
                except Exception as exc:
                    print(f"[key_deeds] the keeper did not learn {did}: {exc}")
            keeper_rekey(conn, b.get("room_id"))
            nb = dict(b)
            nb["carried_off"] = True
            # no lease is left on a key ridden off with: keys.expire_due skips a key with no
            # until_min, so noon never "returns it to the house" (and tells the lord so) while
            # the column's live location still reads the town it left
            nb.pop("until_min", None)
            _set_blob(conn, k["id"], nb)
            out.append({"key_id": k["id"], "deed": rec, "holder": cid, "structure_id": sid,
                        "label": k["name"]})
    return out


def return_left_behind(conn, cids, *, locations=None):
    """Souls of his company who do NOT ride with him (left behind, begged off,
    sent home): each gives back every live inn key she carries to the house,
    while she still stands in that inn's town (FX-A: she rode home with it, and
    the keeper never knew). A stolen key is never the house's. -> the keys
    returned [{key_id, cid, label}]."""
    out = []
    anchors = {}
    for cid in sorted({c for c in cids or () if c}):
        for k in K.keys_of(conn, cid):
            b = k["blob"]
            if b.get("issuer") != K.ISSUER_INN or not b.get("structure_id") \
                    or b.get("stolen_from") or not is_live(conn, b):
                continue
            sid = b["structure_id"]
            if sid not in anchors:
                anchors[sid] = K._anchor_of(conn, sid)
            if not K._within(conn, K._where_is(conn, cid, locations), anchors[sid]):
                continue
            if K.take(conn, k["id"]):
                out.append({"key_id": k["id"], "cid": cid, "label": k["name"]})
    return out


def halt_ride_on(conn, structure_id, cids):
    """A night's halt on the road: as the party rides on in the morning the
    house takes back the keys it cut them (keys.return_keys) — no muster stood
    between the bed and the saddle. -> the keys returned."""
    out = []
    if not structure_id:
        return out
    for cid in cids or ():
        out.extend(K.return_keys(conn, structure_id, cid))
    return out


def ring_view(conn, lord):
    """The lord's ring as the satchel / chips read it: [{key_id, label, live,
    issuer, room_name, inn}] by id."""
    out = []
    for k in K.keys_of(conn, lord):
        b = k["blob"]
        row = {"key_id": k["id"], "label": k["name"], "live": is_live(conn, b),
               "issuer": b.get("issuer") or "", "room_name": b.get("room_name") or ""}
        if b.get("issuer") == K.ISSUER_INN and b.get("structure_id"):
            row["inn"] = _inn_title(conn, b["structure_id"])
        out.append(row)
    return out
