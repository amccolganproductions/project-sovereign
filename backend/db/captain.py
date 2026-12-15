"""The Captain of the Guard — the one door for the player's seat watch,
wall defence in a siege, road-guard selection, and appointing / dismissing
the captain (Knights epic P4b).

Public API:
  captain_of(conn, fort_id)          -> cid | None
  watch_of(conn, title_id)           -> 'lax' | 'steady' | 'hard'
  set_watch(conn, title_id, level)   -> dict
  watch_factor(conn, fort_id)        -> float
  appoint(conn, lord_id, cid)        -> dict
  dismiss(conn, lord_id)             -> dict
  candidates_for(conn, lord_id, fort_id=None) -> list[dict]
  wall_holder(conn, fort_id, title_id=None, state=None) -> dict
  siege_wall_defense(conn, title_id, fort_id=None, state=None) -> dict
  can_sortie(conn, title_id=None, fort_id=None, state=None) -> bool
  road_guard_cap(conn, fort_id, guards_present, title_cap=None) -> int
  pick_road_guard(conn, fort_id, count, guards_present=None) -> list[str]
  watch_wage_delta(conn, title_id, tier='Count', state=None) -> int
"""

import contextlib
import datetime
import json
import threading
import zlib
from db import (
    finance_engine,
    finance_military,
    finance_model,
    knights,
    lieges,
    skills,
    war_engine,
)


WATCH_LEVELS = ("lax", "steady", "hard")
DEFAULT_WATCH = "steady"
CASTLE_WATCH_SHARE = {"lax": 0.35, "steady": 0.55, "hard": 0.80}
CASTLE_PATROL_POSTS = ("gatehouse", "wall_walk", "bailey", "treasury", "counting")
SIEGE_PATROL_POSTS = ("gatehouse", "wall_walk")
_GUARD_ROLES = frozenset({"guard", "gate guard", "guard sergeant", "captain of the guard"})
_PATROL_CACHE_GEN = [0]

# Siege garrison banners added by the martial band of whoever holds the walls.
CAPTAIN_SIEGE_BANNERS = {
    "hopeless": -15,
    "green": 0,
    "seasoned": 25,
    "veteran": 50,
    "master": 75,
}

# Road-guard rules: always keep at least MIN_HOME_WATCH guards on the walls,
# and when CAPTAIN_LEAD_MIN_GUARDS or more ride out, the captain leads them.
MIN_HOME_WATCH = 2
CAPTAIN_LEAD_MIN_GUARDS = 4

# Watch wage adjustment per guard slot on the seat's guard quota (pence/month).
# 'hard' costs extra guard wages; 'lax' trims the watch bill.
WATCH_WAGE_DELTA_PER_GUARD = {
    "lax": -5,
    "steady": 0,
    "hard": 5,
}

# Sneak leeway multiplier by watch level (lax > steady > hard for the sneak)
# and how the captain's martial band bends it (a veteran/master captain tightens
# the watch further; a hopeless captain or empty captaincy leaves it looser).
_WATCH_SNEAK_BASE = {
    "lax": 1.30,
    "steady": 1.00,
    "hard": 0.75,
}
_BAND_SNEAK_MULT = {
    "none": 1.15,
    "hopeless": 1.10,
    "green": 1.00,
    "seasoned": 0.90,
    "veteran": 0.80,
    "master": 0.70,
}
_NPC_DEGRADED_WATCH_MULT = 1.10
_DROWSY_WATCH_MULT = 1.5
_DROWSY_WATCH_CAP = 1.65

_COUNCIL_ROLES = {
    "bailiff", "steward", "marshal", "chancellor", "spymaster",
    "chaplain", "court chaplain", "lord's chaplain", "bishop", "imam", "rabbi",
}


# ---------------------------------------------------------------------------
# Kuzu query helpers
# ---------------------------------------------------------------------------

def _one(conn, cypher, params=None):
    res = conn.execute(cypher, params or {})
    return res.get_next() if res.has_next() else None


