"""The favourite's bed — the lord may keep ONE of his wives or concubines beside
him at night.

Commit 8f4646f gave every wife and every concubine of a lord a chamber of her
OWN; the lord sleeps alone in the Lord's Bedchamber, whose Lord's Bed still has
two places (:a and :b). The PLAYER may now choose one of them to sleep in it
beside him. She keeps everything else that is hers: her own chamber, her
SLEEPS_AT edge, her handmaid, her cradle. Only her NIGHT place changes
(`tick_engine._castle_pass` asks `night_place` and stands her in the lord's
room for the night). By day nothing changes.

The choice is a JSON blob in GameState.bed_favourite (the valet_state pattern):
    {"cid": "<her id>", "since": <absolute minute>}     or  ''  for nobody.

CHOOSING IS A WORD, NOT A MECHANISM. Choosing her, changing the choice or
clearing it deals a short-term memory to the women concerned (the lines below)
so that their own natures can take offence or not in later talk. NOTHING ELSE
reacts: no opinion bump, no canned line, no scene. The four memory lines are
the user's own words and are written verbatim; do not reword them.

An avoid order the lord has given her against his own room still wins
(`_castle_pass` reads the order before it reads the favour): a bed she has been
ordered out of is not hers tonight.
"""
import json
import threading

# THE LEAF LOCK. `choose` runs on a request thread while `current` is read by
# the castle pass on the tick daemon, and BOTH may rewrite the one blob (the
# pass clears it when she is no longer his). Nothing else is acquired while it
# is held.
_LOCK = threading.RLock()

KIND = "bedfav"        # the memory kind (MemoryNode id prefix mem_bedfav...)
IMPORTANCE = 6

# The four lines, verbatim (orchestrator text, 2026-10-06). {lord} is the
# lord's name, {obj}/{pos} him/his or her/her by the lord's gender, {favourite}
# the new favourite's name.
LINE_CHOSEN = "{lord} has chosen me to sleep beside {obj} each night, in {pos} own bed."
LINE_DISPLACED = ("{lord} no longer keeps me beside {obj} at night; "
                  "{favourite} sleeps in {pos} bed now.")
LINE_CLEARED = "{lord} no longer keeps me beside {obj} at night, and sleeps alone now."
LINE_OTHERS = "{lord} has chosen {favourite} to sleep beside {obj} each night, in {pos} own bed."


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# ---------------------------------------------------------------------------
# The blob (GameState.bed_favourite — declared in schema.POST_BIRTH_MIGRATIONS)
# ---------------------------------------------------------------------------

def _load(conn):
    try:
        rows = _rows(conn, "MATCH (g:GameState) RETURN g.bed_favourite")
        raw = rows[0][0] if rows else ""
        blob = json.loads(raw) if raw else {}
        return blob if isinstance(blob, dict) else {}
    except Exception:
        return {}


def _save(conn, blob):
    text = json.dumps(blob) if blob else ""
    try:
        conn.execute("MATCH (g:GameState) SET g.bed_favourite = $s", {"s": text})
    except Exception:
        # A world older than the column: the one migration list adds it.
        from db import schema
        schema.ensure_migrations(conn)
        conn.execute("MATCH (g:GameState) SET g.bed_favourite = $s", {"s": text})


# ---------------------------------------------------------------------------
# Who may be chosen
# ---------------------------------------------------------------------------

def _candidate_rows(conn, lord_id):
    """[(id, name, kind)] — the lord's living wives (MARRIED_TO, either way
    round) and concubines. A wife who is also a concubine counts once, as a
    wife. Unsorted."""
    seen = {}
    for cid, name in _rows(
            conn,
            "MATCH (l:Character {id: $id})-[:MARRIED_TO]-(w:Character) "
            "WHERE coalesce(w.is_dead, false) = false "
            "RETURN DISTINCT w.id, w.name", {"id": lord_id}):
        seen[cid] = (cid, name or "", "wife")
    # CONCUBINE_OF is a LAZY table (a world that never saw a concubine has no
    # such table), so it is asked on its own and the throw is swallowed. It
    # points ONE way: the concubine -> her lord.
    try:
        for cid, name in _rows(
                conn,
                "MATCH (k:Character)-[:CONCUBINE_OF]->(l:Character {id: $id}) "
                "WHERE coalesce(k.is_dead, false) = false "
                "RETURN DISTINCT k.id, k.name", {"id": lord_id}):
            seen.setdefault(cid, (cid, name or "", "concubine"))
    except Exception:
        pass
    return list(seen.values())


def candidates(conn, lord_id):
    """The women the lord may keep beside him, wives first and then by name:
    [{id, name, kind: 'wife'|'concubine', favourite: bool}]."""
    fav = (_load(conn) or {}).get("cid") or None
    rows = _candidate_rows(conn, lord_id)
    rows.sort(key=lambda r: (0 if r[2] == "wife" else 1, r[1].lower(), r[0]))
    return [{"id": cid, "name": name, "kind": kind, "favourite": cid == fav}
            for cid, name, kind in rows]


