"""Outdoor door-crossing tracker (on-foot P3.2, S4.7).

In-memory only (no Kuzu writes): remembers which building a soul stepped OUT
of (`came_from`) or stepped INTO (`went_into`) at each outdoor place within a
short game-minute TTL. Reads (`came_from`, `went_into`) are strictly read-only
(R1: `/life` never mutates this store). Cleared on world switch / succession
via `move_engine._forget_street_memos()`.
"""
import threading

TTL_MIN = 10          # game minutes a door crossing remains fresh
MAX_PER_PLACE = 128   # ring cap per (place, direction)
_NODE_CACHE_CAP = 20000

_LOCK = threading.Lock()
_CAME_FROM = {}       # place_id -> {cid: (structure_id, now_min)}
_WENT_INTO = {}       # place_id -> {cid: (structure_id, now_min)}
_NODE_CACHE = {}      # node_id -> ("out"|"in"|"other", place_id|None, struct_id|None)
_STRUCT_PLACE = {}    # structure_id -> outdoor place_id | None
_LINK_CACHE = {}      # place_id -> castle-linked other place_id
_FORT_CACHE = {}      # place_id -> bool (True when LocationNode.type == 'Fortification')


def clear():
    """Drop all recorded crossings and topology memos (world switch / reload)."""
    with _LOCK:
        _CAME_FROM.clear()
        _WENT_INTO.clear()
        _NODE_CACHE.clear()
        _STRUCT_PLACE.clear()
        _LINK_CACHE.clear()
        _FORT_CACHE.clear()


def clear_topology():
    """Drop topology memos without clearing live crossings (lazy layout/lot build)."""
    with _LOCK:
        _NODE_CACHE.clear()
        _STRUCT_PLACE.clear()
        _LINK_CACHE.clear()
        _FORT_CACHE.clear()


def _resolve_now(now_min):
    if now_min is not None:
        return int(now_min)
    try:
        import move_engine as _me
        conn = getattr(_me, "_conn", None)
        if conn is None:
            return None
        from db import drama_engine as _de
        return int(_de.now_abs(conn))
    except Exception:
        return None


def _linked_place(place_id):
    """For a town that draws its castle (or that castle's fort), the paired
    outdoor node id; None for an estate fort (town_id == fort_id) or any
    unlinked place."""
    if not place_id:
        return None
    with _LOCK:
        if place_id in _LINK_CACHE:
            return _LINK_CACHE[place_id]
    other = None
    try:
        import move_engine as _me
        if getattr(_me, "_conn", None) is None:
            return None
        link = _me.castle_link(place_id)
        if isinstance(link, dict):
            tid, fid = link.get("town_id"), link.get("fort_id")
            if tid and fid and tid != fid:
                other = fid if place_id == tid else tid if place_id == fid else None
    except Exception:
        return None
    if other is not None:
        with _LOCK:
            if len(_LINK_CACHE) > 2048:
                _LINK_CACHE.clear()
            _LINK_CACHE[place_id] = other
    return other


def _is_fort(place_id):
    """True when `place_id` is a Fortification root node (memoised)."""
    if not place_id:
        return False
    with _LOCK:
        if place_id in _FORT_CACHE:
            return _FORT_CACHE[place_id]
    try:
        import move_engine as _me
        conn = getattr(_me, "_conn", None)
        if conn is None:
            return False
        res = conn.execute(
            "MATCH (l:LocationNode {id: $id}) RETURN l.type",
            {"id": str(place_id)},
        )
        is_f = bool(res.has_next() and res.get_next()[0] == "Fortification")
    except Exception:
        return False
    with _LOCK:
        if len(_FORT_CACHE) > 2048:
            _FORT_CACHE.clear()
        _FORT_CACHE[place_id] = is_f
    return is_f


def _struct_place(struct_id):
    """The outdoor place a Structure belongs to (Settlement / Village /
    Fortification, or an estate Fortification via its Hamlet), else None."""
    with _LOCK:
        if struct_id in _STRUCT_PLACE:
            return _STRUCT_PLACE[struct_id]
    import move_engine as _me
    place = _me.outdoor_of(struct_id)
    if place is None:
        for anc in _me.ancestry(struct_id, max_hops=4)[1:]:
            g = _me.grounds_of(anc)
            if g:
                place = g
                break
    with _LOCK:
        if len(_STRUCT_PLACE) > _NODE_CACHE_CAP:
            _STRUCT_PLACE.clear()
        _STRUCT_PLACE[struct_id] = place
    return place