def _rows(conn, cypher, params=None):
    res = conn.execute(cypher, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# ---------------------------------------------------------------------------
# Seat / title resolution helpers
# ---------------------------------------------------------------------------

def _resolve_fort_id(conn, fort_or_other):
    """Resolve a fort id, structure/room id, title id, or character id to its
    Fortification LocationNode id."""
    if not fort_or_other:
        pid = knights.player_id(conn)
        if not pid:
            return None
        tid = knights.top_title_of(conn, pid)
        return knights.seat_fort_of(conn, tid, holder_cid=pid) if tid else None

    s = str(fort_or_other)
    f = knights.fort_of_node(conn, s)
    if f:
        return f

    # Could be a TitleNode id
    trow = _one(conn, "MATCH (t:TitleNode {id: $id}) RETURN t.id ORDER BY t.id LIMIT 1", {"id": s})
    if trow:
        return knights.seat_fort_of(conn, s) or None

    # Could be a Character id
    crow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.id, c.home_id ORDER BY c.id LIMIT 1", {"id": s})
    if crow:
        tid = knights.top_title_of(conn, s)
        if tid:
            sf = knights.seat_fort_of(conn, tid, holder_cid=s)
            if sf:
                return sf
        if crow[1]:
            return knights.fort_of_node(conn, crow[1])
    return None


def _resolve_title_id(conn, title_or_other=None):
    """Resolve a title id, fort id, character id, or None to the relevant
    title id (preferring the player's top_title when it is the player's seat)."""
    if not title_or_other:
        return knights.top_title_of(conn)

    s = str(title_or_other)
    trow = _one(conn, "MATCH (t:TitleNode {id: $id}) RETURN t.id ORDER BY t.id LIMIT 1", {"id": s})
    if trow:
        if knights.is_player_title(conn, s):
            return knights.top_title_of(conn) or s
        return s

    # Character id?
    crow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.id ORDER BY c.id LIMIT 1", {"id": s})
    if crow:
        return knights.top_title_of(conn, s) or lieges.top_title(conn, s)

    # Fort / location id?
    fort_id = knights.fort_of_node(conn, s)
    if fort_id:
        if knights.is_player_fort(conn, fort_id):
            return knights.top_title_of(conn)
        row = _one(
            conn,
            "MATCH (f:LocationNode {id: $f})-[:LOCATED_IN]->(r:LocationNode)"
            "<-[:GOVERNS]-(t:TitleNode) "
            "RETURN t.id ORDER BY t.id LIMIT 1",
            {"f": fort_id},
        )
        if row:
            holder = lieges.holder_of(conn, row[0])
            return (lieges.top_title(conn, holder) if holder else None) or row[0]
    return s


def _player_seat_title_ids(conn, primary_tid=None):
    """All title ids associated with the player's seat (top title + county of
    the seat fort) so watch reads/writes stay consistent regardless of which
    title id a caller passes."""
    out = []
    if primary_tid:
        out.append(str(primary_tid))
    top_tid = knights.top_title_of(conn)
    if top_tid and top_tid not in out:
        out.append(top_tid)
    pid = knights.player_id(conn)
    if pid and top_tid:
        fort_id = knights.seat_fort_of(conn, top_tid, holder_cid=pid)
        if fort_id:
            row = _one(
                conn,
                "MATCH (f:LocationNode {id: $f})-[:LOCATED_IN]->(r:LocationNode)"
                "<-[:GOVERNS]-(t:TitleNode) "
                "RETURN t.id ORDER BY t.id LIMIT 1",
                {"f": fort_id},
            )
            if row and row[0] and row[0] not in out:
                out.append(row[0])
    return out


def _fort_tree_nodes(conn, fort_id):
    """Every LocationNode id inside `fort_id` (fort + structures + rooms)."""
    if not fort_id:
        return set()
    nodes = set(knights.seat_homes(conn, fort_id))
    nodes.add(fort_id)
    for (sid,) in _rows(
        conn,
        "MATCH (:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) RETURN s.id",
        {"f": fort_id},
    ):
        if sid:
            nodes.add(sid)
    for (rid,) in _rows(
        conn,
        "MATCH (:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) RETURN r.id",
        {"f": fort_id},
    ):
        if rid:
            nodes.add(rid)
    return nodes


def _seat_lord_of_fort(conn, fort_id):
    """The lord whose seat is `fort_id` (player first if it is the player's fort)."""
    if not fort_id:
        return None
    if knights.is_player_fort(conn, fort_id):
        pid = knights.player_id(conn)
        if pid:
            return pid
    row = _one(
        conn,
        "MATCH (f:LocationNode {id: $f})-[:LOCATED_IN]->(r:LocationNode)"
        "<-[:GOVERNS]-(t:TitleNode)<-[:HOLDS_TITLE]-(c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id ORDER BY c.id LIMIT 1",
        {"f": fort_id},
    )
    return row[0] if row else None


def _is_captive(conn, cid):
    if not cid:
        return False
    return bool(
        _one(
            conn,
            "MATCH (c:Character {id: $c})-[:PRISONER_OF]->(t:TitleNode) "
            "RETURN t.id ORDER BY t.id LIMIT 1",
            {"c": cid},
        )
    )


def _with_lord_cids(conn):
    """Souls riding in the player's own v2 party journey ONLY (never a
    knight_patrol, npc_visit, or merchant train)."""
    try:
        return set(knights._with_lord_cids(conn))
    except Exception:
        return set()


# menus-perf round 2: ONE request's reads (the dict offer_eligibility.eligible / one makes), thread-local
# and bound to one connection, held for the span of the `with` only (cleaned in finally). _seat_residents,
# captain_of and household_roles._fort_resident_ids consult it; with no scope open (every other caller)
# they read afresh exactly as before. Read-only evaluations only: nothing inside may move a soul.
_RQ = threading.local()


@contextlib.contextmanager
def request_scope(conn, ctx=None):
    """Open this module's own request memo (never the caller's `ctx` dict: offer_eligibility and
    knights_make keep their own keys there, and two layers sharing one key space collide).
    `ctx` is accepted for the callers' signature and not used."""
    prev = getattr(_RQ, "cur", None)
    own = {}
    _RQ.cur = (conn, own)
    try:
        yield own
    finally:
        _RQ.cur = prev


def invalidate_request_scope():
    """Drop what the open request scope has read. A write inside a scope that moves a captain's
    seat (council_engine.stamp_unstamped_captains stamps council_of) calls this so the next read
    is fresh."""
    cur = getattr(_RQ, "cur", None)
    if cur is not None and cur[1] is not None:
        cur[1].clear()


def rq_memo(conn, key, compute):
    """The open request scope's memo for `key` (computed once), else `compute()` afresh."""
    cur = getattr(_RQ, "cur", None)
    if cur is None or cur[0] is not conn or cur[1] is None:
        return compute()
    ctx = cur[1]
    if key not in ctx:
        ctx[key] = compute()
    return ctx[key]


def _seat_residents(conn, fort_id):
    """All living souls belonging to `fort_id` (home in the fort tree, or
    homeless and sleeping/located in the fort tree, or council_of the seat's
    lord), excluding foreign captives."""
    fort_id = _resolve_fort_id(conn, fort_id)
    if not fort_id:
        return []
    return list(rq_memo(conn, ("seatres", fort_id), lambda: _seat_residents_read(conn, fort_id)))


def _seat_residents_read(conn, fort_id):
    tree = list(_fort_tree_nodes(conn, fort_id))
    if not tree:
        return []
    tree_set = set(tree)
    lord_id = _seat_lord_of_fort(conn, fort_id) or ""

    by_cid = {}
    for cid, name, roles, dob, home_id, council_of in _rows(
        conn,
        "MATCH (c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "  AND (c.home_id IN $nodes "
        "       OR ($lord <> '' AND coalesce(c.council_of, '') = $lord)) "
        "RETURN c.id, c.name, c.roles, c.dob, coalesce(c.home_id, ''), "
        "       coalesce(c.council_of, '') "
        "ORDER BY c.id",
        {"nodes": tree, "lord": lord_id},
    ):
        by_cid[cid] = (cid, name or "", list(roles or []), dob, home_id or "", council_of or "")

    # Also include souls who sleep or stand in the fort tree
    for rel in ("SLEEPS_AT", "LOCATED_IN"):
        for cid, name, roles, dob, home_id, council_of in _rows(
            conn,
            f"MATCH (c:Character)-[:{rel}]->(n:LocationNode) "
            "WHERE coalesce(c.is_dead, false) = false "
            "  AND n.id IN $nodes "
            "RETURN c.id, c.name, c.roles, c.dob, coalesce(c.home_id, ''), "
            "       coalesce(c.council_of, '') "
            "ORDER BY c.id",
            {"nodes": tree},
        ):
            if cid not in by_cid:
                by_cid[cid] = (cid, name or "", list(roles or []), dob, home_id or "", council_of or "")

    # Exclude foreign captives whose home is not this seat
    out = []
    for rec in by_cid.values():
        cid, _name, _roles, _dob, home_id, _council_of = rec
        if home_id not in tree_set and _is_captive(conn, cid):
            continue
        out.append(rec)
    return out


def _dob_sort_key(dob, cid):
    if isinstance(dob, datetime.date):
        return (dob, str(cid))
    return (datetime.date(9999, 12, 31), str(cid))


# ---------------------------------------------------------------------------
# 1. captain_of / watch_of / set_watch / appoint / dismiss
# ---------------------------------------------------------------------------

def captain_of(conn, fort_id):
    """Return the cid of the living soul with role 'Captain of the Guard'
    whose home is `fort_id`; fall back to 'Guard Sergeant' for worlds not
    yet doctored. Returns None when the post is vacant."""
    fort_id = _resolve_fort_id(conn, fort_id)
    if not fort_id:
        return None
    return rq_memo(conn, ("capof", fort_id), lambda: _captain_of_read(conn, fort_id))


def _captain_of_read(conn, fort_id):
    residents = _seat_residents(conn, fort_id)
    captains = []
    sergeants = []
    for cid, _name, roles, dob, _home_id, _council_of in residents:
        rlow = {str(r).strip().lower() for r in (roles or []) if r}
        if "captain of the guard" in rlow:
            captains.append((_dob_sort_key(dob, cid), cid))
        elif "guard sergeant" in rlow or "guard_sergeant" in rlow:
            sergeants.append((_dob_sort_key(dob, cid), cid))
    if captains:
        captains.sort(key=lambda x: x[0])
        return captains[0][1]
    if sergeants:
        sergeants.sort(key=lambda x: x[0])
        return sergeants[0][1]

    # Fallback for undoctored worlds where guard sergeant may not be in _seat_residents
    try:
        from db import household_generator as _hg
        cands = _hg._fort_captain_candidates(conn, fort_id)
        for m in cands:
            cid = m.get("cid")
            if not cid or cid in war_engine.away_cids(conn) or _is_captive(conn, cid):
                continue
            rlow = {str(r).strip().lower() for r in (m.get("roles") or []) if r}
            dob = m.get("dob")
            if "captain of the guard" in rlow:
                captains.append((_dob_sort_key(dob, cid), cid))
            elif "guard sergeant" in rlow or "guard_sergeant" in rlow or _hg.role_key_of(m.get("roles") or []) == "guard_sergeant":
                sergeants.append((_dob_sort_key(dob, cid), cid))
        if captains:
            captains.sort(key=lambda x: x[0])
            return captains[0][1]
        if sergeants:
            sergeants.sort(key=lambda x: x[0])
            return sergeants[0][1]
    except Exception:
        pass

    return None


def watch_of(conn, title_id=None, state=None):
    """Return 'lax' | 'steady' | 'hard' for `title_id` (stored on the
    military book in finance_state under key 'watch', default 'steady')."""
    tid = _resolve_title_id(conn, title_id)
    if state is None:
        state = finance_engine._load_state(conn)
    mil = (state or {}).get("military") or {}

    # Check the requested title first, then any linked player seat titles
    check_tids = [tid] if tid else []
    if not tid or knights.is_player_title(conn, tid):
        for ptid in _player_seat_title_ids(conn, tid):
            if ptid not in check_tids:
                check_tids.append(ptid)

    for k in check_tids:
        if not k:
            continue
        rec = mil.get(k)
        if isinstance(rec, dict):
            w = str(rec.get("watch") or "").strip().lower()
            if w in WATCH_LEVELS:
                return w
    return DEFAULT_WATCH


def set_watch(conn, title_id, level):
    """Set the seat watch level ('lax' | 'steady' | 'hard') on the military
    book in finance_state and persist it."""
    lv = str(level or "").strip().lower()
    if lv not in WATCH_LEVELS:
        return {
            "ok": False,
            "error": "invalid_watch",
            "reason": "The watch must be lax, steady, or hard.",
        }
    tid = _resolve_title_id(conn, title_id)
    if not tid:
        return {
            "ok": False,
            "error": "no_title",
            "reason": "No seat title was found for the watch.",
        }

    trow = _one(conn, "MATCH (t:TitleNode {id: $id}) RETURN t.tier ORDER BY t.id LIMIT 1", {"id": tid})
    tier = (trow[0] if trow and trow[0] else None) or "Count"

    state = finance_engine._load_state(conn)
    m = finance_military.military_of(state, tid, tier)
    m["watch"] = lv

    # Mirror onto all player seat title keys so reading by county or top title agrees
    if knights.is_player_title(conn, tid):
        for ptid in _player_seat_title_ids(conn, tid):
            if ptid and ptid != tid:
                ptrow = _one(
                    conn,
                    "MATCH (t:TitleNode {id: $id}) RETURN t.tier ORDER BY t.id LIMIT 1",
                    {"id": ptid},
                )
                ptier = (ptrow[0] if ptrow and ptrow[0] else None) or tier
                pm = finance_military.military_of(state, ptid, ptier)
                pm["watch"] = lv

    finance_engine._save_state(conn, state)
    _PATROL_CACHE_GEN[0] += 1
    return {"ok": True, "watch": lv, "title_id": tid}


def _is_eligible_captain_candidate(roles):
    rlow = {str(r).strip().lower() for r in (roles or []) if r}
    if "player" in rlow:
        return False
    return bool(
        rlow
        & {
            "guard",
            "gate guard",
            "guard sergeant",
            "captain of the guard",
            "household knight",
        }
    )


def _candidate_role_label(roles):
    rlow = {str(r).strip().lower() for r in (roles or []) if r}
    if "captain of the guard" in rlow:
        return "Captain of the Guard"
    if "household knight" in rlow:
        return "Household Knight"
    if "guard sergeant" in rlow:
        return "Guard Sergeant"
    return "Guard"


def _demote_to_guard_roles(roles):
    """Strip Captain of the Guard / Guard Sergeant from `roles` and ensure
    'Guard' is present (preserving 'Household Knight' if he is a knight)."""
    cleaned = []
    seen_low = set()
    for r in roles or []:
        rs = str(r).strip()
        rl = rs.lower()
        if not rs or rl in ("captain of the guard", "guard sergeant", "watch sergeant"):
            continue
        if rl not in seen_low:
            cleaned.append(rs)
            seen_low.add(rl)
    if "guard" not in seen_low and "gate guard" not in seen_low and "household knight" not in seen_low:
        cleaned.append("Guard")
        seen_low.add("guard")
    if "resident" not in seen_low:
        cleaned.insert(0, "Resident")
        seen_low.add("resident")
    if "household" not in seen_low:
        idx = 1 if cleaned and cleaned[0].lower() == "resident" else 0
        cleaned.insert(idx, "Household")
    return cleaned


def _promote_to_captain_roles(roles):
    """Replace guard / sergeant roles with 'Captain of the Guard' while
    preserving 'Household Knight' (placed after 'Captain of the Guard' so
    role_key_of resolves his post while _is_knight still sees his spurs)."""
    cleaned = []
    seen_low = set()
    has_knight = False
    for r in roles or []:
        rs = str(r).strip()
        rl = rs.lower()
        if not rs:
            continue
        if rl in ("guard", "gate guard", "guard sergeant", "watch sergeant", "captain of the guard"):
            continue
        if rl == "household knight":
            has_knight = True
            continue
        if rl not in seen_low:
            cleaned.append(rs)
            seen_low.add(rl)
    if "resident" not in seen_low:
        cleaned.insert(0, "Resident")
        seen_low.add("resident")
    if "household" not in seen_low:
        idx = 1 if cleaned and cleaned[0].lower() == "resident" else 0
        cleaned.insert(idx, "Household")
        seen_low.add("household")
    cleaned.append("Captain of the Guard")
    if has_knight:
        cleaned.append("Household Knight")
    return cleaned


def _holds_other_council_office(roles):
    rlow = {str(r).strip().lower() for r in (roles or []) if r}
    return bool(rlow & _COUNCIL_ROLES)


def appoint(conn, lord_id, cid):
    """Appoint `cid` (a guard or a household knight at `lord_id`'s seat) as
    Captain of the Guard. Any previous captain / guard sergeant at that seat
    becomes a guard."""
    lord_id = str(lord_id or "").strip() or (knights.player_id(conn) or "")
    cid = str(cid or "").strip()
    if not lord_id or not cid:
        return {
            "ok": False,
            "error": "missing_ids",
            "reason": "Name who is to be Captain of the Guard.",
        }

    top_tid = knights.top_title_of(conn, lord_id)
    fort_id = knights.seat_fort_of(conn, top_tid, holder_cid=lord_id) if top_tid else _resolve_fort_id(conn, lord_id)
    if not fort_id:
        return {
            "ok": False,
            "error": "no_seat",
            "reason": "You have no castle seat.",
        }

    crow = _one(
        conn,
        "MATCH (c:Character {id: $c}) "
        "RETURN c.name, c.roles, coalesce(c.is_dead, false), "
        "       coalesce(c.home_id, ''), coalesce(c.council_of, '')",
        {"c": cid},
    )
    if not crow:
        return {"ok": False, "error": "not_found", "reason": "No such soul stands in your household."}
    cname, croles, is_dead, _chome, _ccouncil = crow
    croles = list(croles or [])
    if is_dead:
        return {"ok": False, "error": "dead", "reason": f"{cname} is no longer among the living."}
    if _is_captive(conn, cid):
        return {"ok": False, "error": "captive", "reason": f"{cname} lies in bonds."}
    if cid in war_engine.away_cids(conn):
        return {"ok": False, "error": "in_field", "reason": f"{cname} rides with the host in the field."}
    if cid in knights.patrol_out_map(conn):
        return {"ok": False, "error": "on_patrol", "reason": f"{cname} is out riding patrol in the county."}
    if cid in knights._with_lord_cids(conn):
        return {"ok": False, "error": "with_lord", "reason": f"{cname} rides on the road with you."}

    residents = _seat_residents(conn, fort_id)
    res_by_cid = {r[0]: r for r in residents}
    if cid not in res_by_cid:
        return {
            "ok": False,
            "error": "not_at_seat",
            "reason": f"{cname} does not belong to your seat.",
        }
    if not _is_eligible_captain_candidate(croles):
        return {
            "ok": False,
            "error": "ineligible_role",
            "reason": "Only a guard or a household knight may be made Captain of the Guard.",
        }

    old_cap = captain_of(conn, fort_id)
    keep_id = knights.keep_of_fort(conn, fort_id) or fort_id

    # Demote every existing Captain of the Guard / Guard Sergeant at this seat (except cid)
    for r_cid, _r_name, r_roles, _r_dob, _r_home, r_council in residents:
        if r_cid == cid:
            continue
        rlow = {str(x).strip().lower() for x in (r_roles or []) if x}
        if "captain of the guard" in rlow or "guard sergeant" in rlow:
            new_r = _demote_to_guard_roles(r_roles)
            new_council = r_council
            if r_council == lord_id and not _holds_other_council_office(new_r):
                new_council = ""
            conn.execute(
                "MATCH (c:Character {id: $c}) "
                "SET c.roles = $roles, c.council_of = $co",
                {"c": r_cid, "roles": new_r, "co": new_council or ""},
            )

    # Strip any other council seat held by cid so one soul never holds two seats (K5c)
    stripped_seats = []
    try:
        from db import council_engine as _ce
        from db import officer_missions as _om
        for s in _ce.SEATS:
            if s == "captain":
                continue
            s_toks = _om._seat_tokens(conn, lord_id, s)
            if _om.seat_holder(conn, lord_id, s) == cid or any(
                str(r).strip().lower() in s_toks for r in croles
            ):
                _ce._strip_seat(conn, lord_id, s, cid)
                stripped_seats.append(s)
        if stripped_seats:
            crow_after = _one(
                conn,
                "MATCH (c:Character {id: $c}) RETURN c.roles",
                {"c": cid},
            )
            if crow_after:
                croles = list(crow_after[0] or [])
    except Exception:
        pass

    # Promote cid to Captain of the Guard
    promoted_roles = _promote_to_captain_roles(croles)
    conn.execute(
        "MATCH (c:Character {id: $c}) "
        "SET c.roles = $roles, c.home_id = $home, c.council_of = $lord",
        {"c": cid, "roles": promoted_roles, "home": keep_id, "lord": lord_id},
    )

    if any(s in ("steward", "marshal") for s in stripped_seats):
        try:
            from db import council_engine as _ce
            st_cap = finance_engine._load_state(conn)
            for s in stripped_seats:
                _ce._drop_finance_snaps(st_cap, s, {cid})
                _ce._set_grace(st_cap, lord_id, s, 0)
            finance_engine._save_state(conn, st_cap)
        except Exception:
            pass

    if top_tid and knights.is_player_title(conn, top_tid):
        try:
            knights.sync(conn, title_id=top_tid)
        except Exception:
            pass

    _PATROL_CACHE_GEN[0] += 1
    return {
        "ok": True,
        "cid": cid,
        "name": cname or "",
        "captain_cid": cid,
        "previous_cid": old_cap if old_cap != cid else None,
    }


def dismiss(conn, lord_id):
    """Dismiss the seat's Captain of the Guard; he becomes an ordinary guard."""
    lord_id = str(lord_id or "").strip() or (knights.player_id(conn) or "")
    if not lord_id:
        return {"ok": False, "error": "missing_lord", "reason": "No lord holds the seat."}

    top_tid = knights.top_title_of(conn, lord_id)
    fort_id = knights.seat_fort_of(conn, top_tid, holder_cid=lord_id) if top_tid else _resolve_fort_id(conn, lord_id)
    if not fort_id:
        return {"ok": False, "error": "no_seat", "reason": "You have no castle seat."}

    cur = captain_of(conn, fort_id)
    if not cur:
        return {
            "ok": False,
            "error": "no_captain",
            "reason": "No Captain of the Guard holds the post.",
        }

    residents = _seat_residents(conn, fort_id)
    for r_cid, _r_name, r_roles, _r_dob, _r_home, r_council in residents:
        rlow = {str(x).strip().lower() for x in (r_roles or []) if x}
        if "captain of the guard" in rlow or "guard sergeant" in rlow:
            new_r = _demote_to_guard_roles(r_roles)
            new_council = r_council
            if r_council == lord_id and not _holds_other_council_office(new_r):
                new_council = ""
            conn.execute(
                "MATCH (c:Character {id: $c}) "
                "SET c.roles = $roles, c.council_of = $co",
                {"c": r_cid, "roles": new_r, "co": new_council or ""},
            )

    if top_tid and knights.is_player_title(conn, top_tid):
        try:
            knights.sync(conn, title_id=top_tid)
        except Exception:
            pass

    _PATROL_CACHE_GEN[0] += 1
    return {"ok": True, "cid": cur, "dismissed_cid": cur}


def candidates_for(conn, lord_id=None, fort_id=None):
    """Living guards and household knights at the seat who can be appointed
    Captain of the Guard (excluding the current captain, captives, and men
    away in the field, on patrol, or riding with the lord). Skills are returned
    only through skills.marshal_judgement (K8)."""
    lord_id = str(lord_id or "").strip() or (knights.player_id(conn) or "")
    if not fort_id:
        top_tid = knights.top_title_of(conn, lord_id) if lord_id else knights.top_title_of(conn)
        fort_id = knights.seat_fort_of(conn, top_tid, holder_cid=lord_id) if top_tid else None
    else:
        fort_id = _resolve_fort_id(conn, fort_id)
    if not fort_id:
        return []
    if not lord_id:
        lord_id = _seat_lord_of_fort(conn, fort_id) or ""

    from db import officer_missions as _om
    marshal_cid = _om.seat_holder(conn, lord_id, "marshal") or "" if lord_id else ""
    band_rank = {slug: i for i, slug in enumerate(skills.BAND_SLUGS)}

    cur_cap = captain_of(conn, fort_id)
    away = war_engine.away_cids(conn)
    patrol_out = knights.patrol_out_map(conn)
    with_lord = knights._with_lord_cids(conn)
    residents = _seat_residents(conn, fort_id)

    scored = []
    for cid, name, roles, _dob, _home, _council in residents:
        if cid == cur_cap or cid == lord_id:
            continue
        if not _is_eligible_captain_candidate(roles):
            continue
        if (cid in away or cid in patrol_out or cid in with_lord
                or _is_captive(conn, cid)):
            continue
        band_label, band = skills.marshal_judgement(
            conn, marshal_cid, cid, lord_cid=lord_id
        )
        known = bool(band and band_label and band_label != "untried")
        if lord_id and skills.knows_skill(conn, lord_id, cid, "martial"):
            judged_by = "self"
        elif marshal_cid and known:
            judged_by = "marshal"
        else:
            judged_by = "none"
        role_label = _candidate_role_label(roles)
        cname = name or cid
        b_idx = band_rank.get(band, -1) if known else -1
        scored.append((
            0 if known else 1,
            -b_idx if known else 0,
            str(cname),
            str(cid),
            {
                "cid": cid,
                "name": cname,
                "role": role_label,
                "band": band if known else "",
                "band_label": band_label if known else "untried",
                "band_slug": band if known else "",
                "band_word": band_label if known else "untried",
                "judged_by": judged_by,
                "known": known,
                "word": band_label if known else "untried",
            },
        ))
    scored.sort(key=lambda t: (t[0], t[1], t[2], t[3]))
    return [t[4] for t in scored]


candidates = candidates_for


def candidate_ok(conn, lord_id, cid, fort_id=None):
    """Would candidates_for(conn, lord_id, fort_id) list `cid`? The same rules, asked of ONE soul
    (the actions menu's 'Offer a post' asks it instead of scoring the whole garrison): a living
    resident of the seat, not the sitting captain nor the lord, a guard or household knight, not
    away in the field, on patrol, riding with the lord, nor a captive."""
    lord_id = str(lord_id or "").strip() or (knights.player_id(conn) or "")
    cid = str(cid or "")
    if not cid:
        return False
    if not fort_id:
        top_tid = knights.top_title_of(conn, lord_id) if lord_id else knights.top_title_of(conn)
        fort_id = knights.seat_fort_of(conn, top_tid, holder_cid=lord_id) if top_tid else None
    else:
        fort_id = _resolve_fort_id(conn, fort_id)
    if not fort_id:
        return False
    if not lord_id:
        lord_id = _seat_lord_of_fort(conn, fort_id) or ""
    if cid == lord_id:
        return False
    row = _one(conn, "MATCH (c:Character {id: $id}) WHERE coalesce(c.is_dead, false) = false "
                     "RETURN c.roles", {"id": cid})
    if not row or not _is_eligible_captain_candidate(row[0]):
        return False                    # the cheap refusal first: most souls are no guard
    rec = next((r for r in _seat_residents(conn, fort_id) if r[0] == cid), None)
    if rec is None or not _is_eligible_captain_candidate(rec[2]):
        return False
    if cid == captain_of(conn, fort_id):
        return False
    if (cid in war_engine.away_cids(conn) or cid in knights.patrol_out_map(conn)
            or cid in knights._with_lord_cids(conn) or _is_captive(conn, cid)):
        return False
    return True


def captain_summary(conn, title_id=None, fort_id=None, state=None):
    """Build the captain payload dict `{cid, name, band, band_label, watch,
    candidates}` for GET /api/knights."""
    pid = knights.player_id(conn)
    tid = _resolve_title_id(conn, title_id) or knights.top_title_of(conn, pid)
    if not fort_id:
        fort_id = knights.seat_fort_of(conn, tid, holder_cid=pid) if tid else None
    else:
        fort_id = _resolve_fort_id(conn, fort_id)

    watch = watch_of(conn, tid, state=state)
    cap_cid = captain_of(conn, fort_id) if fort_id else None
    cands = candidates_for(conn, lord_id=pid, fort_id=fort_id) if fort_id else []

    if not cap_cid:
        return {
            "cid": None,
            "name": "",
            "gender": "",
            "band": "",
            "band_label": "",
            "watch": watch,
            "candidates": cands,
        }

    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.name, coalesce(c.gender, '') ORDER BY c.id LIMIT 1",
        {"c": cap_cid},
    )
    cap_name = (row[0] if row and row[0] else "") or cap_cid
    cap_gender = (row[1] if row and len(row) > 1 and row[1] else "")
    # The captain's word is as the lord knows it (K8): the Marshal's judgement,
    # or the lord's own eye - never the true value read off for free.
    from db import officer_missions as _om
    marshal_cid = _om.seat_holder(conn, pid, "marshal") or "" if pid else ""
    band_label, band = skills.marshal_judgement(conn, marshal_cid, cap_cid,
                                                lord_cid=pid)
    if pid and skills.knows_skill(conn, pid, cap_cid, "martial"):
        judged_by = "self"
    elif marshal_cid and band:
        judged_by = "marshal"
    else:
        judged_by = "none"
    return {
        "cid": cap_cid,
        "name": cap_name,
        "gender": cap_gender,
        "band": band,
        "band_label": band_label,
        "band_slug": band,
        "band_word": band_label,
        "judged_by": judged_by,
        "watch": watch,
        "candidates": cands,
    }


# ---------------------------------------------------------------------------
# 2. He keeps the watch: watch_factor & guard wage delta
# ---------------------------------------------------------------------------

def _captain_home_and_fit(conn, cap_cid):
    """True when `cap_cid` is alive, not captive, not in the war field, not
    out on a knight_patrol circuit, and not away on the road with the lord."""
    if not cap_cid:
        return False
    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)",
        {"c": cap_cid},
    )
    if not row or bool(row[0]):
        return False
    if _is_captive(conn, cap_cid):
        return False
    if cap_cid in war_engine.away_cids(conn):
        return False
    if cap_cid in _with_lord_cids(conn):
        return False
    if cap_cid in knights.patrol_out_map(conn):
        return False
    return True


