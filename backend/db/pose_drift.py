"""THE DRIFT DETECTOR (body authority P4).

The server owns who holds which station and in which posture family; the
client draws it. When the two disagree the player sees a soul seated where
the talk says she stood - so a disagreement now reports itself in
backend.log (which the F8 bug report ships) instead of waiting for a report.

The client piggybacks on POST /api/idle/pulse a snapshot of the bodies it
draws, `{cid: [station_id|null, family, walking]}` (family: stand / seat /
rest / kneel; walking: on a route, departing, held up by a courtesy rise or
a pose request still in flight). `check` resolves the lord's room read-only
(body_truth.resolve_room, write=False) with the context the last /api/room
used - the same roster, hour activities and attending pages, so the answer
is the one the client was given - and prints

    [pose_drift] <name>: server <station|floor> <family>, body <station|floor> <family>

once per soul per distinct divergence. The caller asks only on a pulse that
itself moved nothing; `check` skips walkers and the fighters of a live fight
(a downed fighter is the fight's overlay, not the book's), and stays silent
when the clock has moved more than CTX_STALE_MIN since that /api/room (its
activities are stale). On a pulse that moved something, main asks it of the
held bodies only (bed-council BA1).
"""

_CTX = {}     # the last /api/room's body context
_SEEN = {}    # cid -> the divergence last printed for her

_FAMILIES = ("seat", "rest", "kneel")
CTX_STALE_MIN = 10   # game minutes a /api/room context still answers (check)


def remember_room(room_id, now_min, activity_of, attending, player_id):
    """/api/room's resolve context, for the next quiet pulse."""
    _CTX.clear()
    _CTX.update({"room": room_id, "now": int(now_min or 0),
                 "acts": dict(activity_of or {}),
                 "attending": set(attending or ()), "player": player_id})


def family(kind):
    """A posture kind as its family (render/pose.ts poseFamily): warm, gaze
    and work are all on the feet."""
    return kind if kind in _FAMILIES else "stand"


def server_body(truth):
    """(station_id | None, family) as the client would draw this truth."""
    station = None if truth.get("on") else (truth.get("station_id") or None)
    return station, family(truth.get("kind") or truth.get("posture"))


def _names(conn, cids):
    out = {}
    try:
        res = conn.execute("MATCH (c:Character) WHERE c.id IN $ids "
                           "RETURN c.id, c.name", {"ids": list(cids)})
        while res.has_next():
            cid, name = res.get_next()
            out[cid] = name or cid
    except Exception:
        pass
    return out


def check(conn, bodies, room_id, now_min, *, M=None, locations=None,
          skip=()):
    """Diff the client's snapshot against the server's answer for the lord's
    room. -> {"checked": n, "drift": [line, ...]} (every divergence, printed
    or not), or None when no check could be made."""
    if not bodies or not isinstance(bodies, dict) or not _CTX:
        return None
    # A FEW MINUTES OLD STILL ANSWERS (bed-council BA1, B3.2): a quiet room
    # is not re-read, so a context that had to match the minute exactly went
    # blind a minute after the last /api/room and stayed so. Its hour
    # activities hold for CTX_STALE_MIN; the books are read at `now_min`.
    if _CTX.get("room") != room_id \
            or abs(int(now_min or 0) - int(_CTX.get("now") or 0)) > CTX_STALE_MIN:
        return None
    from db import body_truth
    acts = _CTX["acts"]
    pid = _CTX.get("player")
    truths, _bound = body_truth.resolve_room(
        conn, room_id, list(acts.keys()), now_min, M=M, activity_of=acts,
        write=False, player_ids=[pid] if pid else [],
        attending=_CTX.get("attending"), locations=locations)
    skip = set(skip or ())
    pending = []
    checked = 0
    for cid, entry in bodies.items():
        truth = truths.get(cid)
        if truth is None or cid in skip:
            continue
        try:
            b_station, b_family, walking = entry[0] or None, entry[1], entry[2]
        except (TypeError, IndexError, KeyError):
            continue
        if walking:
            continue
        checked += 1
        srv = server_body(truth)
        body = (b_station, family(b_family))
        if srv == body:
            _SEEN.pop(cid, None)
            continue
        pending.append((cid, srv, body))
    lines = []
    fresh = [p for p in pending if _SEEN.get(p[0]) != (p[1], p[2])]
    names = _names(conn, [p[0] for p in fresh]) if fresh else {}
    for cid, srv, body in pending:
        line = (f"[pose_drift] {names.get(cid, cid)}: "
                f"server {srv[0] or 'floor'} {srv[1]}, "
                f"body {body[0] or 'floor'} {body[1]}")
        lines.append(line)
        if _SEEN.get(cid) != (srv, body):
            _SEEN[cid] = (srv, body)
            print(line)
    # `cids`: the drifted bodies by id, one per line - the client heals them
    # (re-applies the book's pose from the room read that follows).
    return {"checked": checked, "drift": lines,
            "cids": [cid for cid, _srv, _body in pending]}
