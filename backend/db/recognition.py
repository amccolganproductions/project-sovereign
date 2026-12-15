"""
recognition.py — does this soul take the lord for the lord? (Living Inn epic,
"going plainly", the user 2026-10-04.)

A lord who wants to ride unmarked may. Whether a stranger at a counter takes a
man for gentry is a question of what that stranger SEES, and this module is the
one place it is asked:

    sees_lord(conn, viewer_cid, lord_cid, room_id=None) -> bool
    perceived_rank(conn, viewer_cid, lord_cid, room_id=None) -> "lord"|"gentry"|"commoner"
    causes(conn, viewer_cid, lord_cid, room_id=None) -> ["met", "garments", ...]

`sees_lord` is True when ANY of four things holds:

  met       the two have met (HAS_MET, either direction — read the way
            name_knowledge._has_met reads it), or the viewer is of the lord's
            own household (no disguise fools your own servants), or knew him
            by voice in a bite's talk. A met viewer knows him whatever he wears.
  garments  the station claimed by what he is WEARING right now
            (outfit_values.claimed_station of the worn set) is a rank's: read
            for the lord even when the garments are his OWN. outfit_store.
            get_outfit keeps a soul's recorded station for his own clothes and
            only a foreign garment claims the cloth's; that is right for a
            disguise and wrong here — a lord in the plain set must read as
            plain.
  retinue   two or more of his party or household are in the room with him
            (RETINUE_MIN): souls following him (idle_engine tails), his
            journey's companions and guards, his pages and valets
            (serves_cid), the household staff of his own seat. A caller that
            knows the whole party is arriving with him (booking on arrival)
            passes `party=` and the room test is skipped.
  seat      he stands in his own seat county and a keyed roll per (viewer,
            lord) at SEAT_SIGHT_P says this local knows their lord by sight.
            The roll is crc32 of the pair — the same answer every time — and
            the viewer must be a local (their home, else where they stand, is
            in the lord's seat county).

THIS IS NOT name_knowledge.recognises(), which means VOICE identity (masks,
vampire bites, voices in the dark) and is not touched. A mask or an unseen
viewer (db/unseen — a soul answering through a closed door) sees nothing here
either, exactly as perceived_player would show a stranger.

EPHEMERAL, ON PURPOSE: nothing here writes. Never HAS_MET, never KNOWS_NAME,
never any edge. Writing either for a placeholder enqueues enrichment
(acquaintance.py) and repair_placeholder_leak strips a seeded KNOWS_NAME that
has no HAS_MET on every boot (name_knowledge.py), so a recognition that left a
trace would be undone or would invent a face. Pure reads, and a failed read is
"no" — this never raises.

PROMPT TEXT is not here. How a stranger voices a plain traveller against a lord
is the orchestrator's; this module only says which of the three it is.
"""
import zlib

# The share of a lord's own county that knows him by sight.
SEAT_SIGHT_P = 0.30
# Souls of his party or household in the room that make a retinue.
RETINUE_MIN = 2
# claimed_station values that mark gentry. Armour reads "martial" and a good
# cloth "merchant": a plain soldier and a prosperous trader wear both, so
# neither marks a lord. Widen here if the user wants a knight's harness to.
RANK_STATIONS = frozenset({"noble"})

LORD, GENTRY, COMMONER = "lord", "gentry", "commoner"


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# ---------------------------------------------------------------------------
# where people stand (the live map first, as db/dressing.room_of reads it)
# ---------------------------------------------------------------------------

def _live_map(locations=None):
    """The live room map (who stands in which room) when there is one: the
    caller's, else the tick engine's. None when there is none or it is empty
    (an unconfigured engine, a bare probe) — the graph answers then."""
    if locations:
        return locations
    try:
        import tick_engine
        fn = getattr(tick_engine, "_get_locations", None)
        m = fn() if fn else None
        return m if isinstance(m, dict) and m else None
    except Exception:
        return None


def _room_of(conn, cid, locations=None):
    m = _live_map(locations)
    if m:
        r = m.get(cid)
        if r:
            return r
    rows = _rows(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                       "RETURN l.id ORDER BY l.id", {"id": cid})
    return rows[0][0] if rows else None


def _occupants(conn, room, locations=None):
    m = _live_map(locations)
    if m:
        return {c for c, r in list(m.items()) if r == room}
    return {r[0] for r in _rows(
        conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $r}) "
              "RETURN DISTINCT c.id", {"r": room})}


