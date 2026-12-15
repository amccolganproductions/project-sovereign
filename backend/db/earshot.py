"""THE PLAYER'S EARSHOT IN A TOWN STREET (PLAN_EARSHOT P1a, user 11-19: "I assumed this
applied to players too").

A town street's room is the whole settlement node, so "in the lord's room" meant anywhere in
the town: a reeve 250 m off by the gate heard every word of a talk at the market, could chip
in, learned names, and could be called over. NPC scenes already cut the street to HEARD_M
(npc_scene.STREET_EARSHOT_M re-exports it); this is the same rule for the lord's own talk.

  * HEARD_M (22 m) is who hears him; SEEN_M (50 m) who sees him (kept for later phases,
    not wired to any prompt).
  * THE SPOT MAP is ONE source: the street-life endpoint (world_api /life) writes where it drew
    every soul from its FINAL people list (`note_spots`); a talk reuses that map while it is
    at most REUSE_MIN game minutes old, and only on a true miss computes /life itself (P0:
    a miss costs 110-400 ms; the client polls /life every world minute, so a turn almost
    always finds it fresh). A soul the street does not draw is no ear (fails closed).
  * THE SCOPE is per request (a ContextVar, never a module global): an endpoint that builds the
    lord's talk cast enters `scope(...)` at its top - the snapshot reads Kuzu, so before any
    write transaction - and every reader (`current()`) only reads it. Indoors, a castle's own
    grounds, a talk through a door, a council or moot sitting, the road: mode "room", and every
    reader keeps today's room rule exactly.
  * In street mode the earshot REPLACES the same-room test (never "same room OR in earshot":
    every town soul shares the room). The talk's members always hear (they are added live by
    `hears`), and a lord the street cannot place (his pose is not pinned on this town) is heard
    by his members only.

Side effect of a miss, documented (P0 A3): /life seeds the street and stamps "last seen" in
memory, exactly what the client's next poll would do; it writes no Kuzu.
"""
import contextlib
import contextvars
import math
import threading

HEARD_M = 22.0      # keep equal: npc_scene.STREET_EARSHOT_M, game/src/core/sceneTalk.ts
SEEN_M = 50.0       # the eye's range (user 11-19: "it shouldn't be more than that")
REUSE_MIN = 2       # a served spot map this many game minutes old still stands (P0 A1)

_SPOTS = {}         # town id -> [(abs minute, {cid: (x, z, bailey)})], newest last, at most 2
_RING = {}          # town id -> frozenset(cid): moving-ring cids drawn beside the lord (P3.1)
_RING_FIXED = {}    # town id -> frozenset(cid): non-walker moving-ring cids (guards, page)
_STAND = {}         # cid -> (town, (x, z)): stationary talk stand (P3.1 R-W3 #3)
_WELCOME_STAND = {} # cid -> (town, (x, z)): welcoming head stand (survives parley/scope exits)
_HAILS = {}         # cid -> (town, (x, z) | None): a hail he has not yet ended (see note_hail)
_ANCHOR = {}        # member cid -> (town, (x, z)): where the lord stood when she was last with him
_LEFT = set()       # members who left the talk by distance this talk (note_left)
_LOCK = threading.Lock()
_CUR = contextvars.ContextVar("sovereign_earshot", default=None)
_UNSET = object()


class Ears:
    """One request's snapshot. mode "room": the room hears, as ever (every other field empty).
    mode "street": `ids` = within HEARD_M of the lord at entry (plus a live hail); `seen` =
    within SEEN_M; `grounds` = every soul on the town's grounds (a leaver test: one still here
    has not left); `rooms` = the grounds' nodes at entry; `lord_xz` None = the lord unplaced;
    `fort` = the castle the town draws (P1b: its open-air bailey is part of the street)."""
    __slots__ = ("mode", "town", "fort", "ids", "seen", "grounds", "rooms", "lord_xz", "_members",
                 "pid", "spots_ready")

    def __init__(self, mode, town=None, ids=(), seen=(), grounds=(), lord_xz=None,
                 members=None, rooms=(), fort=None, pid=None, spots_ready=False):
        self.mode = mode
        self.pid = pid
        self.town = town
        self.fort = fort
        self.ids = frozenset(ids)
        self.seen = frozenset(seen)
        self.grounds = frozenset(grounds)
        # (the fort's own node too: an empty bailey at entry is still the street, review P1b)
        self.rooms = frozenset(rooms) | ({town} if town else set()) | ({fort} if fort else set())
        self.lord_xz = lord_xz
        self._members = members or (lambda: ())
        self.spots_ready = bool(spots_ready)

    def outside(self, cid, locations):
        """Still on the street NOW (live map, no Kuzu): one who walked indoors mid-turn is not.
        A node unseen at entry (a bailey sub-room she stepped onto mid-turn) asks the grounds."""
        return self.street_room(locations.get(cid))

    def street_room(self, rm):
        """Is node `rm` this street - the town's grounds or the drawn castle's open bailey?"""
        if rm in self.rooms:
            return True
        if not rm or self.mode != "street":
            return False
        import move_engine
        return any(move_engine.on_grounds(rm, g) for g in (self.town, self.fort) if g)

    def grounds_now(self, locations):
        return {c for c in self.grounds if self.outside(c, locations)}

    def bystanders_now(self, locations):
        """(P1c) The leavers sweep's keep-list: those on the grounds now who have not LEFT the
        talk - a member he walked off from (note_left) has, and is summarised as any leaver."""
        with _LOCK:
            gone = set(_LEFT)
        return self.grounds_now(locations) - gone

    def hears(self, cid):
        """In earshot of the lord's talk: near him at entry, or a member of the talk now."""
        return bool(cid) and (cid in self.ids or cid in set(self._members() or ()))

    def ids_now(self):
        return set(self.ids) | set(self._members() or ())

    def sees(self, cid):
        """(P1c) In eyeshot of the lord: within SEEN_M at entry, or a member of the talk now."""
        return bool(cid) and (cid in self.seen or cid in set(self._members() or ()))

    def far_seen_ids(self):
        """Souls within SEEN_M (50 m) beyond earshot (HEARD_M / live members)."""
        return self.seen - self.ids_now()


