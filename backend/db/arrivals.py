"""
backend/db/arrivals.py — Arrivals Epic (Part V): Arrival Logic, Receptions & Court State.

Two mirrored lanes share durable state under GameState.guests_state:
  * A1 (player_visit): the player lord rides into an NPC castle, receives a
    guest chamber in the keep without moving his home SLEEPS_AT bed, is cried
    aloud by the host's herald (or stand-in) on entering the Great Hall during
    waking hours, and awaits the host's own character-driven decision via
    reaction_lane ('host_arrival': greet / keep_waiting / snub).
  * A2 (court_arrivals): nobles, envoys, invited ceremony guests, and service
    seekers arriving at a castle are placed into the Great Hall (or guest bed
    at night), cried in the Great Hall if the lord is standing there awake (or
    reported by the steward via word.send_word), and resolved at the player's
    court by 'Receive them' or 'Leave to the steward' (or a -5 opinion slight
    when left unaddressed for 3 days / until departure while the lord is home).
"""

import json


# ---------------------------------------------------------------------------
# 2.1 Numeric Constants & Opinion Deltas (design.md:32-39)
# ---------------------------------------------------------------------------

PROMPT_RECEPTION_WINDOW_MIN = 1440    # 24h from max(arrived_min, lord_at_seat_since_min)
SNUB_WAIT_MIN = 4320                  # 3 days ignored while lord is present at seat
LORD_PRESENT_MIN_FOR_SNUB = 1440      # min accumulated waking presence before -5 ignore fires
WAKING_DAY_MIN = 900                  # 15 waking hours credited per day lord is at seat
HOST_WAIT_RETRY_MIN = 60              # re-evaluate interval after host picks keep_waiting
MAX_HOST_WAITS = 3                    # cap on consecutive keep_waiting deferrals
DEPARTED_RETENTION_DAYS = 14          # prune terminal 'departed' records older than 14 days

PROMPT_RECEPTION_OPINION = 4
LATE_RECEPTION_OPINION = 1
DELEGATED_OPINION_TITLED = -2
DELEGATED_OPINION_COMMON = 0
IGNORED_OPINION = -5

_TIER_RANK = {
    "Emperor": 5,
    "King": 4,
    "Duke": 3,
    "Count": 2,
    "Baron": 1,
}

_FALLBACK_LOCS = {}


# ---------------------------------------------------------------------------
# 2.2 Opus Prompt Constants (verbatim from logs/arrivals/opus_text.md:36-78)
# ---------------------------------------------------------------------------

_HOST_ARRIVAL_SITUATION = (
    "WHAT HAS COME TO YOU: {crier_shown} has cried a guest into the great hall of {place_name}: {visitor_shown}.\n"
    "{visitor_style_line}\n"
    "{bond_line}\n"
    "{party_line}\n"
    "{absence_line}\n"
    "The guest waits in the hall. How you receive them is yours to choose."
)

_HOST_ARRIVAL_STANCES = ["welcoming", "guarded", "disdainful"]

_HOST_ARRIVAL_ACTS = [
    ("greet", "Go down to the great hall now and receive the guest in person."),
    ("keep_waiting", "Finish what you are about first, and let the guest wait in the hall a while before you go down."),
    ("snub", "Do not go down at all; leave the guest to your household."),
]

_HOST_GREET_WHY = (
    "{visitor_shown} has been cried into your hall{style_clause}, and you have come down to receive them in person.\n"
    "{bond_line} {reason_line}"
)

_VISITOR_AUDIENCE_WHY = (
    "The lord of this hall has called you forward to stand before him{wait_clause}. You came {purpose}."
)


# ---------------------------------------------------------------------------
# Low-level Kuzu & Runtime Helpers
# ---------------------------------------------------------------------------

def _rows(conn, cypher, params=None):
    if conn is None:
        return []
    res = conn.execute(cypher, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, cypher, params=None):
    if conn is None:
        return None
    res = conn.execute(cypher, params or {})
    return res.get_next() if res.has_next() else None


def _player_id(conn) -> str:
    row = _one(
        conn,
        "MATCH (c:Character) WHERE 'Player' IN c.roles "
        "AND coalesce(c.is_dead, false) = false "
        "RETURN c.id ORDER BY c.id LIMIT 1",
    )
    if row and row[0]:
        return str(row[0])
    row = _one(
        conn,
        "MATCH (c:Character) WHERE 'Player' IN c.roles "
        "RETURN c.id ORDER BY c.id LIMIT 1",
    )
    return str(row[0]) if row and row[0] else ""


def _is_alive(conn, cid) -> bool:
    if not cid:
        return False
    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)",
        {"c": str(cid)},
    )
    return bool(row) and (not bool(row[0]))


def _char_name(conn, cid) -> str:
    if not cid:
        return ""
    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN coalesce(c.name, '')",
        {"c": str(cid)},
    )
    return str(row[0]) if row and row[0] else ""


def _loc_name(conn, loc_id) -> str:
    if not loc_id:
        return ""
    row = _one(
        conn,
        "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.name, '')",
        {"id": str(loc_id)},
    )
    return str(row[0]) if row and row[0] else ""


def _live_locations(conn=None) -> dict:
    try:
        import tick_engine
        if conn is None or getattr(tick_engine, "_conn", None) is conn:
            fn = getattr(tick_engine, "_get_locations", None)
            if callable(fn):
                d = fn()
                if isinstance(d, dict):
                    return d
    except Exception:
        pass
    try:
        import mainref
        m = mainref.live_main()
        if m is not None and (conn is None or getattr(m, "conn", None) is conn):
            d = getattr(m, "character_locations", None)
            if isinstance(d, dict):
                return d
    except Exception:
        pass
    return _FALLBACK_LOCS


def _char_loc_id(conn, cid, locations=None) -> str:
    if not cid:
        return ""
    locs = locations if isinstance(locations, dict) else _live_locations(conn)
    live = locs.get(cid)
    if live:
        return str(live)
    row = _one(
        conn,
        "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id ORDER BY l.id LIMIT 1",
        {"c": str(cid)},
    )
    return str(row[0]) if row and row[0] else ""


def _place_char_in_room(conn, cid, room_id) -> None:
    if not cid or not room_id:
        return
    locs = _live_locations(conn)
    locs[str(cid)] = str(room_id)
    try:
        import move_engine
        mconn = getattr(move_engine, "_conn", None)
        if mconn is not None and (conn is None or mconn is conn):
            move_engine.set_npc_live(str(cid), str(room_id))
    except Exception:
        pass
    if conn is not None:
        try:
            conn.execute(
                "MATCH (c:Character {id: $c})-[r:LOCATED_IN]->() DELETE r",
                {"c": str(cid)},
            )
            conn.execute(
                "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                "CREATE (c)-[:LOCATED_IN]->(l)",
                {"c": str(cid), "l": str(room_id)},
            )
        except Exception as exc:
            print(f"[arrivals] direct LOCATED_IN update skipped for {cid}: {exc}")


def _load_journeys_safe(conn) -> list:
    try:
        import tick_engine
        if getattr(tick_engine, "_conn", None) is conn:
            return list(tick_engine._load_journeys() or [])
    except Exception:
        pass
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.journeys")
        raw = row[0] if row and row[0] else ""
        if raw:
            data = json.loads(raw)
            if isinstance(data, list):
                return data
    except Exception:
        pass
    return []


def _travelling_set(conn) -> set[str]:
    from db.journey_runtime import travelling_cids

    js = _load_journeys_safe(conn)
    out = set(travelling_cids(js))
    for j in js:
        if isinstance(j, dict) and j.get("char_id"):
            out.add(str(j["char_id"]))
    return out


def _is_unavailable_to_arrive(conn, cid) -> bool:
    """True when `cid` is dead/missing node, held captive (PRISONER_OF / dungeon),
    or marching in a war host in the field. Does not check _travelling_set because
    noble_travel.on_arrival runs immediately before noble_travel._drop_journey.
    """
    if not _is_alive(conn, cid):
        return True
    from db import guests

    return bool(guests._is_captive(conn, str(cid)) or guests._in_field(conn, str(cid)))


def _is_gone_durable(conn, cid, trav_set, seat_fort: str = "") -> bool:
    """Jump-safe 'gone' predicate (never reads transient character_locations):
    dead/missing node, travelling on road, captive, marching in a war host,
    or durably LOCATED_IN outside `seat_fort` (e.g. settled in a town).
    """
    if not cid:
        return True
    cid_s = str(cid)
    if cid_s in trav_set:
        return True
    if _is_unavailable_to_arrive(conn, cid_s):
        return True
    if seat_fort:
        from db import knights

        lrow = _one(
            conn,
            "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id ORDER BY l.id LIMIT 1",
            {"c": cid_s},
        )
        if not lrow or not lrow[0]:
            return True
        if (knights.fort_of_node(conn, str(lrow[0])) or "") != str(seat_fort):
            return True
    return False


def _load_visits_safe(conn) -> list:
    try:
        from db import noble_travel
        if getattr(noble_travel, "_conn", None) is conn:
            return list(noble_travel._load_visits() or [])
    except Exception:
        pass
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.noble_visits")
        raw = row[0] if row and row[0] else ""
        if raw:
            data = json.loads(raw)
            if isinstance(data, list):
                return data
    except Exception:
        pass
    return []


def _cry_arrival_safe(conn, fort_id, subject_cid, now_min, *, kind, unbidden=False,
                      unannounced=False) -> dict:
    """Fixed Cross-Part Interface Contract call into Part H (`herald.cry_arrival`).
    `unbidden` (visits epic): the party was refused and came anyway - a DATA flag
    for the cry's fact lines, nothing more. `unannounced` (follow-up A): no letter
    or word came ahead of him - the same kind of flag."""
    default = {"crier_cid": "", "stand_in": False, "heard": []}
    try:
        from db import herald
        if not hasattr(herald, "cry_arrival"):
            return default
        flags = {}
        if unbidden:
            flags["unbidden"] = True
        if unannounced:
            flags["unannounced"] = True
        res = herald.cry_arrival(conn, fort_id, subject_cid, int(now_min), kind=kind,
                                 **flags)
        if isinstance(res, dict):
            return {
                "crier_cid": str(res.get("crier_cid") or ""),
                "stand_in": bool(res.get("stand_in")),
                "heard": list(res.get("heard") or []),
            }
    except Exception as exc:
        print(f"[arrivals] herald.cry_arrival skipped for {subject_cid} at {fort_id}: {exc}")
    return default


def save_arrivals_state(conn, mutator_fn):
    """Atomic read-modify-write for arrivals keys in GameState.guests_state."""
    from db import guests
    st = guests.load_state(conn)
    res = mutator_fn(st)
    st["_arrivals_authoritative"] = True
    guests.save_state(conn, st)
    return res


def lord_currently_at_seat(conn, pid) -> bool:
    """Jump-safe check whether the player lord is currently home at his seat.
    Reads only durable graph/journey/visit state — never transient character_locations.
    """
    if not pid:
        return False
    from db import guests, word

    trav = _travelling_set(conn)
    if str(pid) in trav:
        return False
    if guests._in_field(conn, pid) or guests._is_captive(conn, pid):
        return False
    try:
        pv = (guests.load_state(conn).get("player_visit") or {})
        seat_fort = word.seat_of(conn, pid) or ""
        if pv.get("fort_id") and pv.get("fort_id") != seat_fort:
            return False
    except Exception:
        pass
    return True


# ---------------------------------------------------------------------------
# Style & Bond Helpers (for Opus prompt slots & fog-safe UI state)
# ---------------------------------------------------------------------------

def _plain_title_style(title_name: str, tier: str, gender: str) -> str:
    t = (title_name or "").strip()
    if not t:
        return ""
    fem = str(gender or "").strip().lower().startswith("f")
    prefixes = [
        ("Empire of ", "Empress of " if fem else "Emperor of "),
        ("Kingdom of ", "Queen of " if fem else "King of "),
        ("Duchy of ", "Duchess of " if fem else "Duke of "),
        ("Earldom of ", "Countess of " if fem else "Earl of "),
        ("County of ", "Countess of " if fem else "Count of "),
        ("Barony of ", "Baroness of " if fem else "Baron of "),
        ("Lordship of ", "Lady of " if fem else "Lord of "),
    ]
    for src, dst in prefixes:
        if t.startswith(src):
            return dst + t[len(src):]
    rank_words = {
        "Emperor": "Empress" if fem else "Emperor",
        "King": "Queen" if fem else "King",
        "Duke": "Duchess" if fem else "Duke",
        "Count": "Countess" if fem else "Count",
        "Baron": "Baroness" if fem else "Baron",
    }
    rw = rank_words.get(tier or "")
    if rw and not t.lower().startswith(rw.lower()):
        return f"{rw} of {t}"
    return t


def _cried_style_of(conn, cid) -> str:
    """Public heralded style of `cid` (top landed title, or knighthood, else '')."""
    if not cid:
        return ""
    from db import lieges
    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) "
        "RETURN coalesce(c.gender, ''), c.roles",
        {"c": str(cid)},
    )
    gender = str(row[0] or "") if row else ""
    roles = list(row[1] or []) if row else []
    top_tid = lieges.top_title(conn, str(cid))
    if top_tid:
        trow = _one(
            conn,
            "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.name, ''), coalesce(t.tier, '')",
            {"t": str(top_tid)},
        )
        if trow and trow[0]:
            return _plain_title_style(str(trow[0]), str(trow[1] or ""), gender)
    if any(r in ("Knight", "Household Knight") for r in roles):
        fem = gender.strip().lower().startswith("f")
        return "a dame" if fem else "a knight"
    return ""


def _bond_line_for(conn, viewer_cid, guest_cid) -> str:
    """One sentence of facts `viewer_cid` already has about `guest_cid`:
    kin, fealty owed either way, war between houses, and regard words.
    Empty string if `guest_cid` is a stranger.
    """
    if not viewer_cid or not guest_cid or viewer_cid == guest_cid:
        return ""
    from db import feel_words, guests, idle_engine, lieges

    clauses = []
    if _one(
        conn,
        "MATCH (a:Character {id: $a})-[:MARRIED_TO]-(b:Character {id: $b}) "
        "RETURN b.id ORDER BY b.id LIMIT 1",
        {"a": viewer_cid, "b": guest_cid},
    ):
        clauses.append("they are your spouse")
    elif _one(
        conn,
        "MATCH (a:Character {id: $a})-[:IS_PARENT_OF]->(b:Character {id: $b}) "
        "RETURN b.id ORDER BY b.id LIMIT 1",
        {"a": viewer_cid, "b": guest_cid},
    ):
        clauses.append("they are your child")
    elif _one(
        conn,
        "MATCH (a:Character {id: $a})-[:IS_CHILD_OF]->(b:Character {id: $b}) "
        "RETURN b.id ORDER BY b.id LIMIT 1",
        {"a": viewer_cid, "b": guest_cid},
    ):
        clauses.append("they are your parent")
    elif _one(
        conn,
        "MATCH (p:Character)-[:IS_PARENT_OF]->(a:Character {id: $a}), "
        "(p)-[:IS_PARENT_OF]->(b:Character {id: $b}) "
        "RETURN p.id ORDER BY p.id LIMIT 1",
        {"a": viewer_cid, "b": guest_cid},
    ):
        clauses.append("they are your sibling")

    try:
        if lieges.liege_of(conn, viewer_cid) == guest_cid:
            clauses.append("you owe them fealty as your liege")
        elif lieges.liege_of(conn, guest_cid) == viewer_cid:
            clauses.append("they owe you fealty as your vassal")
    except Exception:
        pass

    try:
        if guests._at_war_with(conn, viewer_cid, guest_cid):
            clauses.append("your houses are at war")
    except Exception:
        pass

    is_rival = bool(
        _one(
            conn,
            "MATCH (a:Character {id: $a})-[:IS_RIVAL]-(b:Character {id: $b}) "
            "RETURN b.id ORDER BY b.id LIMIT 1",
            {"a": viewer_cid, "b": guest_cid},
        )
    )
    is_friend = bool(
        _one(
            conn,
            "MATCH (a:Character {id: $a})-[:IS_FRIEND]-(b:Character {id: $b}) "
            "RETURN b.id ORDER BY b.id LIMIT 1",
            {"a": viewer_cid, "b": guest_cid},
        )
    )
    if is_rival:
        clauses.append("they are your rival")
    elif is_friend:
        clauses.append("they are your friend")

    has_history = bool(clauses)
    if not has_history:
        if _one(
            conn,
            "MATCH (a:Character {id: $a})-[:HAS_MET|SPOKE_WITH]-(b:Character {id: $b}) "
            "RETURN b.id ORDER BY b.id LIMIT 1",
            {"a": viewer_cid, "b": guest_cid},
        ):
            has_history = True

    op = idle_engine._rel_score(conn, viewer_cid, guest_cid, "OPINION_OF")
    if op != 0:
        has_history = True

    if not has_history:
        return ""

    regard = feel_words.approx_opinion(op)
    if regard:
        clauses.append(f"your regard for them is {regard}")

    if not clauses:
        return ""
    if len(clauses) == 1:
        body = clauses[0]
    else:
        body = ", ".join(clauses[:-1]) + ", and " + clauses[-1]
    return body[:1].upper() + body[1:] + "."