def _county_of(conn, place):
    if not place:
        return None
    try:
        from db import rider_fog
        return rider_fog._county_of_place(conn, place)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# the four causes
# ---------------------------------------------------------------------------

def _blind(viewer, lord):
    """True when this viewer cannot take the lord for anyone: an unseen biter's
    mask stands for the pair (V9), or the viewer is a soul answering through a
    shut door who has neither heard nor sighted him (db/unseen) — the two cases
    perceived_player shows as a stranger."""
    try:
        from db import name_knowledge as nk
        if nk.is_masked(viewer, lord):
            return True
    except Exception:
        pass
    try:
        from db import unseen
        if unseen.is_unseen(viewer) and not unseen.player_heard_by(viewer) \
                and not unseen.heard_state(viewer).get("sighted"):
            return True
    except Exception:
        pass
    return False


def met(conn, viewer, lord):
    """The viewer knows the lord from before: HAS_MET (undirected), his own
    household, or known by voice in a bite's talk. A failed read is False
    (name_knowledge._has_met fails OPEN to the old game; this must not)."""
    try:
        from db import name_knowledge as nk
        if nk.voiced_known(viewer, lord):
            return True
        rows = _rows(conn, "MATCH (a:Character {id: $a})-[r:HAS_MET]-(b:Character {id: $b}) "
                           "RETURN count(r)", {"a": viewer, "b": lord})
        if rows and int(rows[0][0] or 0) > 0:
            return True
        return bool(nk._serves_this_lord(conn, viewer, lord))
    except Exception:
        return False


def garment_station(conn, lord):
    """The station the lord's WORN garments claim, own or not (see the module
    docstring). A lord with no worn record at all (a world never dressed) falls
    back to the recorded station; None when nothing is known."""
    try:
        from db import outfit_store
        from db import outfit_values as OV
        rec = outfit_store.load_outfit(conn, lord)
        worn = rec.get("worn") if rec else None
        if isinstance(worn, dict):
            return OV.claimed_station(worn)
        legacy = outfit_store.get_outfit(conn, lord)
        return (legacy or {}).get("station")
    except Exception:
        return None


def marked_by_garments(conn, lord):
    """Do the clothes he has on mark his rank?"""
    return garment_station(conn, lord) in RANK_STATIONS


def _followers_of(lord):
    try:
        from db import idle_engine as ie
        return {c for c in ie.active_followers() if ie.following_target(c) == lord}
    except Exception:
        return set()


def _journey_party(conn, lord):
    """The companions and guards of the journey this lord LEADS (not one he
    merely rides in)."""
    try:
        from db.journey_runtime import party_cids
        from db.schedule_model import _journey_of
        j = _journey_of(conn, lord)
        cids = party_cids(j) if j else []
        return set(cids[1:]) if cids and cids[0] == lord else set()
    except Exception:
        return set()


def _servants_of(conn, lord):
    try:
        from db import dressing
        return set(dressing.servants_of(conn, lord))
    except Exception:
        return set()


def _living(conn, ids):
    """`ids` less the dead (when the world knows who is dead)."""
    ids = set(ids)
    if not ids:
        return ids
    try:
        from db import outfit_store
        if not outfit_store.has_column(conn, "Character", "is_dead"):
            return ids
        gone = {r[0] for r in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids "
                  "AND coalesce(c.is_dead, false) = true RETURN c.id",
            {"ids": sorted(ids)})}
        return ids - gone
    except Exception:
        return ids


def retinue(conn, lord, viewer=None, room_id=None, *, party=None, locations=None):
    """The souls of the lord's party or household who make his retinue, sorted:
    those standing in his room (`room_id`, else wherever he is) who follow him,
    ride in his journey, are his pages and valets, or are household staff of
    his own seat. `party` (the cids arriving WITH him, e.g. a journey's party)
    counts whole and skips the room test. The lord and the viewer are never in
    it."""
    ban = {lord, viewer}
    try:
        if party:
            return sorted(c for c in dict.fromkeys(party) if c and c not in ban)
        room = room_id or _room_of(conn, lord, locations)
        if not room:
            return []
        here = _occupants(conn, room, locations) - ban
        if not here:
            return []
        cands = _followers_of(lord) | _journey_party(conn, lord) | _servants_of(conn, lord)
        out = {c for c in here if c in cands}
        if len(out) < RETINUE_MIN:
            try:
                from db import name_knowledge as nk
                for c in sorted(here - out):
                    if nk._serves_this_lord(conn, c, lord):
                        out.add(c)
            except Exception:
                pass
        return sorted(_living(conn, out))
    except Exception:
        return []