ROOM = Ears("room")


def scene_of(conn, node):
    """The outdoor scene node `node` is heard in (P3.1: one outdoor scope):
      * Settlement / Village -> itself (any layout, rule-1 castle_grounds included)
      * Fortification -> castle_link(node)['town_id'] when a non-estate town draws it,
        else itself (estate fort or lone castle grounds)
      * Hamlet -> its estate fort (move_engine.grounds_of)
      * Open-air town plaza Room (Market Ground, move_engine._town_grounds_of) -> its town
      * Keep courtyard Room, any indoor Room, or anything else -> None
    """
    if not node or conn is None:
        return None
    from db import street_crowd as _scw
    ntype = _scw.node_type(conn, node)
    if ntype in _scw.TOWN_TYPES:
        return node
    if ntype == "Fortification":
        import move_engine as _me_sc
        from db.generate_on_demand import castle_link
        lk = _me_sc.castle_link(node) if _me_sc._conn is not None else castle_link(conn, node)
        if isinstance(lk, dict) and not lk.get("estate") and lk.get("town_id"):
            return lk["town_id"]
        return node
    if ntype == "Hamlet":
        import move_engine as _me_sc
        if _me_sc._conn is not None:
            return _me_sc.grounds_of(node)
        try:
            res = conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": str(node)})
            if res.has_next():
                from db import location_chain as _lc_sc
                return _lc_sc.hamlet_fort_of_blob(res.get_next()[0])
        except Exception:
            return None
        return None
    if ntype == "Room":
        import move_engine as _me_sc
        tg = _me_sc._town_grounds_of(node) if _me_sc._conn is not None else None
        if tg:
            return tg
    return None


def _scene_link(scene, link=_UNSET):
    if link is not _UNSET:
        return link
    import move_engine
    return move_engine.castle_link(scene)


def on_scene(loc, scene, *, link=_UNSET):
    """Standing on outdoor `scene`'s ground (P3.1): `move_engine.on_grounds(loc, scene)`,
    or the open bailey of a castle `scene` draws (castle_link fort_id when town_id == scene),
    or an estate fort's hamlet."""
    if not loc or not scene:
        return False
    import move_engine
    if move_engine.on_grounds(loc, scene):
        return True
    lk = _scene_link(scene, link)
    if isinstance(lk, dict):
        if lk.get("town_id") == scene and lk.get("fort_id"):
            if move_engine.on_grounds(loc, lk["fort_id"]):
                return True
        if lk.get("estate") and lk.get("fort_id") == scene and loc == _hamlet_id(scene):
            return True
    return False


def co_present(room, cid, locations, members=None, *, link=_UNSET):
    """THE one co-presence test (P3.1 R-W3 #4): same node, same outdoor grounds
    (degrades to plain equality indoors), the castle a town draws (and vice versa),
    or a member/hailed soul across an estate fort and its hamlet (symmetric)."""
    loc = (locations or {}).get(cid) if room and cid else None
    if not loc:
        return False
    if loc == room:
        return True
    if hamlet_speaker(room, cid, locations, members):
        return True
    import move_engine
    if move_engine.grounds_of(room) is None:
        return False
    g_room = move_engine._town_grounds_of(room) or room
    if loc == _hamlet_id(g_room):
        return False
    lk = _scene_link(g_room, link if g_room == room else _UNSET)
    if on_scene(loc, g_room, link=lk):
        return True
    if isinstance(lk, dict) and not lk.get("estate") and lk.get("fort_id") == g_room and lk.get("town_id"):
        return move_engine.on_grounds(loc, lk["town_id"])
    return False