def _people_lines(conn, viewer_cid, cids) -> str:
    """THE PEOPLE IN IT lines using reaction_lane._feel_line & viewer_namer."""
    from db import deeds, reaction_lane
    namer = deeds.viewer_namer(conn, viewer_cid)
    seen = {viewer_cid}
    lines = []
    for item in (cids or []):
        if isinstance(item, tuple):
            other, role_word = item[0], item[1]
        else:
            other, role_word = item, ""
        if not other or other in seen:
            continue
        if not _one(conn, "MATCH (c:Character {id: $c}) RETURN c.id", {"c": str(other)}):
            continue
        seen.add(other)
        nm = namer(other) or _char_name(conn, other) or "someone"
        lines.append(reaction_lane._feel_line(conn, viewer_cid, other, nm, role_word))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 3.1 lord_of_fort(conn, fort_id) -> tuple[str, str]
# ---------------------------------------------------------------------------

def lord_of_fort(conn, fort_id) -> tuple[str, str]:
    """Resolve (host_cid, governor_cid) for `fort_id` via CAPITAL_LOCATION & CONTAINS.
    Returns ('', '') if no living holder or appointed governor exists.
    """
    if conn is None or not fort_id:
        return "", ""
    from db import knights, lieges, titles

    cand_titles = {}
    for tid, tier in _rows(
        conn,
        "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(f:LocationNode {id: $f}) "
        "RETURN t.id, coalesce(t.tier, '') ORDER BY t.id",
        {"f": str(fort_id)},
    ):
        if tid:
            cand_titles[str(tid)] = str(tier or "")

    for tid, tier in _rows(
        conn,
        "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(cap:LocationNode)"
        "-[:CONTAINS]->(f:LocationNode {id: $f}) "
        "WHERE f.type = 'Fortification' "
        "RETURN t.id, coalesce(t.tier, '') ORDER BY t.id",
        {"f": str(fort_id)},
    ):
        if tid and str(tid) not in cand_titles:
            cand_titles[str(tid)] = str(tier or "")

    direct_tids = list(cand_titles.keys())
    frontier = list(direct_tids)
    visited = set(direct_tids)
    for _ in range(3):
        if not frontier:
            break
        parents = _rows(
            conn,
            "MATCH (ct:TitleNode)-[:DE_FACTO_VASSAL_OF|DE_JURE_VASSAL_OF]->(pt:TitleNode) "
            "WHERE ct.id IN $ids "
            "RETURN DISTINCT pt.id, coalesce(pt.tier, '') ORDER BY pt.id",
            {"ids": frontier},
        )
        next_frontier = []
        for ptid, ptier in parents:
            if not ptid or str(ptid) in visited:
                continue
            visited.add(str(ptid))
            next_frontier.append(str(ptid))
            holders = _rows(
                conn,
                "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                "WHERE coalesce(c.is_dead, false) = false "
                "RETURN c.id ORDER BY c.id",
                {"t": str(ptid)},
            )
            for (hcid,) in holders:
                if knights.seat_fort_of(conn, str(ptid), holder_cid=str(hcid)) == str(fort_id):
                    cand_titles[str(ptid)] = str(ptier or "")
                    break
            else:
                if not holders and knights.seat_fort_of(conn, str(ptid)) == str(fort_id):
                    cand_titles[str(ptid)] = str(ptier or "")
        frontier = next_frontier

    if not cand_titles:
        return "", ""

    holder_rows = _rows(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE t.id IN $ids AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, t.id, coalesce(t.tier, '') ORDER BY c.id, t.id",
        {"ids": sorted(cand_titles.keys())},
    )

    ranked = []
    for cid, tid, tier in holder_rows:
        cid_s, tid_s, tier_s = str(cid), str(tid), str(tier or "")
        top_tid = lieges.top_title(conn, cid_s) or tid_s
        top_tier_row = _one(
            conn,
            "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.tier, '')",
            {"t": str(top_tid)},
        )
        top_tier = str(top_tier_row[0] or tier_s) if top_tier_row else tier_s
        top_matches = 1 if knights.seat_fort_of(conn, str(top_tid), holder_cid=cid_s) == str(fort_id) else 0
        tid_matches = 1 if knights.seat_fort_of(conn, tid_s, holder_cid=cid_s) == str(fort_id) else 0
        is_direct = 1 if tid_s in direct_tids else 0
        ranked.append((
            -top_matches,
            -tid_matches,
            -is_direct,
            -_TIER_RANK.get(top_tier, _TIER_RANK.get(tier_s, 0)),
            -_TIER_RANK.get(tier_s, 0),
            cid_s,
            tid_s,
        ))

    ranked.sort()
    host_cid = ranked[0][5] if ranked else ""

    gov_check_tids = sorted(
        cand_titles.keys(),
        key=lambda t: (
            0 if t in direct_tids else 1,
            -_TIER_RANK.get(cand_titles.get(t, ""), 0),
            t,
        ),
    )
    governor_cid = ""
    for tid in gov_check_tids:
        gcid = titles.governor_of(conn, tid)
        if gcid and _is_alive(conn, gcid) and str(gcid) != host_cid:
            governor_cid = str(gcid)
            break

    return host_cid, governor_cid


# ---------------------------------------------------------------------------
# 3.2 ensure_host_castle_interior(conn, fort_id) -> tuple[str, str]
# ---------------------------------------------------------------------------

def _fort_room_rows(conn, fort_id) -> list:
    return _rows(
        conn,
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) "
        "WHERE s.type = 'Structure' AND r.type = 'Room' "
        "RETURN s.id, r.id, coalesce(r.name, ''), coalesce(r.blob, '') "
        "ORDER BY r.id",
        {"f": str(fort_id)},
    )


def fill_pending_visit(conn, fort_id) -> None:
    """(PLAN_ESTATES E5d review B4) The player's visit begun while the fort's estate was planned (its keep, hall and
    guest chamber left empty): filled in once the estate stands. WHO (E5d review B2): world_settlement and world_poi,
    holding no lock, after the fort's grounds / keep are served; on_hall_entry (the hall lock held) once he stands in one
    of the fort's rooms - so a visit entered by the POI door, or a save loaded inside, fills too. Idempotent: the keep
    built first under no lock of ours, then the visit re-read, its chamber booked and saved under tick_engine.kuzu_guard
    (the lock the tick's and the hall's guests_state writers hold). Never raises."""
    import tick_engine
    from db import guests

    def _pending():
        pv = guests.load_state(conn).get("player_visit") or None
        return pv if isinstance(pv, dict) and pv.get("fort_id") == str(fort_id) and pv.get("interior_pending") else None
    try:
        if _pending() is None:
            return
        keep_id, hall_id = ensure_host_castle_interior(conn, str(fort_id))
        if not keep_id:
            return
        with tick_engine.kuzu_guard():
            pv = _pending()
            if pv is None:          # (another request filled it meanwhile)
                return
            bk = book_player_guest_chamber(conn, _player_id(conn), str(fort_id), int(pv.get("arrived_min") or 0)) or {}

            def _fill(s):
                cur = s.get("player_visit")
                if isinstance(cur, dict) and cur.get("fort_id") == str(fort_id) and cur.get("interior_pending"):
                    cur.update(keep_id=str(keep_id), great_hall_id=str(hall_id), interior_pending=False,
                               chamber_booking_id=str(bk.get("id") or ""), chamber_room_name=str(bk.get("room_name") or ""))
            save_arrivals_state(conn, _fill)
        print(f"[arrivals] {fort_id}: the visit's keep filled in (keep {keep_id}, chamber {bk.get('room_name') or '-'})")
    except Exception as exc:
        print(f"[arrivals] {fort_id}: the pending visit not filled in ({type(exc).__name__}: {exc})")


def ensure_host_castle_interior(conn, fort_id, *, raise_busy: bool = False) -> tuple[str, str]:
    """Ensure `fort_id`'s keep and interior rooms exist (both live and offline).
    Returns (keep_id, great_hall_id).
    """
    if conn is None or not fort_id:
        return "", ""
    import mainref
    from db import knights

    keep_id = knights.keep_of_fort(conn, str(fort_id)) or ""
    rooms = _fort_room_rows(conn, str(fort_id))
    if not keep_id or not rooms:
        from db import estate as _est_hc
        m = mainref.live_main()
        try:
            if m is not None and hasattr(m, "_materialize_fort_interior"):
                m._materialize_fort_interior(str(fort_id))
            else:
                from db.castle_household_assign import assign_castle_rooms
                from db.generate_on_demand import ensure_poi_structures
                for s in (ensure_poi_structures(conn, str(fort_id)) or []):
                    if isinstance(s, dict) and s.get("id"):
                        assign_castle_rooms(conn, s["id"])
        except _est_hc.Busy:     # (E5d review B4: the keep waits on its estate's planning - never waited for here,
            print(f"[arrivals] {fort_id}: the keep waits on its estate's planning; the visit fills in once it stands")
            if raise_busy:
                raise            # under the tick's locks; fill_pending_visit completes the visit)
            return "", ""
        keep_id = knights.keep_of_fort(conn, str(fort_id)) or ""
        rooms = _fort_room_rows(conn, str(fort_id))

    role_matches = []
    name_matches = []
    for sid, rid, rname, rblob in rooms:
        role = ""
        if rblob:
            try:
                role = str((json.loads(rblob) or {}).get("room_role") or "")
            except Exception:
                role = ""
        key = (0 if str(sid) == str(keep_id) else 1, str(rid))
        if role == "great_hall":
            role_matches.append((key, str(rid)))
        elif "great hall" in str(rname or "").lower():
            name_matches.append((key, str(rid)))

    picks = role_matches or name_matches
    picks.sort(key=lambda x: x[0])
    great_hall_id = picks[0][1] if picks else ""
    return str(keep_id), str(great_hall_id)


# ---------------------------------------------------------------------------
# 3.3 Guest Chamber Booking & Departure Cleanup
# ---------------------------------------------------------------------------

def book_player_guest_chamber(conn, pid, fort_id, now_min) -> dict | None:
    """Book an unoccupied keep guest_chamber for `pid` at `fort_id` without
    touching `(pid)-[:SLEEPS_AT]->(...)`.
    """
    if conn is None or not pid or not fort_id:
        return None
    from db import lodging

    keep_id, _ = ensure_host_castle_interior(conn, fort_id)
    if not keep_id:
        return None

    for b in lodging.stays_of(str(keep_id), str(pid), int(now_min), conn=conn):
        if b.get("structure_id") == keep_id and b.get("lodging") == "castle_guest":
            return b

    room_rows = _rows(
        conn,
        "MATCH (k:LocationNode {id: $k})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' "
        "RETURN r.id, coalesce(r.name, ''), coalesce(r.blob, '') "
        "ORDER BY r.name ASC, r.id ASC",
        {"k": str(keep_id)},
    )
    guest_chambers = []
    fallback_chambers = []
    for rid, rname, rblob in room_rows:
        if not rname:
            continue
        role = ""
        if rblob:
            try:
                role = str((json.loads(rblob) or {}).get("room_role") or "")
            except Exception:
                role = ""
        if role == "guest_chamber":
            guest_chambers.append((str(rid), str(rname)))
        elif "guest" in str(rname).lower() and "chamber" in str(rname).lower():
            fallback_chambers.append((str(rid), str(rname)))

    candidates = guest_chambers or fallback_chambers
    if not candidates:
        return None

    held = lodging.held_rooms(str(keep_id), int(now_min), conn=conn)
    chosen_name = ""
    first_unheld = ""
    for rid, rname in candidates:
        if rname in held:
            continue
        if not first_unheld:
            first_unheld = rname
        sleeper = _one(
            conn,
            "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode {id: $rid}) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN c.id ORDER BY c.id LIMIT 1",
            {"rid": rid},
        )
        if not sleeper:
            chosen_name = rname
            break

    target_room_name = chosen_name or first_unheld
    if not target_room_name:
        return None

    return lodging.book(
        str(keep_id),
        target_room_name,
        str(pid),
        [str(pid)],
        int(now_min),
        int(now_min) + 7 * 1440,
        price=0,
        lodging="castle_guest",
        conn=conn,
    )


def cancel_player_guest_chambers(conn, pid, except_fort="") -> int:
    """Cancel `pid`'s `castle_guest` bookings (except those at `except_fort`)."""
    if conn is None or not pid:
        return 0
    from db import knights, lodging

    st = lodging._load(conn)
    ids = []
    for b in (st.get("bookings") or []):
        if b.get("renter_cid") != str(pid) or b.get("lodging") != "castle_guest":
            continue
        if except_fort:
            bfort = knights.fort_of_node(conn, b.get("structure_id")) or ""
            if bfort == str(except_fort):
                continue
        if b.get("id"):
            ids.append(b["id"])
    if not ids:
        return 0
    return lodging.cancel(ids, conn=conn)


# ---------------------------------------------------------------------------
# 3.3b THE TOWN HALL'S GUEST CHAMBER (inn-arrival W7: the welcome in a town of his own)
# ---------------------------------------------------------------------------

HALL_GUEST_LODGING = "hall_guest"        # the ledger's `lodging` for a bed at the hall
REEVE_HOUSE_LODGING = "reeve_house"      # ...and at the head's own house (a village; an old hall)
TOWN_HOSPITALITY = (HALL_GUEST_LODGING, REEVE_HOUSE_LODGING)
_BED_ASSETS_W7 = None


def _bed_assets():
    global _BED_ASSETS_W7
    if _BED_ASSETS_W7 is None:
        from db.sleep_assign import BED_ASSETS
        _BED_ASSETS_W7 = list(BED_ASSETS)
    return _BED_ASSETS_W7


def town_hall_of(conn, settlement_id, build=True) -> str:
    """The settlement's Town Hall / City Hall Structure id, or ''. With `build`, a hall lot not
    yet raised is raised (generate_on_demand.materialize_single_lot, under world_api's generation
    lock when it can be had) and a hollow hall is given its rooms. A village has none."""
    if conn is None or not settlement_id:
        return ""
    from db import clergy_gen, shire_session
    subs = clergy_gen._structures_of(conn, str(settlement_id))
    try:
        # a v2 town's hall on a fallen or burnt plot (db/town_plots) is no hall (fix round L4)
        from db import town_plots
        closed = town_plots.closed_structures(conn, str(settlement_id))
    except Exception as exc:
        print(f"[arrivals] plot states of {settlement_id} unread: {exc}")
        closed = set()
    for sub in shire_session.HALL_SUBCATS:
        for bid in subs.get(sub, ()):
            if bid in closed:
                continue
            if build:
                try:
                    from db.generate_on_demand import ensure_structure_interior
                    ensure_structure_interior(conn, bid)
                except Exception as exc:
                    print(f"[arrivals] hall interior not ensured for {bid}: {exc}")
            return str(bid)
    if not build:
        return ""
    try:
        from db import generate_on_demand as god
        layout = god.load_cached_layout(str(settlement_id)) or {}
        idx = next((i for i, b in enumerate(layout.get("buildings") or [])
                    if b.get("name") in shire_session.HALL_SUBCATS
                    and god.town_layout.has_door(b)), None)   # not a burnt hall (v2 plots)
        if idx is None:
            return ""
        lock = None
        try:
            import world_api
            lock = getattr(world_api, "_generation_lock", None)
        except Exception:
            lock = None
        got = lock.acquire(timeout=5.0) if lock is not None else False
        try:
            sid, _made = god.materialize_single_lot(conn, str(settlement_id), idx)
        finally:
            if got:
                lock.release()
        return str(sid or "")
    except Exception as exc:
        print(f"[arrivals] hall not raised at {settlement_id}: {exc}")
        return ""


def _room_rows(conn, structure_id):
    return _rows(
        conn,
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
        "RETURN r.id, coalesce(r.name, ''), coalesce(r.blob, '') ORDER BY r.id",
        {"s": str(structure_id)},
    )


def _beds_in(conn, room_id) -> int:
    from db.sleep_assign import BED_CAPACITY
    n = 0
    for (aname,) in _rows(
            conn,
            "MATCH (r:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
            "WHERE a.type = 'AssetPoint' AND a.name IN $beds RETURN a.name ORDER BY a.id",
            {"r": room_id, "beds": _bed_assets()}):
        n += BED_CAPACITY.get(aname, 1)
    return n