def current(conn, lord_id):
    """The favourite's cid, or None — if nobody is chosen, or if she is no
    longer his (dead, divorced, no longer his concubine), in which case the
    stale blob is cleared on the spot."""
    with _LOCK:
        cid = (_load(conn) or {}).get("cid") or None
        if not cid:
            return None
        if any(r[0] == cid for r in _candidate_rows(conn, lord_id)):
            return cid
        _save(conn, {})
        return None


# ---------------------------------------------------------------------------
# Choosing
# ---------------------------------------------------------------------------

def _lord_voice(conn, lord_id):
    """(name, obj, pos) for the memory lines — him/his, or her/her."""
    rows = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.name, c.gender",
                 {"id": lord_id})
    name, gender = (rows[0] if rows else ("", None))
    if gender == "Female":
        return name or "", "her", "her"
    return name or "", "him", "his"


def _deal(conn, cid, text, now_min):
    """One short-term memory to one woman, through the ONE writer
    (send_out._write_memory). That writer's id is one per soul per MINUTE and
    it refuses a second line in the same minute; the clock does not run while
    the lord clicks, so a lord who changes his mind twice in a minute would
    silently lose the second line. A refused write is therefore retried under
    a numbered kind (mem_bedfav2_..., mem_bedfav3_...) - the first of a minute
    is always plain `bedfav`."""
    from db import send_out
    try:
        for i in range(1, 9):
            kind = KIND if i == 1 else f"{KIND}{i}"
            if send_out._write_memory(conn, cid, text, now_min, kind,
                                      long_term=False,
                                      importance=IMPORTANCE):
                return True
    except Exception as exc:
        print(f"[bed_favourite] memory for {cid} skipped: {exc}")
    return False


def choose(conn, lord_id, cid, now_min):
    """Name the lord's favourite, change her, or (cid None) clear her.

    -> {"ok", "favourite", "previous", "changed"} and, on a refusal,
       "reason". A cid who is not one of his living wives or concubines is
       refused; an unchanged choice is an ok no-op that deals nothing."""
    cid = cid or None
    previous = current(conn, lord_id)
    if cid is not None and not any(
            r[0] == cid for r in _candidate_rows(conn, lord_id)):
        return {"ok": False, "reason": "not_his_wife_or_concubine",
                "favourite": previous, "previous": previous, "changed": False}
    if cid == previous:
        return {"ok": True, "favourite": cid, "previous": previous,
                "changed": False}
    with _LOCK:
        _save(conn, {"cid": cid, "since": int(now_min)} if cid else {})

    lord, obj, pos = _lord_voice(conn, lord_id)
    women = {r[0]: r[1] for r in _candidate_rows(conn, lord_id)}
    fmt = {"lord": lord, "obj": obj, "pos": pos,
           "favourite": women.get(cid, "")}
    if cid is not None:
        _deal(conn, cid, LINE_CHOSEN.format(**fmt), now_min)
    if previous is not None:
        line = LINE_DISPLACED if cid is not None else LINE_CLEARED
        _deal(conn, previous, line.format(**fmt), now_min)
    if cid is not None:
        for other in sorted(women):
            if other not in (cid, previous):
                _deal(conn, other, LINE_OTHERS.format(**fmt), now_min)
    return {"ok": True, "favourite": cid, "previous": previous,
            "changed": True}


# ---------------------------------------------------------------------------
# The night
# ---------------------------------------------------------------------------

def night_place(conn, lord_id, fort_id, resident_ids, locations=None):
    """(favourite_cid, lord_room) when the favourite sleeps beside the lord in
    THIS fort tonight, else (None, None): she lives here (is among
    `resident_ids`), the lord's own SLEEPS_AT room is one of this fort's
    rooms, and - given the live `locations` - the lord himself is under this
    roof tonight (she does not keep his bed warm while he rides abroad). Her
    SLEEPS_AT is never touched - the castle pass uses the room as her bed for
    the one pass."""
    if not lord_id:
        return None, None
    cid = current(conn, lord_id)
    if not cid or cid not in resident_ids:
        return None, None
    from db.roster import fort_tree_ids
    inside = fort_tree_ids(conn, fort_id)
    if locations is not None and locations.get(lord_id) not in inside \
            and locations.get(lord_id) != fort_id:
        return None, None
    for (rid,) in _rows(
            conn,
            "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) "
            "RETURN r.id ORDER BY r.id", {"id": lord_id}):
        if rid in inside:
            try:
                from db import infant_care as _ic_bf
                if _ic_bf.carried_by(conn, cid):
                    _ic_bf.settle_carried(conn, cid, reason="bed_favourite",
                                          locations=locations)
            except Exception as exc:
                print(f"[bed_favourite] infant settle skipped: {exc}")
            return cid, rid
    return None, None