def _grounds_tree(conn, root_id):
    """Outdoor grounds nodes under `root_id` (`root_id` plus any open-air Room
    under 1..3 CONTAINS hops whose blob passes `move_engine.grounds_target_types`).
    Uses PK-anchored `{id: $id}` traversals (avoiding Kuzu's full-table scan on
    `WHERE p.id IN $ids`) and directly warms `move_engine._grounds_cache` from
    what was read so callers pay zero per-room `grounds_of` / `ancestry` misses."""
    out = {root_id} if root_id else set()
    if conn is None or not root_id:
        return out
    import json as _json
    import move_engine
    rid_str = str(root_id)
    try:
        t_res = conn.execute(
            "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": rid_str})
        root_type = t_res.get_next()[0] if t_res.has_next() else None
    except Exception:
        return out
    if not root_type:
        return out
    cache = move_engine._grounds_cache

    def _classify(room_id, blob, s_name=None, s_blob=None):
        if not room_id:
            return
        try:
            b = _json.loads(blob) if isinstance(blob, str) and blob else (blob or {})
        except Exception:
            b = {}
        tt = move_engine.grounds_target_types(b, struct_name=s_name, struct_blob=s_blob)
        if not tt:
            cache[room_id] = None
        elif root_type in tt:
            out.add(room_id)
            cache[room_id] = root_id

    for q, has_struct in (
        ("MATCH (p:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
         "WHERE r.type = 'Room' RETURN r.id, r.blob", False),
        ("MATCH (p:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode)"
         "-[:CONTAINS]->(r:LocationNode) "
         "WHERE s.type = 'Structure' AND r.type = 'Room' "
         "RETURN r.id, r.blob, s.name, s.blob", True),
        ("MATCH (p:LocationNode {id: $id})-[:CONTAINS]->(s1:LocationNode)"
         "-[:CONTAINS]->(s2:LocationNode)-[:CONTAINS]->(r:LocationNode) "
         "WHERE s1.type = 'Structure' AND s2.type = 'Structure' AND r.type = 'Room' "
         "RETURN r.id, r.blob, s2.name, s2.blob", True),
    ):
        try:
            res = conn.execute(q, {"id": rid_str})
            while res.has_next():
                row = res.get_next()
                if has_struct:
                    _classify(row[0], row[1], row[2], row[3])
                else:
                    _classify(row[0], row[1])
        except Exception:
            continue
    return out


def _scene_candidate_nodes(conn, room, *, link=_UNSET, symmetric_drawn=False):
    """Superset of node IDs that can satisfy `on_scene(loc, room)` (and, when
    `symmetric_drawn=True`, `co_present`'s drawn-fort -> town branch). Bounded to
    this one scene's grounds tree + linked fort/town + estate hamlet; returns
    `None` only if no Kuzu connection is available (caller falls back)."""
    if not room:
        return set()
    import move_engine
    out = {room}
    g = move_engine.grounds_of(room)
    if g is None:
        return out
    if conn is None:
        conn = getattr(move_engine, "_conn", None)
    if conn is None:
        return None
    tg = move_engine._town_grounds_of(room)
    eff = tg or room
    roots = set()
    if g == room or tg == g:
        roots.add(g)
    lk = _scene_link(eff, link if eff == room else _UNSET)
    if isinstance(lk, dict):
        if lk.get("town_id") == eff and lk.get("fort_id"):
            roots.add(lk["fort_id"])
        if symmetric_drawn and not lk.get("estate") and lk.get("fort_id") == eff and lk.get("town_id"):
            roots.add(lk["town_id"])
    for root in roots:
        out |= _grounds_tree(conn, root)
        out.add(_hamlet_id(root))
    return out


def co_present_ids(conn, room, locations, members=None, *, link=_UNSET):
    """Set of cids in `locations` satisfying `co_present(room, cid, locations,
    members, link=link)` without calling `move_engine.grounds_of` on foreign
    rooms across the world (P3.1 audit fix)."""
    if not room or not locations:
        return set()
    import move_engine
    lk = link
    if lk is _UNSET and move_engine.grounds_of(room) is not None:
        lk = move_engine.castle_link(move_engine._town_grounds_of(room) or room)
    cand_nodes = _scene_candidate_nodes(conn, room, link=lk, symmetric_drawn=True)
    extra_cids = set(members or ())
    try:
        import time
        from db import idle_engine as _ie
        now_t = time.monotonic()
        extra_cids |= {c for c, dl in list(_ie._hailed.items()) if float(dl or 0) > now_t}
    except Exception:
        pass
    out = set()
    for cid, loc in list(locations.items()):
        if not loc:
            continue
        if loc == room:
            out.add(cid)
        elif (cand_nodes is None or loc in cand_nodes or cid in extra_cids) and co_present(
                room, cid, locations, members, link=lk):
            out.add(cid)
    return out