def _has_drowsy(conn, cid):
    """True when `cid` currently carries an active 'Drowsy' temp trait (witch_craft sleep_draught)."""
    if not cid or conn is None:
        return False
    try:
        from db import drama_engine as _de
        now_min = int(_de.now_abs(conn) or 0)
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.temp_traits", {"c": cid})
        raw = row[0] if row else ""
        if not raw or "Drowsy" not in raw:
            return False
        return any(
            isinstance(t, dict) and t.get("trait") == "Drowsy" and int(t.get("until_min") or 0) > now_min
            for t in (json.loads(raw) or ())
        )
    except Exception:
        return False


def _npc_materialized_captain(conn, fort_id):
    """Read-only check for already-materialized guards/captain at an NPC fort (zero minting).
    Returns `(living_free_captain_cid | None, has_materialized_garrison: bool)`."""
    if not fort_id or conn is None:
        return None, False
    homes = list(knights.seat_homes(conn, fort_id))
    if not homes:
        return None, False
    by_cid = {}
    for q in (
        "MATCH (c:Character) WHERE c.home_id IN $h RETURN c.id, c.roles, coalesce(c.is_dead, false), c.dob ORDER BY c.id",
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE l.id IN $h AND coalesce(c.home_id, '') = '' "
        "RETURN c.id, c.roles, coalesce(c.is_dead, false), c.dob ORDER BY c.id",
    ):
        for cid, roles, dead, dob in _rows(conn, q, {"h": homes}):
            if cid and cid not in by_cid:
                by_cid[cid] = (roles, bool(dead), dob)
    has_garrison, captains, sergeants = False, [], []
    for cid, (roles, dead, dob) in by_cid.items():
        rlow = {str(r).strip().lower() for r in (roles or ()) if r}
        if "player" in rlow:
            continue
        is_cap = "captain of the guard" in rlow
        is_sgt = ("guard sergeant" in rlow) or ("guard_sergeant" in rlow)
        if not (is_cap or is_sgt or (rlow & _GUARD_ROLES)):
            continue
        has_garrison = True
        if not dead:
            if is_cap:
                captains.append((_dob_sort_key(dob, cid), cid))
            elif is_sgt:
                sergeants.append((_dob_sort_key(dob, cid), cid))
    for _k, cid in sorted(captains, key=lambda x: x[0]) + sorted(sergeants, key=lambda x: x[0]):
        if not _is_captive(conn, cid):
            return cid, True
    return None, has_garrison