def has_retinue(conn, lord, viewer=None, room_id=None, *, party=None, locations=None):
    return len(retinue(conn, lord, viewer, room_id, party=party,
                       locations=locations)) >= RETINUE_MIN


def sight_roll(viewer, lord):
    """The keyed roll: does THIS local know THIS lord by sight, were he in his
    own county? crc32 of the pair, so the answer is the same every time."""
    key = f"lordsight|{viewer}|{lord}"
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0 < SEAT_SIGHT_P


def seat_counties(conn, lord):
    """The counties that are the lord's own: the county of each title's capital
    (a capital that IS a county node answers for itself) and of the room he
    sleeps in. A set; empty for a soul with neither."""
    out = set()
    try:
        for lid, ltype in _rows(
                conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(:TitleNode)"
                      "-[:CAPITAL_LOCATION]->(l:LocationNode) "
                      "RETURN DISTINCT l.id, l.type ORDER BY l.id", {"c": lord}):
            out.add(lid if ltype == "County" else _county_of(conn, lid))
    except Exception:
        pass
    try:
        for (bed,) in _rows(
                conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(l:LocationNode) "
                      "RETURN DISTINCT l.id ORDER BY l.id", {"c": lord}):
            out.add(_county_of(conn, bed))
    except Exception:
        pass
    out.discard(None)
    return out


def _home_of(conn, cid, locations=None):
    """Where a soul belongs: the room they sleep in, else where they stand."""
    try:
        rows = _rows(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(l:LocationNode) "
                           "RETURN l.id ORDER BY l.id", {"c": cid})
        if rows:
            return rows[0][0]
    except Exception:
        pass
    return _room_of(conn, cid, locations)


def known_by_sight(conn, viewer, lord, room_id=None, *, locations=None):
    """He is in his own seat county, this viewer is a local of it, and the
    keyed roll says they know him by sight. The roll runs FIRST (it is free,
    and fails seven times in ten), so the county reads happen only for the
    pairs that could pass."""
    if not sight_roll(viewer, lord):
        return False
    try:
        seats = seat_counties(conn, lord)
        if not seats:
            return False
        here = room_id or _room_of(conn, lord, locations)
        if _county_of(conn, here) not in seats:
            return False
        return _county_of(conn, _home_of(conn, viewer, locations)) in seats
    except Exception:
        return False


# ---------------------------------------------------------------------------
# the answers
# ---------------------------------------------------------------------------

def _iter_causes(conn, viewer, lord, room_id, party, locations):
    """The causes that hold, lazily, cheapest first."""
    if not viewer or not lord or viewer == lord or _blind(viewer, lord):
        return
    if met(conn, viewer, lord):
        yield "met"
    if marked_by_garments(conn, lord):
        yield "garments"
    if known_by_sight(conn, viewer, lord, room_id, locations=locations):
        yield "seat"
    if has_retinue(conn, lord, viewer, room_id, party=party, locations=locations):
        yield "retinue"


def causes(conn, viewer_cid, lord_cid, room_id=None, *, party=None, locations=None):
    """Every cause that holds, in order: "met", "garments", "seat", "retinue"."""
    try:
        return list(_iter_causes(conn, viewer_cid, lord_cid, room_id, party, locations))
    except Exception:
        return []


def sees_lord(conn, viewer_cid, lord_cid, room_id=None, *, party=None, locations=None):
    """Does this soul take the lord for gentry — or for the lord himself —
    right now? True if ANY cause holds (module docstring). Pure reads; False on
    any failure. `party` and `locations` are optional extras for a caller that
    knows more (a journey's party arriving with him; the live room map)."""
    try:
        return next(_iter_causes(conn, viewer_cid, lord_cid, room_id, party,
                                 locations), None) is not None
    except Exception:
        return False


def perceived_rank(conn, viewer_cid, lord_cid, room_id=None, *, party=None, locations=None):
    """"lord" — the viewer knows him (met, or knows their lord by sight);
    "gentry" — a stranger who reads rank off his clothes or his train;
    "commoner" — a plain traveller. sees_lord() is exactly "not commoner"."""
    cs = causes(conn, viewer_cid, lord_cid, room_id, party=party, locations=locations)
    if "met" in cs or "seat" in cs:
        return LORD
    if cs:
        return GENTRY
    return COMMONER