def on_scene_ids(conn, scene, locations, *, exclude=None, link=_UNSET):
    """{cid: loc} for every soul in `locations` standing on outdoor `scene`
    (`on_scene`), pre-filtered by `_scene_candidate_nodes` so cold
    `_grounds_cache` never queries foreign rooms across the world."""
    if not scene or not locations:
        return {}
    lk = _scene_link(scene, link)
    cand_nodes = _scene_candidate_nodes(conn, scene, link=lk, symmetric_drawn=False)
    out = {}
    for cid, loc in list(locations.items()):
        if not loc or cid == exclude:
            continue
        if loc == scene or ((cand_nodes is None or loc in cand_nodes)
                            and on_scene(loc, scene, link=lk)):
            out[cid] = loc
    return out


def note_spots(town, minute, people, *, ring=None, fixed_ring=None):
    """/life's FINAL people list, kept as the street's spot map for this minute.
    `ring` (P3.1): the moving-ring cids drawn beside the lord (only those translated
    by `note_lord_moved`; stationary parley members and the welcoming head are excluded).
    `fixed_ring`: non-walker subset of `ring` (guards, attending page) so released
    walkers stop translating immediately before the next /life poll."""
    spots = {}
    for p in people or ():
        try:
            spots[p["id"]] = (float(p["x"]), float(p["z"]), bool(p.get("bailey")))
        except Exception:
            continue
    with _LOCK:
        kept = [e for e in _SPOTS.get(town, []) if e[0] != minute][-1:]
        _SPOTS[town] = kept + [(int(minute), spots)]
        if ring is not None:
            _RING[town] = frozenset(c for c in ring if c)
            if fixed_ring is not None:
                _RING_FIXED[town] = frozenset(c for c in fixed_ring if c)
            else:
                _RING_FIXED.pop(town, None)
            for c in _RING[town]:
                _STAND.pop(c, None)     # a member who walks with him has NO stand
                _WELCOME_STAND.pop(c, None)
        if len(_SPOTS) > 64:
            for t in list(_SPOTS)[:-32]:
                _SPOTS.pop(t, None)
                _RING.pop(t, None)
                _RING_FIXED.pop(t, None)


def drop_from_ring(cid):
    """Remove `cid` from every cached moving-ring set immediately on release."""
    if not cid:
        return
    with _LOCK:
        for d in (_RING, _RING_FIXED):
            for t, s in list(d.items()):
                if cid in s:
                    d[t] = s - {cid}


def note_lord_moved(scene, old_xz, new_xz):
    """(P3.1 R-W3 #3) Translate the moving-ring entries of the cached spot maps for
    `scene` by the lord's delta (new_xz - old_xz). In-memory only: no cold /life.
    Stationary parley members and the welcoming head stay where they stood."""
    if not scene or old_xz is None or new_xz is None:
        return
    dx = float(new_xz[0]) - float(old_xz[0])
    dz = float(new_xz[1]) - float(old_xz[1])
    if dx == 0.0 and dz == 0.0:
        return
    moving = set()
    try:
        import move_engine
        from db import idle_engine as _ie
        pid = move_engine.player_id()
        if pid:
            moving |= set(_ie.player_company_cids(pid))
    except Exception:
        pass
    with _LOCK:
        if scene in _RING_FIXED:
            moving |= set(_RING_FIXED[scene])
        else:
            moving |= set(_RING.get(scene, ()))
        if not moving:
            return
        entries = _SPOTS.get(scene)
        if not entries:
            return
        updated = []
        for minute, spots in entries:
            new_spots = dict(spots)
            for cid in moving:
                pt = new_spots.get(cid)
                if pt is not None:
                    new_spots[cid] = (pt[0] + dx, pt[1] + dz, pt[2])
            updated.append((minute, new_spots))
        _SPOTS[scene] = updated


def stand_of(town, cid):
    """(P3.1 R-W3 #3) Where a stationary talk member (or welcoming head) stood when
    the talk began on `town`: (x, z) or None if no stand is set yet."""
    if not town or not cid:
        return None
    with _LOCK:
        rec = _STAND.get(cid)
        if rec is not None and rec[0] == town:
            return rec[1]
        wrec = _WELCOME_STAND.get(cid)
        if wrec is not None and wrec[0] == town:
            return wrec[1]
    return None


def anchor_of(town, cid):
    """Where the lord stood on `town` when `cid` was last anchored in the talk, or None."""
    if not town or not cid:
        return None
    with _LOCK:
        rec = _ANCHOR.get(cid)
        if rec is not None and rec[0] == town:
            return rec[1]
    return None