def _node_info(node_id):
    """Classify `node_id` as outdoor, indoor building, or other (memoised).
    Returns (kind, place_id, struct_id) or None if move_engine is unconfigured."""
    if not node_id:
        return None
    with _LOCK:
        hit = _NODE_CACHE.get(node_id)
        if hit is not None:
            return hit
    import move_engine as _me
    if getattr(_me, "_conn", None) is None:
        return None
    g = _me.grounds_of(node_id)
    if g is not None:
        s = None if g == node_id else _me.structure_of(node_id)
        info = ("out", g, s)
    else:
        s = _me.structure_of(node_id)
        info = ("in", _struct_place(s), s) if s is not None else ("other", None, None)
    with _LOCK:
        if len(_NODE_CACHE) > _NODE_CACHE_CAP:
            _NODE_CACHE.clear()
        _NODE_CACHE[node_id] = info
    return info


def _classify_crossing(old, new):
    """Return (direction, place_id, struct_id) for a building <-> outdoor
    crossing, where direction is 'out' (came_from) or 'in' (went_into), else
    None. Moving between a Structure anchor and one of its own open-air plaza
    rooms (e.g. Market -> Market Ground in seed_plaza_staff) is not a crossing."""
    if not old or not new or old == new:
        return None
    oi, ni = _node_info(old), _node_info(new)
    if not oi or not ni:
        return None
    ok, op, os_ = oi
    nk, np_, ns = ni
    if ok == "in" and nk == "out" and os_ and np_:
        if old == ns:
            return None
        if op == np_ or (op and _linked_place(np_) == op):
            return ("out", np_, os_)
    elif ok == "out" and nk == "in" and ns and op:
        if new == os_:
            return None
        if np_ == op or (np_ and _linked_place(op) == np_):
            return ("in", op, ns)
    elif ok == "out" and nk == "out" and op and np_:
        # Keep bailey room (e.g. gate_passage, in GROUNDS_ROOM_KEYS) classifies
        # as ("out", F, S_keep) while the Fortification root (or linked town) is
        # ("out", F|T, None). Stepping between them crosses the Keep door;
        # Settlement <-> Market plaza room stays excluded via _is_fort.
        if os_ is None and ns is not None and new != ns and _is_fort(np_):
            if np_ == op or _linked_place(op) == np_:
                return ("in", op, ns)
        elif ns is None and os_ is not None and old != os_ and _is_fort(op):
            if op == np_ or _linked_place(np_) == op:
                return ("out", np_, os_)
    return None


def is_crossing(old, new):
    """True when moving `old -> new` crosses a building <-> outdoor threshold."""
    return _classify_crossing(old, new) is not None


def note_crossing(cid, old, new, now_min):
    """Record a crossing between a building and an outdoor place. Recording in
    one direction pops any entry for (place, cid) in the opposite direction
    (and its castle-linked counterpart, if any) so a soul never has both."""
    if not cid or not old or not new or old == new:
        return False
    hit = _classify_crossing(old, new)
    if hit is None:
        return False
    direction, place, struct_id = hit
    now = _resolve_now(now_min)
    if now is None:
        return False
    linked = _linked_place(place)
    target_map, opp_map = (_CAME_FROM, _WENT_INTO) if direction == "out" else (_WENT_INTO, _CAME_FROM)
    with _LOCK:
        # Pop opposite direction on this place (and its castle-linked pair),
        # plus any older same-direction entry on the linked pair.
        for p_opp in (place, linked):
            if not p_opp:
                continue
            ob = opp_map.get(p_opp)
            if ob is not None:
                ob.pop(cid, None)
                if not ob:
                    opp_map.pop(p_opp, None)
        if linked:
            lb = target_map.get(linked)
            if lb is not None:
                lb.pop(cid, None)
                if not lb:
                    target_map.pop(linked, None)
        bucket = target_map.setdefault(place, {})
        bucket.pop(cid, None)
        # Prune expired entries on write (never on read)
        stale = [c for c, (_s, ts) in bucket.items() if now - ts > TTL_MIN or now < ts]
        for c in stale:
            bucket.pop(c, None)
        bucket[cid] = (struct_id, now)
        while len(bucket) > MAX_PER_PLACE:
            del bucket[next(iter(bucket))]
    return True


def _read_fresh(store, place, now_min=None):
    """Pure read (R1: mutates nothing): {cid: structure_id} live within TTL_MIN."""
    if not place:
        return {}
    now = _resolve_now(now_min)
    with _LOCK:
        bucket = store.get(place)
        if not bucket:
            return {}
        return {
            cid: struct_id
            for cid, (struct_id, ts) in bucket.items()
            if now is None or 0 <= now - ts <= TTL_MIN
        }


def came_from(place, now_min=None):
    """{cid: structure_id} of souls who stepped OUT onto `place` within TTL."""
    return _read_fresh(_CAME_FROM, place, now_min=now_min)


def went_into(place, now_min=None):
    """{cid: structure_id} of souls who stepped IN from `place` within TTL."""
    return _read_fresh(_WENT_INTO, place, now_min=now_min)