def watch_factor(conn, fort_id):
    """Multiplier for sneak / trespass / hue-and-cry at `fort_id`.

    Ordering for the sneak: lax > steady > hard (`_WATCH_SNEAK_BASE`), bent by
    the captain's martial band (`_BAND_SNEAK_MULT`: veteran < seasoned < green
    < no captain).
      - A higher factor (> 1.0) means a looser watch (easier for the sneak,
        shorter hue-and-cry reach).
      - A lower factor (< 1.0) means a tighter watch ('hard' watch and/or a
        seasoned/veteran captain: harder for the sneak, wider hue-and-cry).
    For materialized NPC forts, reflects the real captain's martial band (or
    degraded 1.10 when guards exist without a living free captain); unvisited
    NPC forts stay neutral at 1.0. A `Drowsy` active captain weakens watch by
    1.5x (clamped <= 1.65) for both player and NPC forts.
    """
    resolved_fort = _resolve_fort_id(conn, fort_id)
    if not resolved_fort:
        return 1.0

    tid = _resolve_title_id(conn, resolved_fort)
    state = finance_engine._load_state(conn)
    mil = (state or {}).get("military") or {}
    is_player = knights.is_player_fort(conn, resolved_fort) or (
        bool(tid) and knights.is_player_title(conn, tid)
    )
    has_explicit_watch = bool(tid and isinstance(mil.get(tid), dict) and mil[tid].get("watch"))
    base = _WATCH_SNEAK_BASE.get(watch_of(conn, tid, state=state), 1.0) if (is_player or has_explicit_watch) else 1.0

    if is_player:
        cap_cid = captain_of(conn, resolved_fort)
        active_cap = cap_cid if (cap_cid and _captain_home_and_fit(conn, cap_cid)) else None
        if active_cap:
            band = war_engine.knight_martial_band(war_engine.martial_of(conn, active_cap))
        else:
            band = "none"
        mult = _BAND_SNEAK_MULT.get(band, 1.0)
    else:
        active_cap, has_garrison = _npc_materialized_captain(conn, resolved_fort)
        if active_cap:
            band = war_engine.knight_martial_band(war_engine.martial_of(conn, active_cap))
            mult = _BAND_SNEAK_MULT.get(band, 1.0)
        elif has_garrison:
            mult = _NPC_DEGRADED_WATCH_MULT
        else:
            mult = 1.0

    wf = float(base) * float(mult)
    if active_cap and _has_drowsy(conn, active_cap):
        wf = min(_DROWSY_WATCH_CAP, wf * _DROWSY_WATCH_MULT)
    return round(wf, 4)