def _sleepers_in(conn, room_id) -> list:
    return [r[0] for r in _rows(
        conn,
        "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode {id: $r}) "
        "WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
        {"r": room_id})]


def _role_of(blob) -> str:
    try:
        return str((json.loads(blob or "{}") or {}).get("room_role") or "")
    except (TypeError, ValueError):
        return ""


_UPGRADE_ORDER = ("guest", "chamber", "quarters", "living", "bed")
_NEVER_UPGRADE = ("solar", "hall", "kitchen", "clerks_chamber", "counting_room", "stairs")


def _hall_guest_chambers(conn, hall_id) -> list:
    """[room name] of the hall's guest chambers. AN OLD HALL (town_hall_plan.py 'OLD WORLDS': the
    old kit's "Registry Hall" / "Upper Living quarters"...) has none: its best room with a bed
    that nobody sleeps in is UPGRADED in place - its blob gains room_role 'guest_chamber' and
    `reserved` (sleep_assign then never deals a clerk into it), its name and furniture unchanged.
    [] when the old hall has no such room (the head's house is then the fallback)."""
    rows = _room_rows(conn, hall_id)
    have = [name for _rid, name, blob in rows if name and _role_of(blob) == "guest_chamber"]
    if have:
        return sorted(have)
    cands = []
    for rid, name, blob in rows:
        role = _role_of(blob)
        low = (name or "").lower()
        if not name or role in _NEVER_UPGRADE or "stair" in low or "solar" in low:
            continue
        if _beds_in(conn, rid) <= 0 or _sleepers_in(conn, rid):
            continue
        rank = next((i for i, w in enumerate(_UPGRADE_ORDER) if w in low), len(_UPGRADE_ORDER))
        cands.append((rank, rid, name, blob))
    if not cands:
        return []
    cands.sort()
    _rank, rid, name, blob = cands[0]
    try:
        data = json.loads(blob or "{}") or {}
    except (TypeError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data["room_role"] = "guest_chamber"
    data["reserved"] = True
    data["hall_guest_upgraded"] = True
    conn.execute("MATCH (r:LocationNode {id: $r}) SET r.blob = $b",
                 {"r": rid, "b": json.dumps(data)})
    print(f"[arrivals] old hall {hall_id}: {name} made its guest chamber")
    return [name]


def _head_house_rooms(conn, head) -> tuple:
    """(structure id, [room name]) of the head's own house, the rooms he can give a guest: a room
    with a bed nobody sleeps in, else the room he sleeps in himself (the host gives up his own
    bed). ('', []) when he has no house."""
    from db import lodging
    if not head:
        return "", []
    bed = _one(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) "
                     "RETURN r.id ORDER BY r.id LIMIT 1", {"c": head})
    anc = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                     "RETURN l.id ORDER BY l.id LIMIT 1", {"c": head})
    house = (lodging.structure_of_room(conn, bed[0]) if bed else None) \
        or (lodging.structure_of_room(conn, anc[0]) if anc else None)
    if not house:
        return "", []
    free, his = [], []
    for rid, name, _blob in _room_rows(conn, house):
        if not name or _beds_in(conn, rid) <= 0:
            continue
        sl = _sleepers_in(conn, rid)
        if not sl:
            free.append(name)
        elif head in sl:
            his.append(name)
    return str(house), (free or his)[:2]


def _same_day_inn_bookings(conn, pid, settlement_id, keep_structure, now_min) -> list:
    """The lord's ledger lines taken TODAY at another house of this town (an inn), live now."""
    from db import lodging
    out = []
    day = int(now_min) // 1440
    for b in lodging._load(conn).get("bookings") or []:
        if b.get("renter_cid") != str(pid) or b.get("structure_id") == keep_structure:
            continue
        if b.get("lodging") in TOWN_HOSPITALITY or b.get("lodging") == "castle_guest":
            continue
        # taken today FOR TONIGHT (its lease runs past midnight): a bed taken at 01:00, its
        # night already slept, is not given back
        if int(b.get("from_min", 0)) // 1440 != day or int(b.get("until_min", 0)) <= (day + 1) * 1440 \
                or not lodging._live(b, int(now_min)):
            continue
        if str(settlement_id) not in lodging._inn_place(conn, b.get("structure_id")):
            continue
        out.append(b)
    return out


def _give_up_inn_beds(conn, pid, settlement_id, keep_structure, housed, now_min, *,
                      locations=None) -> dict:
    """Strike from today's inn bookings in this town everyone now housed at the hall; a booking
    left empty is cancelled and its price refunded out of the house's till (what it holds), a loft
    line that only shrinks is refunded per head. ONLY BEFORE NIGHTFALL (world_clock.is_dark_at):
    after dark the house has let the bed and keeps the coin (the hall's booking is the later one
    and wins: lodging.booked_room_of). -> {cancelled: [ids], refunded: pence}."""
    from db import lodging, purse
    out = {"cancelled": [], "refunded": 0, "kept_after_dark": []}
    lines = _same_day_inn_bookings(conn, pid, settlement_id, keep_structure, now_min)
    if not lines:
        return out
    try:
        import world_clock
        dark = bool(world_clock.is_dark_at(int(now_min)))
    except Exception:
        dark = False
    if dark:
        out["kept_after_dark"] = [b.get("id") for b in lines]
        return out
    housed = set(housed or ())
    store = lodging._load(conn)
    refunds = []             # (structure, pence)
    touched = []             # every structure whose booking changed, refund or not
    by_id = {b.get("id"): b for b in lines}
    keep = []
    for b in store.get("bookings") or []:
        if b.get("id") not in by_id:
            keep.append(b)
            continue
        party = list(b.get("party") or [b.get("renter_cid")])
        left = [c for c in party if c not in housed]
        price = int(b.get("price") or 0)
        if len(left) < len(party) and b.get("structure_id") not in touched:
            touched.append(b.get("structure_id"))
        if not left:
            out["cancelled"].append(b.get("id"))
            refunds.append((b.get("structure_id"), price))
            continue
        if len(left) < len(party) and b.get("room_name") == lodging.LOFT_NAME and party:
            new_price = int(round(price * len(left) / float(len(party))))
            refunds.append((b.get("structure_id"), price - new_price))
            b = dict(b, party=left, price=new_price)
        elif len(left) < len(party):
            b = dict(b, party=left)       # a chamber is priced per room: no refund
        keep.append(b)
    store["bookings"] = keep
    if not lodging._save(conn, store):
        return {"cancelled": [], "refunded": 0, "kept_after_dark": []}
    # The inn chambers given up for the hall: their keys go back to the house
    # (db/keys.return_keys) from every soul the hall now lodges.
    # (review 2026-11-12) every inn whose booking mutated, a chamber that only lost a
    # head (no refund: it is priced per room) as well as one cancelled: the housed
    # souls' keys go back, and the souls still lodged there are keyed afresh.
    out["keys_returned"] = {}
    for _sid_gu in [s for s in dict.fromkeys(touched) if s]:
        try:
            from db import keys as _keys_gu
            for _c_gu in housed:
                _keys_gu.return_keys(conn, _sid_gu, _c_gu)
            out["keys_returned"][_sid_gu] = sorted(housed)
        except Exception as exc:
            print(f"[arrivals] inn keys not returned at {_sid_gu}: {exc}")
        try:
            lodging.sync_keys(conn, _sid_gu, locations=locations)
        except Exception as exc:
            print(f"[arrivals] inn keys not synced at {_sid_gu}: {exc}")
    for sid, pence in refunds:
        if pence > 0 and sid:
            try:
                out["refunded"] += int(purse.transfer(
                    conn, (purse.TILL, sid), (purse.CHAR, str(pid)), int(pence),
                    "a night's lodging given up for the town's hospitality", partial=True) or 0)
            except Exception as exc:
                print(f"[arrivals] inn refund skipped at {sid}: {exc}")
    return out


def book_town_hall_chamber(conn, pid, settlement_id, now_min, *, party=None,
                           locations=None) -> dict:
    """THE HALL'S HOSPITALITY (W7): beds for the lord and his company at the town's hall - free
    of charge, written to the lodging ledger (lodging.book, price 0, lodging 'hall_guest') so the
    bed and the door law read it like any booking.

      * the hall: town_hall_of (raised if not yet); its guest chamber(s), an OLD hall's best free
        bedded room upgraded in place (_hall_guest_chambers); a VILLAGE (no hall), or an old hall
        with nothing to give, falls back to the head's own house (lodging 'reeve_house');
      * the company (`party`, default lodging.company_here: the last trip's riders in this town)
        is placed by lodging.default_placement's kinds where the house has room - the spouse with
        him, kin/companions of rank/knights in a chamber two to a room - and whoever it would put
        in a loft (servants, guards: a hall keeps none) is NOT housed here and keeps whatever bed
        he had;
      * today's inn booking in this town is given up for everyone now housed here, refunded, if
        before nightfall (_give_up_inn_beds);
      * the supper is laid (town_welcome.schedule_supper).
    Idempotent: a second call today returns the beds already held. -> {ok, structure_id,
    lodging, rooms, placement, booking_ids, already?, inn, supper_id} | {ok: False, code, reason}."""
    from db import lodging
    if conn is None or not pid or not settlement_id:
        return {"ok": False, "code": 400, "reason": "Nobody to lodge."}
    now_min = int(now_min)
    typ = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": str(settlement_id)})
    if not typ or typ[0] not in ("Settlement", "Village"):
        return {"ok": False, "code": 422, "reason": "That is no town."}
    from db import reeves
    head = reeves.reeve_of(conn, str(settlement_id), create=False)

    structure, rooms, kind = "", [], HALL_GUEST_LODGING
    hall = town_hall_of(conn, str(settlement_id), build=True) if typ[0] == "Settlement" else ""
    if hall:
        rooms = _hall_guest_chambers(conn, hall)
        if rooms:
            structure = hall
    if not structure:
        structure, rooms = _head_house_rooms(conn, head)
        kind = REEVE_HOUSE_LODGING
    if not structure or not rooms:
        return {"ok": False, "code": 409, "reason": "There is no bed to be had at the hall tonight."}

    held_here = [b for b in lodging.bookings_for(structure, now_min, conn=conn)
                 if b.get("renter_cid") == str(pid) and b.get("lodging") in TOWN_HOSPITALITY]
    supper = None
    if held_here:
        try:
            from db import town_welcome
            supper = town_welcome.schedule_supper(conn, str(pid), str(settlement_id), structure,
                                                  now_min, locations=locations)
        except Exception as exc:
            print(f"[arrivals] supper not laid: {exc}")
        placement = {c: b["room_name"] for b in held_here for c in (b.get("party") or [])}
        return {"ok": True, "already": True, "structure_id": structure, "lodging": kind,
                "rooms": sorted({b["room_name"] for b in held_here}), "placement": placement,
                "booking_ids": [b["id"] for b in held_here], "inn": {}, "supper_id": supper}

    if party is None:
        party = lodging.company_here(conn, str(pid), structure)
    company = [c for c in dict.fromkeys(party or []) if c and c != str(pid)]
    held = lodging.held_rooms(structure, now_min, conn=conn)
    facts = {"structure_id": structure,
             "rooms": {"loft": None, "best": None, "private": sorted(rooms)},
             "held": sorted(held), "best_free": False}
    free = [r for r in rooms if r not in held]
    if not free:
        return {"ok": False, "code": 409, "reason": "The hall's guest chamber is taken tonight."}
    placement = lodging.default_placement(conn, structure, str(pid), company,
                                          lord_room=free[0], facts=facts)
    by_room = {}
    for cid in [str(pid)] + company:
        r = placement.get(cid)
        if r and r in rooms:
            by_room.setdefault(r, []).append(cid)
    until = lodging.lease_end(now_min)
    made = []
    for room, heads in by_room.items():
        rec = lodging.book(structure, room, str(pid), heads, now_min, until, 0,
                           lodging=kind, conn=conn)
        if rec is None:
            lodging.cancel([m["id"] for m in made], conn=conn)
            return {"ok": False, "code": 409, "reason": "The hall's guest chamber is taken tonight."}
        made.append(rec)
    housed = [c for heads in by_room.values() for c in heads]
    inn = _give_up_inn_beds(conn, str(pid), str(settlement_id), structure, housed, now_min,
                            locations=locations)
    lodging.sync_keys(conn, structure, locations=locations)
    try:
        from db import town_welcome
        supper = town_welcome.schedule_supper(conn, str(pid), str(settlement_id), structure,
                                              now_min, locations=locations)
    except Exception as exc:
        print(f"[arrivals] supper not laid: {exc}")
    return {"ok": True, "structure_id": structure, "lodging": kind,
            "rooms": sorted(by_room), "placement": {c: r for r, hs in by_room.items() for c in hs},
            "booking_ids": [m["id"] for m in made], "inn": inn, "supper_id": supper}


def _clear_host_arrival_lane(fort_id: str, pid: str = "") -> None:
    """Clear in-memory 'host_arrival' reaction_lane entries/done keys for `fort_id`
    when a visit ends or a fresh visit begins, so repeat visits to the same castle
    are never blocked by `reaction_lane._done` from a previous visit.
    """
    if not fort_id:
        return
    try:
        from db import reaction_lane

        prefix = f"host_arrival|{fort_id}|{pid}|" if pid else f"host_arrival|{fort_id}|"
        with reaction_lane._lock:
            for dkey in [k for k in reaction_lane._done if str(k).startswith(prefix)]:
                reaction_lane._done.discard(dkey)
            for qcid in list(reaction_lane._queue.keys()):
                kept = [
                    e for e in reaction_lane._queue[qcid]
                    if not (
                        e.get("kind") == "host_arrival"
                        and str((e.get("payload") or {}).get("fort_id") or "") == str(fort_id)
                        and (not pid or str((e.get("payload") or {}).get("pid") or "") == str(pid))
                    )
                ]
                if kept:
                    reaction_lane._queue[qcid] = kept
                else:
                    reaction_lane._queue.pop(qcid, None)
            reaction_lane._results[:] = [
                r for r in reaction_lane._results
                if not (
                    (r.get("entry") or {}).get("kind") == "host_arrival"
                    and str(((r.get("entry") or {}).get("payload") or {}).get("fort_id") or "") == str(fort_id)
                    and (not pid or str(((r.get("entry") or {}).get("payload") or {}).get("pid") or "") == str(pid))
                )
            ]
    except Exception:
        pass


def check_player_departure(conn, pid, hint_room="") -> None:
    """If the player has set out on the road or left the visited castle,
    release his castle_guest booking and clear guests_state['player_visit'].
    """
    if conn is None or not pid:
        return
    from db import guests, knights, word

    pv = (guests.load_state(conn).get("player_visit") or None)
    if not isinstance(pv, dict) or not pv.get("fort_id"):
        return
    v_fort = str(pv["fort_id"])

    trav = _travelling_set(conn)
    on_road = str(pid) in trav

    cur_fort = None
    if hint_room:
        cur_fort = knights.fort_of_node(conn, str(hint_room)) or word.place_of(conn, str(hint_room))
    else:
        cur_fort = word.lord_place(conn, str(pid), locations=_live_locations(conn))

    if on_road or (cur_fort is not None and str(cur_fort) != v_fort):
        _clear_host_arrival_lane(v_fort, str(pid))
        cancel_player_guest_chambers(conn, str(pid))
        save_arrivals_state(conn, lambda s: s.__setitem__("player_visit", None))


# ---------------------------------------------------------------------------
# 3.4 resolve_hall_receiver(conn, fort_id, now_min) -> dict
# ---------------------------------------------------------------------------

def _soul_at_fort(conn, cid, fort_id, travelling_set, locations) -> bool:
    if not cid or not _is_alive(conn, cid):
        return False
    from db import guests, knights
    if str(cid) in travelling_set:
        return False
    if guests._in_field(conn, cid) or guests._is_captive(conn, cid):
        return False
    loc_id = _char_loc_id(conn, cid, locations=locations)
    if not loc_id:
        return False
    return (knights.fort_of_node(conn, loc_id) or "") == str(fort_id)