def note_stand(town, cid, xz, *, welcome=False):
    """(P3.1 R-W3 #3) Record `cid`'s stand on `town` the first time /life draws her
    in the talk; never overwrites an existing stand on the same `town`.
    `welcome=True` records a welcoming head's stand separately so parley/scope exits
    do not wipe it."""
    if not town or not cid or xz is None:
        return None
    pt = (float(xz[0]), float(xz[1]))
    with _LOCK:
        store = _WELCOME_STAND if welcome else _STAND
        rec = store.get(cid)
        if rec is not None and rec[0] == town:
            return rec[1]
        store[cid] = (town, pt)
        return pt


def clear(*, keep_parley=False):
    """A world switch, a load, a new lord (move_engine._forget_street_memos): the spots and
    the hails belong to the world that wrote them."""
    with _LOCK:
        _SPOTS.clear()
        _RING.clear()
        _RING_FIXED.clear()
        _WELCOME_STAND.clear()
        _HAILS.clear()
        if not keep_parley:
            _STAND.clear()
            _ANCHOR.clear()
            _LEFT.clear()


def note_hail(cid, ears, at=None):
    """He hailed `cid` in this street and she hears him while the hail lives: until she joins
    the talk, the talk ends, or he stands out of earshot of the hail's MEETING SPOT. `at`: a
    walk-up (Parley) - where the client drew HER, which he walks to (the server's map may move
    her on meanwhile, review P1b B1). None: a shout (Hail) - where HE stands; she walks to him."""
    if not cid or ears is None or ears.mode != "street":
        return
    xz = at if at is not None else ears.lord_xz
    with _LOCK:
        _HAILS[cid] = (ears.town, (float(xz[0]), float(xz[1])) if xz else None)


def in_call(cid, ears, at=None):
    """(P1b) Does a hail reach `cid`? A SHOUT (`at` None): within SEEN_M of where he stands on
    the street's spot map, the drawn bailey included, or one of the talk already. A WALK-UP
    (`at` = where the client drew her, which he walks to): measured on the client's own
    drawing, so a figure the server's map has moved on never refuses him at her side (review
    P1b B2). Not a street: True (the room's own law, unchanged)."""
    if ears is None or ears.mode != "street":
        return True
    if not cid:
        return False
    if cid in set(ears._members() or ()):
        return True
    if at is not None:
        return ears.lord_xz is None or math.hypot(
            at[0] - ears.lord_xz[0], at[1] - ears.lord_xz[1]) <= SEEN_M
    return cid in ears.seen


def drop_hail(cid=None):
    """The hail is answered or done (None: every hail - the talk has ended)."""
    with _LOCK:
        if cid is None:
            _HAILS.clear()
            _ANCHOR.clear()     # (P1c) the talk has ended: no member is anchored any more
            _STAND.clear()      # (P3.1) the talk has ended: no member holds a stand any more
            _LEFT.clear()
        else:
            _HAILS.pop(cid, None)


def _anchor_members(ears):
    """(P1c) A member is anchored where the lord stood (this request's entry pose) when she
    joined; one no longer a member loses her anchor (a rejoin anchors afresh)."""
    if ears is None or ears.mode != "street":
        return
    mem = set(ears._members() or ())
    walkers = set()
    if ears.pid:
        try:
            from db import idle_engine as _ie_am
            walkers = set(_ie_am.player_company_cids(ears.pid))
        except Exception:
            walkers = set()
    with _LOCK:
        # (P1c review) no member carried over from the talk before (a 1-on-1 whose one member
        # was pruned, a fresh talk opened without the close): its leavers are no one's now
        if not any(c in _ANCHOR for c in mem if c != ears.pid):
            _LEFT.clear()
        if ears.lord_xz is None:
            return
        for c in list(_ANCHOR):
            if c not in mem:
                _ANCHOR.pop(c, None)
        for c in list(_STAND):
            if c not in mem:
                _STAND.pop(c, None)
        in_ring = walkers | set(_RING_FIXED[ears.town] if ears.town in _RING_FIXED
                                else _RING.get(ears.town, ()))
        entries = list(_SPOTS.get(ears.town, ()))
        for c in mem:
            _LEFT.discard(c)        # (a rejoin: she is in the talk again)
            if c != ears.pid and (c not in _ANCHOR or _ANCHOR[c][0] != ears.town):
                _ANCHOR[c] = (ears.town, ears.lord_xz)
            if c != ears.pid and c not in in_ring and (c not in _STAND or _STAND[c][0] != ears.town):
                wrec = _WELCOME_STAND.get(c)
                if wrec is not None and wrec[0] == ears.town:
                    _STAND[c] = (ears.town, wrec[1])
                else:
                    sp_pt = None
                    for _m, _spots in reversed(entries):
                        s = _spots.get(c)
                        if s is not None:
                            sp_pt = (float(s[0]), float(s[1]))
                            break
                    if (sp_pt is not None
                            and math.hypot(sp_pt[0] - ears.lord_xz[0],
                                           sp_pt[1] - ears.lord_xz[1]) <= HEARD_M):
                        _STAND[c] = (ears.town, sp_pt)
                    else:
                        _STAND[c] = (ears.town, ears.lord_xz)