def watch_wage_split(conn, title_id=None, tier="Count", state=None):
    """(pence per guard, guards on the quota) for the watch level on `title_id`. The quota is the
    household's own guard count for the tier (ROLE_CATALOG['guard']['counts'] - 4, 8, 13, 20, 27):
    the old `4 * scale` (8, 12, 16, 20) disagreed with the guards the household is billed for."""
    tid = _resolve_title_id(conn, title_id)
    if not tid:
        return 0, 0
    level = watch_of(conn, tid, state=state)
    per_guard = int(WATCH_WAGE_DELTA_PER_GUARD.get(level, 0))
    if per_guard == 0:
        return 0, 0
    from db.household_generator import ROLE_CATALOG
    tier_n = max(1, min(5, int(finance_model.HOUSEHOLD_TIER.get(tier or "Count", 2))))
    return per_guard, int(ROLE_CATALOG["guard"]["counts"][tier_n - 1])


def watch_wage_delta(conn, title_id=None, tier="Count", state=None):
    """Extra monthly guard wages (in pence) from the watch level on `title_id`.
    'hard' adds +5d per guard on the seat's guard quota; 'lax' saves 5d per
    guard; 'steady' is +0d."""
    per_guard, guard_quota = watch_wage_split(conn, title_id, tier, state=state)
    return guard_quota * per_guard