def resolve_hall_receiver(conn, fort_id, now_min) -> dict:
    """Resolve who holds the hall at `fort_id` to decide how to receive a guest:
    1. host_cid
    2. appointed governor_cid (titles.governor_of)
    3. resident adult spouse (age >= 14)
    4. resident adult child/heir (age >= 14, oldest first)
    5. castle steward (word.steward_of)
    """
    from db import deeds, guests, word

    host_cid, governor_cid = lord_of_fort(conn, fort_id)
    trav = _travelling_set(conn)
    locs = _live_locations(conn)

    if host_cid and _soul_at_fort(conn, host_cid, fort_id, trav, locs):
        return {
            "host_cid": host_cid,
            "governor_cid": governor_cid,
            "receiver_cid": host_cid,
            "host_away_reason": "",
        }

    reason = ""
    if host_cid:
        if guests._is_captive(conn, host_cid):
            reason = "captive"
        elif guests._in_field(conn, host_cid):
            reason = "at_war"
        elif host_cid in trav:
            reason = "travelling"
        else:
            reason = "away"

    if governor_cid and _soul_at_fort(conn, governor_cid, fort_id, trav, locs):
        return {
            "host_cid": host_cid,
            "governor_cid": governor_cid,
            "receiver_cid": governor_cid,
            "host_away_reason": reason,
        }

    if host_cid:
        spouses = _rows(
            conn,
            "MATCH (h:Character {id: $h})-[:MARRIED_TO]-(sp:Character) "
            "WHERE coalesce(sp.is_dead, false) = false "
            "RETURN sp.id ORDER BY sp.id ASC",
            {"h": host_cid},
        )
        for (sp_cid,) in spouses:
            if (deeds.age_now(conn, str(sp_cid)) or 0) >= 14 and _soul_at_fort(
                conn, str(sp_cid), fort_id, trav, locs
            ):
                return {
                    "host_cid": host_cid,
                    "governor_cid": governor_cid,
                    "receiver_cid": str(sp_cid),
                    "host_away_reason": reason,
                }

        children = _rows(
            conn,
            "MATCH (h:Character {id: $h})-[:IS_PARENT_OF]->(ch:Character) "
            "WHERE coalesce(ch.is_dead, false) = false "
            "RETURN ch.id, ch.dob ORDER BY ch.dob ASC, ch.id ASC",
            {"h": host_cid},
        )
        for ch_cid, _dob in children:
            if (deeds.age_now(conn, str(ch_cid)) or 0) >= 14 and _soul_at_fort(
                conn, str(ch_cid), fort_id, trav, locs
            ):
                return {
                    "host_cid": host_cid,
                    "governor_cid": governor_cid,
                    "receiver_cid": str(ch_cid),
                    "host_away_reason": reason,
                }

    steward_cid = word.steward_of(conn, fort_id) or ""
    if steward_cid and _soul_at_fort(conn, steward_cid, fort_id, trav, locs):
        return {
            "host_cid": host_cid,
            "governor_cid": governor_cid,
            "receiver_cid": str(steward_cid),
            "host_away_reason": reason,
        }

    return {
        "host_cid": host_cid,
        "governor_cid": governor_cid,
        "receiver_cid": "",
        "host_away_reason": reason,
    }


# ---------------------------------------------------------------------------
# 3.5 on_player_arrival(conn, pid, fort_id, now_min) -> None (Fixed Contract)
# ---------------------------------------------------------------------------

def _player_party_count(conn, pid, fort_id) -> int:
    from db.journey_runtime import party_cids
    for j in _load_journeys_safe(conn):
        leader = j.get("char_id") or (j.get("party") or {}).get("leader")
        if j.get("is_player") or leader == pid:
            cids = [c for c in party_cids(j) if c and c != pid]
            return len(cids)
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.last_trip")
        raw = row[0] if row and row[0] else ""
        if raw:
            lt = json.loads(raw)
            if isinstance(lt, dict) and str(lt.get("to") or "") == str(fort_id):
                cids = [c for c in party_cids(lt) if c and c != pid]
                return len(cids)
    except Exception:
        pass
    return 0


def on_player_arrival(conn, pid, fort_id, now_min) -> None:
    """Fixed Cross-Part Interface Contract: handle player arriving at `fort_id`."""
    if conn is None or not pid:
        return
    from db import guests, word

    prev_pv = (guests.load_state(conn).get("player_visit") or None)
    if isinstance(prev_pv, dict) and prev_pv.get("fort_id"):
        _clear_host_arrival_lane(str(prev_pv["fort_id"]), str(pid))

    home_fort = word.seat_of(conn, str(pid)) or ""
    cancel_player_guest_chambers(
        conn, str(pid), except_fort="" if (not fort_id or str(fort_id) == home_fort) else str(fort_id)
    )
    if not fort_id or str(fort_id) == home_fort:
        save_arrivals_state(conn, lambda s: s.__setitem__("player_visit", None))
        return

    _clear_host_arrival_lane(str(fort_id), str(pid))
    from db import estate as _est_arr
    pending = False
    try:
        keep_id, great_hall_id = ensure_host_castle_interior(conn, str(fort_id), raise_busy=True)
    except _est_arr.Busy:
        keep_id, great_hall_id, pending = "", "", True     # (E5d: filled in by fill_pending_visit once the estate stands)
    bk = None if pending else book_player_guest_chamber(conn, str(pid), str(fort_id), int(now_min))   # (review B2)
    rcv = resolve_hall_receiver(conn, str(fort_id), int(now_min))
    party_n = _player_party_count(conn, str(pid), str(fort_id))

    pv = {
        "fort_id": str(fort_id),
        "keep_id": str(keep_id),
        "great_hall_id": str(great_hall_id),
        "host_cid": str(rcv.get("host_cid") or ""),
        "governor_cid": str(rcv.get("governor_cid") or ""),
        "receiver_cid": str(rcv.get("receiver_cid") or ""),
        "host_away_reason": str(rcv.get("host_away_reason") or ""),
        "arrived_min": int(now_min),
        "party_count": int(party_n),
        "chamber_booking_id": str((bk or {}).get("id") or ""),
        "chamber_room_name": str((bk or {}).get("room_name") or ""),
        "hall_cried": False,
        "cried_min": 0,
        "crier_cid": "",
        "stand_in": False,
        "night_noted": False,
        "host_decided": False,
        "host_decision": "pending",
        "host_snubbed": False,
        "wait_count": 0,
        "wait_until_min": 0,
        "decision_queued_seq": -1,
        "interior_pending": pending,
    }
    save_arrivals_state(conn, lambda s: s.__setitem__("player_visit", pv))


# ---------------------------------------------------------------------------
# 3.6 A1 Host Idle-Turn Decision via reaction_lane ('host_arrival')
# ---------------------------------------------------------------------------

def _rules_host_decision(conn, pv, pid) -> str:
    """Deterministic fallback under SOVEREIGN_NO_LLM=1 — zero canned voice."""
    from db import guests, idle_engine

    receiver_cid = str(pv.get("receiver_cid") or "")
    host_cid = str(pv.get("host_cid") or receiver_cid)
    seq = int(pv.get("wait_count") or 0)

    at_war = False
    try:
        at_war = bool(guests._at_war_with(conn, host_cid, pid))
    except Exception:
        at_war = False

    is_rival = bool(
        _one(
            conn,
            "MATCH (a:Character {id: $a})-[:IS_RIVAL]-(b:Character {id: $b}) "
            "RETURN b.id ORDER BY b.id LIMIT 1",
            {"a": receiver_cid, "b": pid},
        )
    )
    op = idle_engine._rel_score(conn, receiver_cid, pid, "OPINION_OF")
    if at_war or is_rival or op <= -35:
        return "snub"
    if -35 < op < -10 and seq == 0:
        return "keep_waiting"
    return "greet"


def _seed_receiver_room(conn, receiver_cid, pv, locations, roster, now_min) -> str:
    """Ensure `receiver_cid` stands in a real Room inside `fort_id` without
    teleporting straight onto the player in `great_hall_id`.
    """
    from db import idle_engine, knights

    fort_id = str(pv.get("fort_id") or "")
    keep_id = str(pv.get("keep_id") or "")
    great_hall_id = str(pv.get("great_hall_id") or "")

    cur = locations.get(receiver_cid)
    if cur:
        rrow = _one(
            conn,
            "MATCH (r:LocationNode {id: $r}) RETURN coalesce(r.type, '')",
            {"r": str(cur)},
        )
        if rrow and rrow[0] == "Room" and (knights.fort_of_node(conn, str(cur)) or "") == fort_id:
            return str(cur)

    bed = _one(
        conn,
        "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1",
        {"c": receiver_cid},
    )
    if bed and bed[0] and str(bed[0]) != great_hall_id:
        if (knights.fort_of_node(conn, str(bed[0])) or "") == fort_id:
            locations[receiver_cid] = str(bed[0])
            return str(bed[0])

    try:
        m = next((x for x in (roster or []) if x.get("cid") == receiver_cid), None)
        if m is not None and hasattr(idle_engine, "_schedule_room"):
            sroom = idle_engine._schedule_room(conn, fort_id, m, int(now_min))
            if sroom and str(sroom) != great_hall_id:
                locations[receiver_cid] = str(sroom)
                return str(sroom)
    except Exception:
        pass

    rooms = _fort_room_rows(conn, fort_id)
    non_hall = [
        (0 if str(sid) == keep_id else 1, str(rid))
        for sid, rid, _nm, _bl in rooms
        if str(rid) != great_hall_id
    ]
    non_hall.sort()
    pick = non_hall[0][1] if non_hall else great_hall_id
    if pick:
        locations[receiver_cid] = str(pick)
    return str(pick or "")


def _format_host_greet_why(conn, receiver_cid, pid, reasoning: str) -> str:
    from db import deeds
    namer = deeds.viewer_namer(conn, receiver_cid)
    visitor_shown = namer(pid) or _char_name(conn, pid) or "a visiting lord"
    style = _cried_style_of(conn, pid)
    style_clause = f" as {style}" if style else ""
    bond_line = _bond_line_for(conn, receiver_cid, pid)
    clean_reason = " ".join(str(reasoning or "").split()).strip().rstrip(".")
    reason_line = f"You came because {clean_reason}." if clean_reason else ""
    raw = _HOST_GREET_WHY.format(
        visitor_shown=visitor_shown,
        style_clause=style_clause,
        bond_line=bond_line,
        reason_line=reason_line,
    )
    return "\n".join(ln.strip() for ln in raw.splitlines() if ln.strip())


def _execute_host_decision(conn, pv, act, reasoning, live, now_min) -> str:
    """Apply 'greet' | 'keep_waiting' | 'snub' to `player_visit` and the world.
    Never calls ensure_has_met here (HAS_MET forms only when face-to-face).
    """
    from db import drama_engine, idle_engine

    pid = _player_id(conn)
    receiver_cid = str(pv.get("receiver_cid") or "")
    fort_id = str(pv.get("fort_id") or "")
    act = str(act or "").strip().lower()
    if act not in ("greet", "keep_waiting", "snub"):
        act = "keep_waiting"

    if act == "keep_waiting" and int(pv.get("wait_count") or 0) >= MAX_HOST_WAITS:
        op = idle_engine._rel_score(conn, receiver_cid, pid, "OPINION_OF")
        act = "snub" if op < 0 else "greet"

    if act == "greet":
        def _mut_greet(st):
            cur = st.get("player_visit")
            if isinstance(cur, dict) and cur.get("fort_id") == fort_id:
                cur["host_decided"] = True
                cur["host_decision"] = "greet"
                cur["host_snubbed"] = False

        save_arrivals_state(conn, _mut_greet)
        pv["host_decided"] = True
        pv["host_decision"] = "greet"
        pv["host_snubbed"] = False

        if receiver_cid and pid:
            locations = (live or {}).get("locations") if isinstance(live, dict) else None
            if not isinstance(locations, dict):
                locations = _live_locations(conn)
            if not locations.get(pid) and pv.get("great_hall_id"):
                locations[pid] = str(pv["great_hall_id"])
            roster = (live or {}).get("roster") if isinstance(live, dict) else None
            if not isinstance(roster, list):
                try:
                    roster = drama_engine._load_roster(conn, fort_id)
                except Exception:
                    roster = []
            events_out = (live or {}).get("events_out") if isinstance(live, dict) else None
            if not isinstance(events_out, list):
                events_out = []

            _seed_receiver_room(conn, receiver_cid, pv, locations, roster, int(now_min))
            why = _format_host_greet_why(conn, receiver_cid, pid, reasoning)
            receiver_name = _char_name(conn, receiver_cid) or "the lord"
            idle_engine._begin_search(
                conn,
                fort_id,
                receiver_cid,
                receiver_name,
                {"is_player": True, "name": "the visiting lord"},
                {
                    "opening": None,
                    "why": why,
                    "reasoning": reasoning or "",
                    "flags": {"host_welcome": True},
                },
                locations,
                roster,
                pid,
                events_out,
                int(now_min),
            )
        return "greet"

    if act == "keep_waiting":
        new_waits = int(pv.get("wait_count") or 0) + 1
        retry_at = int(now_min) + HOST_WAIT_RETRY_MIN

        def _mut_wait(st):
            cur = st.get("player_visit")
            if isinstance(cur, dict) and cur.get("fort_id") == fort_id:
                cur["wait_count"] = new_waits
                cur["host_decision"] = "keep_waiting"
                cur["wait_until_min"] = retry_at

        save_arrivals_state(conn, _mut_wait)
        pv["wait_count"] = new_waits
        pv["host_decision"] = "keep_waiting"
        pv["wait_until_min"] = retry_at

        if receiver_cid:
            guest_label = _char_name(conn, pid) or "the visiting guest"
            # the receiver's own DECISION: kept as data (user 11-05)
            idle_engine._ledger(
                conn, receiver_cid, "kept_guest_waiting",
                {"guest": guest_label, "heard": "cried in the great hall",
                 "chose": "to finish his business before going down"},
                now_min=int(now_min))
        return "keep_waiting"

    # act == "snub"
    def _mut_snub(st):
        cur = st.get("player_visit")
        if isinstance(cur, dict) and cur.get("fort_id") == fort_id:
            cur["host_decided"] = True
            cur["host_decision"] = "snub"
            cur["host_snubbed"] = True

    save_arrivals_state(conn, _mut_snub)
    pv["host_decided"] = True
    pv["host_decision"] = "snub"
    pv["host_snubbed"] = True

    if receiver_cid:
        guest_label = _char_name(conn, pid) or "the visiting guest"
        idle_engine._ledger(
            conn, receiver_cid, "snubbed_guest",
            {"guest": guest_label, "heard": "cried in the great hall",
             "chose": "not to go down and receive them"},
            now_min=int(now_min))
    return "snub"


def _host_arrival_live_in_lane(rcid: str, key: str) -> bool:
    """True only while `key` for `rcid` is queued in RAM, actively in flight on
    the background mind slot, or waiting in `_results` for `apply_pending`.
    """
    from db import idle_engine, reaction_lane

    with reaction_lane._lock:
        if any(e.get("key") == key for e in reaction_lane._queue.get(rcid, ())):
            return True
        if any((r.get("entry") or {}).get("key") == key for r in reaction_lane._results):
            return True
        in_done = key in reaction_lane._done
    if in_done and idle_engine._slot_busy() and idle_engine._llm_inflight.get("cid") == rcid:
        return True
    return False