def note_left(cid):
    """(P1c) She left the talk by distance through the ordinary door: the leavers sweep
    summarises her as it would any leaver, though she still stands on the grounds."""
    if cid:
        with _LOCK:
            _LEFT.add(cid)


def left_behind(cid, ears, with_him=False):
    """(P1c, USER DECISIONS 1+2) A member still on the street's grounds has LEFT the talk when
    the lord stands more than HEARD_M from where she joined it - never while `with_him`
    (following or leading him, arm in arm or hand in hand: her anchor moves with him, so a
    slow follower never drops). Unplaced lord, or no anchor yet: she stays (today's rule).
    (P1c review) One the street's map has within HEARD_M of him NOW is with him too (he trails
    her on the client's Follow, or walked up to where she stood): her anchor slides to him. A
    walk-up's map spot lags, so a joining member is still anchored where HE stood."""
    if ears is None or ears.mode != "street" or ears.lord_xz is None or not cid:
        return False
    with _LOCK:
        a = _ANCHOR.get(cid)
        if with_him or cid in ears.ids or a is None or a[0] != ears.town:
            _ANCHOR[cid] = (ears.town, ears.lord_xz)
            return False
    return math.hypot(ears.lord_xz[0] - a[1][0], ears.lord_xz[1] - a[1][1]) > HEARD_M


def _fresh(town, now):
    with _LOCK:
        for minute, spots in reversed(_SPOTS.get(town, [])):
            if 0 <= now - minute <= REUSE_MIN:
                return spots
    return None


def fresh_spots(town, now):
    """Public reader of the fresh spot map (<= REUSE_MIN old), never runs /life (P3.1 R-W3 #8)."""
    return _fresh(town, int(now))


def last_spot(town, cid):
    """Latest drawn (x, z) for `cid` in `town` from the in-memory spot map
    (never runs /life), or None if no spot was recorded for them."""
    if not town or not cid:
        return None
    with _LOCK:
        for _minute, spots in reversed(_SPOTS.get(town, [])):
            s = spots.get(cid)
            if s is not None:
                return (float(s[0]), float(s[1]))
    return None


def spot_map(conn, town):
    """{cid: (x, z, bailey)} where the street draws its souls now - /life's last served map
    when fresh enough, else one /life computed here (the wrapper: its memo is closed)."""
    from db import drama_engine as _de
    now = int(_de.now_abs(conn))
    hit = _fresh(town, now)
    if hit is None:
        try:
            import world_api
            world_api.world_settlement_life(town)
        except Exception as exc:
            print(f"[earshot] the street's spots unread for {town}: {exc}")
        # (the clock may have moved during the miss: read it again, not only the stale minute)
        hit = _fresh(town, int(_de.now_abs(conn))) or _fresh(town, now)
    return hit


def heard_now(conn, pid, locations, members=(), spots=None):
    """(on-foot P1.1, R7) The souls in the lord's earshot by THIS module's mode rule, for the
    presence payloads' `in_earshot`: room mode - everyone on his node; street mode - within
    HEARD_M of his pose pinned on the town, on `spots` ({cid: (x, z, ...)}: /life passes the
    map it is serving, so it never recurses into itself) or else the street's map while fresh
    (never a cold /life run from another read), the drawn bailey included. The talk's members
    always hear; an unplaced lord, or no map, is heard by his members only (fails closed)."""
    mem = {c for c in (members or ()) if c and c != pid}
    proom = locations.get(pid) if pid else None
    if not proom:
        return mem
    town = scene_of(conn, proom)
    if town is None:
        return {c for c, r in list(locations.items()) if r == proom and c != pid} | mem
    from db.pose_store import get_pose
    pose = get_pose(conn, pid) or {}
    if pose.get("ref") != town or not isinstance(pose.get("x"), (int, float)) \
            or not isinstance(pose.get("z"), (int, float)):
        return mem
    if spots is None:
        from db import drama_engine as _de
        spots = _fresh(town, int(_de.now_abs(conn))) or {}
    import move_engine
    link = move_engine.castle_link(town)
    return {c for c, s in spots.items()
            if c != pid and on_scene(locations.get(c), town, link=link)
            and math.hypot(s[0] - pose["x"], s[1] - pose["z"]) <= HEARD_M} | mem