# ---------------------------------------------------------------------------
# 3. He holds the walls: siege garrison banners + sortie eligibility
# ---------------------------------------------------------------------------

def wall_holder(conn, fort_id=None, title_id=None, state=None):
    """Determine who holds the walls of the player's seat during a siege.

    - If the seat's Captain of the Guard is alive, free, and at home, he holds
      the walls.
    - If the captain is captured, dead, away, or the post is vacant, the best
      household knight at home (`knights.roster`, `duty == 'hall'`, highest
      martial) holds them.
    - Returns `{holder_cid, holder_role, band, banners, can_sortie}`.
    """
    tid = _resolve_title_id(conn, title_id or fort_id)
    resolved_fort = _resolve_fort_id(conn, fort_id or tid)
    if not resolved_fort and tid:
        resolved_fort = knights.seat_fort_of(conn, tid)

    cap_cid = captain_of(conn, resolved_fort) if resolved_fort else None
    if cap_cid and _captain_home_and_fit(conn, cap_cid):
        m_val = war_engine.martial_of(conn, cap_cid)
        band = war_engine.knight_martial_band(m_val)
        banners = int(CAPTAIN_SIEGE_BANNERS.get(band, 0))
        return {
            "holder_cid": cap_cid,
            "holder_role": "captain",
            "martial": m_val,
            "band": band,
            "banners": banners,
            "can_sortie": True,
        }

    # Fallback: best knight at home (knights.roster, duty == 'hall', never out)
    if tid:
        patrol_out = set(knights.patrol_out_map(conn).keys())
        r_list = knights.roster(conn, tid, state=state)
        hall_knights = [
            k for k in r_list
            if k.get("duty") == "hall"
            and not k.get("out")
            and not k.get("recalled")
            and k.get("cid")
            and k.get("cid") not in patrol_out
        ]
        if hall_knights:
            hall_knights.sort(
                key=lambda k: (-int(k.get("martial") or 0), str(k.get("cid") or ""))
            )
            best = hall_knights[0]
            m_val = int(best.get("martial") or war_engine.martial_of(conn, best["cid"]))
            band = war_engine.knight_martial_band(m_val)
            banners = int(CAPTAIN_SIEGE_BANNERS.get(band, 0))
            return {
                "holder_cid": best["cid"],
                "holder_role": "knight",
                "martial": m_val,
                "band": band,
                "banners": banners,
                "can_sortie": True,
            }

    return {
        "holder_cid": None,
        "holder_role": "none",
        "martial": 0,
        "band": "",
        "banners": 0,
        "can_sortie": False,
    }