def _queue_host_decision(conn, pv, now_min) -> str:
    """Queue or run the host/receiver's 'host_arrival' reaction_lane decision."""
    from db import idle_engine, reaction_lane

    fort_id = str(pv.get("fort_id") or "")
    pid = _player_id(conn)
    if not fort_id or not pid:
        return "none"

    trav = _travelling_set(conn)
    locs = _live_locations(conn)
    rcid = str(pv.get("receiver_cid") or "")
    if not rcid or not _soul_at_fort(conn, rcid, fort_id, trav, locs):
        rcv = resolve_hall_receiver(conn, fort_id, int(now_min))
        pv["host_cid"] = str(rcv.get("host_cid") or "")
        pv["governor_cid"] = str(rcv.get("governor_cid") or "")
        pv["receiver_cid"] = str(rcv.get("receiver_cid") or "")
        pv["host_away_reason"] = str(rcv.get("host_away_reason") or "")
        rcid = pv["receiver_cid"]

        def _mut_rcv(st):
            cur = st.get("player_visit")
            if isinstance(cur, dict) and cur.get("fort_id") == fort_id:
                cur["host_cid"] = pv["host_cid"]
                cur["governor_cid"] = pv["governor_cid"]
                cur["receiver_cid"] = pv["receiver_cid"]
                cur["host_away_reason"] = pv["host_away_reason"]

        save_arrivals_state(conn, _mut_rcv)

    if not rcid:
        pv["host_decided"] = True
        pv["host_decision"] = "none"

        def _mut_none(st):
            cur = st.get("player_visit")
            if isinstance(cur, dict) and cur.get("fort_id") == fort_id:
                cur["host_decided"] = True
                cur["host_decision"] = "none"

        save_arrivals_state(conn, _mut_none)
        return "none"

    seq = int(pv.get("wait_count") or 0)
    arrived_min = int(pv.get("arrived_min") or 0)
    key = f"host_arrival|{fort_id}|{pid}|{arrived_min}|{seq}"

    if reaction_lane.model_available():
        if _host_arrival_live_in_lane(rcid, key):
            return "queued"
        if not reaction_lane.enriched(conn, rcid):
            try:
                idle_engine.enqueue_enrichment(conn, rcid, why="visiting lord cried in hall")
            except Exception as exc:
                print(f"[arrivals] enqueue_enrichment skipped for {rcid}: {exc}")
            return "enriching"

        with reaction_lane._lock:
            if key in reaction_lane._done:
                reaction_lane._done.discard(key)
                if int(reaction_lane._day.get("n") or 0) > 0:
                    reaction_lane._day["n"] = int(reaction_lane._day["n"]) - 1
            for qcid in list(reaction_lane._queue.keys()):
                kept = [e for e in reaction_lane._queue[qcid] if e.get("key") != key]
                if kept:
                    reaction_lane._queue[qcid] = kept
                else:
                    reaction_lane._queue.pop(qcid, None)
            reaction_lane._asked.pop(rcid, None)

        queued = reaction_lane.request(
            conn,
            rcid,
            "host_arrival",
            {
                "fort_id": fort_id,
                "pid": pid,
                "arrived_min": arrived_min,
                "host_cid": str(pv.get("host_cid") or ""),
                "host_away_reason": str(pv.get("host_away_reason") or ""),
                "seq": seq,
            },
            minute=int(now_min),
        )
        if queued:
            note = idle_engine._note(rcid)
            note["urge"] = max(int(note.get("urge") or 0), 10)
            return "queued"
        return "skipped"

    # Offline / SOVEREIGN_NO_LLM=1 deterministic rules path (zero canned speech).
    act = _rules_host_decision(conn, pv, pid)
    return _execute_host_decision(conn, pv, act, "", None, int(now_min))


def _build_host_arrival(conn, entry, now_min) -> dict | None:
    """Build the reaction_lane packet for 'host_arrival'."""
    from db import deeds, guests, reaction_lane

    payload = entry.get("payload") or {}
    fort_id = str(payload.get("fort_id") or "")
    pid = str(payload.get("pid") or _player_id(conn))
    receiver_cid = str(entry.get("cid") or "")

    pv = (guests.load_state(conn).get("player_visit") or None)
    if not isinstance(pv, dict) or pv.get("fort_id") != fort_id or pv.get("host_decided"):
        return None
    req_arr = int(payload.get("arrived_min") or 0)
    cur_arr = int(pv.get("arrived_min") or 0)
    if req_arr and cur_arr and req_arr != cur_arr:
        return None
    if not receiver_cid or not pid:
        return None

    namer = deeds.viewer_namer(conn, receiver_cid)
    crier_cid = str(pv.get("crier_cid") or "")
    if crier_cid:
        crier_shown = namer(crier_cid) or _char_name(conn, crier_cid) or "The herald"
    else:
        crier_shown = "One of the household" if pv.get("stand_in") else "The herald"

    place_name = _loc_name(conn, fort_id) or "this castle"
    visitor_shown = namer(pid) or _char_name(conn, pid) or "a visiting lord"
    style = _cried_style_of(conn, pid)
    visitor_style_line = f"They come as {style}." if style else ""
    bond_line = _bond_line_for(conn, receiver_cid, pid)
    party_n = int(pv.get("party_count") or 0)
    party_line = f"They ride with {party_n} in their company." if party_n > 0 else ""

    host_cid = str(pv.get("host_cid") or payload.get("host_cid") or "")
    away_raw = str(pv.get("host_away_reason") or payload.get("host_away_reason") or "")
    absence_line = ""
    if host_cid and receiver_cid != host_cid:
        lord_shown = namer(host_cid) or _char_name(conn, host_cid) or "The lord"
        if away_raw == "at_war":
            why_away = " at war"
        elif away_raw == "travelling":
            why_away = " on the road"
        else:
            why_away = ""
        absence_line = (
            f"{lord_shown}, lord of this castle, is away{why_away}, "
            f"and the guest is yours to receive in his stead."
        )

    raw_sit = _HOST_ARRIVAL_SITUATION.format(
        crier_shown=crier_shown,
        place_name=place_name,
        visitor_shown=visitor_shown,
        visitor_style_line=visitor_style_line,
        bond_line=bond_line,
        party_line=party_line,
        absence_line=absence_line,
    )
    sit_lines = [ln.strip() for ln in raw_sit.splitlines() if ln.strip()]
    sit_head = sit_lines[0]
    sit_body = "\n".join(sit_lines[1:])

    people_targets = [(pid, "the guest cried in the hall")]
    if host_cid and host_cid != receiver_cid:
        people_targets.append((host_cid, "lord of this castle"))
    people_block = _people_lines(conn, receiver_cid, people_targets)

    who_block = reaction_lane.who_you_are(conn, receiver_cid)
    sections = [
        ("WHO YOU ARE", who_block),
        ("THE PEOPLE IN IT", people_block),
        (sit_head, sit_body),
    ]
    user_msg = reaction_lane.compose(sections, _HOST_ARRIVAL_STANCES, _HOST_ARRIVAL_ACTS)
    return {
        "system": reaction_lane.SYSTEM,
        "user": user_msg,
        "stances": list(_HOST_ARRIVAL_STANCES),
        "acts": list(_HOST_ARRIVAL_ACTS),
        "nothing": "keep_waiting",
    }


def _apply_host_arrival(conn, entry, answer, live) -> str:
    """Apply the model's 'host_arrival' reaction_lane decision."""
    from db import drama_engine, guests

    payload = entry.get("payload") or {}
    fort_id = str(payload.get("fort_id") or "")
    pv = (guests.load_state(conn).get("player_visit") or None)
    if not isinstance(pv, dict) or pv.get("fort_id") != fort_id or pv.get("host_decided"):
        return "stale"
    req_arr = int(payload.get("arrived_min") or 0)
    cur_arr = int(pv.get("arrived_min") or 0)
    if req_arr and cur_arr and req_arr != cur_arr:
        return "stale"

    now_min = int((live or {}).get("now_min") or drama_engine.now_abs(conn) or 0)
    act = answer.get("act") or "keep_waiting"
    reasoning = answer.get("reasoning") or ""
    return _execute_host_decision(conn, pv, act, reasoning, live, now_min)


def _stale_host_arrival(conn, entry, now_min) -> None:
    from db import guests
    payload = entry.get("payload") or {}
    fort_id = str(payload.get("fort_id") or "")
    pv = (guests.load_state(conn).get("player_visit") or None)
    if isinstance(pv, dict) and pv.get("fort_id") == fort_id and not pv.get("host_decided"):
        req_arr = int(payload.get("arrived_min") or 0)
        cur_arr = int(pv.get("arrived_min") or 0)
        if req_arr and cur_arr and req_arr != cur_arr:
            return
        pid = _player_id(conn)
        act = _rules_host_decision(conn, pv, pid) if pid else "snub"
        _execute_host_decision(conn, pv, act, "", None, int(now_min))


# ---------------------------------------------------------------------------
# 3.7 on_hall_entry(conn, pid, room_id, now_min) & pump_visit
# ---------------------------------------------------------------------------

def on_hall_entry(conn, pid, room_id, now_min) -> dict:
    """Handle the player entering or standing in a Great Hall (A1 visited keep
    or A2 player's own seat).
    Returns {'cried_player': bool, 'cried_visitors': list[str]}.
    """
    import parley_session
    import tick_engine
    import world_clock
    from db import door_locks, guests, word

    out = {"cried_player": False, "cried_visitors": []}
    if conn is None or not pid:
        return out

    locs = _live_locations(conn)
    resolved_room = str(room_id or locs.get(pid) or "")
    check_player_departure(conn, str(pid), hint_room=resolved_room)
    if not resolved_room:
        return out

    now_i = int(now_min)
    is_night = bool(world_clock.household_night_at(now_i))
    barred = bool(door_locks.sitting_hall(resolved_room))

    # --- A1: Player inside visited NPC castle's Great Hall ---
    st = guests.load_state(conn)
    pv = st.get("player_visit")
    if (isinstance(pv, dict) and pv.get("interior_pending")      # (E5d review B2: he is in the fort's keep, built)
            and any(r[1] == resolved_room for r in _fort_room_rows(conn, str(pv.get("fort_id") or "")))):
        fill_pending_visit(conn, str(pv.get("fort_id")))
        st = guests.load_state(conn)
        pv = st.get("player_visit")
    if isinstance(pv, dict) and resolved_room == str(pv.get("great_hall_id") or ""):
        fort_id = str(pv.get("fort_id") or "")
        if not is_night and not barred:
            if not pv.get("hall_cried"):
                cry = _cry_arrival_safe(conn, fort_id, str(pid), now_i, kind="player")
                pv["hall_cried"] = True
                pv["cried_min"] = now_i
                pv["crier_cid"] = str(cry.get("crier_cid") or "")
                pv["stand_in"] = bool(cry.get("stand_in"))

                def _mut_cried(s):
                    cur = s.get("player_visit")
                    if isinstance(cur, dict) and cur.get("fort_id") == fort_id:
                        cur["hall_cried"] = True
                        cur["cried_min"] = now_i
                        cur["crier_cid"] = pv["crier_cid"]
                        cur["stand_in"] = pv["stand_in"]

                save_arrivals_state(conn, _mut_cried)
                out["cried_player"] = True
                _queue_host_decision(conn, pv, now_i)
            elif not pv.get("host_decided"):
                hdec = str(pv.get("host_decision") or "pending")
                if hdec == "pending" or (
                    hdec == "keep_waiting" and now_i >= int(pv.get("wait_until_min") or 0)
                ):
                    _queue_host_decision(conn, pv, now_i)
        elif is_night and not pv.get("hall_cried") and not pv.get("night_noted"):
            tick_engine.queue_ambient([
                "The great hall lies banked and quiet; the household has gone "
                "to its beds, and a guest chamber stands ready till morning."
            ])
            pv["night_noted"] = True

            def _mut_night(s):
                cur = s.get("player_visit")
                if isinstance(cur, dict) and cur.get("fort_id") == fort_id:
                    cur["night_noted"] = True

            save_arrivals_state(conn, _mut_night)

    # --- A2: Player entering/standing in his own seat's Great Hall ---
    seat_fort = word.seat_of(conn, str(pid)) or ""
    if seat_fort:
        _, player_hall_id = ensure_host_castle_interior(conn, seat_fort)
        if (
            player_hall_id
            and resolved_room == player_hall_id
            and not is_night
            and not barred
            and not parley_session.formal_live()
        ):
            st2 = guests.load_state(conn)
            arr_map = st2.get("court_arrivals") or {}
            trav = _travelling_set(conn)
            to_cry = []
            addressed_ids = []
            for aid in sorted(arr_map.keys()):
                rec = arr_map[aid]
                if not isinstance(rec, dict):
                    continue
                if rec.get("fort_id") != seat_fort or rec.get("state") != "pending":
                    continue
                vcid = str(rec.get("visitor_cid") or "")
                if _visitor_dealt_with(conn, vcid, str(pid), rec):
                    addressed_ids.append((aid, str(rec.get("word_ev_id") or "")))
                    continue
                if rec.get("cried_in_hall"):
                    continue
                if not _soul_at_fort(conn, vcid, seat_fort, trav, locs):
                    continue
                to_cry.append((aid, vcid, str(rec.get("kind") or "noble"), str(rec.get("word_ev_id") or ""), bool(rec.get("unannounced"))))

            if addressed_ids:
                def _mut_a2_addressed(s):
                    cmap = s.setdefault("court_arrivals", {})
                    for aid, _wev in addressed_ids:
                        cur = cmap.get(aid)
                        if isinstance(cur, dict) and cur.get("state") == "pending":
                            cur["state"] = "received"
                            if not cur.get("opinion_applied"):
                                cur["opinion_applied"] = True
                                cur["opinion_delta"] = 0

                save_arrivals_state(conn, _mut_a2_addressed)
                for _aid, wev in addressed_ids:
                    if wev:
                        try:
                            word._set_state(conn, wev, "delivered", by="addressed")
                        except Exception:
                            pass

            cried_ids = []
            for aid, vcid, vkind, wev, vunann in to_cry:
                _cry_arrival_safe(conn, seat_fort, vcid, now_i, kind=vkind, unannounced=vunann)
                cried_ids.append(aid)
                out["cried_visitors"].append(vcid)
                if wev:
                    try:
                        word._set_state(conn, wev, "delivered", by="hall")
                    except Exception:
                        pass

            if cried_ids:
                def _mut_a2_cried(s):
                    cmap = s.setdefault("court_arrivals", {})
                    for aid in cried_ids:
                        if aid in cmap and isinstance(cmap[aid], dict):
                            cmap[aid]["cried_in_hall"] = True

                save_arrivals_state(conn, _mut_a2_cried)

    return out


def pump_visit(conn, pid, now_min) -> dict:
    """Pulse hook for re-evaluating keep_waiting / hall state."""
    locs = _live_locations(conn)
    room_id = locs.get(pid) or ""
    return on_hall_entry(conn, pid, room_id, now_min)


def hall_lock():
    """The one lock the hall's cries are taken under. The client POSTs
    /api/arrivals/hall on the threshold and the same threshold wakes the idle
    pulse, which pumps the hall too: both read `cried_in_hall` / `hall_cried`
    before either writes it, so without this the herald cried one visitor twice.
    tick_engine's Kuzu guard is re-entrant and already serialises the tick's
    multi-statement work against background jobs."""
    import tick_engine
    return tick_engine.kuzu_guard()


def _reception_sig(st) -> str:
    """What the hall's reception would show, as a short string: the pending
    court arrivals and whether each has been cried, and the visit's host
    decision. The client re-reads /api/arrivals/state only when it moves."""
    parts = []
    cmap = st.get("court_arrivals") or {}
    for aid in sorted(cmap.keys()):
        rec = cmap[aid]
        if isinstance(rec, dict) and rec.get("state") == "pending":
            parts.append(f"{aid}:{1 if rec.get('cried_in_hall') else 0}")
    pv = st.get("player_visit")
    if isinstance(pv, dict) and pv.get("fort_id"):
        parts.append("pv:{}:{}:{}:{}".format(
            pv.get("fort_id"), 1 if pv.get("hall_cried") else 0,
            pv.get("host_decision") or "pending", 1 if pv.get("host_snubbed") else 0))
    return "|".join(parts)


def pulse_hook(conn, pid, now_min) -> str:
    """The idle pulse's one call into arrivals. Pumps the hall (pump_visit:
    the departure check, a keep_waiting host's next look, a pending visitor
    cried when the lord stands in his hall) ONLY when there is something to
    pump - a visit under way, or a court arrival not yet cried - so a quiet
    castle pays one GameState read a pulse. Returns `_reception_sig`."""
    if conn is None or not pid:
        return ""
    from db import guests
    st = guests.load_state(conn)
    pv = st.get("player_visit")
    busy = isinstance(pv, dict) and bool(pv.get("fort_id"))
    if not busy:
        for rec in (st.get("court_arrivals") or {}).values():
            if (isinstance(rec, dict) and rec.get("state") == "pending"
                    and not rec.get("cried_in_hall")):
                busy = True
                break
    if busy:
        with hall_lock():
            pump_visit(conn, pid, now_min)
        st = guests.load_state(conn)
    return _reception_sig(st)


# ---------------------------------------------------------------------------
# 3.8 kind_for_visit, place_quiet_arrival & on_visitor_arrival (Fixed Contract)
# ---------------------------------------------------------------------------

def _find_finance_mission(conn, mid: str) -> dict | None:
    if not mid:
        return None
    try:
        from db import finance_engine
        st = finance_engine._load_state(conn) or {}
        missions = st.get("missions") or []
        if isinstance(missions, list):
            return next(
                (m for m in missions if isinstance(m, dict) and str(m.get("id") or "") == str(mid)),
                None,
            )
    except Exception:
        pass
    return None


def _find_diplomacy_envoy(conn, mid: str, visitor_cid: str = "") -> dict | None:
    try:
        from db import diplomacy
        envoys = (diplomacy.load_state(conn) or {}).get("envoys") or {}
        if isinstance(envoys, dict):
            if mid and mid in envoys and isinstance(envoys[mid], dict):
                return envoys[mid]
            if visitor_cid:
                for ev in envoys.values():
                    if isinstance(ev, dict) and str(ev.get("envoy_cid") or "") == str(visitor_cid):
                        return ev
    except Exception:
        pass
    return None