def snapshot(conn, pid, locations, members=None, room_only=False, extra=(), *, cold=True):
    proom = locations.get(pid) if pid else None
    if room_only or not proom:
        return ROOM
    town = scene_of(conn, proom)
    if town is None:
        return ROOM
    import move_engine
    from db.pose_store import get_pose
    pose = get_pose(conn, pid) or {}
    lord = None
    if pose.get("ref") == town and isinstance(pose.get("x"), (int, float)) \
            and isinstance(pose.get("z"), (int, float)):
        lord = (float(pose["x"]), float(pose["z"]))
    # The spot map FIRST: a cold miss runs /life, which seeds the street into `locations`;
    # the grounds are read after it, or every soul it just seeded is dropped.
    # When `cold=False` (callers inside /life or a clock tick, R-W3 #8), read the fresh map
    # only - a miss is an unplaced map and fails closed, never triggering a cold /life.
    if lord is None:
        spots, spots_ready = {}, False
    elif cold:
        _got_sp = spot_map(conn, town)
        spots_ready = _got_sp is not None
        spots = _got_sp or {}
    else:
        from db import drama_engine as _de
        _got_sp = fresh_spots(town, _de.now_abs(conn))
        spots_ready = _got_sp is not None
        spots = _got_sp or {}
    # (P1b) A town that draws its castle draws its open-air bailey too (world_api _bailey_life):
    # souls on the FORT's grounds are candidates, in the town's metres. A keep room is never
    # the grounds (move_engine.GROUNDS_ROOM_KEYS): nobody in the keep hears through its walls.
    link = move_engine.castle_link(town)
    fort = link["fort_id"] if link and link.get("town_id") == town else None
    on = on_scene_ids(conn, town, locations, exclude=pid, link=link)
    grounds = set(on)
    near, seen = set(), set()
    if lord is None:
        print(f"[earshot] the lord is unplaced in {town}: only the talk's members hear him")
    else:
        for cid, (x, z, _bailey) in spots.items():
            if cid not in grounds:
                continue
            d = math.hypot(x - lord[0], z - lord[1])
            if d <= SEEN_M:
                seen.add(cid)
                if d <= HEARD_M:
                    near.add(cid)
    # Members are never baked in: `hears`/`ids_now` add the LIVE set, so one pruned or sent
    # off mid-turn stops hearing at once.
    mem = set()
    # A soul he has just HAILED is held for him (idle_engine.hold_hailed) and walks over to him:
    # she hears him though the street's map still has her where her errand was - while the
    # hail lives (note_hail/drop_hail) and he stands within earshot of where he called her.
    try:
        import time
        from db import idle_engine as _ie
        now_t = time.monotonic()
        with _LOCK:
            hails = dict(_HAILS)
        for c, dl in list(_ie._hailed.items()):
            h = hails.get(c)
            if dl <= now_t or c not in grounds or h is None or h[0] != town:
                continue
            if h[1] is None or lord is None \
                    or math.hypot(h[1][0] - lord[0], h[1][1] - lord[1]) <= HEARD_M:
                mem.add(c)
    except Exception:
        pass
    # (P1c) `extra`: a soul the caller knows is walking up to him though the map lags (a
    # walk-up's late opening) - while the map has her within SEEN_M; one gone off is not.
    mem |= {c for c in (extra or ()) if c in seen}
    mem.discard(pid)
    return Ears("street", town=town, ids=near | mem, seen=seen | mem, grounds=grounds,
                lord_xz=lord, members=members, rooms=set(on.values()) | {proom} | ({_hamlet_id(fort)} if link and link.get("estate") and fort else set()), fort=fort,
                pid=pid, spots_ready=spots_ready)


@contextlib.contextmanager
def scope(conn, pid, locations, members=None, room_only=False, extra=(), *, cold=True):
    """Enter the lord's earshot for one request (re-entrant: an inner scope reuses the outer).
    On exit the talk's members are anchored where he stood (P1c, left_behind)."""
    outer = _CUR.get()
    if outer is not None:
        yield outer
        return
    try:
        ears = snapshot(conn, pid, locations, members, room_only, extra, cold=cold)
    except Exception as exc:
        print(f"[earshot] snapshot failed, the room hears as before: {exc}")
        ears = ROOM
    token = _CUR.set(ears)
    try:
        yield ears
    finally:
        _CUR.reset(token)
        try:
            _anchor_members(ears)
        except Exception as exc:
            print(f"[earshot] members unanchored: {exc}")