def siege_wall_defense(conn, title_id, fort_id=None, state=None):
    """Siege wall defence hook for `war_engine`: for the player's seat, returns
    `wall_holder` info (`banners`, `can_sortie`, `holder_cid`, `holder_role`,
    `band`). For NPC seats, inspects already-materialized living free captains
    (never minting): returns their real martial band banners, 0 when the fort
    is materialized without a living free captain, or neutral green (0) when
    unvisited."""
    tid = _resolve_title_id(conn, title_id or fort_id)
    resolved_fort = _resolve_fort_id(conn, fort_id or tid)
    is_player = (bool(tid) and knights.is_player_title(conn, tid)) or (
        bool(resolved_fort) and knights.is_player_fort(conn, resolved_fort)
    )
    if not is_player:
        cap_cid, has_garrison = _npc_materialized_captain(conn, resolved_fort)
        if cap_cid:
            m_val = war_engine.martial_of(conn, cap_cid)
            band = war_engine.knight_martial_band(m_val)
            return {
                "holder_cid": cap_cid,
                "holder_role": "npc",
                "martial": m_val,
                "band": band,
                "banners": int(CAPTAIN_SIEGE_BANNERS.get(band, 0)),
                "can_sortie": True,
            }
        return {
            "holder_cid": None,
            "holder_role": "npc",
            "martial": 0,
            "band": "none" if has_garrison else "green",
            "banners": 0,
            "can_sortie": True,
        }
    return wall_holder(conn, fort_id=resolved_fort, title_id=tid, state=state)


def can_sortie(conn, title_id=None, fort_id=None, state=None):
    """True if the garrison at `title_id` / `fort_id` has a captain or hall
    knight on the walls to lead a sortie."""
    return bool(
        siege_wall_defense(conn, title_id=title_id, fort_id=fort_id, state=state).get(
            "can_sortie", False
        )
    )


# ---------------------------------------------------------------------------
# 4. He picks your road guard (travel_api.py)
# ---------------------------------------------------------------------------

def road_guard_cap(conn, fort_id, guards_present, title_cap=None):
    """Maximum road guards the player may take from `fort_id`:
    - Always leaves at least `MIN_HOME_WATCH` guards at home on the walls
      (and respects the existing `len(guards_present) // 2` half-garrison rule).
    - Respects `title_cap` (`caps['guards']`) when provided.
    """
    n_present = len(guards_present) if isinstance(guards_present, (list, tuple, set)) else int(guards_present or 0)
    if n_present <= 0:
        return 0
    if fort_id:
        by_watch = max(0, n_present - MIN_HOME_WATCH)
        by_half = n_present // 2
        avail = min(by_watch, by_half)
    else:
        avail = n_present
    if title_cap is not None:
        avail = min(int(title_cap), avail)
    return max(0, avail)