def kind_for_visit(conn, v) -> str | None:
    """Classify a noble_travel visit dict into 'noble' | 'envoy' | 'guest' | 'seeker' | None.
    Returns None for guests.py rows (handled solely by guests.py), gate hedge
    knights, and covert unannounced spies.
    """
    if not isinstance(v, dict):
        return None
    from db import seekers

    mid = str(v.get("mission_id") or "")
    reason = str(v.get("reason") or "")
    if mid.startswith("guest_") or reason == "hedge_knight":
        return None
    if v.get("unannounced") is True or str(v.get("cover_kind") or "") == "unannounced":
        return None
    if reason == seekers.SEEK_REASON:
        return "seeker"
    if v.get("visit_id"):
        # A visit (db/visits.py) is a lord's own ride, never an envoy's: it
        # carries no mission_id, so the lookups below would not find one, but
        # name it plainly so a future mission_id cannot change what he is.
        return "noble"

    if mid:
        if _find_diplomacy_envoy(conn, mid) is not None:
            return "envoy"
        m = _find_finance_mission(conn, mid)
        if m is not None:
            mkind = str(m.get("kind") or "")
            if mkind == "embassy":
                return "envoy"
            if mkind == "spy_on_realm":
                ck = str(v.get("cover_kind") or m.get("cover_kind") or "")
                return ck if ck in ("seeker", "envoy", "guest", "noble") else None

    if reason in ("envoy", "embassy"):
        return "envoy"
    return "noble"


def _place_visitor_party_rooms(conn, cids, fort_id, now_min) -> str:
    """Place `cids` into `fort_id`'s Great Hall by day or their SLEEPS_AT guest
    bed at night. Returns `great_hall_id`.
    """
    import world_clock
    from db import guests, knights

    # An off-screen castle whose interior was never built is NOT built here: building
    # it staffs a whole household (45-60 souls), and every NPC visit in the realm passes
    # this door (world_fold_probe: +1,000 souls in 30 days). Its visitors stay where
    # noble_travel already put them, as on the base; the player's own arrival and any
    # castle already materialized are placed as before.
    if not (knights.keep_of_fort(conn, str(fort_id)) and _fort_room_rows(conn, str(fort_id))):
        return ""
    _, great_hall_id = ensure_host_castle_interior(conn, fort_id)
    is_night = bool(world_clock.household_night_at(int(now_min)))

    for c in cids:
        if not c or _is_unavailable_to_arrive(conn, c):
            continue
        placed = False
        if is_night:
            bed = _one(
                conn,
                "MATCH (ch:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) "
                "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1",
                {"c": str(c)},
            )
            if bed and bed[0] and (knights.fort_of_node(conn, str(bed[0])) or "") == str(fort_id):
                _place_char_in_room(conn, str(c), str(bed[0]))
                placed = True
        elif great_hall_id:
            _place_char_in_room(conn, str(c), great_hall_id)
            placed = True

        if not placed:
            if great_hall_id and not is_night:
                _place_char_in_room(conn, str(c), great_hall_id)
            else:
                try:
                    troom = guests._place_in_character_locations(conn, str(c), str(fort_id))
                    if troom:
                        _place_char_in_room(conn, str(c), str(troom))
                except Exception:
                    if great_hall_id:
                        _place_char_in_room(conn, str(c), great_hall_id)

    return great_hall_id


def place_quiet_arrival(conn, v, fort_id) -> None:
    """Place a covert spy quietly into `fort_id` with zero cry, word, or court_arrivals row."""
    if conn is None or not isinstance(v, dict) or not fort_id:
        return
    mid = str(v.get("mission_id") or "")
    reason = str(v.get("reason") or "")
    if mid.startswith("guest_") or reason == "hedge_knight":
        return
    leader = str(v.get("leader") or "")
    if not leader:
        return
    from db import drama_engine
    now_min = int(drama_engine.now_abs(conn) or 0)
    _place_visitor_party_rooms(conn, [leader], str(fort_id), now_min)


def _reason_label_for(kind: str, reason: str, sender_name: str) -> str:
    if kind == "seeker":
        return "Seeking service"
    if kind == "envoy":
        return f"Envoy of {sender_name}" if sender_name else "Foreign envoy"
    if kind == "guest":
        return "Invited guest"
    if reason == "visit_liege":
        return "Visiting his liege"
    if reason == "visit_vassal":
        return "Visiting his vassal"
    if reason in ("visit_kin", "kin"):
        return "Visiting kin"
    return "Visiting the court"


def _unannounced_visit(conn, row) -> bool:
    """Is this lodging row a visit (db/visits.py) whose guest rode in with no
    word sent ahead?"""
    try:
        vid = (row or {}).get("visit_id")
        if not vid:
            return False
        from db import visits
        rec = visits.get(conn, vid)
        return bool(rec and rec.get("unannounced"))
    except Exception:
        return False


def _steward_arrival_facts(conn, visitor_cid: str, kind: str, sender_cid: str,
                           unannounced: bool = False) -> list[str]:
    from db import word
    vtok = word.tok(visitor_cid)
    if unannounced and kind == "noble":
        return [
            f"{vtok} has ridden in with no word sent ahead and been lodged in the keep "
            "awaiting your reception."
        ]
    if kind == "seeker":
        return [
            f"{vtok} has come through the gate seeking service in your household and waits upon your pleasure in the keep."
        ]
    if kind == "envoy":
        if sender_cid:
            return [
                f"{vtok} has ridden in as envoy of {word.tok(sender_cid)} and taken guest quarters in the keep awaiting audience."
            ]
        return [
            f"{vtok} has ridden in as an envoy and taken guest quarters in the keep awaiting audience."
        ]
    if kind == "guest":
        return [
            f"{vtok} has ridden in through the gate as an invited guest and been shown to chambers in the keep."
        ]
    return [
        f"{vtok} has ridden in to visit your court and been lodged in the keep awaiting your reception."
    ]


def on_visitor_arrival(conn, visitor_cid, fort_id, now_min, *, kind) -> None:
    """Fixed Cross-Part Interface Contract: handle an NPC visitor arriving at `fort_id`."""
    if conn is None or not visitor_cid or not fort_id:
        return
    if kind not in ("noble", "envoy", "guest", "seeker"):
        return
    visitor_cid = str(visitor_cid)
    fort_id = str(fort_id)
    if _is_unavailable_to_arrive(conn, visitor_cid):
        return

    import parley_session
    import world_clock
    from db import door_locks, guests, seekers, word

    now_i = int(now_min)
    today_ord = now_i // 1440 if now_i > 0 else int(guests._today_ord(conn))

    visits = _load_visits_safe(conn)
    v = next(
        (
            row for row in reversed(visits)
            if isinstance(row, dict)
            and str(row.get("leader") or "") == visitor_cid
            and str(row.get("dest") or "") == fort_id
        ),
        None,
    )

    gst = guests.load_state(conn)
    gmap = gst.get("guests") or {}
    grow = next(
        (
            row for row in gmap.values()
            if isinstance(row, dict)
            and str(row.get("cid") or "") == visitor_cid
            and str(row.get("host_fort_id") or "") == fort_id
            and str(row.get("status") or "") not in ("closed", "cancelled", "refused")
        ),
        None,
    )

    unannounced = _unannounced_visit(conn, v)
    mid = str((v or {}).get("mission_id") or (grow or {}).get("mission_id") or "")
    raw_reason = str((grow or {}).get("reason") or (v or {}).get("reason") or "")
    event_id = str((grow or {}).get("event_id") or "")

    # Gate hedge knight guard: knights_make owns gate knight offers exclusively.
    if (
        raw_reason == "hedge_knight"
        or mid.startswith("guest_knight_offer:")
        or event_id.startswith("knight_offer:")
    ):
        return

    # Epic C spy_on_realm / unannounced guard.
    fmission = _find_finance_mission(conn, mid) if mid else None
    if fmission is None:
        # Also scan active spy_on_realm / embassy missions by officer_cid in case mid was omitted.
        try:
            from db import finance_engine
            for cand_m in ((finance_engine._load_state(conn) or {}).get("missions") or []):
                if (
                    isinstance(cand_m, dict)
                    and str(cand_m.get("officer_cid") or "") == visitor_cid
                    and str(cand_m.get("state") or "active") not in ("done", "closed", "cancelled", "recalled")
                ):
                    fmission = cand_m
                    if not mid:
                        mid = str(cand_m.get("id") or "")
                    break
        except Exception:
            fmission = None

    if (v or {}).get("unannounced") is True or str((v or {}).get("cover_kind") or "") == "unannounced":
        _place_visitor_party_rooms(conn, [visitor_cid], fort_id, now_i)
        return

    effective_kind = str(kind)
    sender_cid = ""
    reason = raw_reason

    if fmission is not None and str(fmission.get("kind") or "") == "spy_on_realm":
        cover_kind = str((v or {}).get("cover_kind") or fmission.get("cover_kind") or "")
        if cover_kind not in ("seeker", "envoy", "guest", "noble"):
            _place_visitor_party_rooms(conn, [visitor_cid], fort_id, now_i)
            return
        effective_kind = cover_kind
        sender_cid = str((v or {}).get("cover_sender_cid") or fmission.get("cover_sender_cid") or "")
        reason = str((v or {}).get("cover_reason") or fmission.get("cover_reason") or cover_kind)
    else:
        denvoy = _find_diplomacy_envoy(conn, mid, visitor_cid=visitor_cid)
        if denvoy is not None:
            sender_cid = str(denvoy.get("from_ruler") or denvoy.get("sender_cid") or "")
        elif fmission is not None and str(fmission.get("kind") or "") == "embassy":
            sender_cid = str(fmission.get("ruler_cid") or fmission.get("sender_cid") or _player_id(conn))
        elif (v or {}).get("sender_cid"):
            sender_cid = str(v["sender_cid"])

    raw_companions = list((v or {}).get("companions") or [])
    named_companions = [
        str(c) for c in raw_companions
        if c and str(c) != visitor_cid and not _is_unavailable_to_arrive(conn, str(c))
    ]
    party_list = [visitor_cid] + named_companions

    # Live room placement (day: Great Hall; night: SLEEPS_AT bed).
    great_hall_id = _place_visitor_party_rooms(conn, party_list, fort_id, now_i)

    pid = _player_id(conn)
    player_seat = word.seat_of(conn, pid) or "" if pid else ""
    locs = _live_locations(conn)
    player_room = str(locs.get(pid) or "") if pid else ""

    # --- NPC Court Parity (fort_id != player_seat) ---
    if not pid or fort_id != player_seat:
        if (
            pid
            and great_hall_id
            and player_room == great_hall_id
            and not world_clock.household_night_at(now_i)
            and not door_locks.sitting_hall(great_hall_id)
        ):
            _cry_arrival_safe(conn, fort_id, visitor_cid, now_i, kind=effective_kind,
                                unannounced=unannounced)
        return

    # --- Player's Own Court (fort_id == player_seat) ---
    raw_depart = 0
    if grow is not None and grow.get("event_day_ord"):
        raw_depart = int(grow["event_day_ord"]) + 1
    elif v is not None and v.get("depart_day"):
        raw_depart = int(v["depart_day"])

    if effective_kind == "seeker":
        season_cap = today_ord + int(seekers.SEASON_DAYS)
        depart_day = season_cap if (raw_depart <= 0 or raw_depart > season_cap) else raw_depart
    else:
        depart_day = raw_depart if raw_depart > today_ord else (today_ord + 4)

    sender_name = _char_name(conn, sender_cid) if sender_cid else ""
    reason_label = _reason_label_for(effective_kind, reason, sender_name)
    at_seat = lord_currently_at_seat(conn, pid)
    arr_id = f"arr|{visitor_cid}|{today_ord}"

    existing = (gst.get("court_arrivals") or {}).get(arr_id)
    already_cried = bool(existing and existing.get("cried_in_hall"))
    already_word = str((existing or {}).get("word_ev_id") or "")

    in_hall_awake = bool(
        great_hall_id
        and player_room == great_hall_id
        and not world_clock.household_night_at(now_i)
        and not door_locks.sitting_hall(great_hall_id)
        and not parley_session.formal_live()
    )

    cried_now = False
    word_ev_id = already_word
    if in_hall_awake:
        if not already_cried:
            _cry_arrival_safe(conn, fort_id, visitor_cid, now_i, kind=effective_kind,
                                unannounced=unannounced)
            cried_now = True
    else:
        if not already_cried and not already_word:
            # Pass room_id=None when player_room == great_hall_id (e.g. asleep or in formal
            # sitting in the hall) so word.send_word:631 does not drop the steward's report.
            steward_room_arg = (
                great_hall_id if (great_hall_id and player_room != great_hall_id) else None
            )
            try:
                ev_id = word.send_word(
                    conn,
                    facts=_steward_arrival_facts(conn, visitor_cid, effective_kind, sender_cid,
                                                 unannounced=unannounced),
                    subjects=list(party_list),
                    origin_id=fort_id,
                    scope=word.HOUSEHOLD,
                    kind="guest_arrived" if effective_kind == "guest" else "visitor_arrived",
                    bearer=word.steward_of(conn, fort_id),
                    room_id=steward_room_arg,
                    at_minute=now_i,
                    until=int(depart_day) * 1440,
                )
                word_ev_id = str(ev_id or "")
            except Exception as exc:
                print(f"[arrivals] word.send_word skipped for {visitor_cid}: {exc}")

    def _upsert_arrival(s):
        if not s.get("arrivals_cursor_day"):
            s["arrivals_cursor_day"] = int(today_ord)
        cmap = s.setdefault("court_arrivals", {})
        prev = cmap.get(arr_id)
        if isinstance(prev, dict):
            prev["party_cids"] = list(party_list)
            prev["kind"] = effective_kind
            prev["reason"] = reason
            prev["reason_label"] = reason_label
            prev["sender_cid"] = sender_cid
            prev["mission_id"] = mid
            if unannounced:
                prev["unannounced"] = True
            prev["depart_day"] = int(depart_day)
            if cried_now:
                prev["cried_in_hall"] = True
            if word_ev_id and not prev.get("word_ev_id"):
                prev["word_ev_id"] = word_ev_id
            if at_seat and not prev.get("lord_at_seat_since_min"):
                prev["lord_at_seat_since_min"] = now_i
        else:
            cmap[arr_id] = {
                "id": arr_id,
                "visitor_cid": visitor_cid,
                "party_cids": list(party_list),
                "fort_id": fort_id,
                "kind": effective_kind,
                "reason": reason,
                "reason_label": reason_label,
                "sender_cid": sender_cid,
                "mission_id": mid,
                "unannounced": bool(unannounced),
                "arrived_min": now_i,
                "arrive_day": int(today_ord),
                "depart_day": int(depart_day),
                "cried_in_hall": bool(already_cried or cried_now),
                "word_ev_id": word_ev_id,
                "state": "pending",
                "resolved_min": 0,
                "lord_at_seat_since_min": now_i if at_seat else 0,
                "lord_present_accum_min": 0,
                "opinion_applied": False,
                "opinion_delta": 0,
                "snubbed": False,
            }

    save_arrivals_state(conn, _upsert_arrival)


# ---------------------------------------------------------------------------
# 3.9 receive_visitor & delegate_visitor
# ---------------------------------------------------------------------------

def _visitor_purpose_clause(conn, pid: str, rec: dict) -> str:
    from db import name_knowledge

    kind = str(rec.get("kind") or "noble")
    if kind == "guest":
        return "as a guest he invited"
    if kind == "seeker":
        return "seeking service"
    if kind == "envoy":
        scid = str(rec.get("sender_cid") or "")
        if scid:
            sraw = _char_name(conn, scid)
            srow = _one(
                conn,
                "MATCH (c:Character {id: $c}) RETURN c.roles, c.gender, coalesce(c.is_noble, false)",
                {"c": scid},
            )
            pinfo = name_knowledge.perceived_npc(
                conn,
                pid,
                scid,
                sraw or "a foreign lord",
                roles=list(srow[0] or []) if srow else None,
                gender=(srow[1] if srow else None),
                is_noble=bool(srow[2]) if srow else True,
            )
            sender_shown = str(pinfo.get("name") or sraw or "a foreign lord")
            return f"as envoy of {sender_shown}"
        return "as an envoy"
    return "to visit him"