def lord_scope(extra=(), *, cold=True):
    """Router-side entry to the lord's earshot scope (re-entrant; P3.1).
    Moved from main._earshot_scope so player_api / fight_api / tick_engine enter
    the same scope. `cold=False` reads only the fresh spot map (never runs a cold
    /life from inside /life or a clock tick)."""
    import mainref
    import move_engine
    m = mainref.live_main()
    if m is None:
        return contextlib.nullcontext(ROOM)
    room_only = bool((getattr(m, "door_parley", None) or {}).get("cid"))
    try:
        import parley_session as _ps_es
        # (a sitting he has left, or never attended, does not make the street a hall)
        room_only = room_only or bool(_ps_es.formal_live() and _ps_es.lord_at_board(
            m, move_engine.player_id()))
    except Exception:
        pass
    return scope(m.conn, move_engine.player_id(), m.character_locations,
                 lambda: set(m.active_parley_members), room_only=room_only,
                 extra=extra, cold=cold)


def current():
    """This request's Ears, or None outside any scope (the reader keeps the room rule)."""
    return _CUR.get()


def street_of(room):
    """(P1c review) The scoped street's Ears when node `room` is that street, else None."""
    e = _CUR.get()
    if e is None or e.mode != "street" or not room or not e.street_room(room):
        return None
    return e


def _hamlet_id(fort_id):
    import uuid
    return "loc_" + str(uuid.uuid5(uuid.NAMESPACE_URL, f"sovereign:hamlet:{fort_id}"))

def hamlet_speaker(room, cid, locations, members=None):
    """Symmetric across an estate fort's grounds and its hamlet (P3.1): a member or
    hailed soul in the hamlet is heard from the fort's grounds and vice versa."""
    loc = (locations or {}).get(cid) if room and cid else None
    if not loc or loc == room:
        return False
    import time, move_engine
    from db import idle_engine as _ie
    if not (members and cid in members) and float(_ie._hailed.get(cid) or 0) <= time.monotonic():
        return False
    gr = move_engine.grounds_of(room)
    if gr and loc == _hamlet_id(gr):
        return True
    gl = move_engine.grounds_of(loc)
    return bool(gl) and room == _hamlet_id(gl)


def at_hand(room, cid, locations):
    """(P1c review) A reach for a body in `room` (a bite, a blow's company): in the lord's scoped
    street his earshot - the drawn bailey included, a soul 250 m off not - and on the street
    now; elsewhere the same node exactly as ever."""
    e = street_of(room)
    if e is None:
        import mainref
        return bool(room) and ((locations or {}).get(cid) == room or hamlet_speaker(
            room, cid, locations, getattr(mainref.live_main(), "active_parley_members", None)))
    return bool(cid) and (cid == e.pid or e.hears(cid)) and e.outside(cid, locations or {})


def eye_room(room, locations):
    """(P1c review) The eyes on a deed in `room`: in the lord's scoped street, (locations kept to
    those within SEEN_M of him or in the talk - off-street souls as they were -, the street's
    nodes they stand on, the bailey too); None elsewhere (the caller keeps the room's rule)."""
    e = street_of(room)
    if e is None or e.lord_xz is None:
        return None
    locs = {c: r for c, r in list((locations or {}).items())
            if not e.street_room(r) or c == e.pid or e.sees(c)}
    return locs, {r for r in locs.values() if e.street_room(r)} | {room}


def seen_afar_line(conn, speaker_cid, ears, locations, player_id=None, cap=4):
    """Compact prompt line for souls at 22–50 m (SEEN_M, beyond earshot), respecting KNOWS_NAME."""
    if conn is None or not speaker_cid or ears is None or ears.mode != "street":
        return ""
    far = sorted(c for c in ears.far_seen_ids() if c != speaker_cid and ears.outside(c, locations or {}))
    if not far:
        return ""
    try:
        from db import name_knowledge as _nk, sneak_state as _ss
        import dialogue_dynamic_prompts as ddp
        named, sn_set = _nk.named_set(conn, speaker_cid), set(_ss.sneaking_now(conn, None) or ())
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, coalesce(c.name, ''), c.roles, c.gender, coalesce(c.is_placeholder, false) "
            "ORDER BY c.id", {"ids": far})
        known_lbls, anon_lbls = [], []
        while res.has_next():
            cid, nm, roles, gender, is_ph = res.get_next()
            if cid in sn_set and _ss.hidden_from(conn, speaker_cid, cid, None):
                continue
            if player_id and cid == player_id:
                pp = _nk.perceived_player(conn, speaker_cid, {"id": cid, "name": nm, "roles": roles})
                (known_lbls if pp.get("known") else anon_lbls).append(pp["name"])
            elif not is_ph and cid in named and nm:
                known_lbls.append(nm)
            else:
                anon_lbls.append(_nk.stranger_descriptor(roles, gender=gender) or "a passer-by")
        labels = known_lbls + anon_lbls
        if not labels:
            return ""
        shown = labels[:cap] + (["others"] if len(labels) > cap else [])
        return ddp.fill(ddp.DYN_SEEN_AFAR, names=", ".join(shown))
    except Exception:
        return ""