def pick_road_guard(conn, fort_id, count, guards_present=None):
    """Pick `count` road guards at `fort_id`:
    - The seat always keeps at least `MIN_HOME_WATCH` guards at home.
    - Guards are chosen best men first (by martial descending, then cid).
    - When `CAPTAIN_LEAD_MIN_GUARDS` (4) or more ride out, the Captain of the
      Guard leads them (first in the returned list); when fewer than 4 ride,
      the captain stays on the walls unless no other guards can fill the count.
    """
    req = int(count or 0)
    if req <= 0:
        return []

    resolved_fort = _resolve_fort_id(conn, fort_id) if fort_id else None
    if guards_present is None:
        if not resolved_fort:
            return []
        away = war_engine.away_cids(conn)
        with_lord = _with_lord_cids(conn)
        pool = []
        for cid, _name, roles, _dob, _home, _council in _seat_residents(conn, resolved_fort):
            rlow = {str(r).strip().lower() for r in (roles or []) if r}
            if rlow & {"guard", "gate guard", "guard sergeant", "captain of the guard"}:
                if cid not in rank_excluded(away, with_lord) and not _is_captive(conn, cid):
                    pool.append(cid)
    else:
        pool = [
            (g["cid"] if isinstance(g, dict) else str(g))
            for g in guards_present
            if g
        ]

    # Deduplicate while preserving deterministic order
    seen = set()
    uniq_pool = []
    for cid in pool:
        if cid and cid not in seen:
            seen.add(cid)
            uniq_pool.append(cid)

    if not uniq_pool:
        return []

    if resolved_fort:
        max_take = max(0, len(uniq_pool) - MIN_HOME_WATCH)
        take = min(req, max_take)
    else:
        take = min(req, len(uniq_pool))
    if take <= 0:
        return []

    cap_cid = captain_of(conn, resolved_fort) if resolved_fort else None

    scored = []
    for cid in uniq_pool:
        m_val = war_engine.martial_of(conn, cid)
        scored.append((-m_val, str(cid), cid))
    scored.sort(key=lambda t: (t[0], t[1]))
    ordered = [t[2] for t in scored]

    if cap_cid and cap_cid in seen:
        others = [c for c in ordered if c != cap_cid]
        if take >= CAPTAIN_LEAD_MIN_GUARDS:
            return [cap_cid] + others[: take - 1]
        if len(others) >= take:
            return others[:take]
        return (others + [cap_cid])[:take]

    return ordered[:take]


def rank_excluded(away, with_lord):
    return set(away or ()) | set(with_lord or ())


def _all_captives(conn):
    try: return {r[0] for r in _rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) RETURN DISTINCT c.id")}
    except Exception: return set()

def drill_eligible_guards(conn, fort_id):
    resolved = _resolve_fort_id(conn, fort_id)
    if not resolved: return []
    homes = list(knights.seat_homes(conn, resolved))
    excl = rank_excluded(war_engine.away_cids(conn), _with_lord_cids(conn)) | set(knights.patrol_out_map(conn)) | _all_captives(conn)
    found = {}
    queries = (
        ("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND c.home_id IN $n RETURN c.id, c.name, c.roles", {"n": homes}),
        ("MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $f}) WHERE coalesce(c.is_dead, false) = false RETURN c.id, c.name, c.roles", {"f": resolved}),
        ("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) WHERE b.type IN ['Structure', 'Room'] AND coalesce(c.is_dead, false) = false RETURN c.id, c.name, c.roles", {"f": resolved}),
        ("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) WHERE b.type = 'Structure' AND r.type = 'Room' AND coalesce(c.is_dead, false) = false RETURN c.id, c.name, c.roles", {"f": resolved}),
    )
    for q, p in queries:
        for cid, name, roles in _rows(conn, q, p):
            if cid in found or cid in excl: continue
            rl = {str(r).strip().lower() for r in (roles or ()) if r}
            if "player" not in rl and (rl & _GUARD_ROLES): found[cid] = (cid, name or "", list(roles or ()))
    return [found[k] for k in sorted(found)]

def treasury_watch_post(conn, fort_id):
    """Return 'treasury' when `fort_id` has a treasury room, else 'counting' fallback."""
    resolved = _resolve_fort_id(conn, fort_id)
    if not resolved: return "treasury"
    import json as _json
    has_counting = False
    for (raw, nm) in _rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.blob, r.name ORDER BY r.id", {"f": resolved}):
        try: b = _json.loads(raw) if raw else {}
        except Exception: b = {}
        tags = {str(b.get("room_role") or ""), str(b.get("plan_key") or ""), str(b.get("kind") or "")}
        if "treasury" in tags or "treasury" in str(nm or "").lower(): return "treasury"
        if "counting" in tags or "counting" in str(nm or "").lower(): has_counting = True
    return "counting" if has_counting else "treasury"

def castle_patrol_posts(conn, fort_id, now_min=None, *, state=None):
    resolved = _resolve_fort_id(conn, fort_id)
    guards = drill_eligible_guards(conn, resolved) if resolved else []
    if not guards: return []
    watch = watch_of(conn, _resolve_title_id(conn, resolved), state=state)
    try:
        from db import war_leaguer as _wl
        besieged = _wl.besieged_at(conn, resolved) is not None
    except Exception: besieged = False
    g_date, mod = (datetime.date.fromordinal(int(now_min) // 1440), int(now_min) % 1440) if (now_min is not None and int(now_min) >= 1440) else (None, int(now_min) % 1440 if now_min is not None else 480)
    if g_date is None and (grow := _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")):
        gd = grow[0].date() if hasattr(grow[0], "date") else grow[0]
        g_date = gd if isinstance(gd, datetime.date) else None
        if now_min is None and grow[1] is not None: mod = int(grow[1]) % 1440
    import world_clock
    dark = bool(world_clock.is_dark(g_date, mod)) if g_date else (mod >= 1080 or mod < 360)
    shift = (g_date.toordinal() if isinstance(g_date, datetime.date) else 0) * 3 + ((mod // 60 + 2) // 8)
    share = max(0.85, CASTLE_WATCH_SHARE.get(watch, 0.55)) if besieged else CASTLE_WATCH_SHARE.get(watch, 0.55)
    n_out = max(1, min(len(guards), int(len(guards) * share + 0.5)))
    ordered = sorted(guards, key=lambda g: (zlib.crc32(f"{g[0]}|cwatch".encode()), g[0]))
    active_posts = SIEGE_PATROL_POSTS if besieged else ("gatehouse", "wall_walk", "bailey", treasury_watch_post(conn, resolved))
    posts, lantern = active_posts, bool(dark and (watch == "hard" or besieged))
    act, start = ("Walking the watch" if dark else "On patrol"), shift % len(ordered)
    return [{"cid": cid, "name": name or cid, "role": _candidate_role_label(roles), "fort_id": resolved,
             "post": posts[i % len(posts)], "watch": watch, "besieged": besieged, "dark": dark,
             "lantern": lantern, "activity": act, "patrol": True}
            for i, (cid, name, roles) in enumerate(ordered[(start + j) % len(ordered)] for j in range(n_out))]