def receive_visitor(conn, pid, arrival_id, now_min) -> dict:
    """Receive a pending court visitor in the Great Hall: co-locate into the hall,
    grant herald KNOWS_NAME + face-to-face HAS_MET, apply +4/+1 OPINION_OF,
    mark steward word delivered, and open audience parley.
    """
    import mainref
    import parley_session
    import world_clock
    from db import (
        acquaintance,
        door_locks,
        drama_engine,
        guests,
        idle_engine,
        name_knowledge,
        word,
    )

    if conn is None or not pid or not arrival_id:
        return {"ok": False, "status": 400, "error": "Missing arrival_id."}
    if parley_session.formal_live():
        return {"ok": False, "status": 409, "error": "A formal sitting holds the hall."}

    seat_fort = word.seat_of(conn, str(pid)) or ""
    st = guests.load_state(conn)
    rec = (st.get("court_arrivals") or {}).get(str(arrival_id))
    if not isinstance(rec, dict) or rec.get("fort_id") != seat_fort:
        return {"ok": False, "status": 400, "error": "Unknown court arrival."}
    if rec.get("state") != "pending":
        return {"ok": False, "status": 409, "error": "Visitor has already been addressed."}

    visitor_cid = str(rec.get("visitor_cid") or "")
    if _visitor_dealt_with(conn, visitor_cid, str(pid), rec):
        def _mut_already(s):
            cur = (s.get("court_arrivals") or {}).get(str(arrival_id))
            if isinstance(cur, dict) and cur.get("state") == "pending":
                cur["state"] = "received"
                if not cur.get("opinion_applied"):
                    cur["opinion_applied"] = True
                    cur["opinion_delta"] = 0

        save_arrivals_state(conn, _mut_already)
        return {"ok": False, "status": 409, "error": "Visitor has already been addressed."}
    trav = _travelling_set(conn)
    locs = _live_locations(conn)
    if not _soul_at_fort(conn, visitor_cid, seat_fort, trav, locs):
        return {"ok": False, "status": 409, "error": "Visitor is no longer present."}

    _, great_hall_id = ensure_host_castle_interior(conn, seat_fort)
    now_i = int(now_min)

    m = mainref.live_main()
    if m is not None:
        mlocs = getattr(m, "character_locations", None) or {}
        proom = mlocs.get(str(pid))
        if proom:
            if great_hall_id and str(proom) != great_hall_id:
                return {"ok": False, "status": 400, "error": "You must stand in the Great Hall to receive visitors."}
            if world_clock.household_night_at(now_i):
                return {"ok": False, "status": 409, "error": "The household has retired for the night."}
            if great_hall_id and door_locks.sitting_hall(great_hall_id):
                return {"ok": False, "status": 409, "error": "The Great Hall is closed for a sitting."}

    companions = [
        str(c) for c in (rec.get("party_cids") or [])
        if c and str(c) != visitor_cid and _soul_at_fort(conn, str(c), seat_fort, trav, locs)
    ][:2]
    admitted = [visitor_cid] + companions

    if great_hall_id:
        for c in admitted:
            _place_char_in_room(conn, c, great_hall_id)

    for c in admitted:
        name_knowledge.ensure_knows_name(conn, str(pid), c, "herald", now_i)
        acquaintance.ensure_has_met(conn, str(pid), c)
    # A guest of a visit (db/visits.py) received by the lord has SPOKEN with him:
    # HAS_MET alone never takes an idle turn (idle_engine.priority_queue).
    try:
        from db import visits as _visits_rc
        _visits_rc.on_received(conn, str(pid), visitor_cid, "lord", now_i)
    except Exception as _vx:
        print(f"[arrivals] visit reception not recorded: {_vx}")

    wev = str(rec.get("word_ev_id") or "")
    if wev:
        try:
            word._set_state(conn, wev, "delivered", by="hall")
        except Exception:
            pass

    arrived_min = int(rec.get("arrived_min") or now_i)
    seat_since = int(rec.get("lord_at_seat_since_min") or arrived_min)
    ref_min = max(arrived_min, seat_since)
    is_prompt = (now_i - ref_min) <= PROMPT_RECEPTION_WINDOW_MIN
    delta = PROMPT_RECEPTION_OPINION if is_prompt else LATE_RECEPTION_OPINION

    drama_engine._bump_edge(conn, visitor_cid, str(pid), "OPINION_OF", delta)

    def _mut_receive(s):
        cmap = s.setdefault("court_arrivals", {})
        cur = cmap.get(str(arrival_id))
        if isinstance(cur, dict):
            cur["state"] = "received"
            cur["resolved_min"] = now_i
            cur["cried_in_hall"] = True
            cur["opinion_applied"] = True
            cur["opinion_delta"] = delta

    save_arrivals_state(conn, _mut_receive)

    wait_clause = (
        " the moment you were cried in"
        if is_prompt
        else " after you had been kept waiting in the hall"
    )
    purpose = _visitor_purpose_clause(conn, str(pid), rec)
    audience_why = _VISITOR_AUDIENCE_WHY.format(wait_clause=wait_clause, purpose=purpose)

    true_name = _char_name(conn, visitor_cid) or "a visitor"
    vrow = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.roles, c.gender, coalesce(c.is_noble, false)",
        {"c": visitor_cid},
    )
    pinfo = name_knowledge.perceived_npc(
        conn,
        str(pid),
        visitor_cid,
        true_name,
        roles=list(vrow[0] or []) if vrow else None,
        gender=(vrow[1] if vrow else None),
        is_noble=bool(vrow[2]) if vrow else False,
    )
    shown_name = str(pinfo.get("name") or true_name)
    lord_name = _char_name(conn, str(pid)) or "the lord"
    narration = f"You call {shown_name} forward before the dais."
    caption = f"*{lord_name} calls {true_name} forward before the dais in the great hall.*"

    opener_turn = False
    roster_payload = []
    chip_payload = None
    if m is not None:
        try:
            prev_members = list(getattr(m, "active_parley_members", None) or ())
            if prev_members:
                if hasattr(m, "post_parley_leave"):
                    m.post_parley_leave()
                else:
                    if hasattr(m, "close_scene_memories"):
                        m.close_scene_memories(tag="leave")
                    elif hasattr(m, "check_and_summarize_leavers"):
                        m.check_and_summarize_leavers([])
                    if hasattr(m, "fire_reckoning"):
                        m.fire_reckoning(tag="reckoning/leave")
                    for prev_cid in prev_members:
                        if prev_cid and str(prev_cid) != str(pid):
                            try:
                                idle_engine.on_parley_exit(
                                    str(prev_cid), now_i, how="the lord took his leave"
                                )
                            except Exception:
                                pass
                    if hasattr(m, "_clear_parley_state"):
                        m._clear_parley_state()
                    if hasattr(m, "_drop_pending_bid"):
                        m._drop_pending_bid("the talk is over")
            else:
                if hasattr(m, "_clear_parley_state"):
                    m._clear_parley_state()
                if hasattr(m, "_drop_pending_bid"):
                    m._drop_pending_bid("a visitor was called forward")

            for attr in (
                "session_history",
                "witnessed_history",
                "summarized_characters",
                "bed_rolled_with",
                "intimacy_begun_with",
                "challenge_rolls",
                "parley_deferred_walks",
                "scene_bracket_deltas",
                "scene_participants",
            ):
                box = getattr(m, attr, None)
                if hasattr(box, "clear"):
                    box.clear()
            if hasattr(m, "last_reckoned_idx"):
                m.last_reckoned_idx = 0
            if hasattr(m, "scene_talk_minutes"):
                m.scene_talk_minutes = 0
            if hasattr(m, "scene_talk_exchanges"):
                m.scene_talk_exchanges = 0
            if hasattr(m, "scene_pending_note"):
                m.scene_pending_note = None
        except Exception as exc:
            print(f"[arrivals] prior parley close skipped for {visitor_cid}: {exc}")

    try:
        from db import sneak_state
        sneak_state.clear_sneaking(conn, str(pid), reason="parley")
    except Exception:
        pass
    try:
        name_knowledge.unmask("parley")
    except Exception:
        pass
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")

    if m is not None:
        try:
            m.active_parley_members.add(str(pid))
            # Her business is her entry reason (PLAN_opener N11): the wait and the
            # errand reached only the retired opening writer before 11-30.
            m._admit_to_parley(visitor_cid, why=audience_why.strip().rstrip("."))
            for comp_cid in companions:
                m._admit_to_parley(
                    comp_cid,
                    why="you attend your leader before the lord's dais in the great hall",
                )
            m._file_entry_lines(
                [(lord_name, caption)],
                [{"id": c} for c in m.active_parley_members if c != str(pid)],
            )
            # Her first word is her own turn: the client asks for it at once.
            if hasattr(m, "_note_seek_opener"):
                m._note_seek_opener(visitor_cid)
            opener_turn = True
            if hasattr(m, "parley_roster_payload"):
                roster_payload = m.parley_roster_payload(str(pid))
            if hasattr(m, "chip_menu_payload"):
                chip_payload = m.chip_menu_payload(str(pid))
        except Exception as exc:
            print(f"[arrivals] live parley open skipped for {visitor_cid}: {exc}")

    return {
        "ok": True,
        "arrival_id": str(arrival_id),
        "visitor_cid": visitor_cid,
        "opinion_delta": delta,
        "prompt": is_prompt,
        "partner": {"id": visitor_cid, "name": shown_name},
        "narration": narration,
        "speech": None,
        "opener_turn": opener_turn,
        "roster": roster_payload,
        "chip_menu": chip_payload,
    }


def lord_span_open(conn) -> bool:
    """A Span is open (or its skip is running): the lord is not in the hall to
    receive anyone. Never raises."""
    try:
        from db import span_engine
        if span_engine.is_open(conn):
            return True
    except Exception as exc:
        print(f"[arrivals] span read skipped: {exc}")
    try:
        from db import needs
        return bool(getattr(needs, "SPAN_SUSPEND", False))
    except Exception:
        return False


def hall_receives_for_absent_lord(conn, pid, visitor_cid, now_min) -> str:
    """The lord could not be in his hall (away from his seat, or a Span is open)
    when an agreed guest arrived: the hall receiver (resolve_hall_receiver: his
    governor, spouse, heir or steward) receives him, so the stay's ledger names
    a receiver and the verdict is not charged for 'no one'; and the court
    arrival is closed at no regard cost, because the ignored/snub timer must not
    run for a lord who could not be there. A lord at home who then simply
    ignores a guest still earns the snub (this is not called for him). -> the
    receiver's cid, or '' when nothing was done. Never raises."""
    try:
        from db import word
        pid = str(pid or "")
        visitor_cid = str(visitor_cid or "")
        seat_fort = word.seat_of(conn, pid) or ""
        if not (pid and visitor_cid and seat_fort):
            return ""
        now_i = int(now_min)
        recv = str(resolve_hall_receiver(conn, seat_fort, now_i).get("receiver_cid") or "")
        if not recv or recv == pid:
            # a lord shut in a Span is still AT his fort, so the hall receiver
            # resolves to himself: his steward holds the hall for him then
            recv = str(word.steward_of(conn, seat_fort) or "")
        from db import guests as _guests_hr
        st = _guests_hr.load_state(conn)
        arr = next((r for r in (st.get("court_arrivals") or {}).values()
                    if isinstance(r, dict) and r.get("state") == "pending"
                    and r.get("fort_id") == seat_fort
                    and str(r.get("visitor_cid") or "") == visitor_cid), None)
        if arr is not None:
            aid = str(arr.get("id") or "")
            wev = str(arr.get("word_ev_id") or "")

            def _mut_hall(s):
                cur = (s.get("court_arrivals") or {}).get(aid)
                if isinstance(cur, dict) and cur.get("state") == "pending":
                    cur["state"] = "delegated"
                    cur["resolved_min"] = now_i
                    cur["opinion_applied"] = True
                    cur["opinion_delta"] = 0

            save_arrivals_state(conn, _mut_hall)
            if wev:
                try:
                    word._set_state(conn, wev, "delivered", by="hall_receiver")
                except Exception:
                    pass
        from db import visits as _visits_hr
        _visits_hr.on_received(conn, pid, visitor_cid, "steward", now_i)
        return recv or "steward"
    except Exception as exc:
        print(f"[arrivals] hall receiver for the absent lord skipped: {exc}")
        return ""


def delegate_visitor(conn, pid, arrival_id, now_min) -> dict:
    """Delegate a pending court visitor to the steward ('Leave to the steward').
    Applies -2 OPINION_OF for titled rulers or envoys when the lord is at his seat;
    0 for commoners, non-ruler guests, and seekers.
    """
    from db import drama_engine, guests, lieges, word

    if conn is None or not pid or not arrival_id:
        return {"ok": False, "status": 400, "error": "Missing arrival_id."}

    seat_fort = word.seat_of(conn, str(pid)) or ""
    st = guests.load_state(conn)
    rec = (st.get("court_arrivals") or {}).get(str(arrival_id))
    if not isinstance(rec, dict) or rec.get("fort_id") != seat_fort:
        return {"ok": False, "status": 400, "error": "Unknown court arrival."}
    if rec.get("state") != "pending":
        return {"ok": False, "status": 409, "error": "Visitor has already been addressed."}

    visitor_cid = str(rec.get("visitor_cid") or "")
    if _visitor_dealt_with(conn, visitor_cid, str(pid), rec):
        def _mut_del_already(s):
            cur = (s.get("court_arrivals") or {}).get(str(arrival_id))
            if isinstance(cur, dict) and cur.get("state") == "pending":
                cur["state"] = "received"
                if not cur.get("opinion_applied"):
                    cur["opinion_applied"] = True
                    cur["opinion_delta"] = 0

        save_arrivals_state(conn, _mut_del_already)
        return {"ok": False, "status": 409, "error": "Visitor has already been addressed."}
    now_i = int(now_min)

    wev = str(rec.get("word_ev_id") or "")
    if wev:
        try:
            word._set_state(conn, wev, "delivered", by="steward_delegated")
        except Exception:
            pass

    titled_or_envoy = bool(
        lieges.is_ruler(conn, visitor_cid) or str(rec.get("kind") or "") == "envoy"
    )
    delta = (
        DELEGATED_OPINION_TITLED
        if (titled_or_envoy and lord_currently_at_seat(conn, str(pid)))
        else DELEGATED_OPINION_COMMON
    )
    if delta != 0 and _is_alive(conn, visitor_cid):
        drama_engine._bump_edge(conn, visitor_cid, str(pid), "OPINION_OF", delta)
    try:
        from db import visits as _visits_dg
        _visits_dg.on_received(conn, str(pid), visitor_cid, "steward", now_i)
        if delta != 0:
            _visits_dg.on_slight(conn, visitor_cid, str(pid), "delegated", delta, now_i)
    except Exception as _vx:
        print(f"[arrivals] visit delegation not recorded: {_vx}")

    def _mut_delegate(s):
        cmap = s.setdefault("court_arrivals", {})
        cur = cmap.get(str(arrival_id))
        if isinstance(cur, dict):
            cur["state"] = "delegated"
            cur["resolved_min"] = now_i
            cur["opinion_applied"] = True
            cur["opinion_delta"] = delta

    save_arrivals_state(conn, _mut_delegate)
    return {
        "ok": True,
        "arrival_id": str(arrival_id),
        "visitor_cid": visitor_cid,
        "opinion_delta": delta,
    }


# ---------------------------------------------------------------------------
# 3.10 daily_sweep & on_visitor_departure (Catch-up Equivalent)
# ---------------------------------------------------------------------------

def _in_service_of_lord(conn, cid: str, pid: str) -> bool:
    if not cid or not pid:
        return False
    from db import herald, household_roles, knights, word

    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) "
        "RETURN coalesce(c.council_of, ''), coalesce(c.serves_cid, ''), "
        "c.roles, coalesce(c.home_id, '')",
        {"c": str(cid)},
    )
    if not row:
        return False
    council_of, serves_cid, roles, home_id = (
        str(row[0] or ""),
        str(row[1] or ""),
        list(row[2] or []),
        str(row[3] or ""),
    )
    if council_of == str(pid) or serves_cid == str(pid):
        return True
    if herald.herald_of(conn, str(pid)) == str(cid):
        return True
    has_household_role = (
        "Household Knight" in roles
        or "Household" in roles
        or "Herald" in roles
        or any(r in household_roles.HOUSEHOLD_ROLE_TITLES for r in roles)
    )
    if not has_household_role and not serves_cid:
        return False
    seat_fort = word.seat_of(conn, str(pid)) or ""
    if not seat_fort:
        return False
    if has_household_role and home_id and (knights.fort_of_node(conn, home_id) or "") == seat_fort:
        return True
    if serves_cid:
        srow = _one(
            conn,
            "MATCH (s:Character {id: $s}) RETURN coalesce(s.home_id, ''), coalesce(s.council_of, '')",
            {"s": serves_cid},
        )
        if srow:
            shome, scouncil = str(srow[0] or ""), str(srow[1] or "")
            if scouncil == str(pid) or (shome and (knights.fort_of_node(conn, shome) or "") == seat_fort):
                return True
        sbed = _one(
            conn,
            "MATCH (s:Character {id: $s})-[:SLEEPS_AT]->(b:LocationNode) RETURN b.id ORDER BY b.id LIMIT 1",
            {"s": serves_cid},
        )
        if sbed and sbed[0] and (knights.fort_of_node(conn, str(sbed[0])) or "") == seat_fort:
            return True
    return False


def _visitor_dealt_with(conn, cid: str, pid: str, rec: dict | None = None) -> bool:
    """True when `cid` has been dealt with by ANY door (hired into any post,
    refused, granted or refused guest-right, turned out, or settled/resolved).
    """
    if not cid or not pid:
        return False
    cid_s, pid_s = str(cid), str(pid)
    if _in_service_of_lord(conn, cid_s, pid_s):
        return True
    arrive_day = int((rec or {}).get("arrive_day") or 0)
    try:
        from db import finance_engine

        st = finance_engine._load_state(conn) or {}
        srec = (st.get("seekers") or {}).get(cid_s)
        if isinstance(srec, dict):
            if bool(srec.get("resolved")) or bool(srec.get("settled")):
                return True
            if str(srec.get("phase") or "") in ("resolved", "settled", "riding"):
                return True
            shost = str(srec.get("host") or "")
            if shost and shost != pid_s:
                return True
            if str(srec.get("offer_state") or "") in (
                "asking_guest_right",
                "guest_right",
                "turned_out",
            ):
                return True
            if shost == pid_s and int(srec.get("refused_day") or 0) >= max(1, arrive_day):
                return True
    except Exception:
        pass
    try:
        from db import knights_make

        _data, make = knights_make._load_make_state(conn)
        orec = (make.get("offers") or {}).get(cid_s)
        if isinstance(orec, dict) and str(orec.get("lord_id") or "") == pid_s:
            if bool(orec.get("guest_right")):
                return True
            if str(orec.get("state") or "") in (
                "taken",
                "declined",
                "declined_under_guest_right",
                "asking_guest_right",
                "sent_off",
                "departed",
                "closed",
            ):
                return True
    except Exception:
        pass
    return False


def daily_sweep(conn, today_ord) -> None:
    """Catch-up equivalent daily sweep across court_arrivals.
    Steps day-by-day from arrivals_cursor_day + 1 .. today_ord without reading
    transient character_locations so 7 single-day calls == 1 seven-day jump.
    """
    if conn is None:
        return
    from db import drama_engine, guests, idle_engine, word

    pid = _player_id(conn)
    if pid:
        check_player_departure(conn, pid)

    today_i = int(today_ord)
    st = guests.load_state(conn)
    cur = int(st.get("arrivals_cursor_day") or 0)
    if cur >= today_i:
        return

    cmap_init = st.get("court_arrivals") or {}
    if cur <= 0:
        if cmap_init:
            min_arr = min(
                int(r.get("arrive_day") or today_i)
                for r in cmap_init.values()
                if isinstance(r, dict)
            )
            start_day = min(today_i, min_arr + 1)
        else:
            start_day = today_i
    else:
        start_day = cur + 1

    seat_fort = word.seat_of(conn, pid) or "" if pid else ""
    at_seat = lord_currently_at_seat(conn, pid) if pid else False
    # A lord in a Span is at his seat but cannot receive anyone: no snub time
    # accrues for guests who waited through it.
    if at_seat and lord_span_open(conn):
        at_seat = False
    lord_name = _char_name(conn, pid) or "the lord" if pid else "the lord"
    trav = _travelling_set(conn)

    side_effects = []  # (visitor_cid, delta, mem_text, mem_min)
    delivered_words = []

    def _mut_sweep(s):
        cmap = s.setdefault("court_arrivals", {})
        for d in range(start_day, today_i + 1):
            for aid in sorted(cmap.keys()):
                rec = cmap[aid]
                if not isinstance(rec, dict):
                    continue
                if rec.get("fort_id") != seat_fort or rec.get("state") != "pending":
                    continue
                if d < int(rec.get("arrive_day") or 0):
                    continue
                vcid = str(rec.get("visitor_cid") or "")
                if pid and _in_service_of_lord(conn, vcid, pid):
                    rec["state"] = "received"
                    rec["opinion_applied"] = True
                    rec["opinion_delta"] = 0
                    if rec.get("word_ev_id"):
                        delivered_words.append(str(rec["word_ev_id"]))
                    continue
                if _is_gone_durable(conn, vcid, trav, seat_fort=seat_fort):
                    if not rec.get("opinion_applied"):
                        rec["opinion_applied"] = True
                        rec["opinion_delta"] = 0
                    rec["state"] = "departed"
                    rec["depart_day"] = d
                    if rec.get("word_ev_id"):
                        delivered_words.append(str(rec["word_ev_id"]))
                    continue
                if pid and _visitor_dealt_with(conn, vcid, pid, rec):
                    if not rec.get("opinion_applied"):
                        rec["opinion_applied"] = True
                        rec["opinion_delta"] = 0
                    rec["state"] = "received"
                    if rec.get("word_ev_id"):
                        delivered_words.append(str(rec["word_ev_id"]))
                    continue
                if at_seat:
                    if not rec.get("lord_at_seat_since_min"):
                        rec["lord_at_seat_since_min"] = d * 1440 + 360
                    rec["lord_present_accum_min"] = (
                        int(rec.get("lord_present_accum_min") or 0) + WAKING_DAY_MIN
                    )
                day_end_min = d * 1440 + 1260
                arr_min = int(rec.get("arrived_min") or (d * 1440))
                ref_min = max(arr_min, int(rec.get("lord_at_seat_since_min") or arr_min))
                if (
                    not rec.get("opinion_applied")
                    and int(rec.get("lord_present_accum_min") or 0) >= LORD_PRESENT_MIN_FOR_SNUB
                    and (day_end_min - ref_min) >= SNUB_WAIT_MIN
                ):
                    rec["opinion_applied"] = True
                    rec["opinion_delta"] = IGNORED_OPINION
                    rec["snubbed"] = True
                    side_effects.append((
                        vcid,
                        IGNORED_OPINION,
                        f"{_char_name(conn, vcid)} waited days in {lord_name}'s hall without being received.",
                        day_end_min,
                    ))

        prune_ids = [
            aid for aid, rec in cmap.items()
            if isinstance(rec, dict)
            and rec.get("state") == "departed"
            and (today_i - int(rec.get("depart_day") or 0)) > DEPARTED_RETENTION_DAYS
        ]
        for aid in prune_ids:
            cmap.pop(aid, None)
        s["arrivals_cursor_day"] = today_i

    save_arrivals_state(conn, _mut_sweep)

    for wev in delivered_words:
        if wev:
            try:
                word._set_state(conn, wev, "delivered", by="addressed")
            except Exception:
                pass

    for vcid, delta, mem_text, mem_min in side_effects:
        if pid and vcid and not _is_unavailable_to_arrive(conn, vcid):
            drama_engine._bump_edge(conn, vcid, pid, "OPINION_OF", delta)
            try:
                idle_engine._write_event_memory(conn, vcid, mem_text, int(mem_min))
            except Exception:
                pass
            try:
                from db import visits as _visits_sw
                _visits_sw.on_slight(conn, vcid, pid, "ignored", delta, int(mem_min))
            except Exception:
                pass


def on_visitor_departure(conn, visitor_cid, fort_id, today_ord, why="") -> None:
    """Close any active court_arrivals record when `visitor_cid` leaves `fort_id`.
    Applies -5 IGNORED_OPINION if left pending while lord_present_accum_min >= 1440
    (unless taken into service, war, dead, captive, or completed).
    """
    if conn is None or not visitor_cid or not fort_id:
        return
    from db import drama_engine, guests, idle_engine, word

    vcid = str(visitor_cid)
    fid = str(fort_id)
    today_i = int(today_ord if today_ord is not None else guests._today_ord(conn))
    pid = _player_id(conn)
    exempt = str(why or "") in (
        "taken_into_service",
        "war",
        "dead",
        "captive",
        "completed",
        "guest_right",
        "turned_out",
        "refused",
        "settled",
    )
    if not exempt and pid and _visitor_dealt_with(conn, vcid, pid):
        exempt = True

    lord_name = _char_name(conn, pid) or "the lord" if pid else "the lord"
    side_effects = []
    delivered_words = []

    def _mut_depart(s):
        cmap = s.get("court_arrivals") or {}
        for aid in sorted(cmap.keys()):
            rec = cmap[aid]
            if not isinstance(rec, dict):
                continue
            if str(rec.get("visitor_cid") or "") != vcid or str(rec.get("fort_id") or "") != fid:
                continue
            if rec.get("state") == "departed":
                continue
            if rec.get("state") == "pending" and not rec.get("opinion_applied"):
                if exempt or (pid and _visitor_dealt_with(conn, vcid, pid, rec)):
                    rec["opinion_applied"] = True
                    rec["opinion_delta"] = 0
                elif int(rec.get("lord_present_accum_min") or 0) >= LORD_PRESENT_MIN_FOR_SNUB:
                    rec["opinion_applied"] = True
                    rec["opinion_delta"] = IGNORED_OPINION
                    rec["snubbed"] = True
                    side_effects.append((
                        vcid,
                        IGNORED_OPINION,
                        f"{_char_name(conn, vcid)} departed {lord_name}'s court without ever being granted audience.",
                        today_i * 1440 + 720,
                    ))
            if rec.get("word_ev_id"):
                delivered_words.append(str(rec["word_ev_id"]))
            rec["state"] = "departed"
            rec["depart_day"] = today_i

    save_arrivals_state(conn, _mut_depart)

    for wev in delivered_words:
        if wev:
            try:
                word._set_state(conn, wev, "delivered", by="departed")
            except Exception:
                pass

    for scid, delta, mem_text, mem_min in side_effects:
        if pid and scid and _is_alive(conn, scid):
            drama_engine._bump_edge(conn, scid, pid, "OPINION_OF", delta)
            try:
                idle_engine._write_event_memory(conn, scid, mem_text, int(mem_min))
            except Exception:
                pass
            try:
                from db import visits as _visits_dp
                _visits_dp.on_slight(conn, scid, pid, "unreceived", delta, int(mem_min))
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Read-only State Builder for GET /api/arrivals/state (Zero DB/loc writes)
# ---------------------------------------------------------------------------

def get_arrivals_state(conn, pid: str = "", room_id: str = "") -> dict:
    """Pure read-only state payload for [[OPUS UI]] (/api/arrivals/state)."""
    from db import drama_engine, guests, knights, name_knowledge, word

    empty = {
        "in_player_great_hall": False,
        "in_host_great_hall": False,
        "receptions": [],
        "player_visit": None,
    }
    if conn is None:
        return empty
    pid = str(pid or _player_id(conn))
    if not pid:
        return empty

    locs = _live_locations(conn)
    cur_room = str(room_id or locs.get(pid) or "")
    now_i = int(drama_engine.now_abs(conn) or 0)

    seat_fort = word.seat_of(conn, pid) or ""
    player_hall_id = ""
    if seat_fort:
        keep_id = knights.keep_of_fort(conn, seat_fort) or ""
        for sid, rid, rname, rblob in _fort_room_rows(conn, seat_fort):
            role = ""
            if rblob:
                try:
                    role = str((json.loads(rblob) or {}).get("room_role") or "")
                except Exception:
                    role = ""
            if role == "great_hall" or "great hall" in str(rname or "").lower():
                if not player_hall_id or str(sid) == str(keep_id):
                    player_hall_id = str(rid)

    st = guests.load_state(conn)
    pv = st.get("player_visit")
    pv_out = None
    in_host_hall = False
    if isinstance(pv, dict) and pv.get("fort_id"):
        in_host_hall = bool(cur_room and cur_room == str(pv.get("great_hall_id") or ""))
        pv_out = {
            "fort_id": str(pv.get("fort_id") or ""),
            "great_hall_id": str(pv.get("great_hall_id") or ""),
            "chamber_room_name": str(pv.get("chamber_room_name") or ""),
            "hall_cried": bool(pv.get("hall_cried")),
            "host_decided": bool(pv.get("host_decided")),
            "host_decision": str(pv.get("host_decision") or "pending"),
            "host_snubbed": bool(pv.get("host_snubbed")),
            "host_away_reason": str(pv.get("host_away_reason") or ""),
        }

    in_player_hall = bool(cur_room and player_hall_id and cur_room == player_hall_id)

    receptions = []
    cmap = st.get("court_arrivals") or {}
    trav = _travelling_set(conn)
    for aid in sorted(cmap.keys()):
        rec = cmap[aid]
        if not isinstance(rec, dict):
            continue
        if rec.get("fort_id") != seat_fort or rec.get("state") != "pending":
            continue
        vcid = str(rec.get("visitor_cid") or "")
        if not _soul_at_fort(conn, vcid, seat_fort, trav, locs):
            continue
        if _visitor_dealt_with(conn, vcid, pid, rec):
            continue

        vrow = _one(
            conn,
            "MATCH (c:Character {id: $c}) "
            "RETURN coalesce(c.name, ''), c.roles, c.gender, coalesce(c.is_noble, false)",
            {"c": vcid},
        )
        raw_name = str(vrow[0] or "A visitor") if vrow else "A visitor"
        roles = list(vrow[1] or []) if vrow else []
        gender = vrow[2] if vrow else None
        is_noble = bool(vrow[3]) if vrow else False
        trows = _rows(
            conn,
            "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
            "RETURN coalesce(t.name, '') ORDER BY t.id",
            {"c": vcid},
        )
        tnames = [str(r[0]) for r in trows if r and r[0]]
        cried = bool(rec.get("cried_in_hall"))

        pinfo = name_knowledge.perceived_npc(
            conn,
            pid,
            vcid,
            raw_name,
            roles=roles,
            gender=gender,
            is_noble=is_noble,
            titles=tnames or None,
        )
        known = bool(pinfo.get("known"))
        shown_name = str(pinfo.get("name") or raw_name)
        style = _cried_style_of(conn, vcid) if (known or is_noble) else ""

        sender_name = ""
        scid = str(rec.get("sender_cid") or "")
        if scid:
            sraw = _char_name(conn, scid)
            srow = _one(
                conn,
                "MATCH (c:Character {id: $c}) RETURN c.roles, c.gender, coalesce(c.is_noble, false)",
                {"c": scid},
            )
            strows = _rows(
                conn,
                "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                "RETURN coalesce(t.name, '') ORDER BY t.id",
                {"c": scid},
            )
            stnames = [str(r[0]) for r in strows if r and r[0]]
            sp = name_knowledge.perceived_npc(
                conn,
                pid,
                scid,
                sraw or "A ruler",
                roles=list(srow[0] or []) if srow else None,
                gender=(srow[1] if srow else None),
                is_noble=bool(srow[2]) if srow else True,
                titles=stnames or None,
            )
            sender_name = str(sp.get("name") or sraw)
            reason_label = _reason_label_for(str(rec.get("kind") or "noble"), str(rec.get("reason") or ""), sender_name)
        else:
            reason_label = str(rec.get("reason_label") or "")

        arrived_min = int(rec.get("arrived_min") or 0)
        seat_since = int(rec.get("lord_at_seat_since_min") or arrived_min)
        ref_min = max(arrived_min, seat_since)
        prompt_until = ref_min + PROMPT_RECEPTION_WINDOW_MIN
        is_prompt = now_i <= prompt_until

        receptions.append({
            "id": str(rec.get("id") or aid),
            "visitor_cid": vcid,
            "name": shown_name,
            "known": known,
            "style": style,
            "kind": str(rec.get("kind") or "noble"),
            "reason_label": reason_label,
            "seeking_service": str(rec.get("kind") or "") == "seeker",
            "sender_name": sender_name,
            "party_count": max(1, len(rec.get("party_cids") or [vcid])),
            "arrived_min": arrived_min,
            "prompt_until_min": prompt_until,
            "is_prompt": is_prompt,
            "cried_in_hall": cried,
        })

    receptions.sort(key=lambda r: (int(r["arrived_min"]), str(r["id"])))
    return {
        "in_player_great_hall": in_player_hall,
        "in_host_great_hall": in_host_hall,
        "receptions": receptions,
        "player_visit": pv_out,
    }


def register_reaction_kind() -> None:
    from db import reaction_lane
    reaction_lane.register(
        "host_arrival",
        _build_host_arrival,
        _apply_host_arrival,
        key=lambda p: (
            f"{p.get('fort_id', '')}|{p.get('pid', '')}|"
            f"{int(p.get('arrived_min') or 0)}|{int(p.get('seq') or 0)}"
        ),
        speaks=(),
        ttl_days=1,
        on_stale=_stale_host_arrival,
    )


register_reaction_kind()
